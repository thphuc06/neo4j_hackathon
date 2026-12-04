"""Tests for the Ask engine v2 with a fake model client: no network, no key.

Routes (template, text-to-Cypher fallback, refusal), the repair loop, the read-only filter, the
citation mapping, the CLI. Tests that need ``neo4j`` or ``neo4j-graphrag`` skip when the extra is
absent; the Relate binary is used (and always stopped) only by the tests marked ``real``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from shipset import ask, ask_tools
from shipset import models as m
from shipset.change import receive_change
from shipset.checks import persist_findings, run_checks
from shipset.ingest import ingest_fixtures
from shipset.store import GraphStore

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
REFS = ["SHP-001", "SHP-002", "SHP-003", "SHP-004", "SHP-005", "SHP-006"]
SECRET = "sk-ant-test-0123456789-not-a-real-key"
FIXED_AT = datetime(2026, 12, 5, 9, 30, tzinfo=timezone.utc)
SEAL_FINDING = "SHP-001/C1/draft_bl/seal_no@1"
BL_SEAL = "SHP-001/draft_bl/seal_no@1"
NOTICE_SEAL_OLD = "SHP-001/container_seal_notice/seal_no@1"
NOTICE_SEAL_NEW = "SHP-001/container_seal_notice/seal_no@2"


def relate_available() -> bool:
    try:
        ask.relate_executable()
    except ask.AskError:
        return False
    return True


HAVE_EXTRA = all(importlib.util.find_spec(name) is not None for name in ("neo4j", "neo4j_graphrag"))
needs_extra = pytest.mark.skipif(not HAVE_EXTRA, reason="neo4j-graphrag is not installed")
real = pytest.mark.skipif(
    not (HAVE_EXTRA and relate_available()), reason="needs the extra and the Relate CLI"
)


def build_store(path: Path) -> GraphStore:
    store = GraphStore(str(path))
    store.apply_schema()
    ingest_fixtures(store, FIXTURES)
    for ref in REFS:
        persist_findings(store, run_checks(store, ref), ref)
    return store


@pytest.fixture(scope="module")
def pristine(tmp_path_factory):
    store = build_store(tmp_path_factory.mktemp("ask") / "store")
    yield store
    store.close()


@pytest.fixture
def changed(tmp_path):
    """A writable store after the SHP-001 seal change (corrections not applied)."""
    store = build_store(tmp_path / "store")
    text = (FIXTURES / "changes" / "SHP-001.container_seal_notice.txt").read_text(encoding="utf-8")
    receive_change(store, "SHP-001", text, now=lambda: FIXED_AT)
    yield store
    store.close()


# --- a fake client ---------------------------------------------------------------------------


def usage(inp=100, out=10, cache=0):
    return SimpleNamespace(input_tokens=inp, output_tokens=out, cache_read_input_tokens=cache)


def tool_reply(name, inp=100, out=10, cache=0, **arguments):
    block = SimpleNamespace(type="tool_use", id="toolu_1", name=name, input=arguments)
    return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage(inp, out, cache))


def text_reply(text, inp=50, out=20, cache=0):
    block = SimpleNamespace(type="text", text=text, citations=None)
    return SimpleNamespace(content=[block], stop_reason="end_turn", usage=usage(inp, out, cache))


def cited_reply(*parts, inp=200, out=40, cache=0):
    """A reply of ``(text, [sources])`` parts, one cited text block each."""
    blocks = []
    for text, sources in parts:
        cites = [
            SimpleNamespace(type="search_result_location", source=s, search_result_index=0)
            for s in sources
        ]
        blocks.append(SimpleNamespace(type="text", text=text, citations=cites or None))
    return SimpleNamespace(content=blocks, stop_reason="end_turn", usage=usage(inp, out, cache))


class FakeClient:
    """Plays a script of replies (or callables or exceptions) and records every request."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.script:
            raise AssertionError("the engine made more model calls than the test scripted")
        item = self.script.pop(0)
        if callable(item):
            item = item(kwargs)
        if isinstance(item, Exception):
            raise item
        return item


def engine_for(store, client, **kw):
    kw.setdefault("mode", "router")
    return ask.AskEngine(store, store.path, client=client, **kw)


def blocks_of(call):
    return call["messages"][0]["content"]


# --- read-only safety filter -----------------------------------------------------------------

BAD_STATEMENTS = [
    "CREATE (:X)",
    "CALL db.labels()",
    "LOAD CSV FROM 'https://x' AS x RETURN x",
    "MATCH (n) DELETE n",
    "MATCH (n) SET n.x = 1 RETURN n",
    "MATCH (n) RETURN n; CALL x()",
    "MATCH (n) RETURN n;",
    "MATCH (n) // hi\nRETURN n",
    "MATCH (n) /* hi */ RETURN n",
    "MATCH (`n`) RETURN n",
    "MATCH (n) RETURN n UNION MATCH (m) RETURN m",
    "FOREACH (x IN [1] | CREATE (:Y))",
    "SHOW CONSTRAINTS",
    "RETURN 1",
    "  ",
]


def test_validate_allows_read_and_rejects_external_or_write():
    assert ask.validate_cypher("MATCH (s:Shipment) RETURN s.key LIMIT 10")
    assert ask.validate_cypher("OPTIONAL MATCH (s:Shipment) RETURN s.key")
    assert ask.validate_cypher("WITH 1 AS x MATCH (s:Shipment) RETURN s.key, x")
    assert ask.validate_cypher("UNWIND [1] AS x RETURN x")
    for query in BAD_STATEMENTS:
        with pytest.raises(ask.AskError):
            ask.validate_cypher(query)


def test_rejections_name_the_reason_so_the_model_can_repair():
    assert "CREATE" in ask.cypher_problem("MATCH (n) CREATE (m)")
    assert "semicolon" in ask.cypher_problem("MATCH (n) RETURN n;")
    assert "must start with" in ask.cypher_problem("RETURN 1")
    assert ask.cypher_problem("MATCH (n) RETURN n") is None
    with pytest.raises(ask.AskError, match="rejected by the read-only safety filter: .*CALL"):
        ask.validate_cypher("MATCH (n) CALL x()")


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("MATCH (n) RETURN n", "MATCH (n) RETURN n LIMIT 50"),
        ("MATCH (n) RETURN n LIMIT 5", "MATCH (n) RETURN n LIMIT 5"),
        ("MATCH (n) RETURN n limit 5", "MATCH (n) RETURN n limit 5"),
        ("MATCH (n) WITH n LIMIT 5 RETURN n", "MATCH (n) WITH n LIMIT 5 RETURN n LIMIT 50"),
        ("MATCH (n) RETURN n ORDER BY n.key  ", "MATCH (n) RETURN n ORDER BY n.key LIMIT 50"),
    ],
)
def test_limit_is_injected_when_the_final_return_has_none(query, expected):
    assert ask.inject_limit(query) == expected


# --- status ----------------------------------------------------------------------------------


def test_status_reasons(monkeypatch):
    monkeypatch.delenv(ask.MODEL_ENV, raising=False)
    monkeypatch.setattr(ask, "_missing_extra", lambda: True)
    monkeypatch.setenv(ask.KEY_ENV, SECRET)
    state = ask.status()
    assert state == {
        "available": False,
        "reason": "no_extra",
        "model": "claude-sonnet-5-5",
        "provider": "Anthropic",
    }
    monkeypatch.setattr(ask, "_missing_extra", lambda: False)
    monkeypatch.delenv(ask.KEY_ENV)
    assert ask.status()["reason"] == "no_key" and not ask.status()["available"]
    monkeypatch.setenv(ask.KEY_ENV, "   ")
    assert ask.status()["reason"] == "no_key"
    monkeypatch.setenv(ask.KEY_ENV, SECRET)
    monkeypatch.setattr(ask, "relate_executable", lambda: "relate")
    assert ask.status()["reason"] == "ok" and ask.status()["available"]
    assert SECRET not in json.dumps(ask.status())


def test_status_without_the_relate_binary_is_still_available(monkeypatch):
    def missing():
        raise ask.AskError("Relate CLI not found")

    monkeypatch.setattr(ask, "_missing_extra", lambda: False)
    monkeypatch.setenv(ask.KEY_ENV, SECRET)
    monkeypatch.setattr(ask, "relate_executable", missing)
    state = ask.status()
    assert state["reason"] == "no_relate_binary"
    assert state["available"] is True  # the template route needs no binary


