"""Scripted Ask v3 Messages turns, with no calls to a live model."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from shipset import ask, ask_agent, ask_tools
from tests import test_ask as router_tests
from tests.test_ask import (
    BAD_STATEMENTS,
    BL_SEAL,
    LINE_COUNT,
    LINE_ROW,
    PASTED,
    REFS,
    FakeClient,
    cited_reply,
    make_driver,
    needs_extra,
    notice,
    real,
    text_reply,
    tool_reply,
    usage,
    with_reader,
)

changed = router_tests.changed
pristine = router_tests.pristine

SEAL = "RS19252914"
EXPLAIN_BAD = "MATCH (d:Dokumint) RETURN d.key AS document_key"
LINE_KEY = LINE_ROW["document_key"]
READY = ("readiness", {"ref": "SHP-003"})
REISSUE = ("reissue_list", {"ref": "SHP-003"})


def tool_turn(*calls, plan=None, thinking=None):
    content = [thinking] if thinking else []
    if plan:
        content.extend(text_reply(plan).content)
    for number, (name, args) in enumerate(calls, start=1):
        block = tool_reply(name, **args).content[0]
        block.id = f"toolu_{number}"
        content.append(block)
    return SimpleNamespace(content=content, stop_reason="tool_use", usage=usage())


def cypher_turn(query=LINE_COUNT):
    return tool_turn(("run_cypher", {"cypher": query, "purpose": "Count the packing list lines."}))


def ready_answer():
    return cited_reply(("SHP-003 is blocked.", ["SHP-003"]))


def line_answer():
    return cited_reply(("The packing list has four lines.", [LINE_KEY]))


def engine_for(store, client, **kwargs):
    return ask.AskEngine(store, store.path, client=client, **kwargs)


def tool_results(client, call_index):
    return client.calls[call_index]["messages"][-1]["content"]


def test_agent_definitions_are_strict_and_use_graph_enums(pristine):
    definitions = ask_agent.agent_tools(pristine)
    assert definitions[:-3] == ask_tools.tool_definitions(pristine)
    assert [tool["name"] for tool in definitions[-3:]] == [
        "run_cypher", "search_text", "cannot_answer",
    ]
    for tool in definitions:
        schema = tool["input_schema"]
        assert tool["strict"] is True
        assert schema["additionalProperties"] is False
        assert schema["required"] == list(schema["properties"])
        assert tool["description"]
    assert definitions[-2]["input_schema"]["properties"]["ref"]["enum"] == [*REFS, "any"]
    for rule in ("read-only", "<var>_key", "count", "collect", "sum"):
        assert rule in definitions[-3]["description"]


def test_agent_one_tool_two_calls_and_static_prefix(pristine, monkeypatch):
    monkeypatch.delenv(ask.MODEL_ENV, raising=False)
    client = FakeClient(tool_turn(READY), ready_answer(), tool_turn(READY), ready_answer())
    engine = engine_for(pristine, client)
    first = engine.ask("Is it ready?", "SHP-003")
    assert len(client.calls) == 2
    assert first["mode"] == first["route"] == "agent"
    assert first["model"] == "claude-sonnet-5-5"
    assert first["status"] == "answered" and first["tool"] == "readiness"
    assert first["arguments"] == READY[1] and first["params"] == READY[1]
    assert first["node_keys"] == first["steps"][0]["node_keys"]
    assert "SHP-003" in first["node_keys"]
    assert first["answer"]["segments"] == [{"text": "SHP-003 is blocked.", "cites": ["SHP-003"]}]
    assert first["usage"] == {
        "input_tokens": 300, "output_tokens": 50, "cache_read_input_tokens": 0,
    }
    assert list(first) == [*ask.ASK_KEYS, "mode", "steps"]
    assert engine._reader is None
    assert client.calls[0]["messages"] == [
        {"role": "user", "content": "The clerk has shipment SHP-003 open on the page.\n"
                                     "Question: Is it ready?"},
    ]
    engine.ask("Is SHP-003 ready?")
    assert client.calls[2]["messages"][0]["content"].startswith(ask.PAGE_NONE)
    system = client.calls[0]["system"]
    assert system[0]["cache_control"] == {"type": "ephemeral"}
    assert len(system[0]["text"].split()) >= 512
    for part in (ask.GLOSSARY, ask.schema_from_store(pristine), *ask.example_texts()):
        assert part in system[0]["text"]
    for call in client.calls:
        assert call["tools"] is client.calls[0]["tools"] and call["system"] is system
        assert call["tool_choice"] == {"type": "auto"}
        assert call["output_config"] == {"effort": "low"}
        assert call["max_tokens"] == 4096


def test_parallel_then_dependent_calls_preserve_transcript_and_citations(pristine):
    thinking = SimpleNamespace(type="thinking", thinking="Private reasoning", signature="signed")
    first = tool_turn(READY, ("readiness", {"ref": "SHP-001"}),
                      plan="I’ll look up readiness for both shipments.", thinking=thinking)

    def follow_up(call):
        message = call["messages"][-1]
        assert message["role"] == "user"
        assert [r["tool_use_id"] for r in message["content"]] == ["toolu_1", "toolu_2"]
        assert [r["content"][0]["source"] for r in message["content"]] == ["SHP-003", "SHP-001"]
        return tool_turn(REISSUE, plan="I’ll look up what the blocked shipment must re-issue.")

    client = FakeClient(first, follow_up, ready_answer())
    out = engine_for(pristine, client).ask("Which is blocked, and what needs re-issue?")
    assert len(client.calls) == 3
    echoed = client.calls[1]["messages"][1]
    assert echoed == {"role": "assistant", "content": first.content}
    assert echoed["content"] is first.content and echoed["content"][0] is thinking
    assert client.calls[2]["messages"][:3] == client.calls[1]["messages"]
    for index in (1, 2):
        for reply in tool_results(client, index):
            assert all(
                block["type"] == "search_result"
                and block["source"] in out["node_keys"]
                and block["citations"] == {"enabled": True}
                for block in reply["content"]
            )
    assert [(step["n"], step["turn"], step["kind"]) for step in out["steps"]] == [
        (1, 1, "plan"), (2, 1, "tool"), (3, 1, "tool"), (4, 2, "plan"), (5, 2, "tool"),
    ]
    assert out["tool"] is out["cypher"] is out["params"] is None
    assert out["rows"] == [row for step in out["steps"] for row in step["rows"]]
    assert "Private reasoning" not in str(out)


def test_agent_events_exact_order_and_payload(pristine):
    events = []
    question = "Is it ready?"
    plan = "I’ll check readiness."

    def first_call(_):
        assert [event["type"] for event in events] == ["start"]
        return tool_turn(READY, plan=plan)

    def second_call(_):
        assert [event["type"] for event in events] == ["start", "plan", "step_start", "step_end"]
        return ready_answer()

    engine = engine_for(pristine, FakeClient(first_call, second_call))
    out = engine.ask(question, "SHP-003", on_event=events.append)
    assert events == [
        {"type": "start", "question": question, "ref": "SHP-003", "mode": "agent",
         "model": out["model"]},
        {"type": "plan", "turn": 1, "text": plan},
        {"type": "step_start", "n": 2, "turn": 1, "tool": "readiness", "arguments": READY[1]},
        {"type": "step_end", **out["steps"][1]},
        {"type": "answer", **out},
    ]


def test_router_events_and_per_question_mode_override(pristine):
    events = []

    def callback(event):
        events.append(event)
        raise ValueError("Callback failures are ignored.")

    def answer_call(_):
        assert [event["type"] for event in events] == ["start", "step_start", "step_end"]
        return ready_answer()

    client = FakeClient(tool_reply("readiness", **READY[1]), answer_call)
    out = engine_for(pristine, client).ask("Is it ready?", mode="router", on_event=callback)
    assert events[0] == {"type": "start", "question": "Is it ready?", "ref": None,
                         "mode": "router", "model": out["model"]}
    assert events[1] == {"type": "step_start", "n": 1, "turn": 1, "tool": "readiness",
                         "arguments": READY[1]}
    assert events[2] == {"type": "step_end", "n": 1, "turn": 1, "tool": "readiness",
                         "arguments": READY[1], "kind": "tool", "status": "ok",
                         "rows": out["rows"], "row_count": len(out["rows"]),
                         "node_keys": out["node_keys"], "path_keys": out["path_keys"],
                         "ms": events[2]["ms"]}
    assert events[3] == {"type": "answer", **out}
    assert out["mode"] == "router" and "steps" not in out


def test_unavailable_engine_emits_error_without_an_answer(pristine, monkeypatch):
    monkeypatch.setattr(ask, "_missing_extra", lambda: True)
    engine = ask.AskEngine(pristine, pristine.path)
    events = []
    with pytest.raises(ask.AskUnavailable):
        engine.ask("Is it ready?", on_event=events.append)
    assert [event["type"] for event in events] == ["start", "error"]
    assert events[-1] == {"type": "error", "error": "ask_unavailable", "detail": "no_extra"}


def test_public_run_agent_accepts_a_lazy_reader(pristine):
    def unexpected_reader():
        pytest.fail("A template tool started the Bolt reader.")

    out = ask_agent.run_agent(
        client=FakeClient(tool_turn(READY), ready_answer()), model=ask.DEFAULT_MODEL,
        store=pristine, reader=unexpected_reader, question="Is it ready?", ref="SHP-003",
        usage=ask._Usage(),
    )
    assert out["status"] == "answered" and out["tool"] == "readiness"


@pytest.mark.parametrize(
    ("model", "thinking"),
    [("claude-sonnet-5-5-verified", {"type": "between_tools"}),
     ("claude-haiku-5-5-verified", {"type": "disabled"}), ("claude-other", None)],
)
@pytest.mark.parametrize("mode", ["agent", "router"])
def test_thinking_setting_on_each_request(pristine, mode, model, thinking):
    client = FakeClient(tool_turn(READY), ready_answer())
    engine_for(pristine, client, mode=mode, model=model).ask("Is it ready?")
    assert ask.thinking_for(model) == thinking
    assert len(client.calls) == 2
    for call in client.calls:
        if thinking is None:
            assert "thinking" not in call
        else:
            assert call["thinking"] == thinking
        if "tools" in call:
            assert call["tool_choice"] == {"type": "auto"}


def test_thinking_settings_match_extract_when_extra_is_installed():
    if any(importlib.util.find_spec(name) is None for name in ask.EXTRA_PACKAGES):
        pytest.skip("the Ask extra is not installed")
    from shipset import extract

    for model in ("claude-sonnet-5-5", "claude-haiku-5-5", "claude-other"):
        assert ask.thinking_for(model) == extract._thinking_for(model)


@needs_extra
def test_cypher_explain_error_then_database_error_then_repair(pristine):
    bad = LINE_COUNT.replace("count(l)", "unknownFunction(l)")
    client = FakeClient(cypher_turn(EXPLAIN_BAD), cypher_turn(bad), cypher_turn(), line_answer())

    def handler(query):
        if query.startswith(bad):
            raise RuntimeError("Unknown function unknownFunction")
        return [LINE_ROW]

    driver = make_driver(handler, lambda query: [notice("Unknown label")] if "Dokumint" in query
                         else [])
    events = []
    engine = with_reader(engine_for(pristine, client), driver)
    out = engine.ask("How many packing list lines?", on_event=events.append)
    query = LINE_COUNT + " LIMIT 50"
    assert out["status"] == "answered" and out["cypher"] == query and out["params"] == {}
    assert driver.queries == [
        "EXPLAIN " + EXPLAIN_BAD + " LIMIT 50", "EXPLAIN " + bad + " LIMIT 50", bad + " LIMIT 50",
        "EXPLAIN " + query, query,
    ]
    for index, message in [(1, "Unknown label"), (2, "Unknown function unknownFunction")]:
        (reply,) = tool_results(client, index)
        assert reply["is_error"] is True and reply["content"] == [{"type": "text", "text": message}]
    assert out["attempts"] == [
        {"cypher": EXPLAIN_BAD + " LIMIT 50", "outcome": "error", "feedback": "Unknown label"},
        {"cypher": bad + " LIMIT 50", "outcome": "error",
         "feedback": "Unknown function unknownFunction"},
        {"cypher": query, "outcome": "ok", "feedback": ""},
    ]
    assert [step["status"] for step in out["steps"]] == ["error", "error", "ok"]
    assert events[1]["purpose"] == "Count the packing list lines."
    assert out["rows"] == [LINE_ROW] and out["node_keys"] == [LINE_KEY]


@needs_extra
def test_router_generated_events_surround_query_and_precede_answer(pristine):
    events = []

    def assert_step_ended(_):
        assert [event["type"] for event in events] == ["start", "step_start", "step_end"]
        return line_answer()

    client = FakeClient(tool_reply("text_to_cypher", question="Count packing list lines."),
                        text_reply(LINE_COUNT), assert_step_ended)
    driver = make_driver(lambda query: [LINE_ROW])
    out = with_reader(engine_for(pristine, client, mode="router"), driver).ask(
        "How many packing list lines?", on_event=events.append,
    )
    assert events[1]["tool"] == "text_to_cypher"
    assert events[2]["cypher"] == out["cypher"] and events[2]["rows"] == out["rows"]
    assert events[3] == {"type": "answer", **out}


@needs_extra
def test_generated_key_alias_without_a_node_cannot_be_cited(pristine):
    query = "MATCH (d:Document) RETURN 'SHP-999' AS document_key LIMIT 1"
    client = FakeClient(cypher_turn(query), cited_reply(("An unknown shipment.", ["SHP-999"])))
    driver = make_driver(lambda query: [{"document_key": "SHP-999"}])
    out = with_reader(engine_for(pristine, client), driver).ask("List documents.")
    assert out["rows"] == [{"document_key": "SHP-999"}] and out["node_keys"] == []
    (reply,) = tool_results(client, 1)
    assert reply["content"] == [
        {"type": "text", "text": ask_agent.ROWS_WITHOUT_KEYS.format(count=1)},
    ]
    assert out["status"] == "error" and out["notice"] == ask_agent.UNCITED_RESULTS


@needs_extra
def test_cypher_zero_rows_provides_direction_and_unknown_literals(pristine):
    client = FakeClient(cypher_turn(LINE_COUNT.replace("SHP-004", "SHP-099")), text_reply("Guess."))
    engine = with_reader(engine_for(pristine, client), make_driver(lambda _: []))
    out = engine.ask("How many packing list lines?")
    (reply,) = tool_results(client, 1)
    (content,) = reply["content"]
    assert content["type"] == "text" and "is_error" not in reply
    assert ask.DIRECTION_HINT in content["text"] and "SHP-099/packing_list" in content["text"]
    assert out["attempts"][0]["feedback"] == content["text"]
    assert out["status"] == "no_rows" and out["suggestions"]
    assert out["answer"] == ask._fixed_answer(ask.NO_ROWS)


@pytest.mark.parametrize("statement", BAD_STATEMENTS)
def test_unsafe_cypher_never_reaches_the_reader(pristine, monkeypatch, statement):
    client = FakeClient(cypher_turn(statement), text_reply("Guess."))
    engine = engine_for(pristine, client)

    def unexpected_reader():
        pytest.fail("An unsafe query reached the reader.")

    monkeypatch.setattr(engine, "_fresh_reader", unexpected_reader)
    out = engine.ask("Run the query.")
    (reply,) = tool_results(client, 1)
    assert reply["is_error"] and "safety filter" in reply["content"][0]["text"]
    assert out["status"] == "error" and out["attempts"][0]["cypher"] == statement


def test_missing_binary_does_not_disable_template_tools(pristine, monkeypatch):
    def missing():
        raise ask.AskError("Relate CLI not found")

    client = FakeClient(cypher_turn(), tool_turn(READY), ready_answer())
    engine = engine_for(pristine, client)
    monkeypatch.setattr(engine, "_fresh_reader", missing)
    out = engine.ask("Is it ready?")
    (reply,) = tool_results(client, 1)
    assert reply["is_error"] is True
    assert reply["content"][0]["text"] == ask.READER_FAILED.format(why="Relate CLI not found")
    assert out["status"] == "answered"


@pytest.mark.parametrize("ref", ["any", "SHP-001", "SHP-006"])
def test_search_uses_graph_keys_and_scopes_ref(pristine, ref):
    client = FakeClient(tool_turn(("search_text", {"term": SEAL, "ref": ref})),
                        cited_reply(("The draft B/L contains the seal.", [BL_SEAL])))
    out = engine_for(pristine, client).ask("Where does the seal appear?")
    (reply,) = tool_results(client, 1)
    if ref == "SHP-006":
        assert out["status"] == "no_rows" and out["suggestions"]
        assert reply["content"] == [{"type": "text", "text": ask.NO_ROWS}]
    else:
        assert out["status"] == "answered" and out["tool"] == "search_text"
        expected = [row["key"] for row in out["rows"]]
        assert expected and all(key.startswith("SHP-001/") for key in expected)
        assert [block["source"] for block in reply["content"]] == expected == out["node_keys"]


@pytest.mark.parametrize("first", [tool_turn(("cannot_answer", {"reason": "No rates."})),
                                    text_reply("A rate from memory.")])
def test_cannot_answer_and_no_tool_refuse_without_model_text(pristine, first):
    client = FakeClient(first)
    out = engine_for(pristine, client).ask("What is the freight rate?", "SHP-001")
    assert out["status"] == "out_of_scope" and out["suggestions"] and len(client.calls) == 1
    assert out["answer"] == ask._fixed_answer(ask.OUT_OF_SCOPE)


def test_all_templates_empty_use_fixed_answer_and_suggestions(pristine):
    call = ("open_findings", {"ref": "SHP-001", "check": "any"})
    client = FakeClient(tool_turn(call, call), text_reply("There are certainly five findings."))
    out = engine_for(pristine, client).ask("What is wrong?", "SHP-001")
    assert [step["status"] for step in out["steps"]] == ["empty", "empty"]
    assert out["status"] == "no_rows" and out["suggestions"]
    assert out["answer"] == ask._fixed_answer(ask.NO_ROWS)


def test_model_call_budget_preserves_rows(pristine):
    client = FakeClient(*(tool_turn(READY) for _ in range(6)))
    out = engine_for(pristine, client).ask("Is it ready?")
    assert len(client.calls) == len(out["steps"]) == len(out["rows"]) == 6
    assert out["status"] == "error" and out["notice"] == ask_agent.MODEL_BUDGET


def test_tool_call_budget_replies_for_every_requested_call(pristine, monkeypatch):
    tools = []
    original = ask_tools.run_tool

    def record(store, name, arguments):
        tools.append((name, arguments))
        return original(store, name, arguments)

    monkeypatch.setattr(ask_tools, "run_tool", record)
    client = FakeClient(tool_turn(*([READY] * 18)), ready_answer())
    out = engine_for(pristine, client).ask("Is it ready?")
    replies = tool_results(client, 1)
    assert len(tools) == len(out["rows"]) == 16
    assert out["status"] == "answered" and len(replies) == 18
    assert [reply["tool_use_id"] for reply in replies] == [f"toolu_{n}" for n in range(1, 19)]
    assert all("is_error" not in reply for reply in replies[:16])
    for reply in replies[16:]:
        assert reply["is_error"] and reply["content"][0]["text"] == ask_agent.TOOL_BUDGET


@needs_extra
def test_visible_step_rows_and_search_result_budgets(pristine):
    query = "MATCH (d:Document) RETURN d.key AS document_key LIMIT 60"
    rows = [{"document_key": row["key"]} for row in pristine.read(
        "MATCH (d:Document) RETURN d.key AS key ORDER BY key",
    )]
    assert len(rows) == 54
    client = FakeClient(*(cypher_turn(query) for _ in range(4)), line_answer())
    engine = with_reader(engine_for(pristine, client), make_driver(lambda _: rows))
    out = engine.ask("List documents.")
    assert out["rows"] == rows * 4
    assert all(len(step["rows"]) == 50 and step["row_count"] == 54 for step in out["steps"])
    content = [tool_results(client, index)[0]["content"] for index in range(1, 5)]
    counts = [sum(b["type"] == "search_result" for b in blocks) for blocks in content]
    assert counts == [20, 20, 20, 0]
    assert content[-1] == [{"type": "text", "text": ask_agent.ROWS_WITHOUT_BLOCKS.format(count=54)}]


def test_cut_answer_is_never_shown(pristine):
    cut = ready_answer()
    cut.stop_reason = "max_tokens"
    out = engine_for(pristine, FakeClient(tool_turn(READY), cut)).ask("Is it ready?")
    assert out["status"] == "error" and out["notice"] == ask.ANSWER_CUT
    assert out["answer"]["text"] == "" and out["rows"]


@pytest.mark.parametrize("pastes_again", [False, True])
def test_pasted_result_lines_get_exactly_one_reminder(changed, pastes_again):
    pasted = cited_reply((PASTED, [BL_SEAL]))
    normal = cited_reply(("The draft B/L still lists the old seal.", [BL_SEAL, "unknown-key"]))
    first = tool_reply("explain_finding", finding_key="SHP-001/C1/draft_bl/seal_no@1")
    client = FakeClient(first, pasted, pasted if pastes_again else normal)
    out = engine_for(changed, client).ask("Why is the seal number wrong?", "SHP-001")
    assert len(client.calls) == 3
    assert client.calls[2]["messages"][-2:] == [
        {"role": "assistant", "content": pasted.content},
        {"role": "user", "content": ask.COPIED_RETRY},
    ]
    if pastes_again:
        assert out["status"] == "error" and out["notice"] == ask.COPIED_LINES
        assert out["answer"]["text"] == ""
    else:
        assert out["status"] == "answered"
        assert out["answer"]["segments"] == [{"text": normal.content[0].text, "cites": [BL_SEAL]}]


def test_agent_what_if_keeps_preview_and_leaves_graph_unchanged(pristine):
    graph = Path(pristine.path) / "graph.json"
    before = graph.read_bytes()
    first = tool_reply("what_if", ref="SHP-001", document_type="container_seal_notice",
                       field="seal_no", new_raw="RS47882505")
    answer = cited_reply(("The draft B/L would have the old seal.", [BL_SEAL]))
    out = engine_for(pristine, FakeClient(first, answer)).ask("What if the seal changes?")
    assert out["preview"] is True and out["rows"] and graph.read_bytes() == before


@real
def test_agent_cypher_runs_on_the_read_only_bolt_reader(pristine):
    graph = Path(pristine.path) / "graph.json"
    before = graph.read_bytes()
    engine = engine_for(pristine, FakeClient(cypher_turn(), line_answer()))
    try:
        out = engine.ask("How many packing list lines?")
        assert out["status"] == "answered" and out["rows"] == [LINE_ROW]
        assert out["answer"]["segments"][0]["cites"] == [LINE_KEY]
    finally:
        engine.close()
    assert graph.read_bytes() == before
