import asyncio
import hashlib
import json
import logging
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import shipset
from shipset import api, ask_tools, change, document_extract, extract
from shipset.api import create_app
from shipset.checks import QUERIES, persist_findings, run_checks
from shipset.extract import ExtractError, ExtractUnavailable, extract_change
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
    assert client.get("/lineage.js").status_code == 200
    for name in (
        "ask.js", "reissue.js", "preview.js", "dialog.js", "util.js", "workspace.js",
        "graph-canvas.js",
    ):
        assert client.get("/" + name).status_code == 200, name
    assert 'id="pane-ask"' in response.text


def test_workspace_graph_includes_all_shipments_and_citable_nodes(demo):
    scenario = seal_scenario(demo)
    assert demo.post("/api/shipments/SHP-001/changes", json=scenario).status_code == 200

    response = demo.get("/api/graph")
    assert response.status_code == 200
    graph = response.json()
    nodes = {node["id"]: node for node in graph["nodes"]}
    assert {node["key"] for node in nodes.values() if node["label"] == "Shipment"} == {
        f"SHP-{n:03d}" for n in range(1, 7)
    }
    assert {"Party", "Container", "Product", "Line", "Finding", "Change"} <= {
        node["label"] for node in nodes.values()
    }
    assert all(edge["source"] in nodes and edge["target"] in nodes for edge in graph["edges"])
    assert any(
        edge["type"] == "SUPERSEDES"
        and nodes[edge["source"]]["key"] == "SHP-001/container_seal_notice/seal_no@2"
        and nodes[edge["target"]]["key"] == "SHP-001/container_seal_notice/seal_no@1"
        for edge in graph["edges"]
    )


def test_graph_with_lines_adds_the_current_source_lines(demo):
    plain = demo.get("/api/shipments/SHP-004/graph").json()
    with_lines = demo.get("/api/shipments/SHP-004/graph?lines=1").json()
    tally_lines = [
        n for n in with_lines["nodes"]
        if n["label"] == "Line" and n["key"].startswith("SHP-004/loading_tally/line/")
    ]
    assert tally_lines and all(n["props"]["current"] for n in tally_lines)
    assert {n["key"] for n in plain["nodes"]} <= {n["key"] for n in with_lines["nodes"]}
    assert not [
        n for n in with_lines["nodes"]
        if n["label"] == "Line" and n["key"].split("/")[1] in ("packing_list", "commercial_invoice")
        and n["key"] not in {p["key"] for p in plain["nodes"]}
    ]


def test_store_is_closed_on_shutdown(store_path):
    with TestClient(create_app(store_path)) as c:
        assert c.get("/api/health").status_code == 200
    # the single writer lock is free again, so a new writable open succeeds
    GraphStore(store_path).close()


# --- Phase 7: insights, ask, tools, extract (SPEC 7.8) --------------------------------------