def test_status_model_follows_the_environment(monkeypatch):
    monkeypatch.setenv(ask.MODEL_ENV, "claude-haiku-5-5")
    assert ask.status()["model"] == "claude-haiku-5-5"
    monkeypatch.setenv(ask.MODEL_ENV, "  ")
    assert ask.status()["model"] == "claude-sonnet-5-5"


def test_status_reports_no_extra_when_a_package_cannot_be_imported(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)
    monkeypatch.setenv(ask.KEY_ENV, SECRET)
    assert ask.status()["reason"] == "no_extra"


def test_the_module_imports_nothing_optional_at_import_time():
    code = (
        "import sys\n"
        "for name in ('anthropic', 'neo4j', 'neo4j_graphrag'):\n"
        "    sys.modules[name] = None\n"
        "import shipset.ask as ask\n"
        "print(ask.status()['reason'])\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT), env=os.environ
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() in ("no_extra",)


def test_an_engine_without_a_client_or_key_is_unavailable(pristine, monkeypatch):
    monkeypatch.delenv(ask.KEY_ENV, raising=False)
    monkeypatch.setattr(ask, "_missing_extra", lambda: False)
    engine = ask.AskEngine(pristine, pristine.path)
    with pytest.raises(ask.AskUnavailable) as caught:
        engine.ask("What is wrong?")
    assert caught.value.reason == "no_key"
    assert "ANTHROPIC_API_KEY" in str(caught.value)
    monkeypatch.setattr(ask, "_missing_extra", lambda: True)
    with pytest.raises(ask.AskUnavailable) as caught:
        ask.AskEngine(pristine, pristine.path).ask("What is wrong?")
    assert caught.value.reason == "no_extra"


# --- prompts ---------------------------------------------------------------------------------


def test_router_system_prompt_is_long_enough_to_cache_and_complete():
    # Haiku 5.5 caches prefixes of at least 512 tokens; a token is well under 4 characters here.
    assert len(ask.ROUTER_SYSTEM) > 2400 and len(ask.ROUTER_SYSTEM.split()) > 400
    assert len(ask.ANSWER_SYSTEM.split()) > 400
    for doc_type in m.DOCUMENT_TYPES:
        assert doc_type in ask.ROUTER_SYSTEM
    for name in m.CANONICAL_FIELDS:
        assert name in ask.ROUTER_SYSTEM
    for word in ("source", "copy", "stale", "superseded", "current", "raw", "norm"):
        assert word in ask.ROUTER_SYSTEM.lower()
    for tool in ask_tools.TOOLS:
        assert f"- {tool.name}:" in ask.ROUTER_SYSTEM
    assert "- text_to_cypher:" in ask.ROUTER_SYSTEM and "- cannot_answer:" in ask.ROUTER_SYSTEM


def test_tool_guide_has_one_line_per_tool():
    assert set(ask.TOOL_GUIDE) == {t.name for t in ask_tools.TOOLS} | {
        "text_to_cypher",
        "cannot_answer",
    }
    assert all("\n" not in line for line in ask.TOOL_GUIDE.values())


def test_answer_system_prompt_holds_the_four_rules():
    text = ask.ANSWER_SYSTEM
    assert "at most five sentences" in text and "name every one" in text
    assert "Use only the search results" in text
    assert "Cite every claim" in text
    assert "do not answer" in text or "does not answer" in text or "not answer the question" in text


def test_router_tools_are_strict_and_closed(pristine):
    tools = ask.router_tools(pristine)
    assert [t["name"] for t in tools] == [t.name for t in ask_tools.TOOLS] + [
        "text_to_cypher",
        "cannot_answer",
    ]
    for tool in tools:
        assert tool["strict"] is True
        schema = tool["input_schema"]
        assert schema["additionalProperties"] is False
        assert sorted(schema["required"]) == sorted(schema["properties"])
    assert tools[-2]["input_schema"]["required"] == ["question"]
    assert tools[-1]["input_schema"]["required"] == ["reason"]


# --- search results and segments -------------------------------------------------------------


def test_key_title_reads_like_the_page():
    assert ask.key_title(BL_SEAL) == "SHP-001 · Draft B/L · seal number (revision 1)"
    assert ask.key_title("SHP-001/draft_bl") == "SHP-001 · Draft B/L"
    assert ask.key_title("SHP-001") == "SHP-001"
    assert ask.key_title("SHP-001/packing_list/line/1@1") == (
        "SHP-001 · Packing List · line 1 (revision 1)"
    )
    assert ask.key_title("KESTREL BAY") == "KESTREL BAY"


def test_search_results_one_block_per_row_with_the_key_as_source():
    rows = [
        {"document": "draft_bl", "raw": "RS19252914", "up_to_date": False, "path": [BL_SEAL]},
        {"document": "packing_list", "raw": None, "extra": {"a": 1}},
    ]
    keys = [BL_SEAL, "SHP-001/packing_list/seal_no@1"]
    blocks = ask.build_search_results(rows, keys)
    assert [b["source"] for b in blocks][:2] == keys
    first = blocks[0]
    assert first["type"] == "search_result"
    assert first["title"] == "SHP-001 · Draft B/L · seal number (revision 1)"
    assert first["citations"] == {"enabled": True}
    assert first["content"] == [
        {
            "type": "text",
            "text": f'document: draft_bl\nraw: RS19252914\nup_to_date: false\npath: ["{BL_SEAL}"]',
        }
    ]
    assert "raw" not in blocks[1]["content"][0]["text"]  # None values are left out
    assert 'extra: {"a": 1}' in blocks[1]["content"][0]["text"]


def test_search_results_add_blocks_for_the_other_keys_of_a_row():
    row = {
        "about": BL_SEAL,
        "source": NOTICE_SEAL_OLD,
        "source_raw": "RS19252914",
        "superseded_by": NOTICE_SEAL_NEW,
        "superseded_by_raw": "RS47882505",
        "evidence": [{"key": "SHP-001/packing_list/seal_no@1", "raw": "RS19252914"}],
        "chain": [BL_SEAL, "SHP-001/shipping_instruction/seal_no@1", NOTICE_SEAL_OLD],
    }
    blocks = ask.build_search_results([row], [BL_SEAL])
    sources = [b["source"] for b in blocks]
    assert sources == [
        BL_SEAL,
        NOTICE_SEAL_OLD,
        NOTICE_SEAL_NEW,
        "SHP-001/packing_list/seal_no@1",
        "SHP-001/shipping_instruction/seal_no@1",
    ]
    by_source = {b["source"]: b["content"][0]["text"] for b in blocks}
    new = by_source[NOTICE_SEAL_NEW]
    assert "says: RS47882505" in new and "role: superseded by" in new
    assert ask.key_title(NOTICE_SEAL_NEW) in new  # readable, so the model can cite it
    assert "RS19252914" in by_source["SHP-001/packing_list/seal_no@1"]
    assert "copy chain: step 2 of 3" in by_source["SHP-001/shipping_instruction/seal_no@1"]


def test_the_replacing_value_carries_the_change_that_made_it():
    row = {
        "about": BL_SEAL,
        "superseded_by": NOTICE_SEAL_NEW,
        "superseded_by_raw": "RS47882505",
        "change": "CHG-0001",
        "at": "2026-12-04T10:31:29Z",
        "actor": "clerk",
        "summary": "Container and Seal Notice for SHP-001 changed the seal number",
    }
    blocks = ask.build_search_results([row], [BL_SEAL])
    text = {b["source"]: b["content"][0]["text"] for b in blocks}[NOTICE_SEAL_NEW]
    assert "change: CHG-0001" in text and "actor: clerk" in text and "summary: " in text
    # Each fact sits in one block, so the model must cite the block that holds it.
    own = {b["source"]: b["content"][0]["text"] for b in blocks}[BL_SEAL]
    assert "RS47882505" not in own and "CHG-0001" not in own


def test_a_key_named_twice_in_a_row_keeps_the_lines_of_both():
    # explain_finding: the evidence list and superseded_by name the same value, and the chain
    # ends at the source; the change and the old source value must survive in one block each.
    source = "SHP-001/container_seal_notice/seal_no@1"
    row = {
        "about": BL_SEAL,
        "evidence": [{"key": NOTICE_SEAL_NEW, "document": "container_seal_notice"}],
        "chain": [BL_SEAL, source],
        "source": source,
        "source_raw": "RS19252914",
        "superseded_by": NOTICE_SEAL_NEW,
        "superseded_by_raw": "RS47882505",
        "change": "CHG-0001",
        "actor": "clerk",
    }
    blocks = ask.build_search_results([row], [BL_SEAL])
    text = {b["source"]: b["content"][0]["text"] for b in blocks}
    assert [b["source"] for b in blocks] == [BL_SEAL, NOTICE_SEAL_NEW, source]
    assert "change: CHG-0001" in text[NOTICE_SEAL_NEW]
    assert "document: container_seal_notice" in text[NOTICE_SEAL_NEW]
    assert "says: RS19252914" in text[source] and "copy chain: step 2 of 2" in text[source]
    assert "CHG-0001" not in text[BL_SEAL] and "RS19252914" not in text[BL_SEAL]


def test_the_row_keeps_every_fact_when_the_extra_blocks_do_not_fit():
    row = {
        "about": BL_SEAL,
        "superseded_by": NOTICE_SEAL_NEW,
        "superseded_by_raw": "RS47882505",
        "change": "CHG-0001",
    }
    blocks = ask.build_search_results([row], [BL_SEAL], limit=1)
    assert [b["source"] for b in blocks] == [BL_SEAL]
    text = blocks[0]["content"][0]["text"]
    assert "RS47882505" in text and "CHG-0001" in text


def test_search_results_are_capped_deduplicated_and_never_without_a_source():
    rows = [{"n": i} for i in range(60)]
    keys = [f"SHP-001/draft_bl/vessel@{i}" for i in range(60)]
    assert len(ask.build_search_results(rows, keys)) == 40
    assert len(ask.build_search_results(rows, keys, limit=3)) == 3
    twins = ask.build_search_results([{"a": 1}, {"a": 2}], ["SHP-001", "SHP-001"])
    assert [b["source"] for b in twins] == ["SHP-001"]
    keyless = ask.build_search_results([{"count": 4}], [None])
    assert keyless[0]["source"] == "result:1" and keyless[0]["title"] == "Result 1"


def test_long_cells_are_cut():
    blocks = ask.build_search_results([{"text": "x" * 5000}], ["SHP-001"])
    assert len(blocks[0]["content"][0]["text"]) < 500


def test_segments_keep_the_citations_that_were_sent_in_order():
    response = cited_reply(
        ("The draft B/L says RS19252914", [BL_SEAL, NOTICE_SEAL_OLD, BL_SEAL]),
        (", and the notice now says RS47882505.", [NOTICE_SEAL_NEW, "SHP-009/made/up@1"]),
        (" ", []),
    )
    segments = ask.segments_of(response, {BL_SEAL, NOTICE_SEAL_OLD, NOTICE_SEAL_NEW})
    assert segments == [
        {"text": "The draft B/L says RS19252914", "cites": [BL_SEAL, NOTICE_SEAL_OLD]},
        {"text": ", and the notice now says RS47882505.", "cites": [NOTICE_SEAL_NEW]},
        {"text": " ", "cites": []},
    ]
    thinking = SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking="x")])
    assert ask.segments_of(thinking, set()) == []


