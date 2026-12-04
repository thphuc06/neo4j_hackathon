"""Score the real Ask engine with scripted or live model calls (SPEC 10.5)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import statistics
import sys
import tempfile
import time
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from shipset.ask_tools import BOOKING_VESSELS, TOOLS, row_keys, run_tool
from shipset.change import receive_change
from shipset.evaluate import format_table
from shipset.store import GraphStore

ROOT = Path(__file__).resolve().parent.parent
CASE_FILE = ROOT / "fixtures" / "ask_eval.json"
SCENARIO = CASE_FILE.parent / "changes" / "SHP-001.container_seal_notice.txt"
COMMITTED_SNAPSHOT = ROOT / "data" / "store" / "graph.json"
LOCK_NAMES = (".relate.lock", ".relate.writer")
CHANGE_TIME = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
MODES = ("agent", "router")
KINDS = ("template", "fallback", "multi_step", "out_of_scope", "no_rows")
REFUSALS = ("out_of_scope", "no_rows")
DEFAULT_MODEL = "claude-sonnet-5-5"
PRICES = {DEFAULT_MODEL: (2.0, 10.0, 0.10), "claude-haiku-5-5": (0.10, 0.50, 0.01)}
TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_input_tokens")
MINIMUM_EXECUTION = {"template": .95, "fallback": .80, "multi_step": .80}
AGENT_BUDGET = (6, 16)
ROUTER_BUDGET = {"text2cypher": 5, "template": 2, "refused": 2}
LIVE_COST_TARGET = 3.0
LIVE_START = "Live Ask cost target is under US$3 for both modes. Model {model}."
LIVE_TOTAL = "Estimated total model cost {cost}."
PLAN_TEXT = "I will check the shipment records."
SCRIPT_ANSWER = "The graph returned the requested evidence."
SCRIPT_FACTS = "The returned evidence includes {values}."
SCRIPT_EMPTY = "The query returned no evidence."
SCRIPT_REFUSAL = "The request is outside the shipment graph."
SCRIPT_PURPOSE = "Read the requested shipment records."
FIXED_REFUSALS = {
    "no_rows": "The graph has no rows for this question.",
    "out_of_scope": (
        "This question is outside what the graph can answer. Try one of the suggested questions."
    ),
}
TEMPLATE_NAMES = frozenset(tool.name for tool in TOOLS)

IDS = re.compile(
    r"\b(?:SHP-\d{3}|CHG-\d{4}|RS[ -]?\d{8}|[A-Z]{3}[UJZ][ -]?\d{6}[ -]?\d)\b", re.I
)
NUMBER = re.compile(
    r"(?<![\w.])[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\w|\.\d)"
)
UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
WORDS = {**dict(zip(UNITS, range(20))), **dict(zip(TENS, range(20, 100, 10)))}
SCALES = {"hundred": 100, "thousand": 1000, "million": 1000000}
WORD = "|".join((*WORDS, *SCALES))
NUMBER_WORDS = re.compile(rf"\b(?:{WORD})(?:(?:[- ]| and )(?:{WORD}))*\b", re.I)
VESSEL_CUE = re.compile(
    r"\b(?:[Mm]/[Vv]\s+|(?:[Vv]essel|[Aa]board|[Oo]n board)[: ]+)"
    r"([A-Z][A-Za-z]*(?:[ -][A-Z][A-Za-z]*){0,3})\b"
)
CAPITALIZED_NAME = re.compile(r"\b[A-Z]{2,}(?:[ -][A-Z]{2,}){1,3}\b")
BULLET = re.compile(r"(?m)^[ \t]*(?:[-*]|\d+[.)])[ \t]+")
SENTENCE = re.compile(
    r"(?<!\b[eEiI]\.[gGeE])(?<!\b[Vv]s)(?<!\b[Ll]td)(?<!\b[Ii]nc)(?<=[.!?])(?=\s|$)"
)
LIST_BREAK = re.compile(r"\n(?=[ \t]*(?:[-*] |\d+[.)] |\n))")


def load_items() -> list[dict]:
    """Read the evaluation fixtures in their published order."""
    return json.loads(CASE_FILE.read_text(encoding="utf-8"))


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _snapshot(path, *, open_store=False):
    files = {}
    for p in path.rglob("*"):
        if not p.is_file():
            continue
        try:
            files[p.relative_to(path).as_posix()] = _digest(p)
        except PermissionError:
            # Windows prevents a second handle reading a locked file. The closed snapshots
            # cover those files, and the open snapshots catch changes erased on close.
            if not open_store or p.name not in LOCK_NAMES:
                raise
    return files


def _changed(before, after):
    return {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}


def _copy_store_file(source, destination):
    # A running writer may lock its empty marker on Windows. Recreate that empty file in
    # the copy, while carrying over the separate .relate.lock files that identify storage roles.
    path = Path(source)
    if path.name == ".relate.writer" and path.stat().st_size == 0:
        Path(destination).touch()
    else:
        shutil.copy2(source, destination)


def _scalars(value):
    if isinstance(value, dict):
        value = tuple(value.values())
    if isinstance(value, (list, tuple)):
        for cell in value:
            yield from _scalars(cell)
    elif value is not None and not isinstance(value, bool):
        yield str(value)


def _numbers(text):
    text = IDS.sub(" ", text)
    counts = {Decimal(m.group().replace(",", "")) for m in NUMBER.finditer(text)}
    for match in NUMBER_WORDS.finditer(text):
        total = subtotal = 0
        for word in re.split(r"[- ]", match.group().lower()):
            if word == "hundred":
                subtotal = (subtotal or 1) * SCALES[word]
            elif word in SCALES:
                total += (subtotal or 1) * SCALES[word]
                subtotal = 0
            else:
                subtotal += WORDS.get(word, 0)
        counts.add(Decimal(total + subtotal))
    return counts


def _ids(text):
    return {re.sub(r"[\s-]", "", m.group()).upper(): m.group() for m in IDS.finditer(text)}


def _phrase_in(phrase, text):
    return re.search(rf"\b{re.escape(phrase)}\b", text, re.I) is not None


def _grounding(text, rows, vessels, fragments):
    evidence = "\n".join(_scalars(rows))
    candidates = {name for name in vessels if _phrase_in(name, text)}
    candidates.update(m.group(1) for m in VESSEL_CUE.finditer(text))
    candidates.update(m.group() for m in CAPITALIZED_NAME.finditer(text))
    evidence_ids = _ids(evidence)
    missing_ids = [display for key, display in _ids(text).items() if key not in evidence_ids]
    missing_names = [name for name in candidates if not _phrase_in(name, evidence)]
    actual_numbers = _numbers(BULLET.sub("", text))
    missing_numbers = sorted(format(n.normalize(), "f") for n in actual_numbers
                             - _numbers(evidence))
    missing_text = [
        part for part in fragments
        if (not _numbers(part) <= actual_numbers if NUMBER.fullmatch(part)
            else part.casefold() not in text.casefold())
    ]
    return {
        "passed": bool(text.strip()) and not any((missing_ids, missing_names, missing_numbers,
                                                 missing_text)),
        "missing_identifiers": sorted(set(missing_ids + missing_names)),
        "missing_numbers": missing_numbers,
        "missing_answer_text": missing_text,
    }


def _citations(segments, keys):
    joined = "".join(segment["text"] for segment in segments)
    spans, cites, offset = [], [], 0
    for segment in segments:
        end = offset + len(segment["text"])
        if segment["cites"]:
            spans.append((offset, end))
            cites.extend(segment["cites"])
        offset = end
    # Mask list numbering before finding sentence boundaries, preserving segment offsets.
    body = BULLET.sub(lambda m: " " * len(m.group()), joined)
    ends = sorted({len(body), *(m.start() for m in SENTENCE.finditer(body)),
                   *(m.start() for m in LIST_BREAK.finditer(joined))})
    start = sentences = cited = 0
    for end in ends:
        if body[start:end].strip():
            sentences += 1
            cited += any(body[max(start, a):min(end, b)].strip()
                         for a, b in spans if a < end and b > start)
        start = end
    return {
        "sentences": max(sentences, 1), "cited_sentences": cited,
        "citations": len(cites), "valid_citations": sum(key in keys for key in cites),
        "unexpected_cites": sorted(set(cites) - keys),
    }


def _steps(result, events, mode):
    if mode == "agent":
        return [step for step in result.get("steps", []) if step["kind"] == "tool"]
    end = [event for name, _, event in events if name == "step_end"]
    if end or not result.get("tool"):
        return end
    return [{k: result[k] for k in ("tool", "arguments", "rows")}]


def _cost(usage, model):
    if model not in PRICES:
        return None
    return sum(usage[key] * rate for key, rate in zip(TOKEN_FIELDS, PRICES[model])) / 1e6


def _score(item, result, events, mode, calls, vessels, refusal_text):
    expect, kind = item["expect"], item["kind"]
    steps = _steps(result, events, mode)
    tools = [step["tool"] for step in steps]
    evidence = set(_scalars(result["rows"]))
    for step in steps:
        # A re-issue row identifies the affected Value via its Finding key.
        if step["tool"] == "reissue_list":
            evidence.update(key for key in row_keys("reissue_list", step["rows"]) if key)
    missing = sorted(set(expect.get("keys_all", ())) - evidence)
    choices = expect.get("keys_any", ())
    if choices and not evidence.intersection(choices):
        missing.append("any of " + ", ".join(choices))
    missing_tools = sorted(set(expect.get("tools_all", ())) - set(tools)) if mode == "agent" else []
    status, answer = result["status"], result["answer"]
    text, segments = answer["text"], answer["segments"]
    answered = status == "answered"
    turns = Counter(step["turn"] for step in steps if "turn" in step)
    usage = {key: (result.get("usage") or {}).get(key, 0) for key in TOKEN_FIELDS}
    route = result["route"]
    model_budget = AGENT_BUDGET[0] if mode == "agent" else ROUTER_BUDGET.get(route, 2)
    execution = answered and bool(result["rows"]) and not missing
    return {
        "id": item["id"], "kind": kind, "state": item["state"], "question": item["question"],
        "status": status, "route": route, "missing_keys": missing,
        "route_accuracy": any(step["tool"] == expect["tool"]
                              and step["arguments"] == expect["arguments"] for step in steps)
        if kind == "template" else None,
        "execution_accuracy": execution if kind not in REFUSALS else None,
        "plan_complete": not missing_tools if mode == "agent" and expect.get("tools_all") else None,
        "missing_tools": missing_tools, "model_calls": calls, "tool_calls": len(tools),
        "tools": tools, "tool_turns": len(turns),
        "parallel_turns": sum(n > 1 for n in turns.values()),
        "within_budget": ((calls is None or calls <= model_budget)
                          and (mode != "agent" or len(tools) <= AGENT_BUDGET[1])),
        "citation_coverage": _citations(segments, evidence) if answered else None,
        "answer_grounding": _grounding(text, result["rows"], vessels, expect.get("answer_has", ()))
        if answered else None,
        "refusal": (
            status == kind and not result["rows"] and len(segments) == 1
            and not segments[0]["cites"] and segments[0]["text"] == text == refusal_text
        ) if kind in REFUSALS else None,
        "model": result.get("model"), "usage": usage, "tokens": sum(usage.values()),
        "cost_usd": _cost(usage, result.get("model")), "elapsed_ms": result["elapsed_ms"],
        "first_event_ms": next((ms for name, ms, _ in events if name == "start"), None),
        "first_progress_ms": next((ms for name, ms, _ in events
                                   if name in ("plan", "step_start")), None),
        "tool_ms": [step["ms"] for step in steps if "ms" in step],
    }


def _evaluate_item(source, item, mode, engine_factory):
    with tempfile.TemporaryDirectory(prefix="shipset-ask-eval-") as scratch:
        path = Path(scratch) / "store"
        shutil.copytree(source, path, copy_function=_copy_store_file)
        if item["state"] == "changed":
            with GraphStore(str(path)) as setup:
                receive_change(setup, "SHP-001", SCENARIO.read_text(encoding="utf-8"),
                               now=lambda: CHANGE_TIME)
        # Snapshot outside the connection lifetime so Windows permits reads of the lock files.
        before = _snapshot(path)
        store = GraphStore(str(path))
        try:
            vessels = {row["norm"] for row in store.read(BOOKING_VESSELS) if row["norm"]}
            open_before = _snapshot(path, open_store=True)
            engine = engine_factory(store, path, mode=mode, item=item)
            events = []
            started = time.perf_counter()

            def on_event(event):
                events.append((event["type"], (time.perf_counter() - started) * 1000, event))

            try:
                result = engine.ask(item["question"], item["ref"], on_event=on_event)
                calls = getattr(engine, "model_calls", None)
            finally:
                engine.close()
            open_after = _snapshot(path, open_store=True)
            refusal_text = FIXED_REFUSALS.get(item["kind"])
            if (item["kind"] == result["status"] == "no_rows"
                    and result["route"] == "template" and result["tool"] in TEMPLATE_NAMES):
                fixed = run_tool(store, result["tool"], result["arguments"])
                if fixed["status"] == "no_rows":
                    refusal_text = fixed["answer"]["text"]
        finally:
            store.close()
        after = _snapshot(path)
        scored = _score(item, result, events, mode, calls, vessels, refusal_text)
        scored["writes"] = sorted(_changed(before, after) | _changed(open_before, open_after))
        return scored


def _rate(passed, total):
    return {"passed": passed, "total": total, "rate": passed / total if total else None}


def _values(items, key):
    return [i[key] for i in items if i[key] is not None]


def _median(items, key):
    values = _values(items, key)
    return round(statistics.median(values), 3) if values else None


def _total_cost(items):
    costs = _values(items, "cost_usd")
    return sum(costs) if len(costs) == len(items) else None


RATES = {
    "route_accuracy": "Route accuracy",
    "execution_accuracy": "Execution accuracy",
    "plan_complete": "Expected tools called",
    "refusal": "Refusal",
}
MEDIANS = {
    "tool_calls": "Median tool calls", "model_calls": "Median model calls",
    "elapsed_ms": "Median answer ms", "first_event_ms": "Median first event ms",
    "first_progress_ms": "Median first plan or tool ms",
}


def _aggregate(items):
    summary = {}
    for key in RATES:
        values = _values(items, key)
        summary[key] = _rate(sum(values), len(values))
    cites = _values(items, "citation_coverage")
    grounding = _values(items, "answer_grounding")
    summary.update({
        "questions": len(items),
        "parallel_turns": _rate(sum(i["parallel_turns"] for i in items),
                                sum(i["tool_turns"] for i in items)),
        "citation_coverage": _rate(sum(c["cited_sentences"] for c in cites),
                                   sum(c["sentences"] for c in cites)),
        "citation_validity": _rate(sum(c["valid_citations"] for c in cites),
                                   sum(c["citations"] for c in cites)),
        "answer_grounding": _rate(sum(g["passed"] for g in grounding), len(grounding)),
        "writes": sum(len(i["writes"]) for i in items),
        "usage": {key: sum(i["usage"][key] for i in items) for key in TOKEN_FIELDS},
        "tokens": sum(i["tokens"] for i in items), "cost_usd": _total_cost(items),
    })
    summary.update({f"median_{key}": _median(items, key) for key in MEDIANS})
    return summary


def _minimum(metric, value, target):
    return {"metric": metric, "value": value, "target": target,
            "met": value is None or value >= target}


def _mode_report(items, mode, snapshot_unchanged):
    summary = _aggregate(items)
    by_kind = {kind: _aggregate([i for i in items if i["kind"] == kind]) for kind in KINDS}
    targets = [_minimum(key, summary[key]["rate"], target) for key, target in (
        ("route_accuracy", .95), ("citation_coverage", 1), ("citation_validity", 1),
        ("answer_grounding", .95), ("refusal", 1),
    )]
    targets.extend(_minimum(f"execution_accuracy.{kind}", by_kind[kind]["execution_accuracy"][
        "rate"], target) for kind, target in MINIMUM_EXECUTION.items()
        if mode == "agent" or kind != "multi_step")
    if mode == "agent":
        targets.append(_minimum("execution_accuracy.overall", summary["execution_accuracy"][
            "rate"], .90))
        calls = by_kind["multi_step"]["median_model_calls"]
        targets.append({"metric": "multi_step.median_model_calls", "value": calls, "target": 3,
                        "met": calls is None or calls <= 3})
    budget_misses = sum(not i["within_budget"] for i in items)
    targets.extend([
        {"metric": "writes", "value": summary["writes"], "target": 0,
         "met": summary["writes"] == 0 and snapshot_unchanged},
        {"metric": "budget_misses", "value": budget_misses, "target": 0, "met": budget_misses == 0},
    ])
    return {
        "items": items, "summary": summary, "by_kind": by_kind,
        "by_route": {route: _aggregate([i for i in items if i["route"] == route])
                     for route in sorted({i["route"] for i in items})},
        "targets": targets, "passed": all(target["met"] for target in targets),
    }


def run(store_path, *, engine_factory, mode, items=None) -> dict:
    """Score fresh copies using engine_factory(store, copy_path, mode=mode, item=item)."""
    if mode not in (*MODES, "both"):
        raise ValueError("Ask evaluation mode must be agent, router or both.")
    source = Path(store_path)
    cases = load_items() if items is None else list(items)
    paths = {source / "graph.json", COMMITTED_SNAPSHOT}
    before = {path: _digest(path) for path in paths}
    modes = MODES if mode == "both" else (mode,)
    results = {name: [_evaluate_item(source, case, name, engine_factory) for case in cases]
               for name in modes}
    unchanged = before == {path: _digest(path) for path in paths}
    reports = {name: _mode_report(rows, name, unchanged) for name, rows in results.items()}
    combined = [row for rows in results.values() for row in rows]
    cost = _total_cost(combined)
    return {
        "mode": mode, "modes": reports, "snapshots_unchanged": unchanged,
        "tokens": sum(i["tokens"] for i in combined), "cost_usd": cost,
        "within_live_cost_target": cost < LIVE_COST_TARGET if cost is not None else None,
        "passed": reports["agent" if "agent" in reports else "router"]["passed"],
    }


class _CountedEngine:
    def __init__(self, engine_type, store, path, *, mode, model, client):
        self.model_calls = 0

        def create(**kwargs):
            self.model_calls += 1
            return client.messages.create(**kwargs)

        adapter = SimpleNamespace(messages=SimpleNamespace(create=create))
        self._engine = engine_type(store, path, mode=mode, model=model, client=adapter)

    def ask(self, question, ref, *, on_event):
        """Forward the ask and its trace events to the engine."""
        return self._engine.ask(question, ref, on_event=on_event)

    def close(self):
        """Close a reader that the engine started."""
        self._engine.close()


def _text(text, cites=()):
    return SimpleNamespace(type="text", text=text, citations=[
        SimpleNamespace(type="search_result_location", source=key) for key in cites
    ])


class _FakeClient:
    def __init__(self, mode, item):
        self.messages = self
        self.mode, self.item = mode, item

    def _calls(self):
        item, expect = self.item, self.item["expect"]
        if item["kind"] == "out_of_scope":
            return [("cannot_answer", {"reason": SCRIPT_REFUSAL})]
        if self.mode == "router" and "fake_cypher" in item:
            return [("text_to_cypher", {"question": item["question"]})]
        if expect.get("tool"):
            return [(expect["tool"], expect["arguments"])]
        if expect.get("tools_all") and "arguments" in expect:
            return [
                (tool, arguments)
                for tool in expect["tools_all"] for arguments in expect["arguments"][tool]
            ]
        return [("run_cypher", {"cypher": item["fake_cypher"], "purpose": SCRIPT_PURPOSE})]

    def create(self, **kwargs):
        """Return the scripted Messages turn, with evidence citations on the final turn."""
        item, expect = self.item, self.item["expect"]
        if "tools" in kwargs and len(kwargs["messages"]) == 1:
            blocks = [SimpleNamespace(type="tool_use", id=f"toolu_{i}", name=name, input=args)
                      for i, (name, args) in enumerate(self._calls(), 1)]
            if self.mode == "agent":
                blocks.insert(0, _text(PLAN_TEXT))
            stop = "tool_use"
        else:
            if isinstance(kwargs["system"], str):
                block = _text(item["fake_cypher"])
            elif item["kind"] == "no_rows":
                block = _text(SCRIPT_EMPTY)
            else:
                values = expect.get("answer_has", ())
                text = SCRIPT_FACTS.format(values=", ".join(values)) if values else SCRIPT_ANSWER
                block = _text(text, expect.get("keys_all", expect.get("keys_any", ())))
            blocks, stop = [block], "end_turn"
        return SimpleNamespace(content=blocks, stop_reason=stop, usage=SimpleNamespace(
            input_tokens=100, output_tokens=20, cache_read_input_tokens=10))


class _LocalDriver:
    def __init__(self, store):
        self.store = store

    def execute_query(self, query, **_kwargs):
        """Execute actual Cypher through an embedded read-only store."""
        records = [SimpleNamespace(data=lambda row=row: row) for row in self.store.read(query)]
        return records, SimpleNamespace(query_type="r", gql_status_objects=[]), []


class _LocalRetriever:
    def __init__(self, *, driver, llm, **_kwargs):
        self.driver, self.llm = driver, llm

    def get_search_results(self, *, query_text, prompt_params):
        """Use the engine's guarded QueryModel and return the resulting records."""
        statement = self.llm.invoke(query_text + "\n" + prompt_params["feedback"]).content
        records, _, _ = self.driver.execute_query(statement)
        return SimpleNamespace(records=records)