SEAL_TYPE = "container_seal_notice"
SECRET = "sk-ant-api03-DUMMY-not-a-real-key-0123456789"
STATUS_KEYS = {"available", "reason", "model", "provider"}
ASK_JSON_KEYS = {
    "question",
    "ref",
    "status",
    "route",
    "tool",
    "arguments",
    "cypher",
    "params",
    "rows",
    "node_keys",
    "path_keys",
    "answer",
    "attempts",
    "model",
    "usage",
    "elapsed_ms",
}
CHANGE_JSON_KEYS = {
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
STATUS_OK = {"available": True, "reason": "ok", "model": "claude-test", "provider": "anthropic"}


def ask_json(question="", ref=None, **extra):
    """An Ask JSON object of the SPEC 7.10 shape."""
    return {
        "question": question,
        "ref": ref,
        "status": "answered",
        "route": "text2cypher",
        "tool": None,
        "arguments": {},
        "cypher": "MATCH (n) RETURN n",
        "params": {},
        "rows": [],
        "node_keys": [],
        "path_keys": [],
        "answer": {"text": "Fine.", "segments": [{"text": "Fine.", "cites": []}]},
        "attempts": [],
        "model": "claude-test",
        "usage": {"input_tokens": 1, "output_tokens": 1, "cache_read_input_tokens": 0},
        "elapsed_ms": 1,
        **extra,
    }


class FakeEngine:
    """Stands in for ``ask.AskEngine`` (SPEC 7.5): records every call, calls no model."""

    def __init__(self, store, store_path):
        self.store = store
        self.store_path = store_path
        self.asked = []
        self.modes = []
        self.restarts = 0
        self.closed = 0
        self.fail_restart = False

    def ask(self, question, ref=None, *, mode=None, on_event=None):
        self.asked.append((question, ref))
        self.modes.append(mode)
        return ask_json(question, ref)

    def restart_reader(self):
        self.restarts += 1
        if self.fail_restart:
            raise RuntimeError("reader did not restart")

    def close(self):
        self.closed += 1


TRACE_COPY = "SHP-001/draft_bl/seal_no@1"
TRACE_SOURCE = "SHP-001/container_seal_notice/seal_no@2"
TRACE_PATH = "SHP-001/shipping_instruction/seal_no@1"
TRACE_ERROR = "Unknown property 'seal_number'."
TRACE_SEGMENTS = [
    {"text": "**SHP-001**\n\n- The draft B/L still lists ", "cites": []},
    {"text": "the **old seal**.", "cites": [TRACE_COPY]},
    {"text": "\n- The notice has the updated seal.", "cites": [TRACE_SOURCE]},
    {"text": "\n\nConfirm <draft> separately.", "cites": []},
]


def trace_plan(n, turn, text):
    return {
        "n": n, "turn": turn, "kind": "plan", "text": text, "status": "ok", "rows": [],
        "row_count": 0, "node_keys": [], "path_keys": [], "ms": 0,
    }


def trace_step(n, turn, tool, arguments, *, status="ok", keys=(), paths=(), **fields):
    rows = [{"key": key} for key in keys]
    return {
        "n": n, "turn": turn, "kind": "tool", "tool": tool, "arguments": arguments,
        "status": status, "rows": rows, "row_count": len(rows), "node_keys": list(keys),
        "path_keys": list(paths), "ms": 8, **fields,
    }


def trace_fixture(question, ref, mode=None):
    """A two-turn answer with parallel tools, a failed query and cited Markdown spans."""
    mode = mode or "agent"
    cypher = "MATCH (v:Value) RETURN v.key AS value_key LIMIT 5"
    bad_cypher = "MATCH (v:Value) RETURN v.seal_number AS seal_number"
    steps = [
        trace_plan(1, 1, "I’ll check readiness and look up the seal."),
        trace_step(2, 1, "readiness", {"ref": "SHP-001"}, keys=(TRACE_COPY,), paths=(TRACE_PATH,)),
        trace_step(3, 1, "run_cypher", {"cypher": bad_cypher, "purpose": "Look up the seal"},
                   status="error", purpose="Look up the seal", cypher=bad_cypher,
                   error=TRACE_ERROR),
        trace_plan(4, 2, "I’ll fix the query and check any re-issues."),
        trace_step(5, 2, "run_cypher", {"cypher": cypher, "purpose": "Check the corrected query"},
                   keys=(TRACE_SOURCE,), purpose="Check the corrected query", cypher=cypher),
        trace_step(6, 2, "reissue_list", {"ref": "SHP-002"}, status="empty"),
    ]
    result = ask_json(
        question, ref, route="agent", mode=mode, model="claude-sonnet-5-5", steps=steps,
        answer={"text": "".join(s["text"] for s in TRACE_SEGMENTS), "segments": TRACE_SEGMENTS},
        cypher=cypher, rows=[row for step in steps for row in step["rows"]],
        node_keys=[TRACE_COPY, TRACE_SOURCE], path_keys=[TRACE_PATH],
        attempts=[{"cypher": bad_cypher, "outcome": "error", "feedback": TRACE_ERROR},
                  {"cypher": cypher, "outcome": "ok", "feedback": ""}],
    )
    events = [{"type": "start", "question": question, "ref": ref, "mode": mode,
               "model": result["model"]}]
    for step in steps:
        if step["kind"] == "plan":
            events.append({"type": "plan", "turn": step["turn"], "text": step["text"]})
        else:
            start = {k: step[k] for k in ("n", "turn", "tool", "arguments", "purpose") if k in step}
            events.extend(({"type": "step_start", **start}, {"type": "step_end", **step}))
    events.append({"type": "answer", **result})
    return result, events


class StreamingEngine(FakeEngine):
    """Emit the trace fixture through the same callback interface as the Ask engine."""

    def ask(self, question, ref=None, *, mode=None, on_event=None):
        self.asked.append((question, ref))
        self.modes.append(mode)
        result, events = trace_fixture(question, ref, mode)
        if on_event is not None:
            for event in events:
                on_event(event)
        return result


class EngineFactory:
    def __init__(self, engine=FakeEngine):
        self.engine = engine
        self.engines = []

    def __call__(self, store, store_path):
        engine = self.engine(store, store_path)
        self.engines.append(engine)
        return engine


@contextmanager
def phase7_client(path, **hooks):
    with TestClient(create_app(path, **hooks)) as c:
        yield c


@pytest.fixture
def factory():
    return EngineFactory()


@pytest.fixture
def asking(demo_path, factory):
    with phase7_client(demo_path, ask_factory=factory, ask_status=lambda: STATUS_OK) as c:
        yield c


def seal_scenario(c):
    return c.get("/api/shipments/SHP-001/scenario").json()


def hash_store_dir(path):
    """SHA-256 of every readable file under the store; locked engine files are 'locked'."""
    found = {}
    for file in sorted(Path(path).rglob("*")):
        if file.is_file():
            name = file.relative_to(path).as_posix()
            try:
                found[name] = hashlib.sha256(file.read_bytes()).hexdigest()
            except PermissionError:
                found[name] = "locked"
    return found


def block_module(monkeypatch, name):
    """Make ``from shipset import <name>`` raise ImportError."""
    monkeypatch.delattr(shipset, name, raising=False)
    monkeypatch.setitem(sys.modules, f"shipset.{name}", None)


# -- readiness --------------------------------------------------------------------------------


def test_readiness_for_every_shipment(demo):
    body = demo.get("/api/readiness").json()
    assert [e["ref"] for e in body] == [f"SHP-{n:03d}" for n in range(1, 7)]
    assert [e["status"] for e in body] == ["ready", "ready", "blocked", "ready", "blocked", "ready"]
    for entry in body:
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
        assert set(entry["by_check"]) == {"C1", "C2", "C3", "C4"}
        assert all(set(d) == {"document_type", "open"} for d in entry["documents"])
    assert body[0]["sentence"] == "Ready: no open findings."


def test_readiness_of_one_shipment_follows_the_change(demo):
    prefix = "/api/shipments/SHP-001"
    before = demo.get(f"{prefix}/readiness").json()
    assert before["ref"] == "SHP-001" and before["status"] == "ready"
    assert demo.post(f"{prefix}/changes", json=seal_scenario(demo)).status_code == 200
    after = demo.get(f"{prefix}/readiness").json()
    assert after["status"] == "blocked" and after["by_check"]["C1"] == 5
    assert after["sentence"] == "Not ready: 5 documents still state the old seal number."
    assert [e for e in demo.get("/api/readiness").json() if e["ref"] == "SHP-001"] == [after]
    assert demo.post(f"{prefix}/corrections").status_code == 200
    assert demo.get(f"{prefix}/readiness").json()["status"] == "ready"


def test_readiness_of_an_unknown_shipment_is_404(demo):
    assert_error(demo.get("/api/shipments/NOPE/readiness"), 404)


# -- re-issue ---------------------------------------------------------------------------------


def test_reissue_after_the_change_lists_five_documents(demo):
    prefix = "/api/shipments/SHP-001"
    empty = demo.get(f"{prefix}/reissue").json()
    assert empty == {"ref": "SHP-001", "documents": [], "request_text": ""}
    demo.post(f"{prefix}/changes", json=seal_scenario(demo))
    body = demo.get(f"{prefix}/reissue").json()
    assert set(body) == {"ref", "documents", "request_text"}
    assert len(body["documents"]) == 5
    for document in body["documents"]:
        assert set(document) == {"document_type", "title", "version", "next_version", "items"}
        assert document["next_version"] == document["version"] + 1
        (item,) = document["items"]
        assert set(item) == {"field", "says", "should_say", "check", "finding_key", "action"}
        assert (item["field"], item["says"], item["should_say"]) == (
            "seal_no",
            "RS19252914",
            "RS47882505",
        )
        assert item["check"] == "C1" and item["action"] is None
    assert body["request_text"].startswith("Please re-issue these documents for SHP-001:")
    demo.post(f"{prefix}/corrections")
    assert demo.get(f"{prefix}/reissue").json()["documents"] == []


def test_reissue_of_an_unknown_shipment_is_404(demo):
    assert_error(demo.get("/api/shipments/NOPE/reissue"), 404)


# -- preview ----------------------------------------------------------------------------------


def test_preview_returns_change_json_and_leaves_the_store_byte_identical(demo, demo_path):
    prefix = "/api/shipments/SHP-001"
    scenario = seal_scenario(demo)
    assert demo.get("/api/health").status_code == 200
    before = hash_store_dir(demo_path)
    assert before["graph.json"] != "locked"
    assert any(name.startswith("wal/") and digest != "locked" for name, digest in before.items())

    responses = [demo.post(f"{prefix}/changes/preview", json=scenario) for _ in range(3)]
    assert [r.status_code for r in responses] == [200, 200, 200]
    preview = responses[0].json()
    assert set(preview) == CHANGE_JSON_KEYS | {"preview"}
    assert preview["preview"] is True and preview["noop"] is False
    assert preview["change_key"] == "CHG-0001"
    assert preview["fields"] == [
        {
            "document_type": SEAL_TYPE,
            "field": "seal_no",
            "old": "RS19252914",
            "new": "RS47882505",
        }
    ]
    assert len(preview["new_findings"]) == 5 == len(preview["findings"])
    assert all(f["check"] == "C1" and f["cypher"] == QUERIES["C1"] for f in preview["findings"])

    assert hash_store_dir(demo_path) == before
    assert demo.get(f"{prefix}/findings").json() == []
    assert demo.get("/api/readiness").json()[0]["status"] == "ready"
    real = demo.post(f"{prefix}/changes", json=scenario).json()
    assert real["change_key"] == preview["change_key"] == "CHG-0001"
    # edge ids inside a rolled-back transaction are not the real ones (7A); everything else is
    without_edges = [
        {k: v for k, v in f.items() if k != "path_edge_ids"} for f in real["new_findings"]
    ]
    assert without_edges == [
        {k: v for k, v in f.items() if k != "path_edge_ids"} for f in preview["new_findings"]
    ]
    assert "preview" not in real


def test_preview_has_the_same_400_rules_as_the_change(demo, demo_path):
    prefix = "/api/shipments/SHP-001"
    packing_list = (FIXTURES / "shipments/SHP-001/packing_list.txt").read_text(encoding="utf-8")
    tally = (FIXTURES / "shipments/SHP-004/loading_tally.txt").read_text(encoding="utf-8")
    duplicated = tally.replace("2 | Frozen Tuna Loins", "1 | Frozen Tuna Loins")
    assert duplicated != tally
    scenario = seal_scenario(demo)
    wrong_type = {**scenario, "type": "booking_confirmation"}
    bodies = [
        (prefix, {"type": SEAL_TYPE, "text": "invalid"}),
        (prefix, {"type": "packing_list", "text": packing_list}),
        (prefix, wrong_type),
        (prefix, {"type": SEAL_TYPE}),
        (prefix, {"text": scenario["text"]}),
        ("/api/shipments/SHP-004", {"type": "loading_tally", "text": duplicated}),
    ]
    before = hash_store_dir(demo_path)
    for base, body in bodies:
        preview = demo.post(f"{base}/changes/preview", json=body)
        real = demo.post(f"{base}/changes", json=body)
        assert_error(preview, 400)
        assert_error(real, 400)
        assert preview.json() == real.json()
    assert hash_store_dir(demo_path) == before


def test_preview_of_an_unknown_shipment_is_404(demo):
    assert_error(demo.post("/api/shipments/NOPE/changes/preview", json=seal_scenario(demo)), 404)


# -- draft ------------------------------------------------------------------------------------


def test_draft_returns_the_replacement_document_and_feeds_the_change_flow(demo):
    prefix = "/api/shipments/SHP-001"
    response = demo.post(
        f"{prefix}/changes/draft",
        json={"document_type": SEAL_TYPE, "fields": {"seal_no": "RS47882505"}},
    )
    assert response.status_code == 200
    draft = response.json()
    assert set(draft) == {"type", "text"} and draft["type"] == SEAL_TYPE
    assert "RS47882505" in draft["text"] and "RS19252914" not in draft["text"]
    preview = demo.post(f"{prefix}/changes/preview", json=draft)
    assert preview.status_code == 200
    assert [(f["field"], f["new"]) for f in preview.json()["fields"]] == [("seal_no", "RS47882505")]
    assert len(preview.json()["new_findings"]) == 5
    assert demo.post(f"{prefix}/changes", json=draft).json()["fields"] == preview.json()["fields"]


def test_draft_replaces_line_measures_keyed_by_string_line_numbers(demo):
    prefix = "/api/shipments/SHP-004"
    response = demo.post(
        f"{prefix}/changes/draft",
        json={
            "document_type": "loading_tally",
            "fields": {},
            "lines": {"1": {"cartons": "120", "net_kg": "1,200.50"}},
        },
    )
    assert response.status_code == 200
    draft = response.json()
    preview = demo.post(f"{prefix}/changes/preview", json=draft)
    assert preview.status_code == 200
    assert preview.json()["lines"] == [{"document_type": "loading_tally", "no": 1}]


def test_draft_refuses_bad_input_with_400(demo, demo_path):
    prefix = "/api/shipments/SHP-001"
    before = hash_store_dir(demo_path)
    bad = [
        {"document_type": "packing_list", "fields": {"seal_no": "X"}},
        {"document_type": "nothing", "fields": {"seal_no": "X"}},
        {"document_type": SEAL_TYPE, "fields": {"vessel": "X"}},
        {"document_type": SEAL_TYPE, "fields": {"seal_no": "A\nB"}},
        {"document_type": SEAL_TYPE, "fields": {"seal_no": ""}},
        {"document_type": SEAL_TYPE, "fields": {"seal_no": 5}},
        {"document_type": SEAL_TYPE, "fields": {"seal_no": "X"}, "lines": {"1": {"cartons": "1"}}},
        {"document_type": SEAL_TYPE, "fields": {"seal_no": "X"}, "lines": {"one": {}}},
        {"document_type": SEAL_TYPE},
        {"fields": {"seal_no": "X"}},
        {"document_type": SEAL_TYPE, "fields": ["seal_no"]},
    ]
    for body in bad:
        assert_error(demo.post(f"{prefix}/changes/draft", json=body), 400)
    assert hash_store_dir(demo_path) == before


def test_draft_of_an_unknown_shipment_is_404(demo):
    body = {"document_type": SEAL_TYPE, "fields": {"seal_no": "X"}}
    assert_error(demo.post("/api/shipments/NOPE/changes/draft", json=body), 404)


# -- ask status -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "state",
    [
        STATUS_OK,
        {"available": False, "reason": "no_key", "model": "claude-test", "provider": "anthropic"},
        {"available": False, "reason": "no_extra", "model": None, "provider": "anthropic"},
        {"available": True, "reason": "no_relate_binary", "model": "m", "provider": "anthropic"},
    ],
)
def test_ask_status_reports_the_reason_it_is_given(demo_path, state):
    with phase7_client(demo_path, ask_status=lambda: dict(state)) as c:
        response = c.get("/api/ask/status")
    assert response.status_code == 200
    assert response.json() == state


