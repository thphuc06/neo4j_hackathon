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


# -- GraphStore.transaction ---------------------------------------------------------------------


def test_transaction_commits_and_returns_the_result(tmp_path):
    path = tmp_path / "store"
    with GraphStore(str(path)) as s:
        s.apply_schema()

        def work(tx):
            tx.execute("CREATE (:Shipment {key: $k, ref: $k})", {"k": "SHP-001"})
            return "done"

        assert s.transaction(work) == "done"
        assert count(s, "Shipment") == 1
        # flushed: graph.json already holds the commit
        assert "SHP-001" in (path / "graph.json").read_text(encoding="utf-8")
        # autocommit is back on: a plain write_tx still works
        s.write_tx([("CREATE (:Shipment {key: 'SHP-002'})", {})])
        assert count(s, "Shipment") == 2


def test_transaction_rollback_leaves_graph_json_byte_identical(tmp_path):
    path = tmp_path / "store"
    with GraphStore(str(path)) as s:
        s.apply_schema()
        s.write_tx([("CREATE (:Shipment {key: 'SHP-001', ref: 'SHP-001'})", {})])
        before = (path / "graph.json").read_bytes()

        def work(tx):
            tx.execute("CREATE (:Shipment {key: 'SHP-002'})", {})
            tx.execute("MATCH (s:Shipment {key: 'SHP-001'}) SET s.ref = 'changed'", {})
            raise ValueError("boom")

        with pytest.raises(ValueError, match="boom"):
            s.transaction(work)
        s.flush()
        assert (path / "graph.json").read_bytes() == before
        assert count(s, "Shipment") == 1
        s.write_tx([("CREATE (:Shipment {key: 'SHP-003'})", {})])  # autocommit restored
        assert count(s, "Shipment") == 2


def test_transaction_reads_its_own_writes(store):
    def work(tx):
        tx.execute("CREATE (:Shipment {key: $k})", {"k": "SHP-001"})
        return tx.read("MATCH (s:Shipment) RETURN s, s.key AS key", {})

    rows = store.transaction(work)
    assert rows[0]["key"] == "SHP-001"
    assert rows[0]["s"]["labels"] == ["Shipment"]  # same conversion as GraphStore.read
    json.dumps(rows)


def test_transaction_refuses_reentry_through_the_store(store):
    def via_read(tx):
        tx.execute("CREATE (:Shipment {key: 'SHP-001'})", {})
        store.read("MATCH (n) RETURN n", {})

    def via_write_tx(tx):
        store.write_tx([("CREATE (:Shipment {key: 'SHP-002'})", {})])

    with pytest.raises(RuntimeError):
        store.transaction(via_read)
    with pytest.raises(RuntimeError):
        store.transaction(via_write_tx)
    with pytest.raises(RuntimeError):
        store.transaction(lambda tx: store.transaction(lambda inner: None))
    assert count(store, "Shipment") == 0  # rolled back, and the store is still usable


def test_close_inside_a_transaction_raises_and_changes_nothing(tmp_path):
    path = str(tmp_path / "store")
    s = GraphStore(path)
    try:
        s.apply_schema()

        def work(tx):
            tx.execute("CREATE (:Shipment {key: 'SHP-001'})", {})
            s.close()

        with pytest.raises(RuntimeError, match="inside its own transaction"):
            s.transaction(work)
        assert count(s, "Shipment") == 0  # rolled back; the store is still open and usable
        s.write_tx([("CREATE (:Shipment {key: 'SHP-002'})", {})])
    finally:
        s.close()
    with GraphStore(path) as again:  # the writer lock was released by the real close
        assert count(again, "Shipment") == 1


def test_transaction_on_read_only_store_raises(tmp_path):
    path = str(tmp_path / "store")
    with GraphStore(path) as writer:
        writer.apply_schema()
        with GraphStore(path, read_only=True) as reader:
            with pytest.raises(RuntimeError):
                reader.transaction(lambda tx: None)


# -- GraphStore.transaction(commit=False): the dry run --------------------------------------------


def test_dry_run_transaction_returns_the_result_and_rolls_back(tmp_path):
    path = tmp_path / "store"
    with GraphStore(str(path)) as s:
        s.apply_schema()
        s.write_tx([("CREATE (:Shipment {key: 'SHP-001', ref: 'SHP-001'})", {})])
        before = (path / "graph.json").read_bytes()

        def work(tx):
            tx.execute("CREATE (:Shipment {key: 'SHP-002', ref: 'SHP-002'})", {})
            tx.execute("MATCH (s:Shipment {key: 'SHP-001'}) SET s.ref = 'changed'", {})
            return tx.read("MATCH (s:Shipment) RETURN s.ref AS ref ORDER BY ref", {})

        # fn succeeds, its own writes are visible inside, its result comes back ...
        rows = s.transaction(work, commit=False)
        assert [r["ref"] for r in rows] == ["SHP-002", "changed"]
        # ... and nothing was committed or flushed
        assert [r["ref"] for r in s.read("MATCH (s:Shipment) RETURN s.ref AS ref")] == ["SHP-001"]
        assert (path / "graph.json").read_bytes() == before
        s.flush()
        assert (path / "graph.json").read_bytes() == before
        # autocommit is back, and a real transaction afterwards commits and flushes as before
        s.transaction(lambda tx: tx.execute("CREATE (:Shipment {key: 'SHP-003'})", {}))
        assert count(s, "Shipment") == 2
        assert "SHP-003" in (path / "graph.json").read_text(encoding="utf-8")


def test_dry_run_transaction_is_not_flushed(tmp_path, monkeypatch):
    with GraphStore(str(tmp_path / "store")) as s:
        s.apply_schema()
        flushed = []
        real_flush = s._conn.flush
        monkeypatch.setattr(type(s._conn), "flush", lambda conn: flushed.append(1) or real_flush())
        create = "CREATE (:Shipment {key: 'SHP-001'})"
        s.transaction(lambda tx: tx.execute(create, {}), commit=False)
        assert flushed == []
        s.transaction(lambda tx: tx.execute("CREATE (:Shipment {key: 'SHP-002'})", {}))
        assert flushed == [1]  # the default still flushes once after the commit


def test_dry_run_transaction_still_raises_what_fn_raises(store):
    def work(tx):
        tx.execute("CREATE (:Shipment {key: 'SHP-001'})", {})
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        store.transaction(work, commit=False)
    assert count(store, "Shipment") == 0
    store.write_tx([("CREATE (:Shipment {key: 'SHP-002'})", {})])  # autocommit restored
    assert count(store, "Shipment") == 1


def test_dry_run_transaction_on_read_only_store_raises(tmp_path):
    path = str(tmp_path / "store")
    with GraphStore(path) as writer:
        writer.apply_schema()
        with GraphStore(path, read_only=True) as reader:
            with pytest.raises(RuntimeError):
                reader.transaction(lambda tx: None, commit=False)


def test_dry_run_transaction_refuses_reentry_too(store):
    with pytest.raises(RuntimeError):
        store.transaction(lambda tx: store.read("MATCH (n) RETURN n", {}), commit=False)
    assert count(store, "Shipment") == 0
