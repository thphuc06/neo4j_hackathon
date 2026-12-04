"""Email extraction (SPEC 7.12): schema, fake-client runs on the fixture emails, and the
deterministic validation that runs after the model. No test calls a network API."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from shipset import extract
from shipset.extract import ExtractError, ExtractUnavailable, extract_change, validate_extraction
from shipset.ingest import ingest_fixtures
from shipset.store import GraphStore

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "fixtures"
EMAILS = FIXTURES / "emails"
EXPECTED = json.loads((EMAILS / "expected.json").read_text(encoding="utf-8"))["emails"]
SECRET = "sk-ant-test-secret-do-not-leak"


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    """A store built from the committed fixtures; extraction only reads it."""
    s = GraphStore(str(tmp_path_factory.mktemp("extract") / "store"))
    s.apply_schema()
    ingest_fixtures(s, FIXTURES)
    yield s
    s.close()


def answer(**overrides):
    """A model answer with nothing in it, overridden per test."""
    base = {
        "shipment_ref": "SHP-001",
        "document_type": "container_seal_notice",
        "changes": [],
        "line_changes": [],
        "unclear": [],
    }
    base.update(overrides)
    return base


def response(data, *, stop_reason="end_turn", usage=(120, 45)):
    """What ``messages.create`` returns: a thinking block, then the JSON text block."""
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking"),
            SimpleNamespace(type="text", text=json.dumps(data)),
        ],
        stop_reason=stop_reason,
        usage=SimpleNamespace(
            input_tokens=usage[0], output_tokens=usage[1], cache_read_input_tokens=0
        ),
    )


class FakeClient:
    """A client whose ``messages.create`` returns a canned response and records the call."""

    def __init__(self, reply=None, error=None):
        self.calls = []
        self.reply = reply
        self.error = error
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.reply


def email(name):
    return (EMAILS / name).read_text(encoding="utf-8")


def validate(graph, text, data, ref="SHP-001"):
    return validate_extraction(graph, ref, text, data)


# --- Fixture emails with a fake client -------------------------------------------------------


def projection(result):
    """The Extract JSON fields that expected.json states."""
    return {
        "ref": result["ref"],
        "model_ref": result["model_ref"],
        "document_type": result["document_type"],
        "proposals": [
            {k: p[k] for k in ("field", "current_raw", "new_raw", "status")}
            for p in result["proposals"]
        ],
        "lines": [
            {k: x[k] for k in ("no", "current_raw", "new_raw", "changed", "status")}
            for x in result["lines"]
        ],
        "unclear": result["unclear"],
    }


@pytest.mark.parametrize("case", EXPECTED, ids=lambda c: c["file"])
def test_fixture_email_gives_the_expected_proposals(graph, case):
    client = FakeClient(response(case["model_response"]))
    result = extract_change(graph, case["ref"], email(case["file"]), client=client)
    assert projection(result) == case["expected"]
    assert result["model"] == "claude-sonnet-5-5"
    assert result["usage"] == {
        "input_tokens": 120,
        "output_tokens": 45,
        "cache_read_input_tokens": 0,
    }
    for item in result["proposals"] + result["lines"]:
        assert item["status"] in extract.STATUSES
        assert item["message"]
        assert set(item) >= {"quote", "status"}


def test_expected_json_covers_five_emails_and_every_file_in_the_folder():
    files = sorted(p.name for p in EMAILS.glob("*.txt"))
    assert len(files) == 5
    assert sorted(c["file"] for c in EXPECTED) == files


def test_expected_json_has_a_not_grounded_and_an_already_current_case():
    statuses = {p["status"] for c in EXPECTED for p in c["expected"]["proposals"]}
    assert {"proposed", "already_current", "not_grounded"} <= statuses


def test_dropped_item_is_the_invented_quote_in_the_seal_email(graph):
    case = EXPECTED[0]
    result = extract_change(
        graph, case["ref"], email(case["file"]), client=FakeClient(response(case["model_response"]))
    )
    dropped = [p for p in result["proposals"] if p["status"] == "not_grounded"]
    assert [p["field"] for p in dropped] == ["container_no"]
    assert dropped[0]["message"] == extract.MSG_NOT_GROUNDED


def test_the_call_asks_for_structured_output_with_low_effort(graph):
    case = EXPECTED[0]
    client = FakeClient(response(case["model_response"]))
    text = email(case["file"])
    extract_change(graph, case["ref"], text, client=client)
    (call,) = client.calls
    refs = [f"SHP-00{n}" for n in range(1, 7)]
    assert call["model"] == "claude-sonnet-5-5"
    assert call["thinking"] == {"type": "between_tools"}
    assert call["output_config"] == {
        "format": {"type": "json_schema", "schema": extract.build_schema(refs)},
        "effort": "low",
    }
    assert call["system"] == extract.SYSTEM_PROMPT
    (turn,) = call["messages"]
    assert turn["role"] == "user" and text.strip() in turn["content"]
    assert text.strip() not in call["system"]
    assert "SHP-001" in json.dumps(call["output_config"])  # refs come from the store


def test_the_page_ref_is_not_sent_to_the_model_as_a_hint(graph):
    client = FakeClient(response(answer(shipment_ref="unknown")))
    extract_change(graph, "SHP-006", "hello there, nothing new", client=client)
    user_turn = client.calls[0]["messages"][0]["content"]
    assert "SHP-006" not in user_turn and "SHP-006" not in client.calls[0]["system"]


def test_model_can_be_chosen_by_argument_and_environment(graph, monkeypatch):
    client = FakeClient(response(answer()))
    extract_change(graph, "SHP-001", "hi", client=client, model="claude-test-1")
    assert client.calls[0]["model"] == "claude-test-1"
    monkeypatch.setenv("SHIPSET_ASK_MODEL", "claude-other-2")
    result = extract_change(graph, "SHP-001", "hi", client=client)
    assert client.calls[1]["model"] == "claude-other-2" and result["model"] == "claude-other-2"


# --- The schema ------------------------------------------------------------------------------


def objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for value in node.values():
            yield from objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from objects(value)


def test_schema_matches_spec_7_12():
    schema = extract.build_schema(["SHP-001", "SHP-002"])
    props = schema["properties"]
    assert list(props) == ["shipment_ref", "document_type", "changes", "line_changes", "unclear"]
    assert props["shipment_ref"]["enum"] == ["SHP-001", "SHP-002", "unknown"]
    assert props["document_type"]["enum"] == [
        "booking_confirmation",
        "container_seal_notice",
        "loading_tally",
        "sales_contract",
    ]
    change = props["changes"]["items"]["properties"]
    assert list(change) == ["field", "new_raw", "quote"]
    assert change["field"]["enum"] == list(extract.m.CANONICAL_FIELDS)
    line = props["line_changes"]["items"]["properties"]
    assert line["no"] == {"type": "integer"}
    assert list(line) == ["no", "cartons", "net_kg", "gross_kg", "quote"]
    assert props["unclear"] == {"type": "array", "items": {"type": "string"}}


def test_every_schema_object_is_closed_and_fully_required():
    found = list(objects(extract.build_schema(["SHP-001"])))
    assert len(found) == 3
    for node in found:
        assert node["additionalProperties"] is False
        assert node["required"] == list(node["properties"])


def test_schema_has_no_nulls_and_is_json_serialisable():
    text = json.dumps(extract.build_schema(["SHP-001"]))
    assert "null" not in text


def test_system_prompt_names_the_four_documents_and_their_fields():
    from shipset import labels

    prompt = extract.SYSTEM_PROMPT
    for doc_type in extract.SOURCE_TYPES:
        assert doc_type in prompt
        for field in labels.fields_of(doc_type):
            assert field in prompt, (doc_type, field)
    assert "verbatim" in prompt and "unclear" in prompt


# --- Quote grounding (no model) --------------------------------------------------------------


def test_quote_matching_ignores_whitespace_layout_and_case():
    text = "so the new seal is\nRS47882505, the\told seal"
    assert extract.quote_in_email("SO THE NEW SEAL IS RS47882505", text)
    assert extract.quote_in_email("  the new   seal is rs47882505 ", text)
    assert not extract.quote_in_email("the new seal is RS47882506", text)


def test_an_empty_quote_is_never_grounded():
    assert not extract.quote_in_email("", "anything")
    assert not extract.quote_in_email("   \n ", "anything")


def test_a_quote_not_in_the_email_is_not_grounded(graph):
    text = email("SHP-001.seal.txt")
    result = validate(
        graph,
        text,
        answer(changes=[{"field": "seal_no", "new_raw": "RS1", "quote": "seal is RS1"}]),
    )
    (item,) = result["proposals"]
    assert item["status"] == "not_grounded"
    assert item["current_raw"] == "RS19252914"


def test_grounding_comes_before_the_field_check(graph):
    result = validate(
        graph,
        "text",
        answer(changes=[{"field": "vessel", "new_raw": "X", "quote": "not there"}]),
    )
    assert result["proposals"][0]["status"] == "not_grounded"


# --- Field belongs to the document -----------------------------------------------------------


def test_a_field_the_document_does_not_state_is_invalid(graph):
    text = "vessel changed to MEKONG DAWN"
    result = validate(
        graph,
        text,
        answer(changes=[{"field": "vessel", "new_raw": "MEKONG DAWN", "quote": text}]),
    )
    (item,) = result["proposals"]
    assert item["status"] == "invalid"
    assert item["current_raw"] == ""
    assert "does not state" in item["message"]


def test_a_field_that_is_not_canonical_is_invalid(graph):
    text = "freight rate is 3 dollars"
    result = validate(
        graph,
        text,
        answer(changes=[{"field": "freight_rate", "new_raw": "3", "quote": text}]),
    )
    assert result["proposals"][0]["status"] == "invalid"


# --- Normalisation ---------------------------------------------------------------------------


def test_a_value_that_does_not_normalise_is_invalid(graph):
    text = "ETD moves to next tuesday"
    result = validate(
        graph,
        text,
        answer(
            document_type="booking_confirmation",
            shipment_ref="SHP-002",
            changes=[{"field": "etd", "new_raw": "next tuesday", "quote": text}],
        ),
        ref="SHP-002",
    )
    (item,) = result["proposals"]
    assert item["status"] == "invalid"
    assert item["current_raw"] == "14 NOV 2026"
    assert "cannot be read" in item["message"]


def test_an_empty_value_is_invalid(graph):
    text = "the seal changed"
    result = validate(
        graph,
        text,
        answer(changes=[{"field": "seal_no", "new_raw": "  ", "quote": text}]),
    )
    assert result["proposals"][0]["status"] == "invalid"


def test_a_value_that_normalises_to_nothing_is_invalid(graph):
    text = "vessel is ???"
    result = validate(
        graph,
        text,
        answer(
            document_type="booking_confirmation",
            changes=[{"field": "vessel", "new_raw": "???", "quote": text}],
        ),
    )
    assert result["proposals"][0]["status"] == "invalid"


def test_same_norm_in_another_format_is_already_current(graph):
    text = "seal: rs 19252914 stays"
    result = validate(
        graph,
        text,
        answer(changes=[{"field": "seal_no", "new_raw": "rs 19252914", "quote": text}]),
    )
    (item,) = result["proposals"]
    assert item["status"] == "already_current"
    assert item["current_raw"] == "RS19252914"
    assert item["new_raw"] == "rs 19252914"


def test_date_in_another_format_is_compared_by_norm(graph):
    text = "ETD 2026-11-14"
    result = validate(
        graph,
        text,
        answer(
            document_type="booking_confirmation",
            changes=[{"field": "etd", "new_raw": "2026-11-14", "quote": text}],
        ),
        ref="SHP-002",
    )
    assert result["proposals"][0]["status"] == "already_current"


def test_a_field_given_twice_is_proposed_once(graph):
    text = "seal RS11112222 or maybe RS33334444"
    changes = [
        {"field": "seal_no", "new_raw": "RS11112222", "quote": "seal RS11112222"},
        {"field": "seal_no", "new_raw": "RS33334444", "quote": "RS33334444"},
    ]
    result = validate(graph, text, answer(changes=changes))
    assert [p["status"] for p in result["proposals"]] == ["proposed", "invalid"]
    assert "more than once" in result["proposals"][1]["message"]


# --- Shipment ref ----------------------------------------------------------------------------


def test_the_page_ref_wins_and_a_mismatch_is_reported(graph):
    text = "SHP-005 seal is now RS30417766"
    result = validate(
        graph,
        text,
        answer(
            shipment_ref="SHP-005",
            changes=[{"field": "seal_no", "new_raw": "RS30417766", "quote": text}],
        ),
    )
    assert result["ref"] == "SHP-001" and result["model_ref"] == "SHP-005"
    assert result["proposals"][0]["current_raw"] == "RS19252914"  # SHP-001's value
    assert result["unclear"] == [
        "The email mentions SHP-005, but it was pasted into SHP-001; "
        "proposals are checked against SHP-001."
    ]


@pytest.mark.parametrize("model_ref", ["SHP-001", "unknown", ""])
def test_same_or_unknown_model_ref_is_no_mismatch(graph, model_ref):
    result = validate(graph, "text", answer(shipment_ref=model_ref))
    assert result["unclear"] == []


def test_model_unclear_notes_follow_the_mismatch_note(graph):
    result = validate(
        graph, "text", answer(shipment_ref="SHP-002", unclear=["  unsure  ", "", 3, "two"])
    )
    assert result["unclear"][1:] == ["unsure", "two"]
    assert result["unclear"][0].startswith("The email mentions SHP-002")


def test_unknown_page_ref_is_a_value_error_before_any_model_call(graph):
    client = FakeClient(response(answer()))
    with pytest.raises(ValueError, match="SHP-999"):
        extract_change(graph, "SHP-999", "hello", client=client)
    assert client.calls == []


@pytest.mark.parametrize("text", ["", "  \n\t ", "x" * (extract.MAX_EMAIL_CHARS + 1)])
def test_empty_or_oversized_email_never_reaches_the_model(graph, text):
    client = FakeClient(response(answer()))
    with pytest.raises(ValueError):
        extract_change(graph, "SHP-001", text, client=client)
    assert client.calls == []


def test_a_document_that_a_supplier_cannot_change_is_refused(graph):
    with pytest.raises(ExtractError, match="cannot change"):
        validate(graph, "text", answer(document_type="draft_bl"))


# --- Line changes ----------------------------------------------------------------------------

TALLY_QUOTE = "line 1 is 160 cartons, net 1,600, gross 1,720"


def tally(graph, lines, text=TALLY_QUOTE):
    return validate(
        graph,
        text,
        answer(document_type="loading_tally", shipment_ref="SHP-004", line_changes=lines),
        ref="SHP-004",
    )


def line(**overrides):
    base = {"no": 1, "cartons": "160", "net_kg": "1,600", "gross_kg": "1,720", "quote": TALLY_QUOTE}
    base.update(overrides)
    return base


def test_a_line_change_is_checked_against_the_current_line(graph):
    (item,) = tally(graph, [line()])["lines"]
    assert item["status"] == "proposed"
    assert item["current_raw"] == {"cartons": "120", "net_kg": "1200.00", "gross_kg": "1290.00"}
    assert item["changed"] == ["cartons", "net_kg", "gross_kg"]


def test_a_line_change_states_only_some_figures(graph):
    (item,) = tally(graph, [line(net_kg="", gross_kg="")])["lines"]
    assert item["status"] == "proposed"
    assert item["changed"] == ["cartons"]
    assert item["new_raw"] == {"cartons": "160", "net_kg": "1200.00", "gross_kg": "1290.00"}


def test_a_line_with_the_current_figures_is_already_current(graph):
    (item,) = tally(graph, [line(cartons="120", net_kg="1,200", gross_kg="1290 kg")])["lines"]
    assert item["status"] == "already_current"
    assert item["changed"] == []


def test_a_line_quote_must_be_in_the_email(graph):
    (item,) = tally(graph, [line(quote="not in the email")])["lines"]
    assert item["status"] == "not_grounded"


def test_a_line_that_does_not_exist_is_invalid(graph):
    (item,) = tally(graph, [line(no=9)])["lines"]
    assert item["status"] == "invalid"
    assert "no line 9" in item["message"]


def test_a_line_with_no_figures_is_invalid(graph):
    (item,) = tally(graph, [line(cartons="", net_kg="", gross_kg="")])["lines"]
    assert item["status"] == "invalid"


def test_a_line_figure_that_does_not_normalise_is_invalid(graph):
    (item,) = tally(graph, [line(net_kg="lots")])["lines"]
    assert item["status"] == "invalid"
    assert "net kg" in item["message"]


def test_the_same_line_twice_is_proposed_once(graph):
    first, second = tally(graph, [line(), line(cartons="170")])["lines"]
    assert (first["status"], second["status"]) == ("proposed", "invalid")


def test_a_document_without_lines_rejects_line_changes(graph):
    result = validate(graph, TALLY_QUOTE, answer(line_changes=[line()]))
    (item,) = result["lines"]
    assert item["status"] == "invalid"
    assert "no line items" in item["message"]


def test_model_output_with_wrong_types_is_tolerated(graph):
    data = answer(changes=["x", {"field": 5, "new_raw": None, "quote": None}], line_changes=3)
    result = validate(graph, "text", data)
    assert [p["status"] for p in result["proposals"]] == ["not_grounded"]
    assert result["lines"] == []


# --- Reading the model response --------------------------------------------------------------


def test_text_blocks_are_joined_and_thinking_is_skipped(graph):
    result = extract_change(graph, "SHP-001", "hi", client=FakeClient(response(answer())))
    assert result["proposals"] == [] and result["lines"] == []


@pytest.mark.parametrize(
    "stop_reason, text",
    [("refusal", "{}"), ("max_tokens", "{}"), ("end_turn", "not json"), ("end_turn", "[1]")],
)
def test_unusable_responses_raise_a_safe_error(graph, stop_reason, text):
    reply = SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason, usage=None
    )
    with pytest.raises(ExtractError) as info:
        extract_change(graph, "SHP-001", "hi", client=FakeClient(reply))
    assert not isinstance(info.value, ExtractUnavailable)


def test_a_failed_call_names_the_error_class_and_nothing_else(graph, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)

    class ApiBoom(Exception):
        status_code = 529

    client = FakeClient(error=ApiBoom(f"bad request with {SECRET}"))
    with pytest.raises(ExtractError) as info:
        extract_change(graph, "SHP-001", "hi", client=client)
    assert str(info.value) == "The model call failed (ApiBoom 529)."
    assert SECRET not in repr(info.value) and info.value.__cause__ is None


def test_missing_usage_is_zero(graph):
    reply = response(answer())
    reply.usage = None
    result = extract_change(graph, "SHP-001", "hi", client=FakeClient(reply))
    assert result["usage"] == {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_input_tokens": 0,
    }


def test_extraction_writes_nothing(graph):
    before = graph.read("MATCH (n) RETURN count(n) AS n")
    for case in EXPECTED:
        client = FakeClient(response(case["model_response"]))
        extract_change(graph, case["ref"], email(case["file"]), client=client)
    assert graph.read("MATCH (n) RETURN count(n) AS n") == before


# --- Status and the optional import ----------------------------------------------------------


def fake_anthropic(monkeypatch, created=None):
    """Install a stand-in ``anthropic`` module whose ``Anthropic`` builds ``created``."""
    module = types.ModuleType("anthropic")

    def anthropic_client(**kwargs):
        if created is not None:
            created.append(kwargs)
        return FakeClient(response(answer()))

    module.Anthropic = anthropic_client
    monkeypatch.setitem(sys.modules, "anthropic", module)


def block_anthropic(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)  # import raises ImportError


def test_status_without_the_extra(monkeypatch):
    block_anthropic(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    state = extract.status()
    assert state == {
        "available": False,
        "reason": "no_extra",
        "model": "claude-sonnet-5-5",
        "provider": "Anthropic",
    }


@pytest.mark.parametrize("key", [None, "", "   "])
def test_status_without_a_key(monkeypatch, key):
    fake_anthropic(monkeypatch)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    if key is not None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    state = extract.status()
    assert state["available"] is False and state["reason"] == "no_key"


def test_status_ok_never_contains_the_key(monkeypatch):
    fake_anthropic(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    monkeypatch.delenv("SHIPSET_ASK_MODEL", raising=False)
    state = extract.status()
    assert state["available"] is True and state["reason"] == "ok"
    assert SECRET not in json.dumps(state)


def test_status_model_follows_the_environment(monkeypatch):
    block_anthropic(monkeypatch)
    monkeypatch.setenv("SHIPSET_ASK_MODEL", "claude-other-2")
    assert extract.status()["model"] == "claude-other-2"
    monkeypatch.setenv("SHIPSET_ASK_MODEL", "  ")
    assert extract.status()["model"] == "claude-sonnet-5-5"


@pytest.mark.parametrize("missing", ["no_extra", "no_key"])
def test_extract_change_without_a_client_raises_unavailable(graph, monkeypatch, missing):
    if missing == "no_extra":
        block_anthropic(monkeypatch)
        monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    else:
        fake_anthropic(monkeypatch)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ExtractUnavailable) as info:
        extract_change(graph, "SHP-001", "hi")
    assert info.value.reason == missing
    assert SECRET not in str(info.value)


def test_a_real_client_is_built_only_when_none_is_given(graph, monkeypatch):
    created = []
    fake_anthropic(monkeypatch, created)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    injected = FakeClient(response(answer()))
    extract_change(graph, "SHP-001", "hi", client=injected)
    assert created == []
    extract_change(graph, "SHP-001", "hi")
    assert created == [
        {
            "api_key": SECRET,
            "base_url": "https://api.anthropic.com",
            "timeout": 30.0,
            "max_retries": 0,
        }
    ]


def test_importing_the_module_does_not_import_anthropic():
    code = (
        "import sys; sys.modules['anthropic'] = None\n"
        "import shipset.extract as e\n"
        "print(e.status()['reason'])\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, cwd=str(REPO), check=True
    )
    assert done.stdout.strip() == "no_extra"
    clean = "import sys, shipset.extract; print('anthropic' in sys.modules)"
    done = subprocess.run(
        [sys.executable, "-c", clean], capture_output=True, text=True, cwd=str(REPO), check=True
    )
    assert done.stdout.strip() == "False"  # status() was not called, so nothing imported it


def test_no_module_imports_extract_at_module_level():
    offenders = []
    for path in sorted((REPO / "shipset").glob("*.py")):
        if path.name == "extract.py":
            continue
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                names = [base] + [f"{base}.{a.name}" for a in node.names]
            if any(n in ("shipset.extract", "extract") for n in names):
                offenders.append(path.name)
    assert offenders == []


# --- Command line ----------------------------------------------------------------------------


def test_main_prints_extract_json_for_every_email(tmp_path, monkeypatch, capsys):
    store_path = tmp_path / "copy"
    s = GraphStore(str(store_path))
    s.apply_schema()
    ingest_fixtures(s, FIXTURES)
    s.close()
    by_text = {email(c["file"]).strip(): c["model_response"] for c in EXPECTED}

    class Router(FakeClient):
        def _create(self, **kwargs):
            content = kwargs["messages"][0]["content"]
            for text, reply in by_text.items():
                if text in content:
                    return response(reply)
            raise AssertionError("unknown email")

    monkeypatch.setattr(extract, "status", lambda: {"available": True, "reason": "ok"})
    monkeypatch.setattr(extract, "_build_client", lambda: Router())
    assert extract.main(["--store", str(store_path), "--all"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert list(printed) == [c["file"] for c in EXPECTED]
    assert printed["SHP-001.seal.txt"]["proposals"][0]["new_raw"] == "RS47882505"


def test_main_exits_2_with_one_line_when_unavailable(tmp_path, monkeypatch, capsys):
    block_anthropic(monkeypatch)
    assert extract.main(["--store", str(tmp_path / "none"), "--all"]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.count("\n") == 1