def test_ask_status_without_the_extra_is_no_extra(demo_path, monkeypatch):
    block_module(monkeypatch, "ask")
    with phase7_client(demo_path) as c:
        assert c.get("/api/ask/status").json() == {
            "available": False,
            "reason": "no_extra",
            "model": None,
            "provider": "anthropic",
        }


def test_ask_status_uses_the_ask_module_when_it_imports(demo_path, monkeypatch):
    fake = SimpleNamespace(status=lambda: dict(STATUS_OK))
    monkeypatch.setitem(sys.modules, "shipset.ask", fake)
    monkeypatch.setattr(shipset, "ask", fake, raising=False)
    with phase7_client(demo_path) as c:
        assert c.get("/api/ask/status").json() == STATUS_OK


def test_ask_status_never_passes_on_more_than_its_four_keys(demo_path):
    leaky = {**STATUS_OK, "api_key": SECRET, "env": {"ANTHROPIC_API_KEY": SECRET}}
    with phase7_client(demo_path, ask_status=lambda: leaky) as c:
        response = c.get("/api/ask/status")
    assert set(response.json()) == STATUS_KEYS
    assert SECRET not in response.text


# -- ask --------------------------------------------------------------------------------------


def test_ask_returns_the_engine_ask_json_and_builds_one_engine(asking, factory, demo_path):
    first = asking.post("/api/ask", json={"question": "Why is the seal wrong?", "ref": "SHP-001"})
    assert first.status_code == 200
    body = first.json()
    assert set(body) == ASK_JSON_KEYS
    assert (body["question"], body["ref"]) == ("Why is the seal wrong?", "SHP-001")
    assert body["answer"]["segments"][0]["cites"] == []
    second = asking.post("/api/ask", json={"question": "And now?"})
    assert second.json()["ref"] is None
    assert len(factory.engines) == 1
    engine = factory.engines[0]
    assert engine.asked == [("Why is the seal wrong?", "SHP-001"), ("And now?", None)]
    assert engine.modes == [None, None]
    assert Path(engine.store_path) == Path(demo_path)
    assert engine.store.read("MATCH (s:Shipment) RETURN count(s) AS n") == [{"n": 6}]


