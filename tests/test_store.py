import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from relate.exceptions import IntegrityError

from shipset import schema
from shipset.store import EXPECTED_RELATE, GraphStore, engine_version


def count(store, label):
    return store.read(f"MATCH (n:{label}) RETURN count(n) AS n")[0]["n"]


def test_engine_version_matches_pin():
    assert EXPECTED_RELATE == "1.5.0"
    assert engine_version() == EXPECTED_RELATE


def test_schema_applies_and_is_idempotent(store):
    store.apply_schema()  # second time must not fail
    constraints = store.read("SHOW CONSTRAINTS")
    expected = {schema.constraint_name(label) for label in schema.NODE_LABELS}
    assert {c["name"] for c in constraints} == expected
    indexes = {i["name"]: i for i in store.read("SHOW INDEXES")}
    assert indexes["value_field"]["type"] == "RANGE"
    assert indexes["value_raw"]["type"] == "FULLTEXT"


def test_write_tx_commits(store):
    store.write_tx(
        [
            ("CREATE (:Shipment {key: $k, ref: $k})", {"k": "SHP-001"}),
            ("CREATE (:Shipment {key: $k, ref: $k})", {"k": "SHP-002"}),
        ]
    )
    assert count(store, "Shipment") == 2


def test_failing_write_tx_rolls_back_everything(store):
    store.write_tx([("CREATE (:Shipment {key: 'SHP-001', ref: 'SHP-001'})", {})])
    with pytest.raises(IntegrityError):
        store.write_tx(
            [
                ("CREATE (:Shipment {key: 'SHP-002', ref: 'SHP-002'})", {}),
                ("CREATE (:Document {key: 'SHP-002/draft_bl'})", {}),
                ("CREATE (:Shipment {key: 'SHP-001', ref: 'dup'})", {}),  # violates uniqueness
            ]
        )
    assert count(store, "Shipment") == 1
    assert count(store, "Document") == 0


def test_syntax_error_in_write_tx_rolls_back_and_store_stays_usable(store):
    with pytest.raises(Exception):  # noqa: B017 - exact exception type is Relate's business
        store.write_tx([("CREATE (:Shipment {key: 'SHP-009'})", {}), ("THIS IS NOT CYPHER", {})])
    assert count(store, "Shipment") == 0
    # autocommit was restored: a normal write still works afterwards
    store.write_tx([("CREATE (:Shipment {key: 'SHP-010'})", {})])
    assert count(store, "Shipment") == 1


def test_uniqueness_constraint_raises(store):
    store.write_tx([("CREATE (:Value {key: 'v@1'})", {})])
    with pytest.raises(IntegrityError):
        store.write_tx([("CREATE (:Value {key: 'v@1'})", {})])


def test_graph_shape(store):
    store.write_tx(
        [
            ("CREATE (:Document {key: 'SHP-001/draft_bl', type: 'draft_bl'})", {}),
            ("CREATE (:Value {key: 'SHP-001/draft_bl/seal_no@1', field: 'seal_no'})", {}),
            (
                "MATCH (d:Document), (v:Value) CREATE (d)-[:STATES {since: 1}]->(v)",
                {},
            ),
        ]
    )
    g = store.graph("MATCH (d:Document)-[r:STATES]->(v:Value) RETURN d, r, v")
    assert set(g) == {"nodes", "edges"}
    assert len(g["nodes"]) == 2 and len(g["edges"]) == 1
    json.dumps(g)  # must be JSON serialisable
    by_key = {n["key"]: n for n in g["nodes"]}
    doc = by_key["SHP-001/draft_bl"]
    assert doc["label"] == "Document"
    assert doc["props"]["type"] == "draft_bl"
    assert isinstance(doc["id"], str)
    edge = g["edges"][0]
    assert edge["type"] == "STATES"
    assert edge["source"] == doc["id"]
    assert edge["target"] == by_key["SHP-001/draft_bl/seal_no@1"]["id"]
    assert edge["props"] == {"since": 1}


def test_graph_of_empty_result(store):
    assert store.graph("MATCH (n:Shipment) RETURN n") == {"nodes": [], "edges": []}


def test_read_returns_plain_values(store):
    store.write_tx([("CREATE (:Shipment {key: 'SHP-001'})", {})])
    rows = store.read("MATCH (s:Shipment) RETURN s, s.key AS key")
    assert rows[0]["key"] == "SHP-001"
    assert rows[0]["s"]["labels"] == ["Shipment"]
    json.dumps(rows)


def test_graph_json_exists_after_flush(tmp_path):
    path = tmp_path / "store"
    s = GraphStore(str(path))
    try:
        s.apply_schema()
        s.write_tx([("CREATE (:Shipment {key: 'SHP-001'})", {})])
        s.flush()
        graph_json = path / "graph.json"
        assert graph_json.is_file()
        data = json.loads(graph_json.read_text(encoding="utf-8"))  # JSON codec, not binary
        assert "SHP-001" in json.dumps(data)
        for marker in (".relate.lock", ".relate.writer", "wal"):
            assert (path / marker).exists()
    finally:
        s.close()


def test_calls_from_other_threads_are_marshalled(store):
    store.write_tx([("CREATE (:Shipment {key: 'SHP-001'})", {})])
    results = []
    errors = []

    def work():
        try:
            results.append(store.read("MATCH (n:Shipment) RETURN count(n) AS n")[0]["n"])
            store.write_tx([("CREATE (:Shipment {key: $k})", {"k": uuid.uuid4().hex})])
        except BaseException as exc:  # pragma: no cover - failure path
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in [pool.submit(work) for _ in range(4)]:
            future.result()
    assert not errors
    assert results and all(r >= 1 for r in results)
    assert count(store, "Shipment") == 5


def test_data_survives_close_and_reopen(tmp_path):
    path = str(tmp_path / "store")
    s = GraphStore(path)
    s.write_tx([("CREATE (:Shipment {key: 'SHP-001'})", {})])
    s.close()
    s.close()  # idempotent
    with pytest.raises(RuntimeError):
        s.read("RETURN 1 AS x")
    with GraphStore(path) as again:
        assert count(again, "Shipment") == 1


def test_read_only_sees_committed_writes_and_refuses_writes(tmp_path):
    path = str(tmp_path / "store")
    with GraphStore(path) as writer:
        writer.write_tx([("CREATE (:Shipment {key: 'SHP-001'})", {})])
        with GraphStore(path, read_only=True) as reader:
            assert count(reader, "Shipment") == 1
            with pytest.raises(RuntimeError):
                reader.write_tx([("CREATE (:Shipment {key: 'x'})", {})])


def test_store_directory_has_committable_markers(tmp_path):
    path = tmp_path / "store"
    GraphStore(str(path)).close()
    names = {p.name for p in Path(path).iterdir()}
    assert {".relate.lock", ".relate.writer", "wal", "graph.json"} <= names
