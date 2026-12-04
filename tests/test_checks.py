import json
import time
from pathlib import Path

import pytest

from shipset import checks, labels
from shipset.ingest import ingest_fixtures, ingest_shipment
from shipset.parse import parse_shipment
from shipset.store import GraphStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
SHIPMENTS = FIXTURES / "shipments"
ERRORS = json.loads((FIXTURES / "expected" / "errors.json").read_text(encoding="utf-8"))
CHANGES = json.loads((FIXTURES / "expected" / "changes.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The six committed shipments, ingested once into a scratch store for read-only tests."""
    s = GraphStore(str(tmp_path_factory.mktemp("checks") / "store"))
    s.apply_schema()
    ingest_fixtures(s, FIXTURES)
    yield s
    s.close()


def _summary(finding):
    return {
        "shipment": finding.shipment_ref,
        "check": finding.check,
        "document_type": finding.document_type,
        "field": finding.field,
        "says": finding.says,
        "expected": finding.expected,
    }


def _planted(error):
    return {
        k: error[k] for k in ("shipment", "check", "document_type", "field", "says", "expected")
    }


@pytest.mark.parametrize(
    "error", ERRORS["errors"], ids=lambda e: f"{e['shipment']}-{e['check']}-{e['field']}"
)
def test_planted_error_is_found(built, error):
    found = [_summary(f) for f in checks.run_checks(built, error["shipment"])]
    assert _planted(error) in found


@pytest.mark.parametrize("ref", ["SHP-003", "SHP-005"])
def test_planted_shipment_reports_only_its_planted_errors(built, ref):
    found = sorted(
        (_summary(f) for f in checks.run_checks(built, ref)), key=lambda s: (s["check"], s["field"])
    )
    planted = sorted(
        (_planted(e) for e in ERRORS["errors"] if e["shipment"] == ref),
        key=lambda s: (s["check"], s["field"]),
    )
    assert found == planted


@pytest.mark.parametrize("ref", ERRORS["clean_shipments"])
def test_clean_shipment_has_no_findings(built, ref):
    assert checks.run_checks(built, ref) == []


SUPERSEDE_VALUE = (
    "MATCH (d:Document {key: $document})-[:STATES]->(o:Value {field: $field, current: true}) "
    "SET o.current = false "
    "CREATE (d)-[:STATES]->(n:Value {key: $key, field: $field, raw: $raw, norm: $norm, rev: 2, "
    "current: true}) "
    "CREATE (n)-[:SUPERSEDES]->(o)"
)
SUPERSEDE_LINE = (
    "MATCH (d:Document {key: $document})-[:HAS_LINE]->(o:Line {no: $no, current: true}) "
    "SET o.current = false "
    "CREATE (d)-[:HAS_LINE]->(n:Line {key: $key, no: $no, rev: 2, current: true, "
    "description: o.description, cartons: $cartons, net_kg: $net_kg, gross_kg: $gross_kg, "
    "net_kg_raw: $net_kg, gross_kg_raw: $gross_kg}) "
    "CREATE (n)-[:SUPERSEDES]->(o)"
)


def _apply_change(store, change):
    """Write a scenario change as superseding rev-2 values and lines (SPEC 7.7 step 3)."""
    ref, doc_type = change["shipment"], change["document_type"]
    document = f"{ref}/{doc_type}"
    statements = [
        (
            SUPERSEDE_VALUE,
            {
                "document": document,
                "field": c["field"],
                "key": f"{document}/{c['field']}@2",
                "raw": labels.render_value(labels.format_of(doc_type, c["field"]), c["new"]),
                "norm": c["new"],
            },
        )
        for c in change["changed_fields"]
    ]
    statements += [
        (
            SUPERSEDE_LINE,
            {
                "document": f"{ref}/{line['document_type']}",
                "no": line["no"],
                "key": f"{ref}/{line['document_type']}/line/{line['no']}@2",
                **line["new"],
            },
        )
        for line in change["changed_lines"]
    ]
    store.write_tx(statements)


@pytest.fixture(params=CHANGES["changes"], ids=lambda c: c["shipment"])
def changed(request, store):
    """A store holding one scenario shipment after its source change, and the change."""
    change = request.param
    ingest_shipment(store, parse_shipment(SHIPMENTS / change["shipment"]))
    _apply_change(store, change)
    return store, change


def _assert_paths_exist(store, findings):
    assert findings
    for f in findings:
        assert f.about_key in (f.path_node_keys[0], f.path_node_keys[-1]), f.key
        keys = list(f.path_node_keys)
        found = store.read("MATCH (n) WHERE n.key IN $keys RETURN n.key AS key", {"keys": keys})
        assert {r["key"] for r in found} == set(keys), f.key
        evidence = store.read(
            "MATCH (v:Value) WHERE v.key IN $keys RETURN v.key AS key",
            {"keys": list(f.evidence_keys)},
        )
        assert {r["key"] for r in evidence} == set(f.evidence_keys), f.key
        edges = store.read(
            "MATCH ()-[r]->() WHERE elementId(r) IN $ids RETURN elementId(r) AS id",
            {"ids": list(f.path_edge_ids)},
        )
        assert {r["id"] for r in edges} == set(f.path_edge_ids), f.key


def test_planted_finding_paths_exist(built):
    _assert_paths_exist(built, checks.run_checks(built))


def test_stale_finding_paths_run_from_the_new_source_value_to_the_stale_value(changed):
    store, change = changed
    findings = checks.run_checks(store, change["shipment"])
    _assert_paths_exist(store, findings)
    for f in findings:
        assert f.path_node_keys[0] == f.evidence_keys[0]
        assert f.path_node_keys[-1] == f.about_key
        assert len(f.path_edge_ids) == len(f.path_node_keys) - 1


def test_c3_path_shows_the_total_and_the_differing_lines(built):
    (finding,) = [f for f in checks.run_checks(built, "SHP-003") if f.check == "C3"]
    assert finding.path_node_keys == (
        "SHP-003/packing_list/gross_weight_kg@1",
        "SHP-003/packing_list/line/2@1",
        "SHP-003/loading_tally/line/2@1",
    )
    assert "17,579.50 KGS" in finding.message and "Loading Tally: 2." in finding.message


def test_finding_key_is_ref_check_and_about_key_without_ref(built):
    for f in checks.run_checks(built):
        assert f.key == f"{f.shipment_ref}/{f.check}/{f.about_key.split('/', 1)[1]}"


def test_c4_evidence_is_every_issued_copy_of_the_container_number(built):
    (finding,) = [f for f in checks.run_checks(built, "SHP-005") if f.check == "C4"]
    assert finding.evidence_keys == tuple(
        f"SHP-005/{t}/container_no@1"
        for t in (
            "commercial_invoice",
            "packing_list",
            "shipping_instruction",
            "draft_bl",
            "health_certificate",
        )
    )
    assert finding.severity == "warning"


def test_queries_name_one_statement_per_check():
    assert list(checks.QUERIES) == ["C1", "C2", "C3", "C4"]
    assert checks.QUERIES["C1"] == checks.C1_STALE


FINDING_NODES = (
    "MATCH (f:Finding) WHERE f.key STARTS WITH $prefix "
    "OPTIONAL MATCH (f)-[:ABOUT]->(a:Value) "
    "OPTIONAL MATCH (f)-[:EVIDENCE]->(e:Value) "
    "WITH f, collect(DISTINCT a.key) AS about, collect(DISTINCT e.key) AS evidence "
    "RETURN properties(f) AS props, about, evidence ORDER BY f.key"
)


def _persisted(store, ref):
    return store.read(FINDING_NODES, {"prefix": f"{ref}/"})


def test_persist_findings_writes_finding_nodes_with_about_and_evidence(built):
    findings = checks.run_checks(built, "SHP-005")
    checks.persist_findings(built, findings, "SHP-005")
    rows = _persisted(built, "SHP-005")
    assert [r["props"] for r in rows] == [
        {
            "key": "SHP-005/C2/draft_bl/voyage@1",
            "check": "C2",
            "severity": "error",
            "message": findings[0].message,
            "status": "open",
            "expected": "V104E",
        },
        {
            "key": "SHP-005/C4/container_seal_notice/container_no@1",
            "check": "C4",
            "severity": "warning",
            "message": findings[1].message,
            "status": "open",
        },
    ]
    assert [r["about"] for r in rows] == [[f.about_key] for f in findings]
    assert [sorted(r["evidence"]) for r in rows] == [sorted(f.evidence_keys) for f in findings]


def test_persist_findings_twice_leaves_one_node_per_finding(built):
    findings = checks.run_checks(built, "SHP-003")
    checks.persist_findings(built, findings, "SHP-003")
    checks.persist_findings(built, findings, "SHP-003")
    rows = _persisted(built, "SHP-003")
    assert [r["props"]["key"] for r in rows] == [f.key for f in findings]
    assert all(len(r["about"]) == 1 for r in rows)


def test_persist_findings_replaces_open_findings_and_keeps_resolved_ones(changed):
    store, change = changed
    ref = change["shipment"]
    findings = checks.run_checks(store, ref)
    checks.persist_findings(store, findings, ref)
    resolved, still_open = findings[0], findings[1:]
    store.write_tx(
        [("MATCH (f:Finding {key: $key}) SET f.status = 'resolved'", {"key": resolved.key})]
    )
    checks.persist_findings(store, still_open[:1], ref)
    rows = {r["props"]["key"]: r["props"]["status"] for r in _persisted(store, ref)}
    assert rows == {resolved.key: "resolved", still_open[0].key: "open"}


def test_persist_statements_leave_other_shipments_alone(built):
    checks.persist_findings(built, checks.run_checks(built, "SHP-005"), "SHP-005")
    checks.persist_findings(built, [], "SHP-003")
    assert _persisted(built, "SHP-003") == []
    assert len(_persisted(built, "SHP-005")) == 2


def test_change_makes_c1_report_exactly_the_stale_set(changed):
    store, change = changed
    findings = checks.run_checks(store, change["shipment"])
    assert {f.check for f in findings} == {"C1"}
    assert sorted((f.document_type, f.field) for f in findings) == sorted(
        (s["document_type"], s["field"]) for s in change["stale"]
    )


def test_c1_expected_is_the_new_source_value_in_the_stale_documents_format(changed):
    store, change = changed
    new = {c["field"]: c["new"] for c in change["changed_fields"]}
    for f in checks.run_checks(store, change["shipment"]):
        fmt = labels.format_of(f.document_type, f.field)
        assert f.expected == labels.render_value(fmt, new[f.field])
        assert f.evidence_keys == (f"{change['shipment']}/{change['document_type']}/{f.field}@2",)


def test_all_shipments_gives_the_planted_errors_sorted(built):
    findings = checks.run_checks(built)
    assert len(findings) == len(ERRORS["errors"])
    assert findings == sorted(findings, key=lambda f: (f.shipment_ref, f.check, f.about_key))


@pytest.mark.parametrize("ref", [f"SHP-00{n}" for n in range(1, 7)])
def test_all_checks_for_one_shipment_run_under_100_ms(built, ref):
    checks.run_checks(built, ref)  # warm-up
    started = time.perf_counter()
    checks.run_checks(built, ref)
    assert time.perf_counter() - started < 0.1


class _ReadOnly:
    """A reader exposing only ``read``, like a transaction object."""

    def __init__(self, store):
        self._store = store

    def read(self, cypher, params):
        return self._store.read(cypher, params)


def test_run_checks_needs_only_a_read_method(built):
    assert checks.run_checks(_ReadOnly(built), "SHP-003") == checks.run_checks(built, "SHP-003")


def test_two_source_documents_that_differ_give_one_finding_about_the_later_one(store):
    ingest_shipment(store, parse_shipment(SHIPMENTS / "SHP-001"))
    store.write_tx(
        [
            (
                "MATCH (v:Value) WHERE v.key IN $keys "
                "SET v.norm = 'OTHER SELLER COMPANY LIMITED', v.raw = 'Other Seller'",
                {
                    "keys": [
                        "SHP-001/sales_contract/shipper@1",
                        "SHP-001/commercial_invoice/shipper@1",
                    ]
                },
            )
        ]
    )
    (finding,) = checks.run_checks(store, "SHP-001")
    assert (finding.check, finding.document_type, finding.field) == (
        "C2",
        "sales_contract",
        "shipper",
    )
    assert finding.path_node_keys == (
        "SHP-001/sales_contract/shipper@1",
        "SHP-001/booking_confirmation/shipper@1",
    )
    assert finding.evidence_keys == ("SHP-001/booking_confirmation/shipper@1",)
    assert finding.path_edge_ids == ()
