"""Insights: readiness, re-issue list, what-if preview and replacement drafts (SPEC 7.11)."""

from __future__ import annotations

import ast
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from shipset import checks, insights, labels
from shipset import models as m
from shipset.change import apply_corrections, receive_change
from shipset.ingest import ingest_fixtures
from shipset.normalize import normalize
from shipset.parse import parse_with_warnings
from shipset.store import GraphStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
CHANGES = FIXTURES / "changes"
SCENARIOS = json.loads((FIXTURES / "expected" / "changes.json").read_text(encoding="utf-8"))[
    "changes"
]
SCENARIO_IDS = [s["shipment"] for s in SCENARIOS]
REFS = ["SHP-001", "SHP-002", "SHP-003", "SHP-004", "SHP-005", "SHP-006"]
SOURCE_TYPES = [t for t, role in m.DOCUMENT_ROLE_BY_TYPE.items() if role == m.ROLE_SOURCE]
FIXED_AT = datetime(2026, 12, 5, 9, 30, tzinfo=timezone.utc)


def fixed_clock() -> datetime:
    return FIXED_AT


@pytest.fixture
def built(tmp_path):
    """A writable store built from the committed fixtures."""
    s = GraphStore(str(tmp_path / "store"))
    s.apply_schema()
    ingest_fixtures(s, FIXTURES)
    s.flush()
    yield s
    s.close()


def scenario_text(scenario) -> str:
    return (FIXTURES / scenario["file"]).read_text(encoding="utf-8")


def seal_change(store):
    """The SHP-001 seal change, applied for real."""
    text = (CHANGES / "SHP-001.container_seal_notice.txt").read_text(encoding="utf-8")
    return receive_change(store, "SHP-001", text, now=fixed_clock)


def hash_store_files(store) -> dict:
    """SHA-256 of every file under the store directory; the engine's lock files cannot be read
    while the store is open and are recorded as locked."""
    root = Path(store.path)
    found = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            found[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        except PermissionError:
            found[path.relative_to(root).as_posix()] = "locked"
    return found


# -- preview ---------------------------------------------------------------------------------


@pytest.mark.parametrize("scenario", SCENARIOS, ids=SCENARIO_IDS)
def test_preview_reports_the_stale_set_of_the_real_change(built, scenario):
    ref = scenario["shipment"]
    preview = insights.preview_change(built, ref, scenario_text(scenario))
    assert preview["preview"] is True
    assert preview["noop"] is False
    expected = {(s["document_type"], s["field"]) for s in scenario["stale"]}
    stale = {(f["document_type"], f["field"]) for f in preview["findings"] if f["check"] == "C1"}
    assert stale == expected
    assert {(f["document_type"], f["field"]) for f in preview["new_findings"]} == expected

    real = receive_change(built, ref, scenario_text(scenario), now=fixed_clock)
    assert {(f.document_type, f.field) for f in real.findings if f.check == "C1"} == stale
    assert preview["change_key"] == real.change_key == "CHG-0001"
    assert preview["summary"] == real.summary
    assert preview["message"] == real.message
    assert preview["document_type"] == real.document_type
    assert [(f["document_type"], f["field"], f["old"], f["new"]) for f in preview["fields"]] == [
        tuple(f) for f in real.fields
    ]
    assert [(x["document_type"], x["no"]) for x in preview["lines"]] == list(real.lines)
    assert [f["key"] for f in preview["findings"]] == [f.key for f in real.findings]


def test_preview_has_the_change_json_shape(built):
    scenario = SCENARIOS[0]
    preview = insights.preview_change(built, scenario["shipment"], scenario_text(scenario))
    assert set(preview) == {
        "shipment_ref",
        "document_type",
        "change_key",
        "summary",
        "message",
        "noop",
        "fields",
        "lines",
        "new_findings",
        "findings",
        "preview",
    }
    finding = preview["findings"][0]
    assert finding["check_name"] == m.CHECK_NAMES[finding["check"]]
    assert finding["cypher"] == checks.QUERIES[finding["check"]]
    json.dumps(preview)


def test_three_previews_leave_every_file_identical_and_the_next_change_is_chg_0001(built):
    before = hash_store_files(built)
    assert before["graph.json"] != "locked"
    assert any(name.startswith("wal/") and h != "locked" for name, h in before.items())
    for scenario in SCENARIOS:
        insights.preview_change(built, scenario["shipment"], scenario_text(scenario))
    built.flush()
    assert hash_store_files(built) == before
    assert built.read("MATCH (c:Change) RETURN count(c) AS n") == [{"n": 0}]
    assert built.read("MATCH (v:Value {current: false}) RETURN count(v) AS n") == [{"n": 0}]
    assert seal_change(built).change_key == "CHG-0001"


def test_preview_of_an_unchanged_document_is_a_noop(built):
    original = (FIXTURES / "shipments" / "SHP-001" / "container_seal_notice.txt").read_text(
        encoding="utf-8"
    )
    preview = insights.preview_change(built, "SHP-001", original)
    assert preview["preview"] is True
    assert preview["noop"] is True
    assert preview["change_key"] is None and preview["fields"] == []


def test_preview_refuses_bad_input_like_the_real_change_and_changes_nothing(built):
    before = hash_store_files(built)
    with pytest.raises(ValueError):
        insights.preview_change(built, "SHP-001", "this is not a document")
    booking = (FIXTURES / "shipments" / "SHP-001" / "draft_bl.txt").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="not a source document"):
        insights.preview_change(built, "SHP-001", booking)
    tally = (FIXTURES / "shipments" / "SHP-004" / "loading_tally.txt").read_text(encoding="utf-8")
    duplicated = tally.replace("2 | Frozen Tuna Loins", "1 | Frozen Tuna Loins")
    with pytest.raises(ValueError, match="duplicate line numbers"):
        insights.preview_change(built, "SHP-004", duplicated)
    assert hash_store_files(built) == before