def test_the_engine_is_built_lazily_and_only_when_asked(demo_path, factory):
    with phase7_client(demo_path, ask_factory=factory, ask_status=lambda: STATUS_OK) as c:
        c.get("/api/ask/status")
        c.post("/api/tools/readiness", json={"ref": "all"})
        assert factory.engines == []
        c.post("/api/ask", json={"question": "hello"})
        assert len(factory.engines) == 1


def test_ask_builds_one_engine_under_concurrent_first_requests(demo_path, factory):
    with phase7_client(demo_path, ask_factory=factory, ask_status=lambda: STATUS_OK) as c:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(c.post, "/api/ask", json={"question": f"q{n}"}) for n in range(4)
            ]
            assert [f.result().status_code for f in futures] == [200] * 4
    assert len(factory.engines) == 1 and len(factory.engines[0].asked) == 4


@pytest.mark.parametrize(
    "body",
    [
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 501},
        {"question": 7},
        {"question": None},
        {},
        {"question": "ok", "ref": 5},
    ],
)
@pytest.mark.parametrize("path", ["/api/ask", "/api/ask/stream"])
def test_ask_rejects_a_bad_question_with_400(asking, factory, body, path):
    response = asking.post(path, json=body)
    assert_error(response, 400)
    assert response.headers["content-type"] == "application/json"
    assert factory.engines == []


def test_ask_accepts_questions_from_one_to_five_hundred_characters(asking):
    assert asking.post("/api/ask", json={"question": "x"}).status_code == 200
    assert asking.post("/api/ask", json={"question": "x" * 500}).status_code == 200


@pytest.mark.parametrize("path", ["/api/ask", "/api/ask/stream"])
@pytest.mark.parametrize("mode", ["auto", "", "AGENT", 1, False, None, ["agent"]])
def test_ask_rejects_invalid_modes_before_opening_an_engine(asking, factory, path, mode):
    response = asking.post(path, json={"question": "Is it ready?", "mode": mode})
    assert_error(response, 400)
    assert response.headers["content-type"] == "application/json"
    assert factory.engines == []


def test_ask_accepts_router_mode_and_forwards_it(asking, factory):
    response = asking.post("/api/ask", json={"question": "Is it ready?", "mode": "router"})
    assert response.status_code == 200
    assert factory.engines[0].modes == ["router"]


def test_ask_returns_agent_steps_as_plain_json(demo_path):
    factory = EngineFactory(StreamingEngine)
    with phase7_client(demo_path, ask_factory=factory) as c:
        response = c.post("/api/ask", json={"question": " Why? ", "mode": "agent"})
    expected, _ = trace_fixture("Why?", None)
    assert response.status_code == 200 and response.headers["content-type"] == "application/json"
    assert response.json() == expected
    assert factory.engines[0].modes == ["agent"]


def decode_sse(body):
    assert body.endswith("\n\n")
    events = []
    for frame in body[:-2].split("\n\n"):
        header, data = frame.splitlines()
        event = json.loads(data.removeprefix("data: "))
        assert header == f"event: {event['type']}"
        events.append(event)
    return events


def test_ask_stream_returns_two_turns_and_one_terminal_answer(demo_path):
    factory = EngineFactory(StreamingEngine)
    with phase7_client(demo_path, ask_factory=factory) as c:
        with c.stream("POST", "/api/ask/stream", json={
            "question": " Why? ", "ref": "SHP-001", "mode": "agent",
        }) as response:
            body = response.read().decode("utf-8")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/event-stream; charset=utf-8"
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert "I’ll check readiness" in body
    expected_answer, expected_events = trace_fixture("Why?", "SHP-001")
    events = decode_sse(body)
    assert events == expected_events
    assert events[-1] == {"type": "answer", **expected_answer}
    assert [e["type"] for e in events] == [
        "start", "plan", "step_start", "step_end", "step_start", "step_end",
        "plan", "step_start", "step_end", "step_start", "step_end", "answer",
    ]
    assert factory.engines[0].asked == [("Why?", "SHP-001")]
    assert factory.engines[0].modes == ["agent"]


def test_ask_stream_sanitizes_a_midstream_exception(demo_path, monkeypatch, caplog):
    class Broken(StreamingEngine):
        def ask(self, question, ref=None, *, mode=None, on_event=None):
            _, events = trace_fixture(question, ref, mode)
            events[1]["text"] += f" {SECRET}"
            for event in events[:3]:
                on_event(event)
            on_event({"type": "error", "error": "bad", "detail": SECRET})
            raise RuntimeError(f"Private model exception: {SECRET}")

    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    caplog.set_level(logging.DEBUG)
    with phase7_client(demo_path, ask_factory=Broken) as c:
        response = c.post("/api/ask/stream", json={"question": "Why?"})
    assert response.status_code == 200
    events = decode_sse(response.text)
    assert [event["type"] for event in events] == ["start", "plan", "step_start", "error"]
    assert events[1]["text"].endswith("[redacted]")
    assert events[-1] == {
        "type": "error", "error": "ask_failed", "detail": "Ask could not complete the request "
        "(RuntimeError).",
    }
    assert SECRET not in response.text and SECRET not in caplog.text
    assert "Private model exception" not in response.text and "Traceback" not in response.text


def test_stream_stops_on_disconnect_without_waiting_for_worker():
    release = threading.Event()
    finished = threading.Event()

    def work(question, ref, *, mode, on_event):
        _, events = trace_fixture(question, ref, mode)
        on_event(events[0])
        release.wait(5)
        on_event(events[-1])
        finished.set()

    async def disconnected():
        return True

    async def check():
        request = SimpleNamespace(is_disconnected=disconnected)
        engine = SimpleNamespace(ask=work)
        stream = api._ask_events(request, (engine, "Why?", None, None))
        first = await asyncio.wait_for(stream.__anext__(), 2)
        assert decode_sse(first)[0]["type"] == "start" and not finished.is_set()
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(stream.__anext__(), 2)
        assert not finished.is_set()

    try:
        asyncio.run(check())
    finally:
        release.set()
    assert finished.wait(2)


@pytest.mark.parametrize("path", ["/api/ask", "/api/ask/stream"])
def test_ask_with_an_unknown_shipment_is_404(asking, factory, path):
    response = asking.post(path, json={"question": "hi", "ref": "NOPE"})
    assert_error(response, 404)
    assert response.headers["content-type"] == "application/json"
    assert factory.engines == []


def test_ask_engine_value_error_is_400(demo_path):
    class Picky(FakeEngine):
        def ask(self, question, ref=None, *, mode=None, on_event=None):
            raise ValueError("Not a question we can answer.")

    with phase7_client(
        demo_path, ask_factory=lambda s, p: Picky(s, p), ask_status=lambda: STATUS_OK
    ) as c:
        response = c.post("/api/ask", json={"question": "hi"})
    assert_error(response, 400)
    assert response.json()["detail"] == "Not a question we can answer."


