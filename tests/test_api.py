from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shipset import api, change
from shipset.api import create_app
from shipset.checks import QUERIES, persist_findings, run_checks
from shipset.ingest import ingest_fixtures
from shipset.models import CHECK_NAMES, Finding
from shipset.store import EXPECTED_RELATE, GraphStore

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def store_path(tmp_path):
    path = str(tmp_path / "store")
    with GraphStore(path) as s:
        s.apply_schema()
        s.write_tx(
            [
                ("CREATE (:Shipment {key: 'SHP-001', ref: 'SHP-001'})", {}),
                ("CREATE (:Document {key: 'SHP-001/packing_list', type: 'packing_list'})", {}),
                ("CREATE (:Document {key: 'SHP-001/container_seal_notice'})", {}),
                (
                    "CREATE (:Value {key: 'SHP-001/packing_list/seal_no@1', field: 'seal_no',"
                    " raw: 'SL 1', current: true}),"
                    " (:Value {key: 'SHP-001/container_seal_notice/seal_no@1', field: 'seal_no',"
                    " raw: 'SL1', current: true})",
                    {},
                ),
                (
                    "MATCH (s:Shipment), (d:Document) CREATE (s)-[:HAS_DOC]->(d)",
                    {},
                ),
                (
                    "MATCH (d:Document {key: 'SHP-001/packing_list'}),"
                    " (v:Value {key: 'SHP-001/packing_list/seal_no@1'})"
                    " CREATE (d)-[:STATES]->(v)",
                    {},
                ),
                (
                    "MATCH (d:Document {key: 'SHP-001/container_seal_notice'}),"
                    " (v:Value {key: 'SHP-001/container_seal_notice/seal_no@1'})"
                    " CREATE (d)-[:STATES]->(v)",
                    {},
                ),
                (
                    "MATCH (a:Value {key: 'SHP-001/packing_list/seal_no@1'}),"
                    " (b:Value {key: 'SHP-001/container_seal_notice/seal_no@1'})"
                    " CREATE (a)-[:DERIVED_FROM]->(b)",
                    {},
                ),
            ]
        )
    return path


@pytest.fixture
def client(store_path):
    with TestClient(create_app(store_path)) as c:
        yield c


@pytest.fixture
def demo_path(tmp_path):
    path = tmp_path / "store"
    with GraphStore(str(path)) as store:
        store.apply_schema()
        ingest_fixtures(store, FIXTURES)
        for n in range(1, 7):
            ref = f"SHP-{n:03d}"
            persist_findings(store, run_checks(store, ref), ref)
    return path


@pytest.fixture
def demo(demo_path):
    with TestClient(create_app(demo_path)) as c:
        yield c


def test_findings_contract(demo):
    response = demo.get("/api/shipments/SHP-003/findings")
    assert response.status_code == 200
    findings = response.json()
    assert [(f["check"], f["field"]) for f in findings] == [
        ("C2", "net_weight_kg"),
        ("C3", "gross_weight_kg"),
    ]
    for finding in findings:
        assert set(finding) == {field.name for field in fields(Finding)} | {"check_name", "cypher"}
        assert finding["check_name"] == CHECK_NAMES[finding["check"]]
        assert finding["cypher"] == QUERIES[finding["check"]]
        for name in ("path_node_keys", "path_edge_ids", "evidence_keys"):
            assert isinstance(finding[name], list)
    assert demo.get("/api/shipments/SHP-001/findings").json() == []


def test_shipment_graph_covers_planted_finding_paths(demo):
    for ref in ("SHP-003", "SHP-005"):
        findings = demo.get(f"/api/shipments/{ref}/findings").json()
        graph = demo.get(f"/api/shipments/{ref}/graph").json()
        assert_finding_paths_in_graph(findings, graph)
        if ref == "SHP-003":
            line_ids = {node["id"] for node in graph["nodes"] if node["label"] == "Line"}
            assert line_ids
            attached = {edge["target"] for edge in graph["edges"] if edge["type"] == "HAS_LINE"}
            assert line_ids <= attached


def assert_finding_paths_in_graph(findings, graph):
    keys = {node["key"] for node in graph["nodes"]}
    ids = {node["id"] for node in graph["nodes"]}
    edge_ids = {edge["id"] for edge in graph["edges"]}
    assert len(ids) == len(graph["nodes"])
    assert len(edge_ids) == len(graph["edges"])
    assert all(edge["source"] in ids and edge["target"] in ids for edge in graph["edges"])
    for finding in findings:
        assert set(finding["path_node_keys"]) <= keys
        assert set(finding["path_edge_ids"]) <= edge_ids