def test_preview_after_a_real_change_sees_the_new_state(built):
    seal_change(built)
    scenario = SCENARIOS[1]  # SHP-002, another shipment: unaffected by the SHP-001 change
    preview = insights.preview_change(built, scenario["shipment"], scenario_text(scenario))
    assert preview["change_key"] == "CHG-0002"
    assert built.read("MATCH (c:Change) RETURN count(c) AS n") == [{"n": 1}]


# -- readiness -------------------------------------------------------------------------------


def by_ref(entries):
    return {e["ref"]: e for e in entries}


def test_readiness_on_the_pristine_store(built):
    entries = insights.readiness(built)
    assert [e["ref"] for e in entries] == REFS
    status = {e["ref"]: e["status"] for e in entries}
    assert status == {
        "SHP-001": "ready",
        "SHP-002": "ready",
        "SHP-003": "blocked",
        "SHP-004": "ready",
        "SHP-005": "blocked",
        "SHP-006": "ready",
    }
    shp3, shp5, shp1 = by_ref(entries)["SHP-003"], by_ref(entries)["SHP-005"], entries[0]
    assert (shp3["open_errors"], shp3["open_warnings"]) == (2, 0)
    assert shp3["by_check"] == {"C1": 0, "C2": 1, "C3": 1, "C4": 0}
    assert (shp5["open_errors"], shp5["open_warnings"]) == (1, 1)
    assert shp5["by_check"] == {"C1": 0, "C2": 1, "C3": 0, "C4": 1}
    assert shp1["by_check"] == {"C1": 0, "C2": 0, "C3": 0, "C4": 0}
    assert shp3["sentence"] == (
        "Not ready: 1 value conflicts with another document and 1 total does not match its lines."
    )
    assert shp5["sentence"] == (
        "Not ready: 1 value conflicts with another document and 1 container number fails "
        "the ISO 6346 check digit."
    )
    assert shp1["sentence"] == "Ready: no open findings."