@pytest.mark.parametrize("reason", ["no_extra", "no_key", "no_relate_binary"])
@pytest.mark.parametrize("path", ["/api/ask", "/api/ask/stream"])
def test_ask_is_503_with_the_reason_when_status_says_unavailable(demo_path, factory, reason, path):
    state = {"available": False, "reason": reason, "model": None, "provider": "anthropic"}
    with phase7_client(demo_path, ask_factory=factory, ask_status=lambda: state) as c:
        response = c.post(path, json={"question": "hi"})
    assert response.status_code == 503
    assert response.json() == {"error": "ask_unavailable", "detail": reason}
    assert response.headers["content-type"] == "application/json"
    assert factory.engines == []


def test_ask_is_503_without_the_extra(demo_path, monkeypatch):
    block_module(monkeypatch, "ask")
    with phase7_client(demo_path) as c:
        response = c.post("/api/ask", json={"question": "hi"})
    assert response.status_code == 503
    assert response.json() == {"error": "ask_unavailable", "detail": "no_extra"}


def test_ask_is_503_when_the_default_engine_cannot_be_imported(demo_path, monkeypatch):
    block_module(monkeypatch, "ask")
    with phase7_client(demo_path, ask_status=lambda: STATUS_OK) as c:
        response = c.post("/api/ask", json={"question": "hi"})
    assert response.json() == {"error": "ask_unavailable", "detail": "no_extra"}
    assert response.status_code == 503


def test_ask_uses_the_ask_module_engine_by_default(demo_path, monkeypatch):
    built = []

    def engine(store, store_path):
        built.append((store, store_path))
        return FakeEngine(store, store_path)

    fake = SimpleNamespace(status=lambda: dict(STATUS_OK), AskEngine=engine)
    monkeypatch.setitem(sys.modules, "shipset.ask", fake)
    monkeypatch.setattr(shipset, "ask", fake, raising=False)
    with phase7_client(demo_path) as c:
        assert c.post("/api/ask", json={"question": "hi"}).status_code == 200
    assert len(built) == 1


def test_the_engine_is_closed_at_shutdown_and_the_store_still_closes(demo_path, factory):
    with phase7_client(demo_path, ask_factory=factory, ask_status=lambda: STATUS_OK) as c:
        c.post("/api/ask", json={"question": "hi"})
        (engine,) = factory.engines
        assert engine.closed == 0
    assert engine.closed == 1
    GraphStore(str(demo_path)).close()


def test_an_engine_that_fails_to_close_does_not_keep_the_store_open(demo_path):
    class Stuck(FakeEngine):
        def close(self):
            raise RuntimeError("child would not stop")

    with pytest.raises(RuntimeError, match="would not stop"):
        with phase7_client(
            demo_path, ask_factory=lambda s, p: Stuck(s, p), ask_status=lambda: STATUS_OK
        ) as c:
            c.post("/api/ask", json={"question": "hi"})
    GraphStore(str(demo_path)).close()


def test_reset_restarts_the_reader_and_the_engine_follows_the_new_store(asking, factory):
    asking.post("/api/ask", json={"question": "before"})
    (engine,) = factory.engines
    old_store = asking.app.state.store
    assert asking.post("/api/shipments/SHP-001/changes", json=seal_scenario(asking)).status_code
    assert asking.post("/api/reset").status_code == 200
    assert asking.app.state.store is not old_store
    assert engine.restarts == 1 and engine.closed == 0
    # the engine reads the replaced store, not the closed one
    assert engine.store.read("MATCH (c:Change) RETURN count(c) AS n") == [{"n": 0}]
    assert asking.post("/api/ask", json={"question": "after"}).status_code == 200
    assert len(factory.engines) == 1 and engine.asked[-1] == ("after", None)


def test_reset_without_an_engine_builds_none(asking, factory):
    assert asking.post("/api/reset").status_code == 200
    assert factory.engines == []


def test_reset_rebuilds_an_engine_whose_reader_cannot_restart(demo_path, factory):
    with phase7_client(demo_path, ask_factory=factory, ask_status=lambda: STATUS_OK) as c:
        c.post("/api/ask", json={"question": "before"})
        factory.engines[0].fail_restart = True
        assert c.post("/api/reset").status_code == 200
        assert factory.engines[0].closed == 1
        assert c.post("/api/ask", json={"question": "after"}).status_code == 200
        assert len(factory.engines) == 2


# -- suggestions ------------------------------------------------------------------------------


def test_suggestions_for_the_current_state_each_carry_their_template(demo):
    demo.post("/api/shipments/SHP-001/changes", json=seal_scenario(demo))
    response = demo.get("/api/ask/suggestions", params={"ref": "SHP-001"})
    assert response.status_code == 200
    chips = response.json()
    assert 1 <= len(chips) <= 5
    assert all(set(chip) == {"text", "tool", "arguments"} for chip in chips)
    tools = {chip["tool"] for chip in chips}
    assert {"explain_finding", "reissue_list"} <= tools
    assert tools <= {tool.name for tool in ask_tools.TOOLS}


def test_suggestions_without_a_shipment_are_general(demo):
    chips = demo.get("/api/ask/suggestions").json()
    assert chips == demo.get("/api/ask/suggestions", params={"ref": ""}).json()
    assert [c["tool"] for c in chips] == ["readiness", "compare_shipments"]
    assert chips[0]["arguments"] == {"ref": "all"}


def test_suggestions_for_an_unknown_shipment_are_404(demo):
    assert_error(demo.get("/api/ask/suggestions", params={"ref": "NOPE"}), 404)


# -- template tools ---------------------------------------------------------------------------


def test_every_suggested_chip_runs_as_a_tool_with_no_key(demo, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    demo.post("/api/shipments/SHP-001/changes", json=seal_scenario(demo))
    chips = demo.get("/api/ask/suggestions", params={"ref": "SHP-001"}).json()
    chips += demo.get("/api/ask/suggestions").json()
    assert chips
    for chip in chips:
        response = demo.post(f"/api/tools/{chip['tool']}", json=chip["arguments"])
        assert response.status_code == 200
        body = response.json()
        assert set(body) >= ASK_JSON_KEYS
        assert body["route"] == "template" and body["tool"] == chip["tool"]
        assert body["status"] in ("answered", "no_rows")
        assert body["model"] is None and body["answer"]["text"]


def test_tool_answers_with_the_ask_json_and_no_model(demo):
    response = demo.post("/api/tools/readiness", json={"ref": "SHP-003"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == ASK_JSON_KEYS
    assert (body["route"], body["tool"], body["ref"]) == ("template", "readiness", "SHP-003")
    assert body["arguments"] == {"ref": "SHP-003"}
    assert body["answer"]["segments"] == [{"text": body["answer"]["text"], "cites": []}]
    assert body["answer"]["text"].startswith("SHP-003: Not ready")
    assert body["usage"] is None and body["model"] is None


def test_what_if_tool_previews_and_saves_nothing(demo, demo_path):
    before = hash_store_dir(demo_path)
    args = {
        "ref": "SHP-001",
        "document_type": SEAL_TYPE,
        "field": "seal_no",
        "new_raw": "RS47882505",
    }
    response = demo.post("/api/tools/what_if", json=args)
    assert response.status_code == 200
    body = response.json()
    assert body["preview"] is True and body["route"] == "template"
    assert "Nothing was saved." in body["answer"]["text"]
    assert hash_store_dir(demo_path) == before


def test_unknown_tool_is_404(demo):
    assert_error(demo.post("/api/tools/nope", json={}), 404)
    assert_error(demo.post("/api/tools/nope", json={"ref": "SHP-001"}), 404)


def test_tool_with_wrong_arguments_answers_with_status_error(demo):
    response = demo.post("/api/tools/trace_value", json={"ref": "NOPE"})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "error" and body["rows"] == []
    assert body["answer"]["text"]


@pytest.mark.parametrize("body", [[], "ref", 3, None])
def test_tool_body_that_is_not_an_object_is_400(demo, body):
    assert_error(demo.post("/api/tools/readiness", json=body), 400)


# -- extract ----------------------------------------------------------------------------------


def extract_reply(entry):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=json.dumps(entry["model_response"]))],
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=11, output_tokens=7, cache_read_input_tokens=0),
    )