def test_row_keys_of_generated_queries():
    rows = [
        {"document_key": "SHP-001/draft_bl", "document": "draft_bl", "shipment_keys": ["SHP-001"]},
        {"count": 3},
        {"party_key": "KESTREL BAY", "shipment_keys": ["SHP-001", "SHP-002"]},
        {"x_keys": ["SHP-005"], "key": ""},
    ]
    assert [ask.row_primary_key(r) for r in rows] == [
        "SHP-001/draft_bl",
        None,
        "KESTREL BAY",
        "SHP-005",
    ]
    narrow = {
        "shipment_key": "SHP-002",
        "document_key": "SHP-002/commercial_invoice",
        "value_key": "SHP-002/commercial_invoice/gross_weight_kg@1",
        "raw": "17,495.00 KGS",
    }
    assert ask.row_primary_key(narrow) == narrow["value_key"]
    assert ask.row_node_keys(rows) == [
        "SHP-001/draft_bl",
        "SHP-001",
        "KESTREL BAY",
        "SHP-002",
        "SHP-005",
    ]


# --- schema, examples, feedback --------------------------------------------------------------


def test_schema_text_has_labels_directions_enums_and_example_keys(pristine):
    schema = ask.schema_from_store(pristine)
    for label in ("Shipment", "Document", "Value", "Line", "Product", "Party", "Container"):
        assert f"(:{label})" in schema
    for text in (
        "(Value)-[:DERIVED_FROM]->(Value)",
        "(Value)-[:SUPERSEDES]->(Value)",
        "points upstream",
        "Document.type: booking_confirmation",
        "Value.field: booking_no",
        "Finding.check: C1, C2, C3, C4",
        "Finding.status: open, resolved",
        "SHP-001/booking_confirmation/booking_no@1",
    ):
        assert text in schema


def test_every_example_is_valid_runs_and_returns_keys(pristine):
    texts = ask.example_texts()
    assert len(texts) == len(ask.EXAMPLES) >= 8
    for question, cypher in ask.EXAMPLES:
        ask.validate_cypher(cypher)
        assert ask.cypher_problem(cypher) is None
        rows = pristine.read(cypher)
        assert rows, question
        assert any(name == "key" or name.endswith(("_key", "_keys")) for name in rows[0]), question
    assert texts[0].startswith("Question: ") and "\nCypher: MATCH" in texts[0]


def test_the_prompt_template_formats_with_the_retriever_inputs():
    prompt = ask.CYPHER_PROMPT.format(
        schema="SCHEMA", examples="EXAMPLES", query_text="QUESTION", feedback="FEEDBACK"
    )
    head, marker, tail = prompt.partition(ask.PROMPT_MARKER)
    assert marker and "SCHEMA" in head and "EXAMPLES" in head and "<var>_key" in head
    assert tail.startswith("QUESTIONFEEDBACK") and "QUESTION" not in head


def test_unknown_literals_are_found_against_the_enums_and_the_store(pristine):
    cypher = (
        "MATCH (s:Shipment {ref: 'SHP-099'})-[:HAS_DOC]->(d:Document {type: 'draft bl'}) "
        "MATCH (d)-[:STATES]->(v:Value) WHERE v.field IN ['seal_no', 'sealno'] "
        "AND d.key = 'SHP-001/nope' RETURN v.key"
    )
    found = ask.unknown_literals(pristine, cypher)
    assert any("ref 'SHP-099'" in s and "SHP-001" in s for s in found)
    assert any("type 'draft bl'" in s and "draft_bl" in s for s in found)
    assert any("field 'sealno'" in s for s in found)
    assert any("key 'SHP-001/nope'" in s for s in found)
    assert not any("field 'seal_no'" in s for s in found)
    good = (
        "MATCH (s:Shipment {ref: 'SHP-001'})-[:HAS_DOC]->(d:Document {type: 'draft_bl'}) "
        "WHERE d.key = 'SHP-001/draft_bl' RETURN d.key"
    )
    assert ask.unknown_literals(pristine, good) == []


def test_empty_feedback_has_the_direction_hint_and_the_unknown_literals(pristine):
    text = ask.empty_feedback(
        pristine, "MATCH (d:Document {type: 'invoice'}) RETURN d.key AS document_key"
    )
    assert "DERIVED_FROM points upstream" in text and "SUPERSEDES points from the newer" in text
    assert "type 'invoice' is not in the store" in text
    clean = ask.empty_feedback(pristine, "MATCH (d:Document) RETURN d.key")
    assert "DERIVED_FROM points upstream" in clean and "not in the store" not in clean


# --- template route --------------------------------------------------------------------------


def explain_script(answer=None):
    """Router picks explain_finding; the answer cites the stale value and its source."""
    return [
        tool_reply("explain_finding", inp=1200, out=30, cache=0, finding_key=SEAL_FINDING),
        answer
        or cited_reply(
            ("The draft B/L still says RS19252914", [BL_SEAL]),
            (" while the seal notice was changed to RS47882505.", [NOTICE_SEAL_NEW]),
            inp=900,
            out=60,
        ),
    ]


