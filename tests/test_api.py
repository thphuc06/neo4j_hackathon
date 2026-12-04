import pytest
from fastapi.testclient import TestClient

from shipset.api import create_app
from shipset.store import EXPECTED_RELATE, GraphStore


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


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/shipments/SHP-001/findings"),
        ("post", "/api/shipments/SHP-001/changes"),
        ("post", "/api/shipments/SHP-001/corrections"),
        ("get", "/api/search?q=x"),
        ("post", "/api/reset"),
        ("get", "/api/queries"),
    ],
)
def test_later_endpoints_return_501(client, method, path):
    assert getattr(client, method)(path).status_code == 501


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
