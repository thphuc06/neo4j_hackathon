"""SPEC 10.5 fixture, scoring, write-safety and CLI tests with scripted Messages."""

from __future__ import annotations

import hashlib
import importlib.abc
import json
import sys
from collections import Counter

import pytest

from shipset import ask, ask_eval, cli
from shipset.ingest import ingest_fixtures
from shipset.store import GraphStore


@pytest.fixture(scope="module")
def demo_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("ask-eval")
    with GraphStore(str(cli.store_path(root))) as store:
        store.apply_schema()
        ingest_fixtures(store, ask_eval.CASE_FILE.parent)
        cli.persist_all_findings(store)
    return root


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _case(id):
    return next(item for item in ask_eval.load_items() if item["id"] == id)


def test_fixture_mix_and_tool_scripts():
    cases = ask_eval.load_items()
    assert len({item["id"] for item in cases}) == len(cases)
    assert Counter(item["kind"] for item in cases) == {
        "template": 12, "fallback": 6, "multi_step": 6, "out_of_scope": 4, "no_rows": 2,
    }
    assert {item["state"] for item in cases} == {"pristine", "changed"}
    for item in cases:
        assert set(item) <= {"id", "question", "ref", "state", "kind", "expect", "fake_cypher"}
        if item["kind"] == "multi_step":
            expect = item["expect"]
            assert len(expect["tools_all"]) >= 2
            assert expect["arguments"].keys() == set(expect["tools_all"])
            assert all(expect["arguments"].values())
        if item["kind"] in ("fallback", "multi_step"):
            assert ask.validate_cypher(item["fake_cypher"]) == item["fake_cypher"]


def test_cli_fake_both_modes_meet_every_target_without_extra_or_key(
    demo_root, monkeypatch, capsys,
):
    class RejectExtra(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            if fullname.split(".")[0] in {"anthropic", "neo4j", "neo4j_graphrag"}:
                pytest.fail(f"Offline evaluation tried to import {fullname}")

    monkeypatch.setattr(cli, "REPO_ROOT", demo_root)
    monkeypatch.delenv(ask.KEY_ENV, raising=False)
    for name in tuple(sys.modules):
        if name.split(".")[0] in {"anthropic", "neo4j", "neo4j_graphrag"}:
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "meta_path", [RejectExtra(), *sys.meta_path])
    snapshot = cli.store_path(demo_root) / "graph.json"
    original = _digest(snapshot)
    committed = _digest(ask_eval.COMMITTED_SNAPSHOT)

    assert cli.main(["evaluate", "--ask", "--json"]) == 0
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert not captured.err
    assert report["snapshots_unchanged"]
    assert (_digest(snapshot), _digest(ask_eval.COMMITTED_SNAPSHOT)) == (original, committed)
    assert set(report["modes"]) == {"agent", "router"}
    assert report["passed"]
    assert report["cost_usd"] == pytest.approx(0.048922)
    for mode in report["modes"].values():
        assert mode["passed"] and all(target["met"] for target in mode["targets"])
        assert mode["summary"]["writes"] == 0
        assert mode["summary"]["execution_accuracy"]["total"] == 24
        for item in mode["items"]:
            assert not item["writes"] and item["within_budget"]
            assert item["model_calls"] and item["tokens"] and item["first_event_ms"] is not None
            assert item["first_progress_ms"] is not None
    assert report["modes"]["agent"]["by_kind"]["multi_step"]["median_model_calls"] == 2
    assert report["modes"]["agent"]["by_kind"]["multi_step"]["parallel_turns"]["rate"] == 1
    assert report["modes"]["router"]["by_kind"]["multi_step"]["median_model_calls"] == 3
    table = ask_eval.render_text(report)
    assert "agent" in table and "router" in table and "Cited sentences" in table
    assert "Items with a gap" not in table