def test_template_route_runs_the_tool_then_one_cited_answer(changed):
    client = FakeClient(*explain_script())
    engine = engine_for(changed, client)
    result = engine.ask("Why is the draft B/L seal number wrong?", "SHP-001")

    assert list(result)[:16] == list(ask.ASK_KEYS)
    assert (result["status"], result["route"], result["tool"]) == (
        "answered",
        "template",
        "explain_finding",
    )
    assert result["question"] == "Why is the draft B/L seal number wrong?"
    assert result["ref"] == "SHP-001"
    assert result["arguments"] == {"finding_key": SEAL_FINDING}
    assert result["rows"][0]["about"] == BL_SEAL
    assert result["cypher"].startswith("MATCH (f:Finding {key: $finding_key})")
    assert BL_SEAL in result["node_keys"] and NOTICE_SEAL_OLD in result["node_keys"]
    assert result["attempts"] == []
    # the answer: segments carry the cited node keys, text is their concatenation
    assert result["answer"]["segments"] == [
        {"text": "The draft B/L still says RS19252914", "cites": [BL_SEAL]},
        {
            "text": " while the seal notice was changed to RS47882505.",
            "cites": [NOTICE_SEAL_NEW],
        },
    ]
    assert result["answer"]["text"] == (
        "The draft B/L still says RS19252914 while the seal notice was changed to RS47882505."
    )
    assert set(result["answer"]["segments"][0]["cites"]) <= set(result["node_keys"])
    # usage is summed over both calls, the model is named, the time is measured
    assert result["usage"] == {
        "input_tokens": 2100,
        "output_tokens": 90,
        "cache_read_input_tokens": 0,
    }
    assert result["model"] == "claude-sonnet-5-5"
    assert isinstance(result["elapsed_ms"], int) and result["elapsed_ms"] >= 0
    assert json.loads(json.dumps(result)) == result
    assert len(client.calls) == 2


def test_the_router_request_matches_the_verified_shape(changed):
    client = FakeClient(*explain_script())
    engine_for(changed, client).ask("Why is the draft B/L seal number wrong?", "SHP-001")
    call = client.calls[0]
    assert call["model"] == "claude-sonnet-5-5"
    assert call["tool_choice"] == {"type": "auto"}
    assert call["output_config"] == {"effort": "low"}
    assert [t["name"] for t in call["tools"]][-2:] == ["text_to_cypher", "cannot_answer"]
    assert len(call["tools"]) == 13 and all(t["strict"] is True for t in call["tools"])
    ref_enum = call["tools"][0]["input_schema"]["properties"]["ref"]["enum"]
    assert ref_enum == REFS
    # the static system prompt is cached; the page's shipment goes in the user turn only
    assert call["system"] == [
        {"type": "text", "text": ask.ROUTER_SYSTEM, "cache_control": {"type": "ephemeral"}}
    ]
    assert "SHP-001 open on the page" not in ask.ROUTER_SYSTEM
    assert call["messages"] == [
        {
            "role": "user",
            "content": "The clerk has shipment SHP-001 open on the page.\n"
            "Question: Why is the draft B/L seal number wrong?",
        }
    ]
    assert "format" not in call["output_config"]


def test_the_router_turn_says_when_no_shipment_is_open(changed):
    client = FakeClient(tool_reply("cannot_answer", reason="x"))
    engine_for(changed, client).ask("What is the freight rate?")
    assert client.calls[0]["messages"][0]["content"].startswith("No shipment is open")


def test_the_answer_request_sends_one_search_result_per_row(changed):
    client = FakeClient(*explain_script())
    engine_for(changed, client).ask("Why is the draft B/L seal number wrong?", "SHP-001")
    call = client.calls[1]
    assert "tools" not in call
    assert call["output_config"] == {"effort": "low"}  # never output_config.format with citations
    assert call["system"] == [
        {"type": "text", "text": ask.ANSWER_SYSTEM, "cache_control": {"type": "ephemeral"}}
    ]
    blocks = blocks_of(call)
    *results, final = blocks
    assert all(
        b["type"] == "search_result" and b["citations"] == {"enabled": True} for b in results
    )
    sources = [b["source"] for b in results]
    assert sources[0] == BL_SEAL and NOTICE_SEAL_OLD in sources and NOTICE_SEAL_NEW in sources
    assert results[0]["title"] == "SHP-001 · Draft B/L · seal number (revision 1)"
    assert "says: RS19252914" in results[0]["content"][0]["text"]
    assert final["type"] == "text"
    assert "Question: Why is the draft B/L seal number wrong?" in final["text"]
    assert "template tool explain_finding" in final["text"]
    assert "MATCH (f:Finding {key: $finding_key})" in final["text"]
    assert "cited_text" not in json.dumps(call, default=str)


def test_the_second_call_shows_the_cache_read(changed):
    client = FakeClient(
        tool_reply(
            "copies_of",
            inp=40,
            out=20,
            cache=1800,
            ref="SHP-001",
            document_type="container_seal_notice",
            field="seal_no",
        ),
        cited_reply(("Five documents copy it.", [NOTICE_SEAL_OLD]), inp=300, out=30, cache=900),
    )
    result = engine_for(changed, client).ask("Which documents copy the seal number?", "SHP-001")
    assert result["usage"] == {
        "input_tokens": 340,
        "output_tokens": 50,
        "cache_read_input_tokens": 2700,
    }


def test_a_tool_error_is_returned_without_an_answer_call(changed):
    client = FakeClient(
        tool_reply("trace_value", ref="SHP-001", document_type="loading_tally", field="seal_no")
    )
    result = engine_for(changed, client).ask("Where does the tally seal come from?", "SHP-001")
    assert result["status"] == "error" and result["route"] == "template"
    assert "has no seal number" in result["answer"]["text"]
    assert result["answer"]["segments"][0]["cites"] == []
    assert len(client.calls) == 1


def test_a_template_with_no_rows_gets_no_answer_call_and_offers_suggestions(changed):
    client = FakeClient(tool_reply("open_findings", ref="SHP-002", check="any"))
    result = engine_for(changed, client).ask("What is wrong in SHP-002?", "SHP-002")
    assert result["status"] == "no_rows" and result["rows"] == []
    assert result["answer"]["text"] == "SHP-002 has no open findings."
    assert result["answer"]["segments"] == [{"text": "SHP-002 has no open findings.", "cites": []}]
    assert len(client.calls) == 1
    assert result["suggestions"] and all("text" in s and "tool" in s for s in result["suggestions"])


def test_cannot_answer_is_out_of_scope_with_no_answer_call(changed):
    client = FakeClient(tool_reply("cannot_answer", reason="The graph has no freight rates."))
    result = engine_for(changed, client).ask("What is the freight rate?", "SHP-001")
    assert (result["status"], result["route"], result["tool"]) == ("out_of_scope", "refused", None)
    assert result["answer"]["text"] == ask.OUT_OF_SCOPE
    assert result["answer"]["segments"] == [{"text": ask.OUT_OF_SCOPE, "cites": []}]
    assert result["rows"] == [] and result["cypher"] == ""
    assert result["suggestions"] == ask_tools.suggestions(changed, "SHP-001")
    assert len(client.calls) == 1
    assert "freight" not in result["answer"]["text"]  # the model's reason is never shown as fact


def test_a_reply_without_a_tool_use_counts_as_cannot_answer(changed):
    client = FakeClient(text_reply("The freight rate is $1,200 per container."))
    result = engine_for(changed, client).ask("What is the freight rate?")
    assert result["status"] == "out_of_scope" and result["route"] == "refused"
    assert "1,200" not in json.dumps(result)
    assert len(client.calls) == 1


def test_an_unknown_tool_name_is_out_of_scope(changed):
    client = FakeClient(tool_reply("drop_database"))
    assert engine_for(changed, client).ask("x?")["status"] == "out_of_scope"


def test_citations_are_mapped_to_node_keys_and_unknown_sources_are_dropped(changed):
    answer = cited_reply(
        ("Five documents carry the old seal.", [BL_SEAL, "SHP-001/made_up/seal_no@1"]),
    )
    client = FakeClient(
        tool_reply(
            "copies_of",
            ref="SHP-001",
            document_type="container_seal_notice",
            field="seal_no",
        ),
        answer,
    )
    result = engine_for(changed, client).ask("Which documents still show the old seal?")
    (segment,) = result["answer"]["segments"]
    assert segment["cites"] == [BL_SEAL]
    keys = ask_tools.row_keys("copies_of", result["rows"])
    assert BL_SEAL in keys
    sent = {b["source"] for b in blocks_of(client.calls[1]) if b["type"] == "search_result"}
    assert set(keys) <= sent


