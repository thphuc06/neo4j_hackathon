"""Change engine: receive a replacement source document, then apply corrections (SPEC 7.7)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from relate.exceptions import ProgrammingError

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
            "summary": "Container and Seal Notice for SHP-001 changed the seal number",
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
    assert result.summary == rows[0]["summary"]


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
    assert result.summary is None and result.new_findings == ()
    assert result.message == (
        "The Container and Seal Notice received for SHP-001 matches the stored one, "
        "so nothing was written."
    )
    built.flush()
    assert (tmp_path / "store" / "graph.json").read_bytes() == before


def test_change_result_lists_the_new_findings_apart_from_those_already_open(built):
    original = (FIXTURES / "shipments" / "SHP-005" / "container_seal_notice.txt").read_text(
        encoding="utf-8"
    )
    before = {f.key for f in run_checks(built, "SHP-005")}
    assert before == {
        "SHP-005/C2/draft_bl/voyage@1",
        "SHP-005/C4/container_seal_notice/container_no@1",
    }
    text = original.replace("Seal Number: RS73557780", "Seal Number: RS11223344")
    result = receive_change(built, "SHP-005", text, now=fixed_clock)
    assert result.summary == "Container and Seal Notice for SHP-005 changed the seal number"
    assert {f.key for f in result.findings} == before | {f.key for f in result.new_findings}
    assert sorted(f.key for f in result.new_findings) == [
        f"SHP-005/C1/{doc}/seal_no@1"
        for doc in ("commercial_invoice", "draft_bl", "health_certificate", "packing_list")
    ] + ["SHP-005/C1/shipping_instruction/seal_no@1"]


def test_issued_or_missing_document_is_refused(built):
    issued = (FIXTURES / "shipments" / "SHP-001" / "draft_bl.txt").read_text(encoding="utf-8")
    with pytest.raises(ValueError) as refused:
        receive_change(built, "SHP-001", issued)
    assert str(refused.value) == (
        "The Draft B/L is not a source document, so it cannot be received as a change."
    )
    with pytest.raises(ValueError) as missing:
        receive_change(built, "SHP-999", change_text("SHP-001", "container_seal_notice"))
    assert str(missing.value) == "SHP-999 has no Container and Seal Notice."
    assert built.read("MATCH (c:Change) RETURN count(c) AS n") == [{"n": 0}]


def test_a_replacement_that_adds_or_removes_lines_is_refused(built):
    text = change_text("SHP-004", "loading_tally")
    shorter = "\n".join(line for line in text.splitlines() if not line.startswith("4 | "))
    with pytest.raises(ValueError) as refused:
        receive_change(built, "SHP-004", shorter)
    assert str(refused.value) == (
        "The Loading Tally received for SHP-004 has lines 1, 2 and 3 but the stored one has "
        "lines 1, 2, 3 and 4; lines cannot be added or removed."
    )


def test_a_field_without_a_current_value_is_refused(built):
    built.write_tx(
        [
            (
                "MATCH (v:Value {key: 'SHP-001/container_seal_notice/seal_no@1'}) "
                "SET v.current = false",
                {},
            )
        ]
    )
    with pytest.raises(ValueError) as refused:
        receive_change(built, "SHP-001", change_text("SHP-001", "container_seal_notice"))
    assert str(refused.value) == (
        "The Container and Seal Notice of SHP-001 has no seal number to replace."
    )


def graph_json(store) -> bytes:
    store.flush()
    return (Path(store.path) / "graph.json").read_bytes()


def test_failing_statement_in_receive_change_leaves_graph_json_identical(built, monkeypatch):
    before = graph_json(built)
    # values and lines are already written when the version bump fails
    monkeypatch.setattr(change, "BUMP_VERSION", "THIS IS NOT CYPHER")
    with pytest.raises(ProgrammingError):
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


# -- dry run -------------------------------------------------------------------------------------


def strip_edge_ids(finding):
    return replace(finding, path_edge_ids=())


def test_dry_run_reports_the_real_change_and_writes_nothing(built):
    text = change_text("SHP-001", "container_seal_notice")
    before = graph_json(built)
    dry = receive_change(built, "SHP-001", text, now=fixed_clock, dry_run=True)
    assert graph_json(built) == before
    assert built.read("MATCH (c:Change) RETURN count(c) AS n") == [{"n": 0}]
    assert open_finding_nodes(built, "SHP-001") == []  # the findings were not persisted either
    assert built.read("MATCH (v:Value {current: false}) RETURN count(v) AS n") == [{"n": 0}]

    real = receive_change(built, "SHP-001", text, now=fixed_clock)
    # the same ChangeResult, change number included, except that the relationship ids on a
    # finding's path name edges the rollback removed
    assert dry == replace(real, findings=dry.findings, new_findings=dry.new_findings)
    assert [strip_edge_ids(f) for f in dry.findings] == [strip_edge_ids(f) for f in real.findings]
    assert [strip_edge_ids(f) for f in dry.new_findings] == [
        strip_edge_ids(f) for f in real.new_findings
    ]
    assert real.change_key == "CHG-0001"
    assert len([f for f in real.findings if f.check == "C1"]) == 5


def test_dry_run_default_is_a_real_change(built):
    text = change_text("SHP-002", "booking_confirmation")
    receive_change(built, "SHP-002", text)
    assert built.read("MATCH (c:Change) RETURN count(c) AS n") == [{"n": 1}]
    again = receive_change(built, "SHP-002", text, dry_run=False)
    assert again.noop is True


def test_dry_run_of_an_unchanged_document_is_a_noop(built):
    original = (FIXTURES / "shipments" / "SHP-001" / "container_seal_notice.txt").read_text(
        encoding="utf-8"
    )
    before = graph_json(built)
    result = receive_change(built, "SHP-001", original, dry_run=True)
    assert result.noop is True and result.change_key is None
    assert graph_json(built) == before


def test_failing_dry_run_raises_and_leaves_the_store_usable(built, monkeypatch):
    before = graph_json(built)
    monkeypatch.setattr(change, "BUMP_VERSION", "THIS IS NOT CYPHER")
    with pytest.raises(ProgrammingError):
        receive_change(built, "SHP-004", change_text("SHP-004", "loading_tally"), dry_run=True)
    monkeypatch.undo()
    assert graph_json(built) == before
    result = receive_change(built, "SHP-004", change_text("SHP-004", "loading_tally"))
    assert result.change_key == "CHG-0001"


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


def test_line_only_change_corrects_the_lines_and_resolves_the_totals_findings(built):
    # Ten cartons move from line 2 to line 1 of the tally; its totals stay the same.
    original = (FIXTURES / "shipments" / "SHP-004" / "loading_tally.txt").read_text(
        encoding="utf-8"
    )
    text = original.replace(
        "1 | Frozen Snakehead Fillets | 120 | 1200.00 | 1290.00",
        "1 | Frozen Snakehead Fillets | 130 | 1300.00 | 1390.00",
    ).replace(
        "2 | Frozen Tuna Loins | 460 | 6900.00 | 7406.00",
        "2 | Frozen Tuna Loins | 450 | 6800.00 | 7306.00",
    )
    assert text != original
    received = receive_change(built, "SHP-004", text, now=fixed_clock)
    assert received.fields == ()
    assert received.lines == (("loading_tally", 1), ("loading_tally", 2))
    assert sorted((f.check, f.document_type, f.field) for f in received.findings) == [
        ("C3", "packing_list", "gross_weight_kg"),
        ("C3", "packing_list", "net_weight_kg"),
        ("C3", "packing_list", "total_cartons"),
    ]

    result = apply_corrections(built, "SHP-004", now=fixed_clock)
    assert result.fields == ()
    assert result.lines == (("packing_list", 1), ("packing_list", 2))
    assert result.findings == ()
    # resolved: every finding open before and not open after, though no value was superseded
    assert sorted(f.key for f in result.resolved) == sorted(f.key for f in received.findings)
    summary = built.read("MATCH (c:Change {key: 'CHG-0002'}) RETURN c.summary AS s")
    assert summary == [{"s": "Corrections for CHG-0001"}]


def test_a_conflict_in_the_middle_of_a_chain_is_skipped_and_stays_reported(built):
    # The shipping instruction's voyage was typed wrong before the booking voyage changed.
    built.write_tx(
        [
            (
                "MATCH (v:Value {key: 'SHP-002/shipping_instruction/voyage@1'}) "
                "SET v.raw = 'V999X', v.norm = 'V999X'",
                {},
            )
        ]
    )
    receive_scenario(built, next(s for s in SCENARIOS if s["shipment"] == "SHP-002"))
    result = apply_corrections(built, "SHP-002", now=fixed_clock)

    assert result.noop is False and result.change_key == "CHG-0002"
    assert sorted(f[:2] for f in result.fields) == [
        ("commercial_invoice", "vessel"),
        ("commercial_invoice", "voyage"),
        ("draft_bl", "vessel"),
        ("health_certificate", "vessel"),
        ("shipping_instruction", "vessel"),
    ]
    assert result.skipped == (
        (
            "draft_bl",
            "voyage",
            "The voyage number of the Draft B/L was not corrected because the Shipping "
            "Instruction it copies says V999X, not V185E.",
        ),
    )
    reported = {(f.check, f.document_type, f.field) for f in result.findings}
    assert reported == {("C1", "draft_bl", "voyage"), ("C2", "shipping_instruction", "voyage")}
    assert {r["key"] for r in open_finding_nodes(built, "SHP-002")} == {
        f.key for f in result.findings
    }
    assert all(f.key not in {g.key for g in result.findings} for f in result.resolved)

    again = apply_corrections(built, "SHP-002", now=fixed_clock)
    assert again.noop is True and again.change_key is None
    assert again.skipped == result.skipped


def test_corrections_twice_the_second_is_a_noop(built):
    receive_scenario(built, SCENARIOS[0])
    apply_corrections(built, "SHP-001")
    before = graph_json(built)
    again = apply_corrections(built, "SHP-001")
    assert again.noop is True and again.change_key is None
    assert "nothing was corrected" in again.message
    assert graph_json(built) == before


@pytest.mark.parametrize("ref", ["SHP-003", "SHP-005"])
def test_corrections_without_a_change_are_a_noop_that_writes_nothing(built, ref):
    # SHP-003 has a planted packing-list line that differs from the tally, SHP-005 a planted
    # conflict and an invalid container number: none of them was made stale by a change.
    before = graph_json(built)
    result = apply_corrections(built, ref, now=fixed_clock)
    assert result.noop is True and result.change_key is None
    assert result.fields == () and result.lines == () and result.resolved == ()
    assert result.message == f"{ref} has no stale value or line, so nothing was corrected."
    assert graph_json(built) == before
    assert built.read("MATCH (c:Change) RETURN count(c) AS n") == [{"n": 0}]


def test_failing_statement_in_apply_corrections_leaves_graph_json_identical(built, monkeypatch):
    receive_scenario(built, next(s for s in SCENARIOS if s["shipment"] == "SHP-004"))
    before = graph_json(built)
    # values are corrected and lines are about to be, when the line statement fails
    monkeypatch.setattr(change, "SUPERSEDE_LINES", "THIS IS NOT CYPHER")
    with pytest.raises(ProgrammingError):
        apply_corrections(built, "SHP-004")
    assert graph_json(built) == before
    changes = built.read("MATCH (c:Change) RETURN c.key AS key")
    assert changes == [{"key": "CHG-0001"}]  # the correction Change was rolled back too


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


# -- messages: every template, pinned through the flows that use it ------------------------------


def fixture_text(ref: str, doc_type: str) -> str:
    return (FIXTURES / "shipments" / ref / f"{doc_type}.txt").read_text(encoding="utf-8")


def change_summaries(store):
    rows = store.read("MATCH (c:Change) RETURN c.key AS key, c.summary AS summary ORDER BY key")
    return [(r["key"], r["summary"]) for r in rows]


MESSAGE_FLOWS = [
    (
        "SHP-001",
        "changes/SHP-001.container_seal_notice.txt",
        "Container and Seal Notice for SHP-001 changed the seal number",
        "Container and Seal Notice for SHP-001 changed the seal number; "
        "5 values in other documents are now stale.",
        "Corrected 5 values in 5 documents of SHP-001; no findings remain open.",
    ),
    (
        "SHP-002",
        "changes/SHP-002.booking_confirmation.txt",
        "Booking Confirmation for SHP-002 changed the vessel and the voyage number",
        "Booking Confirmation for SHP-002 changed the vessel and the voyage number; "
        "7 values in other documents are now stale.",
        "Corrected 7 values in 4 documents of SHP-002; no findings remain open.",
    ),
    (
        "SHP-004",
        "changes/SHP-004.loading_tally.txt",
        "Loading Tally for SHP-004 changed the total cartons, the net weight, the gross weight "
        "and line 1",
        "Loading Tally for SHP-004 changed the total cartons, the net weight, the gross weight "
        "and line 1; 12 values and 1 line in other documents are now stale.",
        "Corrected 12 values and 1 line in 5 documents of SHP-004; no findings remain open.",
    ),
]


@pytest.mark.parametrize(
    "ref, file, summary, received_message, corrected_message",
    MESSAGE_FLOWS,
    ids=[flow[0] for flow in MESSAGE_FLOWS],
)
def test_scenario_messages(built, ref, file, summary, received_message, corrected_message):
    received = receive_change(built, ref, (FIXTURES / file).read_text(encoding="utf-8"))
    assert received.summary == summary
    assert received.message == received_message
    corrected = apply_corrections(built, ref)
    assert corrected.message == corrected_message
    assert change_summaries(built) == [
        ("CHG-0001", summary),
        ("CHG-0002", "Corrections for CHG-0001"),
    ]


def test_one_stale_value_in_one_document_uses_the_singular(built):
    text = fixture_text("SHP-001", "booking_confirmation").replace(
        "ETD: 19 DEC 2026", "ETD: 23 DEC 2026"
    )
    received = receive_change(built, "SHP-001", text)
    assert received.message == (
        "Booking Confirmation for SHP-001 changed the ETD; "
        "1 value in another document is now stale."
    )
    corrected = apply_corrections(built, "SHP-001")
    assert corrected.fields == (("commercial_invoice", "etd", "Dec 19, 2026", "Dec 23, 2026"),)
    assert corrected.message == (
        "Corrected 1 value in 1 document of SHP-001; no findings remain open."
    )


def test_line_only_change_messages_use_line_numbers(built):
    text = (
        fixture_text("SHP-004", "loading_tally")
        .replace(
            "1 | Frozen Snakehead Fillets | 120 | 1200.00 | 1290.00",
            "1 | Frozen Snakehead Fillets | 130 | 1300.00 | 1390.00",
        )
        .replace(
            "2 | Frozen Tuna Loins | 460 | 6900.00 | 7406.00",
            "2 | Frozen Tuna Loins | 450 | 6800.00 | 7306.00",
        )
    )
    received = receive_change(built, "SHP-004", text)
    assert received.message == (
        "Loading Tally for SHP-004 changed lines 1 and 2; "
        "2 lines in another document are now stale."
    )
    corrected = apply_corrections(built, "SHP-004")
    assert corrected.message == (
        "Corrected 2 lines in 1 document of SHP-004; no findings remain open."
    )


def test_one_finding_left_open_uses_the_singular(built):
    # A valid container number for SHP-005 clears C4 there; the planted C2 stays.
    text = fixture_text("SHP-005", "container_seal_notice").replace(
        "Container Number: ZJCU 692409-2", "Container Number: ZJCU 692409-1"
    )
    received = receive_change(built, "SHP-005", text)
    assert "SHP-005/C4/container_seal_notice/container_no@1" not in {
        f.key for f in received.findings
    }
    assert received.message == (
        "Container and Seal Notice for SHP-005 changed the container number; "
        "5 values in other documents are now stale."
    )
    corrected = apply_corrections(built, "SHP-005")
    assert corrected.message == (
        "Corrected 5 values in 5 documents of SHP-005; 1 finding remains open."
    )
    assert [f.key for f in corrected.findings] == ["SHP-005/C2/draft_bl/voyage@1"]


def test_skipped_values_messages(built):
    built.write_tx(
        [
            (
                "MATCH (v:Value) WHERE v.key IN $keys SET v.raw = $raw, v.norm = $raw",
                {
                    "keys": [
                        "SHP-002/shipping_instruction/vessel@1",
                        "SHP-002/shipping_instruction/voyage@1",
                    ],
                    "raw": "V999X",
                },
            )
        ]
    )
    receive_change(built, "SHP-002", change_text("SHP-002", "booking_confirmation"))
    corrected = apply_corrections(built, "SHP-002")
    assert sorted(f[:2] for f in corrected.fields) == [
        ("commercial_invoice", "vessel"),
        ("commercial_invoice", "voyage"),
    ]
    assert corrected.message == (
        "Corrected 2 values in 1 document of SHP-002 and skipped 3 values; 5 findings remain open."
    )
    assert [s[2] for s in corrected.skipped] == [
        "The vessel of the Draft B/L was not corrected because the Shipping Instruction it "
        "copies says V999X, not MEKONG DAWN.",
        "The voyage number of the Draft B/L was not corrected because the Shipping "
        "Instruction it copies says V999X, not V185E.",
        "The vessel of the Health Certificate was not corrected because the Shipping "
        "Instruction it copies says V999X, not MEKONG DAWN.",
    ]
    again = apply_corrections(built, "SHP-002")
    assert again.noop is True
    assert again.message == (
        "Nothing was corrected in SHP-002 because its 3 stale values copy values that "
        "disagree with the source; 5 findings remain open."
    )


def test_two_pending_changes_to_the_same_field_are_corrected_together(built):
    first = change_text("SHP-001", "container_seal_notice")
    second = first.replace("Seal Number: RS47882505", "Seal Number: RS90031177")
    one = receive_change(built, "SHP-001", first, now=fixed_clock)
    two = receive_change(built, "SHP-001", second, now=fixed_clock)
    assert (one.change_key, two.change_key) == ("CHG-0001", "CHG-0002")
    assert two.fields == (("container_seal_notice", "seal_no", "RS47882505", "RS90031177"),)
    # still stale against the original seal; the findings now point at the newest revision
    assert two.new_findings == ()
    stale = [f for f in two.findings if f.check == "C1"]
    assert len(stale) == 5
    assert {f.evidence_keys for f in stale} == {("SHP-001/container_seal_notice/seal_no@3",)}
    assert two.message == (
        "Container and Seal Notice for SHP-001 changed the seal number; "
        "5 values in other documents are now stale."
    )

    corrected = apply_corrections(built, "SHP-001", now=fixed_clock)
    assert corrected.change_key == "CHG-0003"
    assert {f[3] for f in corrected.fields} == {"RS90031177"}
    assert corrected.findings == ()
    assert change_summaries(built)[-1] == ("CHG-0003", "Corrections for CHG-0001 and CHG-0002")
    seals = built.read(
        "MATCH (d:Document)-[:STATES]->(v:Value {field: 'seal_no', current: true}) "
        "WHERE d.key STARTS WITH 'SHP-001/' RETURN DISTINCT v.norm AS norm"
    )
    assert seals == [{"norm": "RS90031177"}]


def test_a_withdrawn_change_leaves_nothing_stale(built):
    original = fixture_text("SHP-001", "container_seal_notice")
    receive_change(built, "SHP-001", change_text("SHP-001", "container_seal_notice"))
    back = receive_change(built, "SHP-001", original)
    assert back.change_key == "CHG-0002"
    assert back.message == (
        "Container and Seal Notice for SHP-001 changed the seal number; "
        "no value in another document is stale."
    )
    assert apply_corrections(built, "SHP-001").noop is True