def seal_email_job():
    spec = json.loads((FIXTURES / "emails/expected.json").read_text(encoding="utf-8"))["emails"][0]
    text = (FIXTURES / "emails" / spec["file"]).read_text(encoding="utf-8")
    return spec, text


def fake_model_client(spec):
    return SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: extract_reply(spec)))


def test_extract_returns_extract_json_and_the_proposal_flows_to_apply(demo_path):
    spec, text = seal_email_job()
    client = fake_model_client(spec)

    def run(store, ref, email):
        return extract_change(store, ref, email, client=client)

    with phase7_client(demo_path, extract=run) as c:
        response = c.post("/api/extract", json={"ref": spec["ref"], "text": text})
        assert response.status_code == 200
        body = response.json()
        assert set(body) >= {"ref", "document_type", "proposals", "lines", "unclear", "usage"}
        assert (body["ref"], body["document_type"]) == ("SHP-001", SEAL_TYPE)
        proposed = {p["field"]: p for p in body["proposals"] if p["status"] == "proposed"}
        assert proposed["seal_no"]["new_raw"] == "RS47882505"
        assert body["usage"]["input_tokens"] == 11
        # the proposal fills the same draft -> preview -> apply flow as "Edit fields"
        fields_ = {name: p["new_raw"] for name, p in proposed.items()}
        draft = c.post(
            "/api/shipments/SHP-001/changes/draft",
            json={"document_type": body["document_type"], "fields": fields_},
        ).json()
        preview = c.post("/api/shipments/SHP-001/changes/preview", json=draft).json()
        assert preview["preview"] is True and len(preview["new_findings"]) == 5
        assert c.get("/api/shipments/SHP-001/findings").json() == []
        assert c.post("/api/shipments/SHP-001/changes", json=draft).status_code == 200


def test_extract_passes_the_json_of_the_hook_through(demo_path):
    canned = {"ref": "SHP-001", "document_type": SEAL_TYPE, "proposals": [], "lines": []}
    calls = []

    def fake(store, ref, text):
        calls.append((ref, text))
        return canned

    with phase7_client(demo_path, extract=fake, extract_status=lambda: STATUS_OK) as c:
        response = c.post("/api/extract", json={"ref": "SHP-001", "text": "hello"})
    assert response.json() == canned
    assert calls == [("SHP-001", "hello")]


@pytest.mark.parametrize("reason", ["no_extra", "no_key"])
def test_extract_is_503_with_the_reason_when_status_says_unavailable(demo_path, reason):
    state = {"available": False, "reason": reason, "model": None, "provider": "anthropic"}

    def never(store, ref, text):
        raise AssertionError("must not run")

    with phase7_client(demo_path, extract=never, extract_status=lambda: state) as c:
        response = c.post("/api/extract", json={"ref": "SHP-001", "text": "hello"})
    assert response.status_code == 503
    assert response.json() == {"error": "ask_unavailable", "detail": reason}