def test_when_the_answer_call_fails_the_templates_fixed_answer_stays(changed):
    client = FakeClient(tool_reply("reissue_list", ref="SHP-001"), RuntimeError(f"boom {SECRET}"))
    result = engine_for(changed, client).ask("What has to be re-issued?", "SHP-001")
    assert result["status"] == "answered" and result["route"] == "template"
    assert result["answer"]["text"].startswith("SHP-001: 5 documents to re-issue")
    assert result["answer"]["segments"][0]["cites"] == []
    assert "RuntimeError" in result["notice"] and SECRET not in json.dumps(result)


def test_a_failed_router_call_is_an_error_that_names_only_the_exception_class(changed):
    class ApiError(Exception):
        status_code = 529

    client = FakeClient(ApiError(f"overloaded; key {SECRET}"))
    result = engine_for(changed, client).ask("What is wrong?", "SHP-001")
    assert result["status"] == "error"
    assert result["answer"]["text"] == "The model call failed (ApiError 529)."
    assert SECRET not in json.dumps(result)
    assert result["usage"] == {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}
    assert result["model"] is None


def test_empty_and_overlong_questions_make_no_model_call(changed):
    client = FakeClient()
    engine = engine_for(changed, client)
    assert engine.ask("   ")["answer"]["text"] == ask.EMPTY_QUESTION
    assert engine.ask("x" * 1001)["status"] == "error"
    assert client.calls == []


def test_the_what_if_preview_flag_survives_and_the_store_is_untouched(changed):
    changed.flush()
    before = {
        p.relative_to(changed.path).as_posix(): p.read_bytes()
        for p in sorted(Path(changed.path).rglob("graph.json"))
    }
    client = FakeClient(
        tool_reply(
            "what_if",
            ref="SHP-002",
            document_type="booking_confirmation",
            field="vessel",
            new_raw="JADE HERON",
        ),
        cited_reply(("Some documents would go stale.", [])),
    )
    result = engine_for(changed, client).ask("What if the vessel changes?", "SHP-002")
    assert result["tool"] == "what_if" and result.get("preview") is True
    after = {
        p.relative_to(changed.path).as_posix(): p.read_bytes()
        for p in sorted(Path(changed.path).rglob("graph.json"))
    }
    assert after == before


def test_the_key_never_appears_in_a_result(changed, monkeypatch):
    monkeypatch.setenv(ask.KEY_ENV, SECRET)
    client = FakeClient(*explain_script())
    result = engine_for(changed, client).ask("Why is the draft B/L seal number wrong?", "SHP-001")
    assert SECRET not in json.dumps(result)


def test_the_model_can_be_overridden(changed, monkeypatch):
    monkeypatch.setenv(ask.MODEL_ENV, "claude-sonnet-5-5")
    client = FakeClient(tool_reply("cannot_answer", reason="x"))
    result = engine_for(changed, client).ask("Write me a poem")
    assert client.calls[0]["model"] == "claude-sonnet-5-5" == result["model"]
    client = FakeClient(tool_reply("cannot_answer", reason="x"))
    result = engine_for(changed, client, model="claude-opus-5-5").ask("Write me a poem")
    assert client.calls[0]["model"] == "claude-opus-5-5" == result["model"]


# --- fallback route (fake client, fake driver) -----------------------------------------------


def make_driver(handler, notices=None):
    """A ``neo4j.Driver`` recording every statement; ``handler(query)`` gives rows or raises."""
    import neo4j

    class FakeDriver(neo4j.Driver):
        def __init__(self):
            self._pool = SimpleNamespace(pool_config=SimpleNamespace(user_agent=""))
            self.handler = handler
            self.notices = notices or (lambda query: [])
            self.queries = []
            self.closed = False

        def execute_query(self, query_=None, *args, **kwargs):
            text = str(getattr(query_, "text", query_))
            if text.startswith("CALL dbms.components"):  # the retriever's version check
                row = {"versions": ["5.26.0"], "edition": "community"}
                return [neo4j.Record(zip(row, row.values()))], None, []
            self.queries.append(text)
            if text.startswith("EXPLAIN "):
                summary = SimpleNamespace(
                    query_type="r", gql_status_objects=self.notices(text[len("EXPLAIN ") :])
                )
                return [], summary, []
            rows = self.handler(text)
            return [neo4j.Record(zip(row, row.values())) for row in rows], None, []

        def close(self):
            self.closed = True

    return FakeDriver()


def notice(text):
    return SimpleNamespace(raw_classification="UNRECOGNIZED", status_description=text)


def with_reader(engine, driver):
    engine._reader = SimpleNamespace(driver=driver, alive=lambda: True, stop=lambda: None)
    return engine


PASTED = (
    "It should read RS47882505 document: draft_bl\ntitle: Draft B/L\nsays: RS19252914\ncheck: C1."
)


def test_result_lines_pasted_into_an_answer_are_caught():
    names = {"document", "title", "says", "check"}
    assert ask.copies_result_lines(PASTED, names)
    assert not ask.copies_result_lines("The Draft B/L says RS19252914.\n\nIt is stale.", names)
    assert not ask.copies_result_lines("Note: one line.\nseal: two lines.", names)


def test_a_template_answer_that_pastes_result_lines_keeps_the_fixed_answer(changed):
    client = FakeClient(*explain_script(cited_reply((PASTED, [BL_SEAL]))))
    result = engine_for(changed, client).ask("Why is the seal wrong?", "SHP-001")
    assert result["status"] == "answered"
    assert "document: draft_bl" not in result["answer"]["text"]
    assert ask.COPIED_LINES in result["notice"]
    assert len(client.calls) == 2  # NFR-13: router and one answer on the template route


def test_an_answer_cut_at_the_token_limit_is_never_shown(changed):
    cut = cited_reply(("The draft B/L still says RS19", [BL_SEAL]))
    cut.stop_reason = "max_tokens"
    client = FakeClient(*explain_script(cut))
    result = engine_for(changed, client).ask("Why is the seal wrong?", "SHP-001")
    assert result["status"] == "answered" and ask.ANSWER_CUT in result["notice"]
    assert not result["answer"]["text"].endswith("RS19")
    assert len(client.calls) == 2


def router_to_cypher(question="a question"):
    return tool_reply("text_to_cypher", inp=1500, out=25, question=question)


LINE_COUNT = (
    "MATCH (d:Document {key: 'SHP-004/packing_list'})-[:HAS_LINE]->(l:Line {current: true}) "
    "RETURN d.key AS document_key, count(l) AS line_items"
)
LINE_ROW = {"document_key": "SHP-004/packing_list", "line_items": 4}


def fallback_engine(store, script, handler, notices=None):
    client = FakeClient(*script)
    driver = make_driver(handler, notices)
    engine = with_reader(engine_for(store, client), driver)
    return engine, client, driver


@needs_extra
def test_fallback_route_generates_checks_runs_and_answers(pristine):
    engine, client, driver = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(LINE_COUNT, inp=2000, out=60, cache=1500),
            cited_reply(("The SHP-004 packing list has 4 line items.", ["SHP-004/packing_list"])),
        ],
        lambda query: [LINE_ROW],
    )
    result = engine.ask("How many line items does SHP-004's packing list have?", "SHP-004")
    assert (result["status"], result["route"], result["tool"]) == ("answered", "text2cypher", None)
    assert result["arguments"] == {"question": "a question"}
    assert result["cypher"] == LINE_COUNT + " LIMIT 50"  # a missing LIMIT is injected
    assert result["rows"] == [LINE_ROW]
    assert result["node_keys"] == ["SHP-004/packing_list"] and result["path_keys"] == []
    assert result["attempts"] == [{"cypher": result["cypher"], "outcome": "ok", "feedback": ""}]
    (segment,) = result["answer"]["segments"]
    assert segment["cites"] == ["SHP-004/packing_list"]
    assert result["usage"]["cache_read_input_tokens"] == 1500
    assert len(client.calls) == 3
    # the driver saw the pre-flight EXPLAIN and then the statement, each once
    assert driver.queries == ["EXPLAIN " + result["cypher"]] * 2 + [result["cypher"]]
    assert all(q.endswith("LIMIT 50") for q in driver.queries)


@needs_extra
def test_the_generation_prompt_has_schema_examples_rules_and_a_cached_head(pristine):
    engine, client, _ = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(LINE_COUNT),
            cited_reply(("Four.", ["SHP-004/packing_list"])),
        ],
        lambda query: [LINE_ROW],
    )
    engine.ask("How many line items does SHP-004's packing list have?", "SHP-004")
    call = client.calls[1]
    assert call["system"] == ask.GENERATOR_SYSTEM and call["output_config"] == {"effort": "low"}
    head, tail = call["messages"][0]["content"]
    assert head["cache_control"] == {"type": "ephemeral"} and "cache_control" not in tail
    assert "(:Value)" in head["text"] and "DERIVED_FROM" in head["text"]
    assert "Question: Which documents does SHP-001 have?" in head["text"]
    assert "<var>_key" in head["text"]
    assert tail["text"].strip().startswith("=== QUESTION ===\nHow many line items does SHP-004")
    assert "previous statement" not in tail["text"]