@contextmanager
def _offline_imports():
    # The router imports the retriever inside its fallback, and agent Cypher imports the Bolt
    # routing enum. Scoped stand-ins keep both production paths usable in a base installation.
    shims = {
        "neo4j": SimpleNamespace(RoutingControl=SimpleNamespace(READ="r")),
        "neo4j_graphrag.retrievers": SimpleNamespace(Text2CypherRetriever=_LocalRetriever),
        "neo4j_graphrag.llm": SimpleNamespace(LLMResponse=SimpleNamespace),
        "neo4j_graphrag.retrievers.text2cypher": SimpleNamespace(extract_cypher=str.strip),
    }
    original = {name: sys.modules.get(name) for name in shims}
    try:
        sys.modules.update(shims)
        yield
    finally:
        for name, module in original.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


class _FakeEngine(_CountedEngine):
    def __init__(self, engine_type, store, path, *, mode, item):
        super().__init__(engine_type, store, path, model=DEFAULT_MODEL, mode=mode,
                         client=_FakeClient(mode, item))
        self._local_reader = (
            GraphStore(str(path), read_only=True) if "fake_cypher" in item else None
        )
        if self._local_reader is not None:
            self._engine._reader = SimpleNamespace(
                driver=_LocalDriver(self._local_reader), alive=lambda: True,
                stop=self._local_reader.close,
            )

    def ask(self, question, ref, *, on_event):
        """Run Ask offline, using an embedded reader for generated queries."""
        with _offline_imports() if self._local_reader is not None else nullcontext():
            return super().ask(question, ref, on_event=on_event)


