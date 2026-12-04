"""Tests for the optional ask safety and answer flow without network access."""

from types import SimpleNamespace

import pytest

from shipset.ask import AskError, answer_rows, validate_cypher


def test_validate_allows_read_and_rejects_external_or_write():
    assert validate_cypher("MATCH (s:Shipment) RETURN s.key LIMIT 10")
    for query in (
        "CREATE (:X)",
        "CALL db.labels()",
        "LOAD CSV FROM 'https://x' AS x RETURN x",
        "MATCH (n) DELETE n",
        "MATCH (n) RETURN n; CALL x()",
        "MATCH (n) // hi\nRETURN n",
    ):
        with pytest.raises(AskError):
            validate_cypher(query)


def test_answer_rows_skips_model_when_empty():
    class Model:
        def invoke(self, *args, **kwargs):
            raise AssertionError("must not call model")

    assert answer_rows(Model(), "question", []) == "No rows returned; no answer available."


def test_answer_rows_supplies_only_question_and_rows():
    class Model:
        def invoke(self, prompt, **kwargs):
            assert "SHP-001" in prompt
            return SimpleNamespace(content="One shipment.")

    assert answer_rows(Model(), "question", [{"ref": "SHP-001"}]) == "One shipment."


def test_claude_skips_thinking_blocks(monkeypatch):
    import sys
    import types

    from shipset.ask import ClaudeModel

    fake_llm = types.ModuleType("neo4j_graphrag.llm")
    fake_llm.LLMResponse = lambda content: SimpleNamespace(content=content)
    monkeypatch.setitem(sys.modules, "neo4j_graphrag", types.ModuleType("neo4j_graphrag"))
    monkeypatch.setitem(sys.modules, "neo4j_graphrag.llm", fake_llm)

    class Messages:
        def create(self, **kwargs):
            assert kwargs["model"] == "claude-haiku-5-5"
            assert kwargs["thinking"] == {"type": "adaptive"}
            assert kwargs["output_config"] == {"effort": "low"}
            return SimpleNamespace(
                content=[
                    SimpleNamespace(type="thinking"),
                    SimpleNamespace(type="text", text="answer"),
                ],
                stop_reason="end_turn",
            )

    assert ClaudeModel(SimpleNamespace(messages=Messages())).invoke("test").content == "answer"


def test_missing_key_is_one_line(monkeypatch, capsys):
    from shipset.cli import main

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main(["ask", "question"]) == 2
    assert len(capsys.readouterr().err.splitlines()) == 1


@pytest.mark.parametrize("ref", ["SHP-001", "SHP-006"])
def test_document_type_rows_render_exactly_without_model(ref):
    class Model:
        def invoke(self, *args, **kwargs):
            raise AssertionError("must not call model")

    rows = [
        {"shipment_ref": ref, "document_type": "commercial_invoice"},
        {"shipment_ref": ref, "document_type": "packing_list"},
    ]
    assert answer_rows(Model(), "Which document types?", rows) == (
        f"- {ref}: commercial_invoice\n- {ref}: packing_list"
    )


def test_finding_messages_are_verbatim_without_inferred_counts():
    message = "lines that differ from the Loading Tally: 2"

    class Model:
        def invoke(self, *args, **kwargs):
            raise AssertionError("must not call model")

    assert answer_rows(Model(), "Show findings", [{"message": message}]) == "- " + message
    result = answer_rows(
        Model(),
        "Show findings",
        [
            {
                "check": "C3",
                "message": message,
                "key": "internal",
                "finding_key": "internal",
                "value_key": "internal",
            }
        ],
    )
    assert result == "- check: C3: " + message


def test_document_types_keep_multiple_shipment_scopes():
    rows = [
        {"shipment_ref": "SHP-001", "document_type": "commercial_invoice"},
        {"shipment_ref": "SHP-006", "document_type": "packing_list"},
    ]
    assert answer_rows(None, "List documents", rows) == (
        "- SHP-001: commercial_invoice\n- SHP-006: packing_list"
    )


def test_answer_prompt_treats_rows_as_scoped():
    class Model:
        def invoke(self, prompt, **kwargs):
            assert "already applied the filters" in prompt
            assert "Preserve identifiers and numbers exactly" in prompt
            assert '"count": 6' in prompt
            return SimpleNamespace(content="Six shipments.")

    assert answer_rows(Model(), "How many shipments?", [{"count": 6}]) == "Six shipments."


def test_missing_extras_is_one_line(monkeypatch, capsys):
    import sys

    from shipset.cli import main

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-for-test")
    monkeypatch.setitem(sys.modules, "anthropic", None)
    assert main(["ask", "question"]) == 2
    assert len(capsys.readouterr().err.splitlines()) == 1


def test_local_server_stops_on_failure_and_excludes_key(monkeypatch, tmp_path):
    from shipset import ask

    class Process:
        def __init__(self):
            self.terminated = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout):
            assert timeout == 5

    process = Process()

    def popen(args, **kwargs):
        assert "--read-only" in args and "127.0.0.1" in args
        assert "ANTHROPIC_API_KEY" not in kwargs["env"]
        return process

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-for-test")
    monkeypatch.setattr(ask, "relate_executable", lambda: "relate")
    monkeypatch.setattr(ask.subprocess, "Popen", popen)
    monkeypatch.setattr(ask.socket, "create_connection", lambda *args, **kwargs: Connection())
    with pytest.raises(RuntimeError), ask.local_bolt(tmp_path):
        raise RuntimeError("failure after startup")
    assert process.terminated


def test_duplicate_finding_rows_and_distinct_keys():
    message = "Commercial Invoice net weight differs from Packing List"
    c3 = "lines that differ from the Loading Tally: 2"
    rows = [
        {
            "shipment_ref": "SHP-003",
            "status": "open",
            "check": "C2",
            "document_type": "commercial_invoice",
            "message": message,
        },
        {
            "shipment_ref": "SHP-003",
            "status": "open",
            "check": "C2",
            "document_type": "packing_list",
            "message": message,
        },
        {
            "shipment_ref": "SHP-003",
            "status": "open",
            "check": "C3",
            "document_type": "packing_list",
            "message": c3,
        },
    ]
    result = answer_rows(None, "List findings", rows)
    assert result.count(message) == 2 and result.count(c3) == 1
    assert "commercial_invoice" in result and "packing_list" in result
    keyed = [dict(rows[0], finding_key="one"), dict(rows[1], finding_key="two")]
    assert answer_rows(None, "List findings", keyed).count(message) == 2
    grouped = answer_rows(None, "List findings", [keyed[0], dict(keyed[1], finding_key="one")])
    assert grouped.count(message) == 1
    assert "commercial_invoice" in grouped and "packing_list" in grouped
    assert "one" not in grouped
    assert answer_rows(None, "List findings", [rows[0], rows[0]]).count(message) == 1
    assert answer_rows(None, "List findings", [keyed[0], keyed[0]]).count(message) == 1
    changed_message = dict(keyed[0], message=c3)
    separate = answer_rows(None, "List findings", [keyed[0], changed_message])
    assert separate.count(message) == 1 and separate.count(c3) == 1
    final = answer_rows(None, "List findings", [keyed[0], dict(rows[2], finding_key="three")])
    assert final.count(message) == 1 and final.count(c3) == 1