@needs_extra
def test_one_repair_after_a_database_error(pristine):
    bad = "MATCH (d:Document) RETURN d.key AS document_key, nonsense(d) AS x"

    def handler(query):
        if "nonsense" in query:
            raise RuntimeError("Unknown function 'nonsense'")
        return [LINE_ROW]

    engine, client, driver = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(bad),
            text_reply(LINE_COUNT),
            cited_reply(("Four line items.", ["SHP-004/packing_list"])),
        ],
        handler,
    )
    result = engine.ask("How many line items does SHP-004's packing list have?", "SHP-004")
    assert result["status"] == "answered"
    first, second = result["attempts"]
    assert first["outcome"] == "error" and "Unknown function 'nonsense'" in first["feedback"]
    assert first["cypher"].startswith("MATCH (d:Document) RETURN d.key AS document_key, nonsense")
    assert second["outcome"] == "ok" and second["cypher"] == result["cypher"]
    # the repair prompt carries the database's own error text and the failed statement
    tail = client.calls[2]["messages"][0]["content"][1]["text"]
    assert "Your previous statement failed." in tail
    assert "Unknown function 'nonsense'" in tail and "nonsense(d)" in tail
    assert len(client.calls) == 4  # router, two attempts, answer


@needs_extra
def test_a_fallback_answer_that_pastes_result_lines_is_asked_for_again(pristine):
    pasted = "Four.\ndocument_key: SHP-004/packing_list\nline_items: 4"
    engine, client, _ = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(LINE_COUNT),
            cited_reply((pasted, ["SHP-004/packing_list"])),
            cited_reply(("The packing list has four line items.", ["SHP-004/packing_list"])),
        ],
        lambda query: [LINE_ROW],
    )
    result = engine.ask("How many line items does SHP-004's packing list have?", "SHP-004")
    assert result["status"] == "answered" and "notice" not in result
    assert result["answer"]["text"] == "The packing list has four line items."
    assert len(client.calls) == 4  # router, one attempt, answer, one more answer
    assert client.calls[3]["messages"][0]["content"][-1]["text"].endswith(ask.COPIED_RETRY)
    assert ask.COPIED_RETRY not in client.calls[2]["messages"][0]["content"][-1]["text"]


@needs_extra
def test_the_answer_retry_never_takes_the_fallback_past_five_calls(pristine):
    def handler(query):
        if "nonsense" in query:
            raise RuntimeError("Unknown function 'nonsense'")
        return [LINE_ROW]

    bad = "MATCH (d:Document) RETURN d.key AS document_key, nonsense(d) AS x"
    pasted = "Four.\ndocument_key: SHP-004/packing_list\nline_items: 4"
    engine, client, _ = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(bad),
            text_reply(bad),
            text_reply(LINE_COUNT),
            cited_reply((pasted, ["SHP-004/packing_list"])),
        ],
        handler,
    )
    result = engine.ask("How many line items does SHP-004's packing list have?", "SHP-004")
    assert len(client.calls) == 5  # router, three attempts, one answer: no retry left
    assert result["status"] == "error" and ask.COPIED_LINES in result["notice"]
    assert result["rows"] == [LINE_ROW]


@needs_extra
def test_repair_after_empty_rows_carries_the_direction_hint_and_unknown_literals(pristine):
    empty = (
        "MATCH (d:Document {type: 'invoice'})-[:HAS_LINE]->(l:Line) "
        "RETURN d.key AS document_key, count(l) AS line_items"
    )

    def handler(query):
        return [] if "'invoice'" in query else [LINE_ROW]

    engine, client, _ = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(empty),
            text_reply(LINE_COUNT),
            cited_reply(("Four.", ["SHP-004/packing_list"])),
        ],
        handler,
    )
    result = engine.ask("How many lines?", "SHP-004")
    assert [a["outcome"] for a in result["attempts"]] == ["empty", "ok"]
    feedback = result["attempts"][0]["feedback"]
    assert "DERIVED_FROM points upstream" in feedback
    assert "type 'invoice' is not in the store" in feedback and "packing_list" in feedback
    tail = client.calls[2]["messages"][0]["content"][1]["text"]
    assert "ran but returned no rows" in tail and feedback in tail


@needs_extra
def test_a_row_of_nothing_counts_as_empty(pristine):
    engine, client, _ = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(LINE_COUNT),
            text_reply(LINE_COUNT),
            text_reply(LINE_COUNT),
        ],
        lambda query: [{"document_key": None, "line_items": None}],
    )
    assert engine.ask("x?", "SHP-004")["status"] == "no_rows"


@needs_extra
def test_three_failed_attempts_end_in_an_error_with_every_attempt(pristine):
    def handler(query):
        raise RuntimeError("syntax error near 'RETURN'")

    engine, client, driver = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(LINE_COUNT),
            text_reply(LINE_COUNT),
            text_reply(LINE_COUNT),
        ],
        handler,
    )
    result = engine.ask("How many line items?", "SHP-004")
    assert result["status"] == "error" and result["route"] == "text2cypher"
    assert len(result["attempts"]) == 3 == ask.MAX_ATTEMPTS
    assert all(a["outcome"] == "error" for a in result["attempts"])
    assert all("syntax error near 'RETURN'" in a["feedback"] for a in result["attempts"])
    assert result["rows"] == [] and result["cypher"] == result["attempts"][-1]["cypher"]
    assert "3 attempts" in result["answer"]["text"] and "syntax error" in result["answer"]["text"]
    assert len(client.calls) == 4  # no answer call
    assert result["usage"]["input_tokens"] == 1500 + 50 * 3


@needs_extra
def test_three_empty_attempts_end_in_no_rows_with_suggestions_and_no_answer_call(pristine):
    engine, client, _ = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(LINE_COUNT),
            text_reply(LINE_COUNT),
            text_reply(LINE_COUNT),
        ],
        lambda query: [],
    )
    result = engine.ask("How many line items does SHP-004's packing list have?", "SHP-004")
    assert result["status"] == "no_rows" and result["rows"] == []
    assert [a["outcome"] for a in result["attempts"]] == ["empty"] * 3
    assert result["answer"]["text"] == ask.NO_ROWS
    assert result["suggestions"]
    assert len(client.calls) == 4


@needs_extra
def test_unknown_labels_and_properties_from_explain_become_repair_feedback(pristine):
    guess = "MATCH (v:Value) RETURN v.key AS value_key, v.nope AS nope"

    def notices(query):
        if "v.nope" in query:
            return [notice("The property key `nope` does not exist in this database. (remedy: x)")]
        return []

    engine, client, driver = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply(guess),
            text_reply(LINE_COUNT),
            cited_reply(("Four.", ["SHP-004/packing_list"])),
        ],
        lambda query: [LINE_ROW],
        notices,
    )
    result = engine.ask("x?", "SHP-004")
    first = result["attempts"][0]
    assert first["outcome"] == "error"
    assert first["feedback"] == "The property key `nope` does not exist in this database."
    assert not any(q == first["cypher"] for q in driver.queries)  # only EXPLAINed, never run


@needs_extra
@pytest.mark.parametrize("statement", [s for s in BAD_STATEMENTS if s.strip()])
def test_a_statement_that_fails_the_filter_never_reaches_the_driver(pristine, statement):
    engine, client, driver = fallback_engine(
        pristine,
        [router_to_cypher(), *[text_reply(statement) for _ in range(ask.MAX_ATTEMPTS)]],
        lambda query: [LINE_ROW],
    )
    result = engine.ask("How many line items?", "SHP-004")
    assert result["status"] == "error"
    assert driver.queries == []  # not even the EXPLAIN
    assert [a["outcome"] for a in result["attempts"]] == ["error"] * ask.MAX_ATTEMPTS
    assert all("safety filter" in a["feedback"] for a in result["attempts"])
    assert not any("CREATE (:X)" in a["feedback"] for a in result["attempts"])