def test_readiness_entry_shape_and_documents(built):
    entry = insights.readiness(built, "SHP-003")[0]
    assert set(entry) == {
        "ref",
        "status",
        "open_errors",
        "open_warnings",
        "by_check",
        "documents",
        "sentence",
        "context",
    }
    assert [d["document_type"] for d in entry["documents"]] == list(m.DOCUMENT_TYPES)
    opened = {d["document_type"]: d["open"] for d in entry["documents"] if d["open"]}
    assert opened == {"commercial_invoice": 1, "packing_list": 1}
    json.dumps(entry)


def test_readiness_context_is_the_fixed_icc_note(built):
    contexts = {e["context"] for e in insights.readiness(built)}
    assert contexts == {insights.READINESS_CONTEXT}
    note = insights.READINESS_CONTEXT
    assert "65–80%" in note and "ICC Banking Commission" in note
    assert "not a bank's examination" in note


def test_readiness_with_a_ref_gives_one_entry(built):
    entries = insights.readiness(built, "SHP-005")
    assert len(entries) == 1 and entries[0]["ref"] == "SHP-005"
    assert entries[0] == by_ref(insights.readiness(built))["SHP-005"]


def test_readiness_of_an_unknown_shipment_raises(built):
    with pytest.raises(ValueError, match="Unknown shipment SHP-099."):
        insights.readiness(built, "SHP-099")


def test_readiness_follows_the_change_and_the_corrections(built):
    seal_change(built)
    entry = insights.readiness(built, "SHP-001")[0]
    assert entry["status"] == "blocked"
    assert entry["by_check"]["C1"] == 5
    assert entry["open_errors"] == 5 and entry["open_warnings"] == 0
    assert entry["sentence"] == "Not ready: 5 documents still state the old seal number."
    assert {d["document_type"] for d in entry["documents"] if d["open"]} == {
        "commercial_invoice",
        "packing_list",
        "shipping_instruction",
        "draft_bl",
        "health_certificate",
    }
    assert by_ref(insights.readiness(built))["SHP-002"]["status"] == "ready"

    apply_corrections(built, "SHP-001", now=fixed_clock)
    entry = insights.readiness(built, "SHP-001")[0]
    assert entry["status"] == "ready"
    assert entry["by_check"]["C1"] == 0 and entry["sentence"] == "Ready: no open findings."


def test_readiness_names_every_stale_field(built):
    scenario = SCENARIOS[1]  # SHP-002: vessel and voyage
    receive_change(built, scenario["shipment"], scenario_text(scenario))
    entry = insights.readiness(built, "SHP-002")[0]
    assert entry["by_check"]["C1"] == 7
    assert entry["sentence"] == (
        "Not ready: 4 documents still state the old vessel and voyage number."
    )


def test_readiness_review_when_only_a_warning_is_open(built):
    # remove the SHP-005 conflict (draft B/L voyage) and only the C4 warning stays
    built.write_tx(
        [
            (
                "MATCH (v:Value {key: 'SHP-005/draft_bl/voyage@1'}) "
                "SET v.raw = 'V104E', v.norm = 'V104E'",
                {},
            )
        ]
    )
    entry = insights.readiness(built, "SHP-005")[0]
    assert entry["status"] == "review"
    assert (entry["open_errors"], entry["open_warnings"]) == (0, 1)
    assert entry["sentence"] == "Review: 1 container number fails the ISO 6346 check digit."


# -- re-issue list ---------------------------------------------------------------------------