def test_extract_is_503_with_no_key(demo_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    expected = extract.status()["reason"]
    assert expected in ("no_extra", "no_key")
    with phase7_client(demo_path) as c:
        response = c.post("/api/extract", json={"ref": "SHP-001", "text": "hello"})
    assert response.status_code == 503
    assert response.json() == {"error": "ask_unavailable", "detail": expected}


def test_extract_is_503_without_the_extra(demo_path, monkeypatch):
    block_module(monkeypatch, "extract")
    with phase7_client(demo_path) as c:
        response = c.post("/api/extract", json={"ref": "SHP-001", "text": "hello"})
    assert response.status_code == 503
    assert response.json() == {"error": "ask_unavailable", "detail": "no_extra"}


def test_extract_unavailable_raised_by_the_module_is_503_with_its_reason(demo_path):
    def raising(store, ref, text):
        raise ExtractUnavailable("no_key")

    with phase7_client(demo_path, extract=raising) as c:
        response = c.post("/api/extract", json={"ref": "SHP-001", "text": "hello"})
    assert response.status_code == 503
    assert response.json() == {"error": "ask_unavailable", "detail": "no_key"}


def test_extract_value_error_is_400_and_a_model_failure_is_502(demo_path):
    def raising(store, ref, text):
        if text == "empty":
            raise ValueError("The email text is empty.")
        raise ExtractError("The model call failed (RateLimitError 429).")

    with phase7_client(demo_path, extract=raising) as c:
        bad = c.post("/api/extract", json={"ref": "SHP-001", "text": "empty"})
        failed = c.post("/api/extract", json={"ref": "SHP-001", "text": "x"})
    assert_error(bad, 400)
    assert bad.json()["detail"] == "The email text is empty."
    assert_error(failed, 502)
    assert failed.json()["detail"] == "The model call failed (RateLimitError 429)."


def test_extract_other_failures_are_500_with_the_generic_message(demo_path):
    def raising(store, ref, text):
        raise RuntimeError("boom")

    with TestClient(create_app(demo_path, extract=raising), raise_server_exceptions=False) as c:
        response = c.post("/api/extract", json={"ref": "SHP-001", "text": "x"})
    assert_error(response, 500)
    assert response.json()["detail"] == "Shipset could not complete the request."


def test_extract_with_an_unknown_shipment_is_404_and_a_bad_body_is_400(demo_path):
    with phase7_client(
        demo_path, extract=lambda s, r, t: {}, extract_status=lambda: STATUS_OK
    ) as c:
        assert_error(c.post("/api/extract", json={"ref": "NOPE", "text": "x"}), 404)
        assert_error(c.post("/api/extract", json={"ref": "SHP-001"}), 400)
        assert_error(c.post("/api/extract", json={"text": "x"}), 400)
        assert_error(c.post("/api/extract", json={"ref": "SHP-001", "text": 3}), 400)


# -- the key never leaves --------------------------------------------------------------------


def test_the_key_appears_in_no_response_and_no_log_line(demo_path, factory, monkeypatch, caplog):
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    caplog.set_level(logging.DEBUG)
    spec, text = seal_email_job()
    client = fake_model_client(spec)
    leaky_status = {**STATUS_OK, "api_key": SECRET}
    hooks = {
        "ask_factory": factory,
        "ask_status": lambda: leaky_status,
        "extract": lambda store, ref, email: extract_change(store, ref, email, client=client),
        "extract_status": lambda: leaky_status,
    }
    drafting = {"document_type": SEAL_TYPE, "fields": {"seal_no": "RS47882505"}}
    with phase7_client(demo_path, **hooks) as c:
        scenario = seal_scenario(c)
        calls = [
            ("GET", "/api/readiness", None, 200),
            ("GET", "/api/shipments/SHP-001/readiness", None, 200),
            ("GET", "/api/shipments/SHP-001/reissue", None, 200),
            ("POST", "/api/shipments/SHP-001/changes/preview", scenario, 200),
            ("POST", "/api/shipments/SHP-001/changes/draft", drafting, 200),
            ("GET", "/api/ask/status", None, 200),
            ("GET", "/api/ask/suggestions?ref=SHP-001", None, 200),
            ("POST", "/api/ask", {"question": "hello", "ref": "SHP-001"}, 200),
            ("POST", "/api/ask/stream", {"question": "hello", "ref": "SHP-001"}, 200),
            ("POST", "/api/ask", {"question": ""}, 400),
            ("POST", "/api/tools/readiness", {"ref": "all"}, 200),
            ("POST", "/api/tools/nope", {}, 404),
            ("POST", "/api/extract", {"ref": "SHP-001", "text": text}, 200),
            ("POST", "/api/extract", {"ref": "SHP-001", "text": ""}, 400),
            ("GET", "/api/queries", None, 200),
        ]
        responses = [c.request(method, path, json=body) for method, path, body, _ in calls]
    assert [r.status_code for r in responses] == [status for *_, status in calls]
    seen = "\n".join(r.text + str(dict(r.headers)) for r in responses)
    assert SECRET not in seen and "sk-ant" not in seen
    assert SECRET not in caplog.text and "sk-ant" not in caplog.text


def test_the_unavailable_responses_do_not_carry_the_key(demo_path, monkeypatch, caplog):
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    caplog.set_level(logging.DEBUG)
    block_module(monkeypatch, "ask")
    block_module(monkeypatch, "extract")
    with phase7_client(demo_path) as c:
        responses = [
            c.get("/api/ask/status"),
            c.post("/api/ask", json={"question": "hi"}),
            c.post("/api/extract", json={"ref": "SHP-001", "text": "hi"}),
        ]
    assert [r.status_code for r in responses] == [200, 503, 503]
    assert SECRET not in "".join(r.text for r in responses)
    assert SECRET not in caplog.text


# -- phase 8: evidence extraction with page triage, and weight review (WP 8B) -------------------

_SHA = "1" * 64
_JNCH_BILL = "JNCH2025/77"
_CCLU, _IMTU = "CCLU7072370", "IMTU3024492"


def blank_pdf(pages):
    """A blank PDF whose page ``n`` is ``100 + n`` points wide, so a fake client can tell them."""
    import io

    from pypdf import PdfWriter

    writer = PdfWriter()
    for number in range(1, pages + 1):
        writer.add_blank_page(width=100 + number, height=200)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def attached_widths(request):
    import io
    from base64 import b64decode

    from pypdf import PdfReader

    data = b64decode(request["messages"][0]["content"][0]["source"]["data"])
    return [round(float(p.mediabox.width)) - 100 for p in PdfReader(io.BytesIO(data)).pages]


class FakeEvidenceModel:
    """Triage (Haiku) and extraction (Sonnet) answers; extraction rows sit on subset pages."""

    def __init__(self, relevant, rows, answer):
        self.relevant, self.rows, self.answer = relevant, rows, answer
        self.triage_calls, self.extract_calls = [], []
        self.messages = SimpleNamespace(create=self.create)

    def reply(self, payload, usage=(100, 10)):
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(payload))],
            usage=SimpleNamespace(input_tokens=usage[0], output_tokens=usage[1]))

    def create(self, **request):
        if request["model"].startswith("claude-haiku"):
            self.triage_calls.append(request)
            pages = [{"page": index, "document_type": "customs_examination_report",
                      "container_count": 2 if original in self.relevant else 0,
                      "seals_visible": original in self.relevant,
                      "container_weights_visible": False}
                     for index, original in enumerate(attached_widths(request), start=1)]
            return self.reply({"pages": pages})
        self.extract_calls.append(request)
        return self.reply({**self.answer, "observations": self.rows}, usage=(900, 90))


@pytest.fixture
def evidence_client(tmp_path, monkeypatch):
    """A test client whose extraction runs through the fake model set with ``model``."""
    holder = SimpleNamespace(model=None)
    monkeypatch.setattr(extract, "_build_client", lambda: holder.model)
    monkeypatch.setattr(extract, "status", lambda: {
        "available": True, "reason": None, "model": "claude-sonnet-5-5", "provider": "anthropic"})
    with TestClient(create_app(tmp_path / "store")) as client:
        client.holder = holder
        yield client


def post_pdf(client, data, url="/api/evidence/extract"):
    return client.post(url, content=data, headers={"content-type": "application/pdf"})


def seal_answer(page_rows):
    return {"document_type": "customs_examination_report", "bill_of_lading": None,
            "references": [{"kind": "bill_of_lading", "value": _JNCH_BILL}],
            "observations": page_rows}


def seal_row(container, seal, page):
    return {"container_no": container, "seal_no": seal, "seal_party": "customs",
            "seal_label": "Customs seal", "page": page, "evidence": f"{container} / {seal}"}


def weight_row(container, amount, page):
    return {"container_id": container, "raw_amount": amount, "unit": "Kgs", "page": page,
            "evidence": f"{container} | {amount}", "scope": "container"}


def weight_answer():
    return {"document_type": "customs_examination_report", "detected_basis": "verified_vgm",
            "basis_evidence": "Weighment", "references": [{"kind": "bill_of_lading",
                                                           "value": _JNCH_BILL}]}


def test_a_long_pdf_is_triaged_and_seal_pages_map_back_to_the_original(evidence_client):
    rows = [seal_row(_CCLU, "21314", 1), seal_row(_IMTU, "21315", 2)]
    model = FakeEvidenceModel({49, 50}, rows, seal_answer(rows))
    evidence_client.holder.model = model
    data = blank_pdf(90)

    response = post_pdf(evidence_client, data)

    assert response.status_code == 200, response.text
    body = response.json()
    assert [(o["container_no"], o["page"]) for o in body["observations"]] == [
        (_CCLU, 49), (_IMTU, 50)]
    assert body["source_sha256"] == hashlib.sha256(data).hexdigest()
    assert body["triage"] == {
        "pages_total": 90, "pages_sent": 2, "pages_kept": [49, 50],
        "model": "claude-haiku-5-5", "input_tokens": 2300, "output_tokens": 230}
    assert len(model.triage_calls) == 23 and len(model.extract_calls) == 1
    assert attached_widths(model.extract_calls[0]) == [49, 50]