@needs_extra
def test_a_fenced_statement_is_unwrapped_before_the_filter(pristine):
    engine, _, driver = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply("```cypher\n" + LINE_COUNT + "\n```"),
            cited_reply(("Four.", ["SHP-004/packing_list"])),
        ],
        lambda query: [LINE_ROW],
    )
    result = engine.ask("x?", "SHP-004")
    assert result["status"] == "answered" and "```" not in result["cypher"]


@needs_extra
def test_a_write_that_the_planner_reports_is_refused(pristine):
    engine, client, driver = fallback_engine(
        pristine,
        [router_to_cypher(), *[text_reply(LINE_COUNT) for _ in range(3)]],
        lambda query: [LINE_ROW],
    )
    original = driver.execute_query

    def writes(query_=None, *args, **kwargs):
        rows, summary, keys = original(query_, *args, **kwargs)
        if summary is not None:
            summary.query_type = "rw"
        return rows, summary, keys

    driver.execute_query = writes
    result = engine.ask("x?", "SHP-004")
    assert result["status"] == "error"
    assert all("write" in a["feedback"] for a in result["attempts"])
    assert [q for q in driver.queries if not q.startswith("EXPLAIN")] == []


@needs_extra
def test_a_failed_model_call_during_generation_stops_the_loop(pristine):
    engine, client, driver = fallback_engine(
        pristine, [router_to_cypher(), RuntimeError(f"down {SECRET}")], lambda q: [LINE_ROW]
    )
    result = engine.ask("x?", "SHP-004")
    assert result["status"] == "error"
    assert result["answer"]["text"] == "The model call failed (RuntimeError)."
    assert SECRET not in json.dumps(result) and driver.queries == []


@needs_extra
def test_the_answer_failing_on_the_fallback_keeps_the_rows(pristine):
    engine, client, _ = fallback_engine(
        pristine,
        [router_to_cypher(), text_reply(LINE_COUNT), RuntimeError("down")],
        lambda q: [LINE_ROW],
    )
    result = engine.ask("x?", "SHP-004")
    assert result["status"] == "error" and result["rows"] == [LINE_ROW]
    assert result["answer"]["text"] == "1 rows were found, but the model could not write an answer."


@needs_extra
def test_rows_beyond_the_cap_are_cut_and_the_model_is_told(pristine):
    rows = [{"value_key": f"SHP-001/draft_bl/vessel@{i}", "n": i} for i in range(80)]
    engine, client, _ = fallback_engine(
        pristine,
        [
            router_to_cypher(),
            text_reply("MATCH (v:Value) RETURN v.key AS value_key"),
            cited_reply(("Many.", ["SHP-001/draft_bl/vessel@1"])),
        ],
        lambda q: rows,
    )
    result = engine.ask("x?", "SHP-001")
    assert len(result["rows"]) == ask.MAX_ROWS == 50
    blocks = blocks_of(client.calls[2])
    assert len([b for b in blocks if b["type"] == "search_result"]) == ask.MAX_CITED_ROWS == 40
    assert "Only the first 40 of 50 rows" in blocks[-1]["text"]


def test_the_fallback_without_the_extra_says_so(pristine, monkeypatch):
    monkeypatch.setitem(sys.modules, "neo4j_graphrag.retrievers", None)
    client = FakeClient(router_to_cypher())
    result = engine_for(pristine, client).ask("x?", "SHP-004")
    assert result["status"] == "error" and "requirements-ask.txt" in result["answer"]["text"]


@needs_extra
def test_a_reader_that_cannot_start_is_an_error_not_a_crash(pristine, monkeypatch):
    def fail(path):
        raise ask.AskError("Relate CLI not found; install Relate 1.5.0 and add it to PATH.")

    monkeypatch.setattr(ask, "Reader", fail)
    result = engine_for(pristine, FakeClient(router_to_cypher())).ask("x?", "SHP-004")
    assert result["status"] == "error"
    assert "read-only Relate server is not available" in result["answer"]["text"]
    assert "Relate CLI not found" in result["answer"]["text"]


@needs_extra
def test_the_query_timeout_is_attached_to_every_statement():
    seen = []

    class Driver:
        def execute_query(self, *args, **kwargs):
            seen.append((args, kwargs))

    driver = Driver()
    import neo4j

    ask._with_timeout(driver, 20)
    driver.execute_query(query_="MATCH (n) RETURN n", routing_="r")
    driver.execute_query("MATCH (n) RETURN n")
    for args, kwargs in seen:
        query = kwargs.get("query_") or args[0]
        assert isinstance(query, neo4j.Query) and query.timeout == 20
        assert query.text == "MATCH (n) RETURN n"


# --- the Bolt server -------------------------------------------------------------------------


def test_the_launcher_is_read_only_live_loopback_and_without_the_key(monkeypatch, tmp_path):
    seen = {}

    class Process:
        terminated = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout):
            assert timeout == 5

    process = Process()

    def popen(args, **kwargs):
        seen["args"], seen["env"] = args, kwargs["env"]
        return process

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setenv(ask.KEY_ENV, SECRET)
    monkeypatch.setattr(ask, "relate_executable", lambda: "relate")
    monkeypatch.setattr(ask.subprocess, "Popen", popen)
    monkeypatch.setattr(ask.socket, "create_connection", lambda *a, **k: Connection())
    with pytest.raises(RuntimeError), ask.local_bolt(tmp_path):
        raise RuntimeError("failure after startup")
    args = seen["args"]
    assert "--read-only=live" in args and "127.0.0.1" in args
    assert args[args.index("--auth") + 1] == "none"
    assert ask.KEY_ENV not in seen["env"]
    assert process.terminated


@needs_extra
def test_a_reader_registers_for_exit_and_stops_with_the_driver(monkeypatch, tmp_path):
    class Process:
        stopped = False

        def poll(self):
            return 1 if self.stopped else None

        def terminate(self):
            self.stopped = True

        def wait(self, timeout):
            pass

    process = Process()
    monkeypatch.setattr(ask, "start_bolt", lambda path: (process, 4242))
    reader = ask.Reader(tmp_path)
    assert reader in ask._LIVE_READERS and reader.alive()
    ask._stop_live_readers()  # what atexit runs
    assert process.stopped and not reader.alive() and reader not in ask._LIVE_READERS
    reader.stop()  # twice is harmless


def test_close_and_restart_stop_the_reader_and_it_is_not_restarted_after_close(pristine):
    stops = []
    reader = SimpleNamespace(driver=None, alive=lambda: True, stop=lambda: stops.append(1))
    engine = engine_for(pristine, FakeClient())
    engine._reader = reader
    engine.restart_reader()
    assert stops == [1] and engine._reader is None
    engine.restart_reader()  # nothing to stop
    engine._reader = reader
    engine.close()
    engine.close()
    assert stops == [1, 1]
    with pytest.raises(ask.AskError):
        engine._ensure_reader()


def test_a_dead_reader_is_replaced(pristine, monkeypatch):
    dead = SimpleNamespace(driver=None, alive=lambda: False, stop=lambda: None)
    fresh = SimpleNamespace(driver="driver", alive=lambda: True, stop=lambda: None)
    monkeypatch.setattr(ask, "Reader", lambda path: fresh)
    engine = engine_for(pristine, FakeClient())
    engine._reader = dead
    assert engine._ensure_reader() is fresh and engine._ensure_reader() is fresh


# --- real Bolt (needs the Relate binary) -----------------------------------------------------


SEAL_QUERY = (
    "MATCH (:Document {key: 'SHP-001/container_seal_notice'})"
    "-[:STATES]->(v:Value {field: 'seal_no', current: true}) "
    "RETURN v.key AS value_key, v.raw AS raw"
)


@real
def test_real_reader_follows_commits_serves_queries_and_stops_on_close(tmp_path):
    store = build_store(tmp_path / "store")
    text = (FIXTURES / "changes" / "SHP-001.container_seal_notice.txt").read_text(encoding="utf-8")
    script = [
        router_to_cypher(),
        text_reply(SEAL_QUERY),
        cited_reply(("It says RS19252914.", [NOTICE_SEAL_OLD])),
        router_to_cypher(),
        text_reply(SEAL_QUERY),
        cited_reply(("It says RS47882505.", [NOTICE_SEAL_NEW])),
    ]
    engine = engine_for(store, FakeClient(*script))
    try:
        before = engine.ask("What does the seal notice say?", "SHP-001")
        assert before["status"] == "answered", before["answer"]
        assert before["rows"] == [{"value_key": NOTICE_SEAL_OLD, "raw": "RS19252914"}]
        reader = engine._reader
        assert reader.alive()
        receive_change(store, "SHP-001", text, now=lambda: FIXED_AT)
        after = engine.ask("What does the seal notice say now?", "SHP-001")
        # one long-lived server: --read-only=live shows the commit with no restart
        assert engine._reader is reader
        assert after["rows"] == [{"value_key": NOTICE_SEAL_NEW, "raw": "RS47882505"}]
        assert after["node_keys"] == [NOTICE_SEAL_NEW]
    finally:
        engine.close()
        store.close()
    assert reader.process.poll() is not None