def test_reissue_after_the_seal_change_lists_five_documents(built):
    seal_change(built)
    result = insights.reissue_list(built, "SHP-001")
    assert result["ref"] == "SHP-001"
    assert [d["document_type"] for d in result["documents"]] == [
        "commercial_invoice",
        "packing_list",
        "shipping_instruction",
        "draft_bl",
        "health_certificate",
    ]
    for document in result["documents"]:
        assert document["title"] == checks.DOCUMENT_NAMES[document["document_type"]]
        assert (document["version"], document["next_version"]) == (1, 2)
        [item] = document["items"]
        fmt = labels.format_of(document["document_type"], "seal_no")
        assert item["field"] == "seal_no"
        assert item["says"] == labels.render_value(fmt, normalize("seal_no", "RS19252914"))
        assert item["should_say"] == labels.render_value(fmt, normalize("seal_no", "RS47882505"))
        assert item["check"] == "C1" and item["action"] is None
        assert item["finding_key"] == f"SHP-001/C1/{document['document_type']}/seal_no@1"
    assert result["request_text"] == (
        "Please re-issue these documents for SHP-001:\n"
        "Commercial Invoice (version 1, next version 2):\n"
        "  - seal number: change RS19252914 to RS47882505\n"
        "Packing List (version 1, next version 2):\n"
        "  - seal number: change RS19252914 to RS47882505\n"
        "Shipping Instruction (version 1, next version 2):\n"
        "  - seal number: change RS19252914 to RS47882505\n"
        "Draft B/L (version 1, next version 2):\n"
        "  - seal number: change RS19252914 to RS47882505\n"
        "Health Certificate (version 1, next version 2):\n"
        "  - seal number: change RS19252914 to RS47882505"
    )
    json.dumps(result)


def test_reissue_writes_each_value_in_the_documents_own_format(built):
    scenario = SCENARIOS[1]  # SHP-002: the vessel is written differently in each document
    receive_change(built, scenario["shipment"], scenario_text(scenario))
    documents = {
        d["document_type"]: d for d in insights.reissue_list(built, "SHP-002")["documents"]
    }
    vessels = {}
    for doc_type, document in documents.items():
        for item in document["items"]:
            assert item["should_say"] == labels.render_value(
                labels.format_of(doc_type, item["field"]),
                normalize(
                    item["field"], {"vessel": "MEKONG DAWN", "voyage": "V185E"}[item["field"]]
                ),
            )
            if item["field"] == "vessel":
                vessels[doc_type] = item["should_say"]
    assert len(set(vessels.values())) > 1  # the formats really differ
    assert set(vessels) == {
        "commercial_invoice",
        "draft_bl",
        "health_certificate",
        "shipping_instruction",
    }
    assert {i["field"] for i in documents["commercial_invoice"]["items"]} == {"vessel", "voyage"}


def test_reissue_is_empty_after_corrections(built):
    seal_change(built)
    apply_corrections(built, "SHP-001", now=fixed_clock)
    assert insights.reissue_list(built, "SHP-001") == {
        "ref": "SHP-001",
        "documents": [],
        "request_text": "",
    }


def test_reissue_is_empty_for_a_clean_shipment(built):
    assert insights.reissue_list(built, "SHP-006")["documents"] == []


def test_reissue_c3_and_c4_items_carry_an_action(built):
    shp3 = insights.reissue_list(built, "SHP-003")
    documents = {d["document_type"]: d for d in shp3["documents"]}
    assert list(documents) == ["commercial_invoice", "packing_list"]
    [c2] = documents["commercial_invoice"]["items"]
    assert (c2["check"], c2["field"], c2["says"], c2["should_say"], c2["action"]) == (
        "C2",
        "net_weight_kg",
        "16450 kg",
        "16300 kg",
        None,
    )
    [c3] = documents["packing_list"]["items"]
    assert (c3["check"], c3["field"], c3["says"], c3["should_say"]) == (
        "C3",
        "gross_weight_kg",
        "17,561.00 KGS",
        None,
    )
    assert c3["action"] == "check line totals (line 2)"
    assert shp3["request_text"] == (
        "Please re-issue these documents for SHP-003:\n"
        "Commercial Invoice (version 1, next version 2):\n"
        "  - net weight: change 16450 kg to 16300 kg\n"
        "Packing List (version 1, next version 2):\n"
        "  - gross weight 17,561.00 KGS: check line totals (line 2)"
    )

    shp5 = insights.reissue_list(built, "SHP-005")
    documents = {d["document_type"]: d for d in shp5["documents"]}
    assert list(documents) == ["container_seal_notice", "draft_bl"]
    [c4] = documents["container_seal_notice"]["items"]
    assert (c4["check"], c4["field"], c4["says"], c4["should_say"]) == (
        "C4",
        "container_no",
        "ZJCU 692409-2",
        None,
    )
    assert c4["action"] == "confirm container number with the carrier"
    [c2] = documents["draft_bl"]["items"]
    assert (c2["field"], c2["says"], c2["should_say"]) == ("voyage", "V140E", "V104E")


