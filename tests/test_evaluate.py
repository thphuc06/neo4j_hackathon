"""``shipset evaluate``: SPEC 10.1 against the ground truth, SPEC 10.2 against text search."""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

import pytest

from shipset import cli
from shipset.evaluate import run_evaluation
from shipset.ingest import ingest_fixtures
from shipset.store import GraphStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ERRORS = json.loads((FIXTURES / "expected" / "errors.json").read_text(encoding="utf-8"))
CHANGES = json.loads((FIXTURES / "expected" / "changes.json").read_text(encoding="utf-8"))


def _build(path: Path) -> Path:
    """A store like the committed one: fixtures ingested, findings persisted."""
    s = GraphStore(str(path))
    try:
        s.apply_schema()
        ingest_fixtures(s, FIXTURES)
        cli.persist_all_findings(s)
    finally:
        s.close()
    return path


def _hashes(directory: Path) -> dict[str, str]:
    return {
        p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    return _build(tmp_path_factory.mktemp("evaluate") / "store")


@pytest.fixture(scope="module")
def report(built):
    return run_evaluation(built)


def test_every_planted_error_is_found(report):
    assert report["recall"] == {"planted": 4, "found": 4, "percent": 100.0, "missed": []}


def test_no_finding_outside_the_planted_errors(report):
    assert report["false_positives"] == {"count": 0, "findings": []}


def test_each_scenario_reports_exactly_the_expected_stale_set(report):
    scenarios = report["scenarios"]
    assert [s["shipment"] for s in scenarios] == ["SHP-001", "SHP-002", "SHP-004"]
    for got, want in zip(scenarios, CHANGES["changes"]):
        expected = sorted([v["document_type"], v["field"]] for v in want["stale"])
        assert got["document_type"] == want["document_type"]
        assert got["stale_expected"] == expected
        assert got["stale_reported"] == expected
        assert (got["missing"], got["extra"], got["stale_match"]) == ([], [], True)


def test_no_finding_stays_open_after_corrections(report):
    assert [s["open_after_corrections"] for s in report["scenarios"]] == [0, 0, 0]


def _search_row(report, shipment: str, field: str) -> dict:
    (row,) = [r for r in report["text_search"] if (r["shipment"], r["field"]) == (shipment, field)]
    return row


def test_text_search_has_one_row_per_changed_field(report):
    want = sorted(
        (c["shipment"], f["field"], f["old"])
        for c in CHANGES["changes"]
        for f in c["changed_fields"]
    )
    got = [(r["shipment"], r["field"], r["old_raw"]) for r in report["text_search"]]
    assert got == want
    for row in report["text_search"]:
        assert (row["authority_identified"], row["corrected_value_proposed"]) == ("no", "no")


def test_text_search_finds_a_seal_number_where_the_graph_does(report):
    row = _search_row(report, "SHP-001", "seal_no")
    assert row["term"] == "RS19252914"
    stale = sorted(f"SHP-001/{v['document_type']}" for v in CHANGES["changes"][0]["stale"])
    assert row["stale_documents"] == stale
    assert row["documents_found"] == stale
    assert (row["missed"], row["extra"]) == ([], [])


def test_text_search_misses_a_weight_written_with_a_thousands_separator(report):
    # The packing list writes "14,300.00 KGS": the words 14, 300, 00 and kgs, never 14300.
    row = _search_row(report, "SHP-004", "net_weight_kg")
    assert row["term"] == "14300"
    assert "SHP-004/packing_list" in row["stale_documents"]
    assert "SHP-004/packing_list" in row["missed"]
    assert "SHP-004/packing_list" not in row["documents_found"]


def test_every_spec_10_1_target_is_met(report):
    assert [(t["metric"], t["target"], t["result"], t["met"]) for t in report["targets"]] == [
        ("Planted errors found (recall)", "100%", "100% (4 of 4)", True),
        ("False positives (findings matching no planted error)", "0", "0", True),
        ("Scenarios: reported stale set equals expected", "3 of 3", "3 of 3", True),
        ("Open findings after corrections: SHP-001", "0", "0", True),
        ("Open findings after corrections: SHP-002", "0", "0", True),
        ("Open findings after corrections: SHP-004", "0", "0", True),
    ]
    assert report["passed"] is True


def test_a_missed_planted_error_fails_the_evaluation(tmp_path):
    store_dir = _build(tmp_path / "store")
    with GraphStore(str(store_dir)) as s:  # hide the SHP-003 invoice net weight conflict
        s.write_tx(
            [
                (
                    "MATCH (v:Value {key: $key}) SET v.norm = $norm",
                    {"key": "SHP-003/commercial_invoice/net_weight_kg@1", "norm": "16300.00"},
                )
            ]
        )
    result = run_evaluation(store_dir)
    assert result["recall"]["missed"] == [["SHP-003", "C2", "commercial_invoice", "net_weight_kg"]]
    assert result["targets"][0]["result"] == "75% (3 of 4)"
    assert result["targets"][0]["met"] is False
    assert result["passed"] is False


def test_evaluation_leaves_the_store_untouched(tmp_path):
    store_dir = _build(tmp_path / "store")
    before = _hashes(store_dir)
    run_evaluation(store_dir)
    assert _hashes(store_dir) == before
    assert not list(Path(tempfile.gettempdir()).glob("shipset-evaluate-*"))