def test_reset_change_findings_and_corrections(demo):
    prefix = "/api/shipments/SHP-001"
    initial = demo.post("/api/reset")
    assert initial.status_code == 200
    assert initial.json() == {"status": "ok"}
    assert demo.get(f"{prefix}/findings").json() == []
    shipments = demo.get("/api/shipments").json()
    assert [s["ref"] for s in shipments] == [f"SHP-{n:03d}" for n in range(1, 7)]
    assert [s["open_findings"] for s in shipments] == [0, 0, 2, 0, 2, 0]
    assert {s["documents"] for s in shipments} == {9}

    scenario = demo.get(f"{prefix}/scenario")
    assert scenario.status_code == 200
    scenario_path = FIXTURES / "changes/SHP-001.container_seal_notice.txt"
    assert scenario.json() == {
        "type": "container_seal_notice",
        "text": scenario_path.read_text(encoding="utf-8"),
    }
    response = demo.post(f"{prefix}/changes", json=scenario.json())
    assert response.status_code == 200
    change = response.json()
    assert set(change) == {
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
    }
    assert change["shipment_ref"] == "SHP-001"
    assert change["document_type"] == "container_seal_notice"
    assert change["change_key"] == "CHG-0001"
    assert change["summary"] and change["message"] and not change["noop"]
    assert change["lines"] == []
    assert change["fields"] == [
        {
            "document_type": "container_seal_notice",
            "field": "seal_no",
            "old": "RS19252914",
            "new": "RS47882505",
        }
    ]
    findings = demo.get(f"{prefix}/findings").json()
    assert findings == change["new_findings"] == change["findings"]
    assert len(findings) == 5
    assert all(f["check"] == "C1" and f["cypher"] == QUERIES["C1"] for f in findings)
    assert demo.get("/api/shipments").json()[0]["open_findings"] == 5
    assert_finding_paths_in_graph(findings, demo.get(f"{prefix}/graph").json())

    response = demo.post(f"{prefix}/corrections")
    assert response.status_code == 200
    correction = response.json()
    assert set(correction) == {
        "shipment_ref",
        "change_key",
        "message",
        "noop",
        "fields",
        "lines",
        "skipped",
        "resolved",
        "findings",
    }
    assert correction["shipment_ref"] == "SHP-001"
    assert correction["change_key"] == "CHG-0002"
    assert correction["message"] and not correction["noop"]
    assert correction["lines"] == correction["skipped"] == []
    assert {field["document_type"] for field in correction["fields"]} == {
        f["document_type"] for f in findings
    }
    assert all(field["new"] == "RS47882505" for field in correction["fields"])
    assert correction["resolved"] == findings
    assert correction["findings"] == demo.get(f"{prefix}/findings").json() == []
    assert demo.get("/api/shipments").json()[0]["open_findings"] == 0

    current = demo.get(f"{prefix}/graph").json()
    assert all(n["props"].get("current", True) for n in current["nodes"])
    assert not any(e["type"] == "SUPERSEDES" for e in current["edges"])
    history = demo.get(f"{prefix}/graph?history=1").json()
    assert_finding_paths_in_graph(findings, history)
    assert sum(e["type"] == "SUPERSEDES" for e in history["edges"]) == 6
    assert sum(not n["props"].get("current", True) for n in history["nodes"]) == 6

    assert demo.post("/api/reset").status_code == 200
    assert demo.get("/api/shipments").json() == shipments
    reset_graph = demo.get(f"{prefix}/graph?history=1").json()
    assert not any(e["type"] == "SUPERSEDES" for e in reset_graph["edges"])
    assert any(n["props"].get("raw") == "RS19252914" for n in reset_graph["nodes"])
    assert not any(n["props"].get("raw") == "RS47882505" for n in reset_graph["nodes"])


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["engine_version"] == EXPECTED_RELATE
    assert body["nodes"] == 5
    assert body["relationships"] == 5


def test_health_on_empty_store(tmp_path):
    path = str(tmp_path / "empty")
    GraphStore(path).close()
    with TestClient(create_app(path)) as c:
        body = c.get("/api/health").json()
    assert (body["nodes"], body["relationships"]) == (0, 0)


def test_shipments_list(client):
    assert client.get("/api/shipments").json() == [
        {"ref": "SHP-001", "documents": 2, "open_findings": 0}
    ]


def test_shipments_empty_list(tmp_path):
    path = str(tmp_path / "empty")
    with GraphStore(path) as s:
        s.apply_schema()
    with TestClient(create_app(path)) as c:
        assert c.get("/api/shipments").json() == []