def test_reissue_total_that_only_disagrees_with_its_lines_names_no_line(built):
    # the stated gross total of the SHP-006 packing list no longer matches its lines
    built.write_tx(
        [
            (
                "MATCH (v:Value {key: 'SHP-006/packing_list/gross_weight_kg@1'}) "
                "SET v.raw = '1.00 KGS', v.norm = '1.00'",
                {},
            )
        ]
    )
    items = [
        item
        for document in insights.reissue_list(built, "SHP-006")["documents"]
        for item in document["items"]
        if item["check"] == "C3"
    ]
    assert [i["action"] for i in items] == ["check line totals"]


def test_reissue_after_the_tally_change_covers_values_and_follows_corrections(built):
    scenario = SCENARIOS[2]  # SHP-004
    receive_change(built, scenario["shipment"], scenario_text(scenario))
    result = insights.reissue_list(built, "SHP-004")
    stale = {(s["document_type"], s["field"]) for s in scenario["stale"]}
    listed = {
        (d["document_type"], i["field"])
        for d in result["documents"]
        for i in d["items"]
        if i["check"] == "C1"
    }
    assert listed == stale
    assert all(
        i["should_say"] for d in result["documents"] for i in d["items"] if i["check"] == "C1"
    )
    assert result["request_text"].startswith("Please re-issue these documents for SHP-004:")
    apply_corrections(built, "SHP-004", now=fixed_clock)
    assert insights.reissue_list(built, "SHP-004")["documents"] == []


def test_reissue_of_an_unknown_shipment_raises(built):
    with pytest.raises(ValueError, match="Unknown shipment SHP-099."):
        insights.reissue_list(built, "SHP-099")


def test_reissue_reads_do_not_write(built):
    seal_change(built)
    before = hash_store_files(built)
    insights.reissue_list(built, "SHP-001")
    insights.readiness(built)
    built.flush()
    assert hash_store_files(built) == before


# -- draft replacement document --------------------------------------------------------------

REPLACEMENTS = {
    "booking_confirmation": {"vessel": "MEKONG DAWN", "voyage": "V185E"},
    "container_seal_notice": {"seal_no": "RS47882505"},
    "loading_tally": {"total_cartons": "1500", "gross_weight_kg": "15999.00"},
    "sales_contract": {"incoterm": "CIF", "invoice_amount": "99,999.00"},
}


def current_graph_state(store, ref, doc_type):
    key = f"{ref}/{doc_type}"
    fields = {
        r["field"]: r["raw"]
        for r in store.read(
            "MATCH (:Document {key: $k})-[:STATES]->(v:Value {current: true}) "
            "RETURN v.field AS field, v.raw AS raw",
            {"k": key},
        )
    }
    lines = [
        (r["no"], r["description"], r["cartons"], r["net"], r["gross"])
        for r in store.read(
            "MATCH (:Document {key: $k})-[:HAS_LINE]->(l:Line {current: true}) "
            "RETURN l.no AS no, l.description AS description, l.cartons AS cartons, "
            "l.net_kg_raw AS net, l.gross_kg_raw AS gross ORDER BY no",
            {"k": key},
        )
    ]
    return fields, lines


def parsed_state(text, ref):
    document, problems = parse_with_warnings(text, ref)
    assert problems == []
    lines = [(x.no, x.description, x.cartons, x.net_kg, x.gross_kg) for x in document.lines]
    return document.type, document.fields, lines


def test_the_four_source_types_are_covered():
    assert set(REPLACEMENTS) == set(SOURCE_TYPES)


@pytest.mark.parametrize("ref", ["SHP-001", "SHP-004"])
@pytest.mark.parametrize("doc_type", SOURCE_TYPES)
def test_draft_parses_back_to_the_graph_plus_the_replacements(built, ref, doc_type):
    text = insights.draft_source_document(built, ref, doc_type, REPLACEMENTS[doc_type])
    fields, lines = current_graph_state(built, ref, doc_type)
    parsed_type, parsed_fields, parsed_lines = parsed_state(text, ref)
    assert parsed_type == doc_type
    assert parsed_fields == {**fields, **REPLACEMENTS[doc_type]}
    assert parsed_lines == lines
    assert set(REPLACEMENTS[doc_type]) <= set(parsed_fields)


