"""Change engine: receive a replacement source document, then apply corrections (SPEC 7.7)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from shipset import change
from shipset.change import apply_corrections, receive_change
from shipset.checks import persist_statements, run_checks
from shipset.ingest import ingest_fixtures
from shipset.normalize import normalize
from shipset.store import GraphStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
CHANGES = FIXTURES / "changes"
FIXED_AT = datetime(2026, 12, 5, 9, 30, tzinfo=timezone.utc)


def fixed_clock() -> datetime:
    return FIXED_AT


def change_text(ref: str, doc_type: str) -> str:
    return (CHANGES / f"{ref}.{doc_type}.txt").read_text(encoding="utf-8")


@pytest.fixture
def built(tmp_path):
    """A writable store built from the committed fixtures."""
    s = GraphStore(str(tmp_path / "store"))
    s.apply_schema()
    ingest_fixtures(s, FIXTURES)
    yield s
    s.close()


def test_seal_change_creates_a_change_and_supersedes_the_seal(built):
    result = receive_change(
        built, "SHP-001", change_text("SHP-001", "container_seal_notice"), now=fixed_clock
    )
    assert result.change_key == "CHG-0001"
    assert result.noop is False
    assert result.fields == (("container_seal_notice", "seal_no", "RS19252914", "RS47882505"),)
    assert result.lines == ()

    rows = built.read(
        "MATCH (c:Change {key: 'CHG-0001'})-[:INTRODUCED]->(new:Value)-[:SUPERSEDES]->(old:Value) "
        "MATCH (d:Document)-[:STATES]->(new) "
        "RETURN c.at AS at, c.actor AS actor, c.summary AS summary, d.key AS doc, "
        "d.version AS version, new.key AS new, new.raw AS raw, new.norm AS norm, "
        "new.rev AS rev, new.current AS new_current, old.key AS old, old.current AS old_current"
    )
    assert rows == [
        {
            "at": "2026-12-05T09:30:00Z",
            "actor": "clerk",
            "summary": rows[0]["summary"],
            "doc": "SHP-001/container_seal_notice",
            "version": 2,
            "new": "SHP-001/container_seal_notice/seal_no@2",
            "raw": "RS47882505",
            "norm": "RS47882505",
            "rev": 2,
            "new_current": True,
            "old": "SHP-001/container_seal_notice/seal_no@1",
            "old_current": False,
        }
    ]
    assert "seal_no" in rows[0]["summary"]


def test_tally_change_supersedes_totals_and_line_1(built):
    result = receive_change(
        built, "SHP-004", change_text("SHP-004", "loading_tally"), now=fixed_clock
    )
    assert sorted(f[1] for f in result.fields) == [
        "gross_weight_kg",
        "net_weight_kg",
        "total_cartons",
    ]
    assert result.lines == (("loading_tally", 1),)

    rows = built.read(
        "MATCH (c:Change {key: $change})-[:INTRODUCED]->(new:Line)-[:SUPERSEDES]->(old:Line) "
        "MATCH (d:Document)-[:HAS_LINE]->(new) "
        "MATCH (new)-[:OF]->(p:Product) "
        "MATCH (new)-[:PACKED_IN]->(box:Container) "
        "MATCH (old)-[:OF]->(p) "
        "MATCH (old)-[:PACKED_IN]->(box) "
        "RETURN d.key AS doc, new.key AS new, new.no AS no, new.rev AS rev, "
        "new.current AS current, old.current AS old_current, new.cartons AS cartons, "
        "new.net_kg AS net_kg, new.gross_kg AS gross_kg, new.net_kg_raw AS net_kg_raw, "
        "new.description AS description, p.key AS product, box.key AS box",
        {"change": result.change_key},
    )
    assert rows == [
        {
            "doc": "SHP-004/loading_tally",
            "new": "SHP-004/loading_tally/line/1@2",
            "no": 1,
            "rev": 2,
            "current": True,
            "old_current": False,
            "cartons": 160,
            "net_kg": "1600.00",
            "gross_kg": "1720.00",
            "net_kg_raw": "1600.00",
            "description": "Frozen Snakehead Fillets",
            "product": "PRD-FROZEN-SNAKEHEAD-FILLETS",
            "box": "ZLMU8459292",
        }
    ]
    version = built.read("MATCH (d:Document {key: 'SHP-004/loading_tally'}) RETURN d.version AS v")
    assert version == [{"v": 2}]  # bumped once, not once per value


def test_second_change_takes_the_next_change_number(built):
    first = receive_change(built, "SHP-001", change_text("SHP-001", "container_seal_notice"))
    second = receive_change(built, "SHP-002", change_text("SHP-002", "booking_confirmation"))
    assert (first.change_key, second.change_key) == ("CHG-0001", "CHG-0002")
    at = built.read("MATCH (c:Change {key: 'CHG-0002'}) RETURN c.at AS at")[0]["at"]
    assert datetime.fromisoformat(at.replace("Z", "+00:00")).tzinfo is not None


def test_unchanged_document_is_a_noop_that_writes_nothing(built, tmp_path):
    original = (FIXTURES / "shipments" / "SHP-001" / "container_seal_notice.txt").read_text(
        encoding="utf-8"
    )
    built.flush()
    before = (tmp_path / "store" / "graph.json").read_bytes()
    result = receive_change(built, "SHP-001", original)
    assert result.noop is True
    assert result.change_key is None and result.fields == () and result.lines == ()
    assert "nothing was written" in result.message
    built.flush()
    assert (tmp_path / "store" / "graph.json").read_bytes() == before


def test_issued_or_missing_document_is_refused(built):
    issued = (FIXTURES / "shipments" / "SHP-001" / "draft_bl.txt").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="source"):
        receive_change(built, "SHP-001", issued)
    with pytest.raises(ValueError, match="SHP-999"):
        receive_change(built, "SHP-999", change_text("SHP-001", "container_seal_notice"))


def graph_json(store) -> bytes:
    store.flush()
    return (Path(store.path) / "graph.json").read_bytes()


def test_failing_statement_in_receive_change_leaves_graph_json_identical(built, monkeypatch):
    before = graph_json(built)
    # values and lines are already written when the version bump fails
    monkeypatch.setattr(change, "BUMP_VERSION", "THIS IS NOT CYPHER")
    with pytest.raises(Exception):  # noqa: B017 - the exact error is Relate's
        receive_change(built, "SHP-004", change_text("SHP-004", "loading_tally"))
    assert graph_json(built) == before
    assert built.read("MATCH (c:Change) RETURN count(c) AS n") == [{"n": 0}]


def test_same_change_twice_is_a_noop_the_second_time(built):
    text = change_text("SHP-004", "loading_tally")
    first = receive_change(built, "SHP-004", text)
    before = graph_json(built)
    second = receive_change(built, "SHP-004", text)
    assert first.noop is False and second.noop is True
    assert graph_json(built) == before


# -- scenarios, with the checks of shipset.checks ------------------------------------------------

SCENARIOS = json.loads((FIXTURES / "expected" / "changes.json").read_text(encoding="utf-8"))[
    "changes"
]
SCENARIO_IDS = [s["shipment"] for s in SCENARIOS]


def receive_scenario(store, scenario):
    text = (FIXTURES / scenario["file"]).read_text(encoding="utf-8")
    return receive_change(store, scenario["shipment"], text, now=fixed_clock)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=SCENARIO_IDS)
def test_scenario_change_gives_exactly_the_expected_stale_set(built, scenario):
    result = receive_scenario(built, scenario)
    stale = {(f.document_type, f.field) for f in result.findings if f.check == "C1"}
    assert stale == {(s["document_type"], s["field"]) for s in scenario["stale"]}
    changed = {(f[1], normalize(f[1], f[2]), normalize(f[1], f[3])) for f in result.fields}
    assert changed == {(c["field"], c["old"], c["new"]) for c in scenario["changed_fields"]}
    assert result.lines == tuple((c["document_type"], c["no"]) for c in scenario["changed_lines"])
    # FR-5: the findings were persisted in the same transaction, about the stale values
    persisted = built.read(
        "MATCH (f:Finding {status: 'open'})-[:ABOUT]->(v:Value {current: true}) "
        "WHERE f.key STARTS WITH $prefix RETURN f.key AS key, v.key AS about",
        {"prefix": scenario["shipment"] + "/"},
    )
    assert {(r["key"], r["about"]) for r in persisted} == {
        (f.key, f.about_key) for f in result.findings
    }


def open_finding_nodes(store, ref):
    return store.read(
        "MATCH (f:Finding {status: 'open'}) WHERE f.key STARTS WITH $prefix RETURN f.key AS key",
        {"prefix": ref + "/"},
    )


def revision_counts(store, ref):
    """(document, field or line no, number of current revisions) for every value and line."""
    values = store.read(
        "MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(d:Document)-[:STATES]->(v:Value) "
        "WITH d.key AS doc, v.field AS what, sum(CASE WHEN v.current THEN 1 ELSE 0 END) AS n "
        "RETURN doc, what, n",
        {"ref": ref},
    )
    lines = store.read(
        "MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(d:Document)-[:HAS_LINE]->(l:Line) "
        "WITH d.key AS doc, l.no AS what, sum(CASE WHEN l.current THEN 1 ELSE 0 END) AS n "
        "RETURN doc, what, n",
        {"ref": ref},
    )
    return values + lines


@pytest.mark.parametrize("scenario", SCENARIOS, ids=SCENARIO_IDS)
def test_corrections_resolve_every_finding_and_keep_one_current_revision(built, scenario):
    ref = scenario["shipment"]
    received = receive_scenario(built, scenario)
    result = apply_corrections(built, ref, now=fixed_clock)

    assert result.noop is False
    assert result.change_key == "CHG-0002"
    assert {(f[0], f[1]) for f in result.fields} == {
        (s["document_type"], s["field"]) for s in scenario["stale"]
    }
    assert result.lines == tuple((s["document_type"], s["no"]) for s in scenario["stale_lines"])
    assert result.findings == ()
    assert run_checks(built, ref) == []
    assert open_finding_nodes(built, ref) == []
    resolved_nodes = built.read(
        "MATCH (f:Finding {status: 'resolved'})-[:ABOUT]->(v:Value {current: false}) "
        "WHERE f.key STARTS WITH $prefix RETURN f.key AS key",
        {"prefix": ref + "/"},
    )
    assert {r["key"] for r in resolved_nodes} == {f.key for f in received.findings}
    assert {f.key for f in result.resolved} >= {f.key for f in received.findings if f.check == "C1"}
    counts = revision_counts(built, ref)
    assert counts and all(row["n"] == 1 for row in counts), counts

    summary = built.read("MATCH (c:Change {key: 'CHG-0002'}) RETURN c.summary AS s")
    assert summary == [{"s": "Corrections for CHG-0001"}]


@pytest.mark.parametrize("scenario", SCENARIOS, ids=SCENARIO_IDS)
def test_corrected_values_supersede_the_stale_ones_and_follow_current_upstream(built, scenario):
    ref = scenario["shipment"]
    received = receive_scenario(built, scenario)
    stale_keys = {f.about_key for f in received.findings if f.check == "C1"}
    apply_corrections(built, ref, now=fixed_clock)

    rows = built.read(
        "MATCH (:Change {key: 'CHG-0002'})-[:INTRODUCED]->(new:Value)-[:SUPERSEDES]->(old:Value) "
        "MATCH (new)-[:DERIVED_FROM]->(up:Value) "
        "RETURN new.key AS new, new.current AS current, new.norm AS norm, old.key AS old, "
        "old.current AS old_current, up.current AS up_current, up.norm AS up_norm",
    )
    assert {row["old"] for row in rows} == stale_keys  # the superseded values remain
    for row in rows:
        assert row["current"] is True and row["old_current"] is False
        assert row["up_current"] is True and row["up_norm"] == row["norm"]
    # each new value has exactly one DERIVED_FROM
    assert len(rows) == len(stale_keys)


def test_shp004_packing_list_lines_follow_the_tally(built):
    scenario = next(s for s in SCENARIOS if s["shipment"] == "SHP-004")
    receive_scenario(built, scenario)
    apply_corrections(built, "SHP-004", now=fixed_clock)

    def current_lines(doc_type):
        return built.read(
            "MATCH (:Document {key: $doc})-[:HAS_LINE]->(l:Line {current: true}) "
            "RETURN l.no AS no, l.cartons AS cartons, l.net_kg AS net_kg, l.gross_kg AS gross_kg "
            "ORDER BY no",
            {"doc": f"SHP-004/{doc_type}"},
        )

    assert current_lines("packing_list") == current_lines("loading_tally")
    replaced = built.read(
        "MATCH (:Document {key: 'SHP-004/packing_list'})-[:HAS_LINE]->(new:Line {current: true})"
        "-[:SUPERSEDES]->(old:Line) "
        "MATCH (new)-[:OF]->(:Product)<-[:OF]-(old) "
        "MATCH (new)-[:PACKED_IN]->(:Container)<-[:PACKED_IN]-(old) "
        "RETURN new.key AS new, new.description AS description, new.net_kg_raw AS net_raw, "
        "new.gross_kg_raw AS gross_raw, old.key AS old, old.cartons AS old_cartons",
    )
    assert replaced == [
        {
            "new": "SHP-004/packing_list/line/1@2",
            "description": "FROZEN SNAKEHEAD FILLETS",  # packing-list formats, not the tally's
            "net_raw": "1,600.00",
            "gross_raw": "1,720.00",
            "old": "SHP-004/packing_list/line/1@1",
            "old_cartons": 120,
        }
    ]
    version = built.read("MATCH (d:Document {key: 'SHP-004/packing_list'}) RETURN d.version AS v")
    assert version == [{"v": 2}]  # once, though three totals and a line were corrected


def test_corrections_twice_the_second_is_a_noop(built):
    receive_scenario(built, SCENARIOS[0])
    apply_corrections(built, "SHP-001")
    before = graph_json(built)
    again = apply_corrections(built, "SHP-001")
    assert again.noop is True and again.change_key is None
    assert "nothing was corrected" in again.message
    assert graph_json(built) == before


def test_failing_statement_in_apply_corrections_leaves_graph_json_identical(built, monkeypatch):
    receive_scenario(built, next(s for s in SCENARIOS if s["shipment"] == "SHP-004"))
    before = graph_json(built)
    # values are corrected and lines are about to be, when the line statement fails
    monkeypatch.setattr(change, "SUPERSEDE_LINES", "THIS IS NOT CYPHER")
    with pytest.raises(Exception):  # noqa: B017 - the exact error is Relate's
        apply_corrections(built, "SHP-004")
    assert graph_json(built) == before


def test_change_to_one_shipment_leaves_the_others_untouched(built):
    for ref in ("SHP-001", "SHP-002", "SHP-003", "SHP-004", "SHP-005", "SHP-006"):
        built.write_tx(persist_statements(run_checks(built, ref), ref))
    assert open_finding_nodes(built, "SHP-003")  # planted errors, so there is something to keep

    def snapshot():
        values = built.read(
            "MATCH (d:Document)-[:STATES]->(v:Value) WHERE NOT d.key STARTS WITH 'SHP-001/' "
            "RETURN v.key AS key, v.raw AS raw, v.current AS current ORDER BY key"
        )
        lines = built.read(
            "MATCH (d:Document)-[:HAS_LINE]->(l:Line) WHERE NOT d.key STARTS WITH 'SHP-001/' "
            "RETURN l.key AS key, l.current AS current ORDER BY key"
        )
        findings = built.read(
            "MATCH (f:Finding) WHERE NOT f.key STARTS WITH 'SHP-001/' "
            "RETURN f.key AS key, f.status AS status ORDER BY key"
        )
        return (
            values,
            lines,
            findings,
            [f for f in run_checks(built) if f.shipment_ref != "SHP-001"],
        )

    before = snapshot()
    receive_scenario(built, SCENARIOS[0])
    apply_corrections(built, "SHP-001")
    assert snapshot() == before


def test_party_change_moves_the_names_link_of_each_new_revision(built):
    original = (FIXTURES / "shipments" / "SHP-001" / "booking_confirmation.txt").read_text(
        encoding="utf-8"
    )
    text = original.replace(
        "Notify Party: QUAYSIDE CUSTOMS BROKERAGE LTD.",
        "Notify Party: HERON POINT AGENCY CO., LTD.",
    )
    receive_change(built, "SHP-001", text)
    apply_corrections(built, "SHP-001")
    rows = built.read(
        "MATCH (d:Document)-[:NAMES {as: 'notify_party'}]->(p:Party) "
        "WHERE d.key STARTS WITH 'SHP-001/' RETURN d.type AS doc, p.key AS party ORDER BY doc"
    )
    assert rows == [
        {"doc": doc, "party": "HERON POINT AGENCY COMPANY LIMITED"}
        for doc in ("booking_confirmation", "draft_bl", "shipping_instruction")
    ]