def fake_factory(engine_type):
    """Make offline engines from the given Ask engine class."""
    def factory(store, path, *, mode, item):
        return _FakeEngine(engine_type, store, path, mode=mode, item=item)
    return factory


def live_setup():
    """Return Ask status, an engine factory and any unavailability message."""
    from shipset import ask

    state = ask.status()
    if not state["available"]:
        return state, None, ask.UNAVAILABLE[state["reason"]]
    client = ask._build_client()

    def factory(store, path, *, mode, item):
        return _CountedEngine(ask.AskEngine, store, path, mode=mode, model=state["model"],
                              client=client)

    return state, factory, None


def cost_text(cost):
    """Format an estimated amount in USD, including unpriced models."""
    return f"USD {cost:.4f}" if cost is not None else "unknown"


def _rate_text(value):
    rate = value["rate"]
    return "-" if rate is None else f"{rate:.1%} ({value['passed']}/{value['total']})"


def _failures(item):
    for key, reason in (
        ("route_accuracy", "wrong template tool or arguments"),
        ("refusal", "wrong refusal or empty-answer behavior"),
        ("within_budget", "model or tool budget exceeded"),
    ):
        if item[key] is False:
            yield reason
    if item["execution_accuracy"] is False:
        keys = ", ".join(item["missing_keys"])
        yield f"execution status {item['status']}" + (f", missing keys {keys}" if keys else "")
    if item["missing_tools"]:
        yield "missing expected tools " + ", ".join(item["missing_tools"])
    citations = item["citation_coverage"]
    if citations and citations["cited_sentences"] != citations["sentences"]:
        yield "uncited sentence"
    if citations and citations["unexpected_cites"]:
        yield "citations absent from rows " + ", ".join(citations["unexpected_cites"])
    grounded = item["answer_grounding"]
    if grounded and not grounded["passed"]:
        values = grounded["missing_identifiers"] + grounded["missing_numbers"]
        values += grounded["missing_answer_text"]
        yield "answer grounding " + (", ".join(values) or "empty answer")
    if item["writes"]:
        yield "changed files " + ", ".join(item["writes"])