@pytest.mark.parametrize("doc_type", SOURCE_TYPES)
def test_draft_without_replacements_is_the_current_document(built, doc_type):
    text = insights.draft_source_document(built, "SHP-002", doc_type, {})
    fields, lines = current_graph_state(built, "SHP-002", doc_type)
    assert parsed_state(text, "SHP-002") == (doc_type, fields, lines)
    original = (FIXTURES / "shipments" / "SHP-002" / f"{doc_type}.txt").read_text(encoding="utf-8")
    assert text == original  # the fixtures were written by the same renderer


def test_draft_reads_the_current_revision_after_a_change(built):
    scenario = SCENARIOS[2]  # SHP-004 tally: totals and line 1 change
    receive_change(built, scenario["shipment"], scenario_text(scenario))
    text = insights.draft_source_document(built, "SHP-004", "loading_tally", {})
    fields, lines = current_graph_state(built, "SHP-004", "loading_tally")
    assert parsed_state(text, "SHP-004") == ("loading_tally", fields, lines)
    assert lines[0][2] == 160  # the new line 1, not the first revision
    changed = (FIXTURES / scenario["file"]).read_text(encoding="utf-8")
    assert parse_with_warnings(changed, "SHP-004")[0].fields == parsed_state(text, "SHP-004")[1]


def test_draft_goes_straight_into_the_change_flow(built):
    text = insights.draft_source_document(
        built, "SHP-001", "container_seal_notice", {"seal_no": "RS47882505"}
    )
    before = hash_store_files(built)
    preview = insights.preview_change(built, "SHP-001", text)
    assert preview["noop"] is False and preview["preview"] is True
    assert [(f["field"], f["old"], f["new"]) for f in preview["fields"]] == [
        ("seal_no", "RS19252914", "RS47882505")
    ]
    assert len([f for f in preview["findings"] if f["check"] == "C1"]) == 5
    built.flush()
    assert hash_store_files(built) == before
    real = receive_change(built, "SHP-001", text)
    assert real.fields == (("container_seal_notice", "seal_no", "RS19252914", "RS47882505"),)


def test_draft_with_the_current_values_is_a_noop_change(built):
    fields, _ = current_graph_state(built, "SHP-001", "container_seal_notice")
    text = insights.draft_source_document(built, "SHP-001", "container_seal_notice", fields)
    assert insights.preview_change(built, "SHP-001", text)["noop"] is True


def test_draft_replacement_is_written_as_given(built):
    text = insights.draft_source_document(
        built, "SHP-001", "container_seal_notice", {"seal_no": "  ab 12 "}
    )
    assert parsed_state(text, "SHP-001")[1]["seal_no"] == "ab 12"


def test_draft_rejects_a_document_that_is_not_a_source(built):
    with pytest.raises(ValueError) as refused:
        insights.draft_source_document(built, "SHP-001", "draft_bl", {"seal_no": "X"})
    assert (
        str(refused.value)
        == "The Draft B/L is not a source document, so no replacement can be drafted."
    )


def test_draft_rejects_an_unknown_document_type(built):
    with pytest.raises(ValueError) as refused:
        insights.draft_source_document(built, "SHP-001", "bill_of_sale", {})
    assert str(refused.value) == "bill_of_sale is not a document type."


def test_draft_rejects_an_unknown_field(built):
    with pytest.raises(ValueError) as refused:
        insights.draft_source_document(built, "SHP-001", "container_seal_notice", {"vessel": "X"})
    assert str(refused.value) == "The Container and Seal Notice has no field vessel."
    with pytest.raises(ValueError, match="has no field nonsense"):
        insights.draft_source_document(built, "SHP-001", "loading_tally", {"nonsense": "1"})