def test_weight_extraction_uses_the_same_triage_and_maps_pages(evidence_client):
    rows = [weight_row(_CCLU, "29590", 1), weight_row(_IMTU, "24290", 2),
            weight_row("MSKU1234565", "20,000", 3)]
    model = FakeEvidenceModel({49, 50}, rows, weight_answer())
    evidence_client.holder.model = model

    response = post_pdf(evidence_client, blank_pdf(10), "/api/evidence/extract?basis=verified_vgm")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["observations"] == [] and body["rejected"] == []
    assert body["triage"]["pages_total"] == 10 and body["triage"]["pages_sent"] == 0
    assert "none lists a container" in body["message"] and model.extract_calls == []

    model.relevant = {5, 6}
    body = post_pdf(evidence_client, blank_pdf(10),
                    "/api/evidence/extract?basis=verified_vgm").json()
    assert [(o["container_id"], o["page"], o["kg"]) for o in body["observations"]] == [
        (_CCLU, 5, 29590), (_IMTU, 6, 24290)]
    rejected, = body["rejected"]
    assert rejected["container_id"] == "MSKU1234565" and rejected["page"] is None
    assert "not one of the pages that were read" in rejected["reason"]
    assert body["triage"]["pages_kept"] == [5, 6] and body["detected_basis"] == "verified_vgm"
    assert attached_widths(model.extract_calls[0]) == [5, 6]


def test_a_short_pdf_and_an_image_go_to_the_extractor_whole(evidence_client):
    rows = [seal_row(_CCLU, "21314", 1)]
    model = FakeEvidenceModel(set(), rows, seal_answer(rows))
    evidence_client.holder.model = model

    short = post_pdf(evidence_client, blank_pdf(8))
    image = evidence_client.post("/api/evidence/extract", content=b"\x89PNG\r\n\x1a\nimage",
                                 headers={"content-type": "image/png"})

    assert short.status_code == image.status_code == 200
    assert short.json()["triage"] is None and image.json()["triage"] is None
    assert model.triage_calls == [] and len(model.extract_calls) == 2
    assert attached_widths(model.extract_calls[0]) == list(range(1, 9))


def test_extract_checks_the_basis_and_the_pdf_before_any_model_call(evidence_client):
    model = FakeEvidenceModel(set(), [], seal_answer([]))
    evidence_client.holder.model = model

    bad_basis = post_pdf(evidence_client, blank_pdf(12), "/api/evidence/extract?basis=net")
    broken = post_pdf(evidence_client, b"%PDF-1.7 broken " + b"x" * 40)
    wrong_type = evidence_client.post("/api/evidence/extract", content=b"text",
                                      headers={"content-type": "text/plain"})

    assert bad_basis.status_code == 400 and "weight basis" in bad_basis.json()["detail"]
    assert broken.status_code == 400 and "could not be read" in broken.json()["detail"]
    assert wrong_type.status_code == 415
    assert model.triage_calls == [] and model.extract_calls == []


def test_a_large_packet_is_accepted_only_through_triage(evidence_client, monkeypatch):
    rows = [seal_row(_CCLU, "21314", 1)]
    model = FakeEvidenceModel({40}, rows, seal_answer(rows))
    evidence_client.holder.model = model
    short, packet = blank_pdf(8), blank_pdf(60)
    monkeypatch.setattr(document_extract, "MAX_UPLOAD_BYTES", len(short) - 1)
    monkeypatch.setattr(document_extract, "MAX_PACKET_BYTES", len(packet) + 1)

    too_big = post_pdf(evidence_client, short)
    assert too_big.status_code == 413
    assert model.triage_calls == [] and model.extract_calls == []

    triaged = post_pdf(evidence_client, packet)
    over_packet = post_pdf(evidence_client, blank_pdf(90))

    assert triaged.status_code == 200, triaged.text
    assert triaged.json()["triage"]["pages_kept"] == [40]
    assert [o["page"] for o in triaged.json()["observations"]] == [40]
    assert over_packet.status_code == 413


def test_relevant_pages_over_the_direct_limit_are_refused_with_a_hint(evidence_client,
                                                                      monkeypatch):
    model = FakeEvidenceModel(set(range(1, 13)), [], seal_answer([]))
    evidence_client.holder.model = model
    packet = blank_pdf(12)
    monkeypatch.setattr(document_extract, "MAX_UPLOAD_BYTES", len(blank_pdf(2)))

    response = post_pdf(evidence_client, packet)

    assert response.status_code == 413 and "separate, smaller files" in response.json()["detail"]
    assert model.triage_calls and model.extract_calls == []


def test_a_failed_triage_call_is_a_502_and_a_missing_key_is_a_503(evidence_client, monkeypatch):
    def failing(**request):
        raise TimeoutError("slow")

    evidence_client.holder.model = SimpleNamespace(messages=SimpleNamespace(create=failing))
    failed = post_pdf(evidence_client, blank_pdf(12))
    assert failed.status_code == 502 and "page triage failed" in failed.json()["detail"]

    monkeypatch.setattr(extract, "status", lambda: {
        "available": False, "reason": "no_key", "model": None, "provider": "anthropic"})
    assert post_pdf(evidence_client, blank_pdf(12)).status_code == 503


def weights_payload(rows, **extra):
    return {"name": "weights.pdf", "source_sha256": _SHA, "observations": [
        {"container_id": container, "basis": basis, "raw_amount": amount, "unit": unit,
         "page": 1, "evidence": f"{container} {amount} {unit}"}
        for container, basis, amount, unit in rows], **extra}


def test_weight_review_joins_a_shipment_case_by_key_reference_or_stays_a_vessel_case(tmp_path):
    seals = {"document_type": "bill_of_lading", "name": "bl.pdf", "source_sha256": "2" * 64,
             "bill_of_lading": _JNCH_BILL, "observations": [
                 {"container_no": _CCLU, "seal_no": "21314", "page": 1,
                  "evidence": f"{_CCLU} / 21314"}]}
    cargo = [(_CCLU, "gross_cargo_weight", "25,800.00", "KGS")]
    with TestClient(create_app(tmp_path / "store")) as client:
        case = client.post("/api/evidence/cases", json=seals).json()["case"]["key"]
        by_key = client.post("/api/evidence/weights", json=weights_payload(
            cargo, case_key=case, document_type="bill_of_lading"))
        by_reference = client.post("/api/evidence/weights", json=weights_payload(
            [(_CCLU, "verified_vgm", "29,590", "Kgs")], source_sha256="3" * 64,
            document_type="customs_examination_report",
            references=[{"kind": "bill_of_lading", "value": "JNCH 2025/77"}]))
        vessel = client.post("/api/evidence/weights", json=weights_payload(
            cargo, source_sha256="4" * 64, vessel="Ever Given", case_id="V1"))
        no_target = client.post("/api/evidence/weights", json=weights_payload(
            cargo, source_sha256="5" * 64))
        unknown = client.post("/api/evidence/weights", json=weights_payload(
            cargo, source_sha256="6" * 64, case_key="upload:NOPE"))

    assert by_key.status_code == by_reference.status_code == 200, by_reference.text
    assert by_key.json()["linked_by"] == "reviewer"
    assert by_key.json()["case"]["key"] == f"upload:{_JNCH_BILL}" == case
    shipment = by_reference.json()
    assert shipment["linked_by"] == "reference" and shipment["case"]["key"] == case
    assert [c["status"] for c in shipment["containers"]] == ["incomplete"]
    assert {w["basis"] for w in shipment["weights"]} == {"gross_cargo_weight", "verified_vgm"}
    assert shipment["weight_findings"] == []
    assert vessel.status_code == 200 and "linked_by" not in vessel.json()
    assert vessel.json()["case"]["key"] == "upload-weight:V1"
    assert no_target.status_code == 400 and "vessel" in no_target.json()["detail"]
    assert unknown.status_code == 400 and "does not exist" in unknown.json()["detail"]