def test_shipment_graph_shape(client):
    g = client.get("/api/shipments/SHP-001/graph").json()
    assert {n["label"] for n in g["nodes"]} == {"Shipment", "Document", "Value"}
    assert len(g["nodes"]) == 5
    assert {e["type"] for e in g["edges"]} == {"HAS_DOC", "STATES", "DERIVED_FROM"}
    ids = {n["id"] for n in g["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in g["edges"])
    assert g["nodes"][0].keys() == {"id", "key", "label", "props"}


def test_shipment_graph_unknown_ref_is_404(client):
    assert client.get("/api/shipments/NOPE/graph").status_code == 404


def test_shipment_graph_history_flag_accepted(client):
    assert client.get("/api/shipments/SHP-001/graph?history=1").status_code == 200


def test_search_and_named_queries(demo):
    response = demo.get("/api/search", params={"q": "RS19252914"})
    assert response.status_code == 200
    hits = response.json()
    docs = {
        "commercial_invoice",
        "container_seal_notice",
        "draft_bl",
        "health_certificate",
        "packing_list",
        "shipping_instruction",
    }
    assert {hit["document"] for hit in hits} == {f"SHP-001/{doc}" for doc in docs}
    assert all(set(hit) == {"document", "field", "raw"} for hit in hits)
    assert {hit["field"] for hit in hits} == {"seal_no"}
    assert {hit["raw"] for hit in hits} == {"RS19252914"}
    assert demo.get("/api/search", params={"q": "  "}).json() == []

    response = demo.get("/api/queries")
    assert response.status_code == 200
    queries = response.json()
    assert {check: queries[check] for check in QUERIES} == QUERIES
    assert "DERIVED_FROM" in queries["graph"]
    assert "FULLTEXT INDEX value_raw" in queries["search"]


def assert_error(response, status):
    assert response.status_code == status
    error = response.json()
    assert set(error) == {"error", "detail"}
    assert all(isinstance(value, str) and value for value in error.values())


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/shipments/UNKNOWN/graph", None),
        ("GET", "/api/shipments/UNKNOWN/findings", None),
        ("GET", "/api/shipments/UNKNOWN/scenario", None),
        ("GET", "/api/shipments/SHP-003/scenario", None),
        ("POST", "/api/shipments/UNKNOWN/changes", {"type": "anything", "text": "invalid"}),
        ("POST", "/api/shipments/UNKNOWN/corrections", None),
        ("GET", "/api/unknown", None),
        ("POST", "/api/unknown", None),
    ],
)
def test_not_found_contract(demo, method, path, body):
    assert_error(demo.request(method, path, json=body), 404)


def test_bad_change_leaves_store_unchanged(demo, demo_path):
    prefix = "/api/shipments/SHP-001"
    packing_list = (FIXTURES / "shipments/SHP-001/packing_list.txt").read_text(encoding="utf-8")
    unrelated_type = demo.get(f"{prefix}/scenario").json()
    unrelated_type["type"] = "booking_confirmation"
    snapshot = demo_path / "graph.json"
    before = snapshot.read_bytes()
    for body in (
        {"type": "container_seal_notice", "text": "invalid"},
        {"type": "packing_list", "text": packing_list},
        unrelated_type,
        {"type": "container_seal_notice"},
    ):
        assert_error(demo.post(f"{prefix}/changes", json=body), 400)
        assert snapshot.read_bytes() == before
    assert demo.get(f"{prefix}/findings").json() == []


def test_failed_transaction_and_reset_preserve_store(demo_path, monkeypatch):
    def fail(*args):
        raise RuntimeError("Injected failure")

    prefix = "/api/shipments/SHP-001"
    snapshot = demo_path / "graph.json"
    with TestClient(create_app(demo_path), raise_server_exceptions=False) as c:
        scenario = c.get(f"{prefix}/scenario").json()
        before = snapshot.read_bytes()
        with monkeypatch.context() as m:
            m.setattr(change, "_assert_one_current", fail)
            assert_error(c.post(f"{prefix}/changes", json=scenario), 500)
        assert snapshot.read_bytes() == before
        assert c.post(f"{prefix}/changes", json=scenario).status_code == 200
        changed = snapshot.read_bytes()
        assert changed != before

        monkeypatch.setattr(api, "persist_all_findings", fail)
        assert_error(c.post("/api/reset"), 500)
        assert snapshot.read_bytes() == changed
        findings = c.get(f"{prefix}/findings").json()
        assert len(findings) == 5


def test_concurrent_identical_changes_write_once(demo):
    prefix = "/api/shipments/SHP-001"
    scenario = demo.get(f"{prefix}/scenario").json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(demo.post, f"{prefix}/changes", json=scenario) for _ in range(2)]
        responses = [future.result() for future in futures]
    assert [response.status_code for response in responses] == [200, 200]
    written, repeated = sorted((response.json() for response in responses), key=lambda r: r["noop"])
    assert written["change_key"] == "CHG-0001"
    assert repeated["change_key"] is None and repeated["fields"] == repeated["new_findings"] == []
    assert repeated["findings"] == written["new_findings"]


def test_static_page_is_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Shipset" in response.text
    assert client.get("/vendor/cytoscape.min.js").status_code == 200


def test_store_is_closed_on_shutdown(store_path):
    with TestClient(create_app(store_path)) as c:
        assert c.get("/api/health").status_code == 200
    # the single writer lock is free again, so a new writable open succeeds
    GraphStore(store_path).close()