@pytest.mark.parametrize("raw", ["", "   ", "RS1\nRS2", "RS1\rRS2"])
def test_draft_rejects_a_value_that_is_not_one_line(built, raw):
    with pytest.raises(ValueError) as refused:
        insights.draft_source_document(built, "SHP-001", "container_seal_notice", {"seal_no": raw})
    assert (
        str(refused.value)
        == "The seal number of the Container and Seal Notice must be one line of text."
    )


def test_draft_rejects_text_that_would_not_read_back_the_same(built, monkeypatch):
    # no source document has a combined line, so make the renderer lose a value instead
    real = insights.render_document
    monkeypatch.setattr(
        insights, "render_document", lambda doc: real(doc).replace("RS47882505", "RS00000000")
    )
    with pytest.raises(ValueError) as refused:
        insights.draft_source_document(
            built, "SHP-001", "container_seal_notice", {"seal_no": "RS47882505"}
        )
    assert str(refused.value) == (
        "The values given cannot be written into a Container and Seal Notice that reads back "
        "the same."
    )
    monkeypatch.setattr(insights, "render_document", lambda doc: "not a document")
    with pytest.raises(ValueError, match="cannot be written into a Container and Seal Notice"):
        insights.draft_source_document(built, "SHP-001", "container_seal_notice", {})


def test_draft_of_a_missing_document_or_shipment_raises(built):
    with pytest.raises(ValueError, match="SHP-099 has no Container and Seal Notice."):
        insights.draft_source_document(built, "SHP-099", "container_seal_notice", {})


def test_draft_reads_do_not_write(built):
    before = hash_store_files(built)
    insights.draft_source_document(built, "SHP-001", "booking_confirmation", {"vessel": "X"})
    built.flush()
    assert hash_store_files(built) == before


# -- module rules ----------------------------------------------------------------------------

MODEL_PACKAGES = ("anthropic", "neo4j", "neo4j_graphrag", "openai")
FILES_OF_7A = (
    Path(insights.__file__),
    Path(__file__),
)


@pytest.mark.parametrize("path", FILES_OF_7A, ids=lambda p: p.name)
def test_no_model_import_and_python_39_syntax(path):
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, feature_version=(3, 9))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
            imported.add(node.module)
            imported |= {f"{node.module}.{alias.name}" for alias in node.names}
    assert not imported & set(MODEL_PACKAGES)
    assert not imported & {"shipset.ask", "shipset.extract"}


def test_draft_with_line_changes_rebuilds_the_tally_scenario(built):
    target, _ = parse_with_warnings(
        (CHANGES / "SHP-004.loading_tally.txt").read_text(encoding="utf-8"), "SHP-004"
    )
    lines = {
        line.no: {"cartons": str(line.cartons), "net_kg": line.net_kg, "gross_kg": line.gross_kg}
        for line in target.lines
    }
    text = insights.draft_source_document(
        built, "SHP-004", m.DOC_LOADING_TALLY, dict(target.fields), lines=lines
    )
    again, _ = parse_with_warnings(text, "SHP-004")
    assert again.fields == target.fields
    assert again.lines == target.lines
    preview = insights.preview_change(built, "SHP-004", text)
    real_text = (CHANGES / "SHP-004.loading_tally.txt").read_text(encoding="utf-8")
    real = insights.preview_change(built, "SHP-004", real_text)
    assert {f["key"] for f in preview["new_findings"]} == {f["key"] for f in real["new_findings"]}


def test_draft_line_changes_are_validated(built):
    with pytest.raises(ValueError, match="has no line 99"):
        insights.draft_source_document(
            built, "SHP-004", m.DOC_LOADING_TALLY, {}, lines={99: {"cartons": "1"}}
        )
    with pytest.raises(ValueError, match="whole number of cartons"):
        insights.draft_source_document(
            built, "SHP-004", m.DOC_LOADING_TALLY, {}, lines={1: {"cartons": "many"}}
        )
    with pytest.raises(ValueError, match="whole number of cartons"):
        insights.draft_source_document(
            built, "SHP-004", m.DOC_LOADING_TALLY, {}, lines={1: {"colour": "red"}}
        )