def test_wrong_fake_flags_route_execution_citation_and_number(demo_root, monkeypatch, capsys):
    case = _case("T06")
    monkeypatch.setattr(cli, "REPO_ROOT", demo_root)
    monkeypatch.setattr(ask_eval, "load_items", lambda: [case])
    monkeypatch.setattr(ask_eval._FakeClient, "_calls", lambda self: [
        ("open_findings", {"ref": "SHP-005", "check": "any"})
    ])
    original = ask_eval._FakeClient.create

    def wrong_answer(self, **kwargs):
        response = original(self, **kwargs)
        if response.stop_reason == "end_turn":
            response.content[0].text = "There are 7654 errors."
            response.content[0].citations[0].source = "SHP-005/draft_bl/container_no@1"
            response.content.append(ask_eval._text(" Please check the record."))
        return response

    monkeypatch.setattr(ask_eval._FakeClient, "create", wrong_answer)
    assert cli.main(["evaluate", "--ask", "--mode", "agent", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    item = report["modes"]["agent"]["items"][0]
    assert item["status"] == "answered"
    assert not item["route_accuracy"] and not item["execution_accuracy"]
    assert item["missing_keys"] == ["SHP-003"]
    assert item["citation_coverage"]["sentences"] == 2
    assert item["citation_coverage"]["cited_sentences"] == 1
    assert item["answer_grounding"]["missing_numbers"] == ["7654"]
    for reason in ("wrong template tool", "uncited sentence", "answer grounding"):
        assert reason in ask_eval.render_text(report)


def test_detects_new_and_modified_files_on_each_copy(demo_root):
    source = cli.store_path(demo_root)
    original = _digest(source / "graph.json")
    factory = ask_eval.fake_factory(ask.AskEngine)
    seen = []

    def writer(store, path, *, mode, item):
        seen.append(path)
        engine = factory(store, path, mode=mode, item=item)
        actual_ask = engine.ask

        def after_ask(*args, **kwargs):
            answer = actual_ask(*args, **kwargs)
            (path / "new.txt").write_text("test copy only", encoding="utf-8")
            schema = path / ".relate" / "schema" / "schema.cypher"
            with schema.open("a", encoding="utf-8") as record:
                record.write("\n// Test-only write.\n")
            return answer

        engine.ask = after_ask
        return engine

    report = ask_eval.run(source, mode="agent", engine_factory=writer,
                          items=[_case("T06"), _case("T11")])
    assert not report["passed"] and report["snapshots_unchanged"]
    assert len(set(seen)) == 2 and all(not path.exists() for path in seen)
    for item in report["modes"]["agent"]["items"]:
        assert item["writes"] == [".relate/schema/schema.cypher", "new.txt"]
    assert _digest(source / "graph.json") == original


def test_evaluation_can_copy_a_store_with_an_open_writer(demo_root):
    source = cli.store_path(demo_root)
    with GraphStore(str(source)):
        report = ask_eval.run(source, mode="agent", engine_factory=ask_eval.fake_factory(
            ask.AskEngine), items=[_case("T09"), _case("T11")])
    assert report["passed"] and report["snapshots_unchanged"]
    assert not report["modes"]["agent"]["summary"]["writes"]


@pytest.mark.parametrize("extra", [False, True])
def test_live_cli_missing_extra_or_key_is_one_line(demo_root, monkeypatch, capsys, extra):
    monkeypatch.setattr(cli, "REPO_ROOT", demo_root)
    monkeypatch.setattr(ask, "_missing_extra", lambda: not extra)
    monkeypatch.delenv(ask.KEY_ENV, raising=False)
    assert cli.main(["evaluate", "--ask", "--live", "--mode", "both"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert ("ANTHROPIC_API_KEY" if extra else "requirements-ask.txt") in captured.err


def test_live_cli_cost_lines_leave_json_parseable(demo_root, monkeypatch, capsys):
    case = _case("T06")
    monkeypatch.setattr(cli, "REPO_ROOT", demo_root)
    monkeypatch.setattr(ask_eval, "load_items", lambda: [case])
    monkeypatch.setattr(ask_eval, "live_setup", lambda: (
        {"model": ask_eval.DEFAULT_MODEL}, ask_eval.fake_factory(ask.AskEngine), None,
    ))
    assert cli.main(["evaluate", "--ask", "--live", "--mode", "router", "--json"]) == 0
    captured = capsys.readouterr()
    assert [line.split()[0] for line in captured.err.splitlines()] == ["Live", "Estimated"]
    report = json.loads(captured.out)
    assert set(report["modes"]) == {"router"}
    assert report["cost_usd"] == pytest.approx(0.000802)


def test_sentence_spans_and_evidence_membership():
    key = "SHP-001"
    segments = [
        {"text": "1. The value is 1,234.50. ", "cites": [key]},
        {"text": "It is stale", "cites": []},
        {"text": " because the source changed. ", "cites": [key]},
        {"text": "A third sentence.", "cites": ["bogus"]},
        {"text": "\n- An uncited bullet", "cites": []},
    ]
    assert ask_eval._citations(segments, {key}) == {
        "sentences": 4, "cited_sentences": 3, "citations": 3,
        "valid_citations": 2, "unexpected_cites": ["bogus"],
    }


def test_grounding_checks_all_identifier_types_and_number_values():
    rows = [{"ref": "SHP-001", "seal": "RS47882505", "container": "ZLMU 560262-4",
             "vessel": "JADE HERON", "gross": "1,234.50 KG", "lines": 2}]
    known_vessels = {"JADE HERON", "SAFFRON TIDE"}
    valid = ask_eval._grounding(
        "SHP-001 on Jade Heron uses ZLMU5602624 and RS47882505. It lists two lines and 1234.5 kg.",
        rows, known_vessels, (),
    )
    assert valid["passed"]
    result = ask_eval._grounding(
        "SHP-999 on Saffron Tide uses ZLMU5602621 and RS12345678. "
        "It lists three lines and -1234.5 kg.",
        rows, known_vessels, (),
    )
    assert not result["passed"]
    assert set(result["missing_identifiers"]) == {
        "SHP-999", "SAFFRON TIDE", "ZLMU5602621", "RS12345678",
    }
    assert set(result["missing_numbers"]) == {"3", "-1234.5"}


def test_cost_rates_and_unknown_models():
    usage = dict.fromkeys(ask_eval.TOKEN_FIELDS, 1_000_000)
    assert ask_eval._cost(usage, "claude-sonnet-5-5") == pytest.approx(12.10)
    assert ask_eval._cost(usage, "claude-haiku-5-5") == pytest.approx(0.61)
    assert ask_eval._cost(usage, "unknown") is None