def render_text(report) -> str:
    """Render the metric table, mode and kind comparisons, and failing items."""
    modes = report["modes"]
    summaries = [mode["summary"] for mode in modes.values()]
    rates = {
        **RATES, "parallel_turns": "Parallel tool turns", "citation_coverage": "Cited sentences",
        "citation_validity": "Citations present in rows", "answer_grounding": "Answer grounding",
    }
    rows = [(label, *[_rate_text(s[key]) for s in summaries]) for key, label in rates.items()]
    rows.extend((label, *[s[f"median_{key}"] for s in summaries]) for key, label in MEDIANS.items())
    for label, key in (("Files written", "writes"), ("Total tokens", "tokens")):
        rows.append((label, *[s[key] for s in summaries]))
    rows.append(("Estimated cost", *[cost_text(s["cost_usd"]) for s in summaries]))
    for kind in KINDS:
        cells = [mode["by_kind"][kind] for mode in modes.values()]
        metric = "refusal" if kind in REFUSALS else "execution_accuracy"
        rows.append((kind, *[_rate_text(s[metric]) for s in cells]))
        rows.append((f"{kind} median ms", *[s["median_elapsed_ms"] for s in cells]))
        if kind == "multi_step":
            rows.append((
                "multi_step median model calls", *[s["median_model_calls"] for s in cells]
            ))
    for route in sorted({r for mode in modes.values() for r in mode["by_route"]}):
        rows.append((f"{route} route median ms", *[
            mode["by_route"].get(route, {}).get("median_elapsed_ms", "-") for mode in modes.values()
        ]))
    lines = ["SPEC 10.5 Ask evaluation", format_table(("metric", *modes), rows)]
    gaps = []
    for name, mode in modes.items():
        for item in mode["items"]:
            if reasons := list(_failures(item)):
                gaps.append(f"{name}/{item['id']} ({item['kind']}) " + " | ".join(reasons))
        gaps.extend(f"{name} target {t['metric']} had {t['value']} (target {t['target']})."
                    for t in mode["targets"] if not t["met"])
    if not report["snapshots_unchanged"]:
        gaps.append("An original graph snapshot changed during evaluation.")
    if gaps:
        lines.extend(("", "Items with a gap", *gaps))
    return "\n".join(lines)