@real
def test_real_database_feedback_unknown_property_then_repair(tmp_path):
    store = build_store(tmp_path / "store")
    guess = "MATCH (v:Value {field: 'seal_no'}) RETURN v.key AS value_key, v.sealed AS sealed"
    good = (
        "MATCH (v:Value {field: 'seal_no', current: true}) RETURN v.key AS value_key "
        "ORDER BY value_key LIMIT 3"
    )
    client = FakeClient(
        router_to_cypher(),
        text_reply(guess),
        text_reply(good),
        cited_reply(("Three.", ["SHP-001/commercial_invoice/seal_no@1"])),
    )
    engine = engine_for(store, client)
    try:
        result = engine.ask("Which seal numbers are there?")
    finally:
        engine.close()
        store.close()
    first = result["attempts"][0]
    assert first["outcome"] == "error" and "sealed" in first["feedback"]
    assert result["status"] == "answered" and len(result["rows"]) == 3
    assert result["attempts"][1]["outcome"] == "ok"


@real
def test_real_reader_refuses_a_write_even_if_it_got_past_the_filter(tmp_path):
    import neo4j

    store = build_store(tmp_path / "store")
    engine = engine_for(store, FakeClient())
    try:
        reader = engine._ensure_reader()
        with pytest.raises(Exception, match="(?i)write|read"):
            reader.driver.execute_query(
                "CREATE (n:Hacked {key: 'x'})", routing_=neo4j.RoutingControl.WRITE
            )
        rows = store.read("MATCH (n:Hacked) RETURN count(n) AS n")
        assert rows == [{"n": 0}]
    finally:
        engine.close()
        store.close()


# --- command line ----------------------------------------------------------------------------


def canned_result(**over):
    result = {
        "question": "Why?",
        "ref": "SHP-001",
        "status": "answered",
        "route": "template",
        "tool": "explain_finding",
        "arguments": {},
        "cypher": "MATCH (n) RETURN n",
        "params": {},
        "rows": [{"about": BL_SEAL}],
        "node_keys": [BL_SEAL],
        "path_keys": [],
        "answer": {
            "text": "The draft B/L says X, the notice says Y.",
            "segments": [
                {"text": "The draft B/L says X", "cites": [BL_SEAL]},
                {"text": ", the notice says Y.", "cites": [NOTICE_SEAL_NEW, BL_SEAL]},
            ],
        },
        "attempts": [],
        "model": "claude-haiku-5-5",
        "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 7},
        "elapsed_ms": 1234,
    }
    result.update(over)
    return result


def test_the_answer_is_printed_with_numbered_markers_and_a_key_list():
    from shipset.cli import render_ask

    text = render_ask(canned_result())
    assert "Route: template (explain_finding)" in text
    assert "Cypher:\nMATCH (n) RETURN n" in text
    assert "Rows (1):" in text
    assert "The draft B/L says X[1], the notice says Y.[2][1]" in text
    assert f"Sources:\n[1] {BL_SEAL}\n[2] {NOTICE_SEAL_NEW}" in text
    assert "Usage: claude-haiku-5-5, 10 in, 5 out, 7 cached, 1234 ms" in text
    assert "Attempts:" not in text


def test_a_repaired_fallback_prints_its_attempts():
    from shipset.cli import render_ask

    attempts = [
        {"cypher": "MATCH (a) RETURN a.x", "outcome": "error", "feedback": "no property x"},
        {"cypher": "MATCH (a) RETURN a.key", "outcome": "ok", "feedback": ""},
    ]
    text = render_ask(canned_result(route="text2cypher", tool=None, attempts=attempts))
    assert "Route: text2cypher (1 repair)" in text
    assert "Attempts:\n1. error: MATCH (a) RETURN a.x\n   no property x\n2. ok:" in text


def test_the_states_without_an_answer_print_calmly():
    from shipset.cli import render_ask

    text = render_ask(
        canned_result(
            status="out_of_scope",
            route="refused",
            tool=None,
            cypher="",
            rows=[],
            answer={
                "text": ask.OUT_OF_SCOPE,
                "segments": [{"text": ask.OUT_OF_SCOPE, "cites": []}],
            },
            suggestions=[{"text": "Is SHP-001 ready to present?", "tool": "readiness"}],
            usage={"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0},
            model=None,
        )
    )
    assert "Route: refused" in text and "Status: out_of_scope" in text
    assert ask.OUT_OF_SCOPE in text and "Try:\n- Is SHP-001 ready to present?" in text
    assert "Usage:" not in text and "Sources:" not in text


def test_missing_key_is_one_line(monkeypatch, capsys):
    from shipset.cli import main

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(ask, "_missing_extra", lambda: False)
    assert main(["ask", "question"]) == 2
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1 and "ANTHROPIC_API_KEY" in err


def test_missing_extras_is_one_line(monkeypatch, capsys):
    from shipset.cli import main

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-for-test")
    monkeypatch.setitem(sys.modules, "anthropic", None)
    assert main(["ask", "question"]) == 2
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1 and "requirements-ask.txt" in err


class StubEngine:
    created = []

    def __init__(self, store, path, **kw):
        self.store, self.path, self.asked, self.closed = store, path, [], False
        self.mode = kw["mode"]
        StubEngine.created.append(self)

    def ask(self, question, ref=None, *, on_event=None):
        self.asked.append((question, ref))
        if on_event:
            on_event({"type": "plan", "turn": 1, "text": "I’ll look up the seal."})
            on_event({
                "type": "step_end", "turn": 1, "tool": "explain_finding",
                "arguments": {"finding_key": SEAL_FINDING}, "status": "ok", "row_count": 1,
                "ms": 15,
            })
        return canned_result(question=question, ref=ref)

    def close(self):
        self.closed = True


@pytest.fixture
def cli_ready(monkeypatch):
    StubEngine.created = []
    monkeypatch.setattr(ask, "status", lambda: {"available": True, "reason": "ok"})
    monkeypatch.setattr(ask, "AskEngine", StubEngine)
    return ROOT / "data" / "store"


def test_cli_prints_the_answer_and_closes_the_engine(cli_ready, capsys):
    from shipset.cli import main

    assert main(["ask", "Why?", "--ref", "SHP-001"]) == 0
    out = capsys.readouterr().out
    assert "The draft B/L says X[1]" in out
    assert out.index("Turn 1 plan") < out.index("Turn 1 explain_finding") < out.index("Route:")
    assert "ok, 1 rows, 15 ms" in out
    (engine,) = StubEngine.created
    assert engine.mode == "agent"
    assert engine.asked == [("Why?", "SHP-001")] and engine.closed
    assert Path(engine.path) == cli_ready


def test_cli_json_prints_the_ask_json(cli_ready, capsys):
    from shipset.cli import main

    assert main(["ask", "Why?", "--json", "--store", str(cli_ready)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["question"] == "Why?" and printed["ref"] is None
    assert list(printed)[:3] == ["question", "ref", "status"]


def test_cli_accepts_router_mode_without_agent_trace(cli_ready, capsys):
    from shipset.cli import main

    assert main(["ask", "Why?", "--mode", "router"]) == 0
    assert StubEngine.created[0].mode == "router"
    assert capsys.readouterr().out.startswith("Route:")


def test_cli_exit_codes(cli_ready, capsys, monkeypatch, tmp_path):
    from shipset.cli import main

    def failing(self, question, ref=None, *, on_event=None):
        return canned_result(status="error", answer={"text": "boom", "segments": []})

    monkeypatch.setattr(StubEngine, "ask", failing)
    assert main(["ask", "Why?"]) == 1
    assert main(["ask", "Why?", "--store", str(tmp_path / "missing")]) == 2
    assert len(capsys.readouterr().err.splitlines()) == 1

    def unavailable(self, question, ref=None, *, on_event=None):
        raise ask.AskUnavailable("no_key")

    monkeypatch.setattr(StubEngine, "ask", unavailable)
    assert main(["ask", "Why?"]) == 2
