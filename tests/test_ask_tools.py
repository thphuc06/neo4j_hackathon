"""Template catalogue: the eleven tools of SPEC 7.10.1 (FR-18, PLAN 7B)."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from shipset import ask_tools
from shipset import models as m
from shipset.ask_tools import TOOLS, run_tool, suggestions, tool_definitions
from shipset.change import apply_corrections, receive_change
from shipset.checks import persist_findings, run_checks
from shipset.ingest import ingest_fixtures
from shipset.store import GraphStore
from shipset.views import shipment_view

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
CHANGES = FIXTURES / "changes"
QUERIES_FILE = ROOT / "docs" / "queries.cypher"
REFS = ["SHP-001", "SHP-002", "SHP-003", "SHP-004", "SHP-005", "SHP-006"]
TOOL_NAMES = [
    "shipment_overview",
    "open_findings",
    "explain_finding",
    "trace_value",
    "copies_of",
    "compare_field",
    "value_history",
    "reissue_list",
    "readiness",
    "compare_shipments",
    "what_if",
]
SCENARIOS = json.loads((FIXTURES / "expected" / "changes.json").read_text(encoding="utf-8"))[
    "changes"
]
ASK_JSON_KEYS = [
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
]
ISSUED_ORDER = [
    "commercial_invoice",
    "packing_list",
    "shipping_instruction",
    "draft_bl",
    "health_certificate",
]
FIXED_AT = datetime(2026, 12, 5, 9, 30, tzinfo=timezone.utc)
SEAL_ARGS = {"ref": "SHP-001", "document_type": "container_seal_notice", "field": "seal_no"}
BL_SEAL_ARGS = {"ref": "SHP-001", "document_type": "draft_bl", "field": "seal_no"}


def fixed_clock() -> datetime:
    return FIXED_AT


def change_text(ref: str, doc_type: str) -> str:
    return (CHANGES / f"{ref}.{doc_type}.txt").read_text(encoding="utf-8")


def build_store(path: Path) -> GraphStore:
    """A store built from the committed fixtures with every shipment's findings persisted."""
    store = GraphStore(str(path))
    store.apply_schema()
    ingest_fixtures(store, FIXTURES)
    for ref in REFS:
        persist_findings(store, run_checks(store, ref), ref)
    return store


@pytest.fixture(scope="module")
def pristine(tmp_path_factory):
    """The built store, shared by the read-only tests (nothing here writes to it)."""
    store = build_store(tmp_path_factory.mktemp("ask_tools") / "store")
    yield store
    store.close()


@pytest.fixture
def writable(tmp_path):
    """A fresh built store for tests that change it."""
    store = build_store(tmp_path / "store")
    yield store
    store.close()


@pytest.fixture
def changed(writable):
    """The built store after the SHP-001 seal change (CHG-0001), corrections not applied."""
    receive_change(
        writable,
        "SHP-001",
        change_text("SHP-001", "container_seal_notice"),
        now=fixed_clock,
    )
    return writable


@pytest.fixture
def corrected(changed):
    """The same store after the corrections (CHG-0002)."""
    apply_corrections(changed, "SHP-001", now=fixed_clock)
    return changed


def hash_store_files(store) -> dict:
    """SHA-256 of every file under the store directory (lock files may be unreadable)."""
    root = Path(store.path)
    found = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            try:
                found[path.relative_to(root).as_posix()] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
            except PermissionError:
                found[path.relative_to(root).as_posix()] = "locked"
    return found


def view_keys(store, ref: str) -> set:
    """Every node key the page can show for the shipment, history included."""
    return {n["key"] for n in shipment_view(store, ref, history=True)["nodes"]}


def run(store, name: str, **arguments) -> dict:
    return run_tool(store, name, arguments)


# --- catalogue and schemas -------------------------------------------------------------------


def test_catalogue_has_the_eleven_tools_in_spec_order():
    assert [t.name for t in TOOLS] == TOOL_NAMES
    for tool in TOOLS:
        assert tool.description.startswith("Use when the user asks")
        assert "\n" not in tool.description


def test_tool_definitions_pass_the_schema_check(pristine):
    definitions = tool_definitions(pristine)
    assert [d["name"] for d in definitions] == TOOL_NAMES
    for definition in definitions:
        assert sorted(definition) == ["description", "input_schema", "name", "strict"]
        assert definition["strict"] is True
        schema = definition["input_schema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert sorted(schema["required"]) == sorted(schema["properties"])
        assert schema["required"]
        for prop in schema["properties"].values():
            assert prop["type"] == "string"


def test_tool_definition_enums_come_from_the_store(pristine):
    props = {d["name"]: d["input_schema"]["properties"] for d in tool_definitions(pristine)}
    for name in ("shipment_overview", "open_findings", "trace_value", "copies_of", "what_if"):
        assert props[name]["ref"]["enum"] == REFS
    assert props["readiness"]["ref"]["enum"] == [*REFS, "all"]
    assert props["compare_shipments"]["ref_a"]["enum"] == REFS
    assert props["compare_shipments"]["ref_b"]["enum"] == REFS
    assert props["trace_value"]["document_type"]["enum"] == list(m.DOCUMENT_TYPES)
    assert props["trace_value"]["field"]["enum"] == list(m.CANONICAL_FIELDS)
    assert props["compare_field"]["field"]["enum"] == list(m.CANONICAL_FIELDS)
    assert props["open_findings"]["check"]["enum"] == ["C1", "C2", "C3", "C4", "any"]
    assert "enum" not in props["explain_finding"]["finding_key"]
    assert "enum" not in props["what_if"]["new_raw"]


def test_tool_definitions_are_independent_copies(pristine):
    first = tool_definitions(pristine)
    first[0]["input_schema"]["properties"]["ref"]["enum"].append("SHP-999")
    assert (
        "SHP-999" not in tool_definitions(pristine)[0]["input_schema"]["properties"]["ref"]["enum"]
    )


def test_tool_definitions_follow_the_store(tmp_path):
    store = GraphStore(str(tmp_path / "empty"))
    store.apply_schema()
    try:
        props = tool_definitions(store)[0]["input_schema"]["properties"]
        assert props["ref"]["enum"] == []
    finally:
        store.close()


def test_ask_json_shape_and_fixed_answer(pristine):
    result = run(pristine, "copies_of", **SEAL_ARGS)
    assert list(result) == ASK_JSON_KEYS
    assert result["question"] == ""
    assert result["ref"] == "SHP-001"
    assert result["status"] == "answered"
    assert result["route"] == "template"
    assert result["tool"] == "copies_of"
    assert result["arguments"] == SEAL_ARGS
    assert result["params"] == SEAL_ARGS
    assert result["cypher"] == ask_tools.COPIES_OF.strip()
    assert result["attempts"] == []
    assert result["model"] is None and result["usage"] is None
    assert isinstance(result["elapsed_ms"], int)
    text = result["answer"]["text"]
    assert result["answer"]["segments"] == [{"text": text, "cites": []}]
    assert json.loads(json.dumps(result)) == result


def test_the_module_imports_no_model_and_no_other_package_module_at_top_level():
    tree = ast.parse((ROOT / "shipset" / "ask_tools.py").read_text(encoding="utf-8"))
    top = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            top += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            top.append(node.module or "")
    assert not [name for name in top if name.split(".")[0] in {"anthropic", "neo4j", "openai"}]
    assert "shipset.ask" not in top and "shipset.extract" not in top
    assert "shipset.insights" not in top  # imported inside readiness, reissue_list, what_if
    source = (ROOT / "shipset" / "ask_tools.py").read_text(encoding="utf-8")
    assert "relate.connect" not in source


# --- shipment_overview -----------------------------------------------------------------------


def test_shipment_overview_rows(pristine):
    result = run(pristine, "shipment_overview", ref="SHP-001")
    assert result["status"] == "answered"
    assert result["rows"] == [
        {
            "document_key": f"SHP-001/{doc}",
            "document": doc,
            "title": title,
            "role": role,
            "version": 1,
            "values": values,
            "open_findings": 0,
        }
        for doc, title, role, values in [
            ("booking_confirmation", "BOOKING CONFIRMATION", "source", 9),
            ("container_seal_notice", "CONTAINER AND SEAL NOTICE", "source", 2),
            ("loading_tally", "LOADING TALLY SHEET", "source", 3),
            ("sales_contract", "SALES CONTRACT", "source", 6),
            ("commercial_invoice", "COMMERCIAL INVOICE", "issued", 16),
            ("packing_list", "PACKING LIST", "issued", 5),
            ("shipping_instruction", "SHIPPING INSTRUCTION", "issued", 14),
            ("draft_bl", "DRAFT BILL OF LADING", "issued", 13),
            ("health_certificate", "HEALTH CERTIFICATE", "issued", 6),
        ]
    ]
    assert result["node_keys"] == [f"SHP-001/{t}" for t in m.DOCUMENT_TYPES]
    assert result["path_keys"] == []
    assert result["answer"]["text"] == (
        "SHP-001 has 9 documents (4 source, 5 issued) with 74 current values and no open findings."
    )


def test_shipment_overview_counts_open_findings_per_document(pristine):
    result = run(pristine, "shipment_overview", ref="SHP-003")
    open_by_doc = {r["document"]: r["open_findings"] for r in result["rows"] if r["open_findings"]}
    assert open_by_doc == {"commercial_invoice": 1, "packing_list": 1}
    assert result["answer"]["text"].endswith("and 2 open findings.")


def test_shipment_overview_after_a_change_counts_stale_documents(changed):
    result = run(changed, "shipment_overview", ref="SHP-001")
    versions = {r["document"]: r["version"] for r in result["rows"]}
    assert versions["container_seal_notice"] == 2
    assert {r["document"] for r in result["rows"] if r["open_findings"]} == set(ISSUED_ORDER)
    assert result["answer"]["text"].endswith("and 5 open findings.")


# --- open_findings ---------------------------------------------------------------------------


def test_open_findings_rows_for_a_shipment_with_two_findings(pristine):
    result = run(pristine, "open_findings", ref="SHP-005", check="any")
    assert result["rows"] == [
        {
            "finding_key": "SHP-005/C2/draft_bl/voyage@1",
            "check": "C2",
            "severity": "error",
            "document": "draft_bl",
            "field": "voyage",
            "says": "V140E",
            "expected": "V104E",
            "message": "Draft B/L voyage number says V140E, but Shipping Instruction says V104E.",
            "about": "SHP-005/draft_bl/voyage@1",
            "evidence": ["SHP-005/shipping_instruction/voyage@1"],
        },
        {
            "finding_key": "SHP-005/C4/container_seal_notice/container_no@1",
            "check": "C4",
            "severity": "warning",
            "document": "container_seal_notice",
            "field": "container_no",
            "says": "ZJCU 692409-2",
            "expected": None,
            "message": (
                "Container and Seal Notice container number ZJCU 692409-2 "
                "fails the ISO 6346 check digit."
            ),
            "about": "SHP-005/container_seal_notice/container_no@1",
            "evidence": [
                "SHP-005/health_certificate/container_no@1",
                "SHP-005/draft_bl/container_no@1",
                "SHP-005/shipping_instruction/container_no@1",
                "SHP-005/packing_list/container_no@1",
                "SHP-005/commercial_invoice/container_no@1",
            ],
        },
    ]
    assert result["node_keys"][:2] == [
        "SHP-005/draft_bl/voyage@1",
        "SHP-005/shipping_instruction/voyage@1",
    ]
    assert result["answer"]["text"].startswith("SHP-005 has 2 open findings. Draft B/L voyage")


def test_open_findings_filters_by_check(pristine):
    only = run(pristine, "open_findings", ref="SHP-003", check="C3")
    assert [r["finding_key"] for r in only["rows"]] == ["SHP-003/C3/packing_list/gross_weight_kg@1"]
    assert only["answer"]["text"].startswith("SHP-003 has 1 open finding of kind C3 (Totals).")
    assert only["params"] == {"ref": "SHP-003", "check": "C3"}


def test_open_findings_with_no_rows_says_so(pristine):
    result = run(pristine, "open_findings", ref="SHP-001", check="any")
    assert result["status"] == "no_rows"
    assert result["rows"] == [] and result["node_keys"] == []
    assert result["answer"]["text"] == "SHP-001 has no open findings."
    none = run(pristine, "open_findings", ref="SHP-003", check="C1")
    assert none["status"] == "no_rows"
    assert none["answer"]["text"] == "SHP-003 has no open findings of kind C1 (Stale value)."


def test_open_findings_after_the_change_lists_five_stale_values(changed):
    result = run(changed, "open_findings", ref="SHP-001", check="C1")
    assert [r["document"] for r in result["rows"]] == ISSUED_ORDER
    assert {r["says"] for r in result["rows"]} == {"RS19252914"}
    assert {r["expected"] for r in result["rows"]} == {"RS47882505"}
    assert result["answer"]["text"].startswith(
        "SHP-001 has 5 open findings of kind C1 (Stale value). Commercial Invoice still has"
    )
    assert len(run(changed, "open_findings", ref="SHP-001", check="any")["rows"]) == 5


def test_open_findings_sentence_shows_five_messages_and_counts_the_rest(writable):
    keys = [f"SHP-001/C1/x{i}@1" for i in range(7)]
    writable.write_tx(
        [
            (
                "MATCH (v:Value {key: 'SHP-001/draft_bl/seal_no@1'}) "
                "UNWIND $keys AS k CREATE (f:Finding {key: k, check: 'C1', severity: 'error', "
                "message: 'Message ' + k, status: 'open'})-[:ABOUT]->(v)",
                {"keys": keys},
            )
        ]
    )
    result = run(writable, "open_findings", ref="SHP-001", check="any")
    assert len(result["rows"]) == 7
    text = result["answer"]["text"]
    assert text.startswith("SHP-001 has 7 open findings. ")
    assert text.count("Message ") == 5
    assert text.endswith("And 2 more.")


# --- explain_finding -------------------------------------------------------------------------


def test_explain_finding_c2_row_and_path(pristine):
    key = "SHP-003/C2/commercial_invoice/net_weight_kg@1"
    result = run(pristine, "explain_finding", finding_key=key)
    assert result["ref"] == "SHP-003"
    assert result["rows"] == [
        {
            "finding_key": key,
            "check": "C2",
            "severity": "error",
            "status": "open",
            "message": "Commercial Invoice net weight says 16450 kg, but Packing List says "
            "16,300.00 KGS.",
            "expected": "16300 kg",
            "document": "commercial_invoice",
            "field": "net_weight_kg",
            "about": "SHP-003/commercial_invoice/net_weight_kg@1",
            "says": "16450 kg",
            "evidence": [
                {
                    "key": "SHP-003/packing_list/net_weight_kg@1",
                    "document": "packing_list",
                    "field": "net_weight_kg",
                    "raw": "16,300.00 KGS",
                }
            ],
            "chain": [
                "SHP-003/commercial_invoice/net_weight_kg@1",
                "SHP-003/packing_list/net_weight_kg@1",
                "SHP-003/loading_tally/net_weight_kg@1",
            ],
            "source": "SHP-003/loading_tally/net_weight_kg@1",
            "source_document": "loading_tally",
            "source_raw": "16300.00",
            "superseded_by": None,
            "superseded_by_raw": None,
            "change": None,
            "at": None,
            "actor": None,
            "summary": None,
        }
    ]
    assert result["path_keys"] == result["rows"][0]["chain"]
    assert "was changed by" not in result["answer"]["text"]


def test_explain_finding_c3_and_c4_have_no_upstream_change(pristine):
    c3 = run(pristine, "explain_finding", finding_key="SHP-003/C3/packing_list/gross_weight_kg@1")
    assert c3["status"] == "answered"
    assert c3["rows"][0]["evidence"] == []
    assert c3["rows"][0]["change"] is None
    c4 = run(
        pristine,
        "explain_finding",
        finding_key="SHP-005/C4/container_seal_notice/container_no@1",
    )
    assert c4["rows"][0]["chain"] == []
    assert c4["path_keys"][0] == "SHP-005/container_seal_notice/container_no@1"
    assert len(c4["rows"][0]["evidence"]) == 5
    assert c4["answer"]["text"] == (
        "Container and Seal Notice container number ZJCU 692409-2 fails the ISO 6346 check digit."
    )


def test_explain_finding_after_the_change_names_the_change_that_superseded_the_source(changed):
    key = "SHP-001/C1/draft_bl/seal_no@1"
    result = run(changed, "explain_finding", finding_key=key)
    row = result["rows"][0]
    assert row["change"] == "CHG-0001"
    assert row["at"] == "2026-12-05T09:30:00Z"
    assert row["actor"] == "clerk"
    assert row["summary"] == "Container and Seal Notice for SHP-001 changed the seal number"
    assert row["superseded_by"] == "SHP-001/container_seal_notice/seal_no@2"
    assert row["source"] == "SHP-001/container_seal_notice/seal_no@1"
    assert row["source_document"] == "container_seal_notice"
    assert row["chain"] == [
        "SHP-001/draft_bl/seal_no@1",
        "SHP-001/shipping_instruction/seal_no@1",
        "SHP-001/packing_list/seal_no@1",
        "SHP-001/container_seal_notice/seal_no@1",
    ]
    assert row["evidence"] == [
        {
            "key": "SHP-001/container_seal_notice/seal_no@2",
            "document": "container_seal_notice",
            "field": "seal_no",
            "raw": "RS47882505",
        }
    ]
    assert result["path_keys"] == [*row["chain"], "SHP-001/container_seal_notice/seal_no@2"]
    assert result["answer"]["text"] == (
        "Draft B/L still has the old seal number RS19252914; "
        "Container and Seal Notice now says RS47882505. "
        "The value is copied along 3 steps: Draft B/L, then Shipping Instruction, then "
        "Packing List, then Container and Seal Notice, and the source is the Container and "
        "Seal Notice. The Container and Seal Notice was changed by CHG-0001 on "
        "2026-12-05T09:30:00Z by clerk: Container and Seal Notice for SHP-001 changed the "
        "seal number."
    )


def test_explain_finding_after_corrections_says_it_is_resolved(corrected):
    result = run(corrected, "explain_finding", finding_key="SHP-001/C1/draft_bl/seal_no@1")
    assert result["status"] == "answered"
    assert result["rows"][0]["status"] == "resolved"
    assert result["answer"]["text"].startswith("This finding is now resolved. When it was raised:")
    assert result["rows"][0]["change"] == "CHG-0001"


# --- trace_value -----------------------------------------------------------------------------


def test_trace_value_ends_at_the_seal_notice_with_a_three_hop_path(pristine):
    result = run(pristine, "trace_value", **BL_SEAL_ARGS)
    keys = [
        "SHP-001/draft_bl/seal_no@1",
        "SHP-001/shipping_instruction/seal_no@1",
        "SHP-001/packing_list/seal_no@1",
        "SHP-001/container_seal_notice/seal_no@1",
    ]
    assert [r["key"] for r in result["rows"]] == keys
    assert [r["step"] for r in result["rows"]] == [0, 1, 2, 3]
    assert [r["document"] for r in result["rows"]] == [
        "draft_bl",
        "shipping_instruction",
        "packing_list",
        "container_seal_notice",
    ]
    assert {r["raw"] for r in result["rows"]} == {"RS19252914"}
    assert all(r["current"] and r["latest_key"] == r["key"] for r in result["rows"])
    assert result["path_keys"] == keys
    assert result["node_keys"] == keys
    assert result["answer"]["text"] == (
        "The seal number of the draft B/L of SHP-001 says RS19252914. Upstream it passes through "
        "Shipping Instruction, then Packing List, then Container and Seal Notice, so the "
        "authority is the Container and Seal Notice (RS19252914)."
    )


def test_trace_value_of_a_source_value_is_the_value_itself(pristine):
    result = run(pristine, "trace_value", **SEAL_ARGS)
    assert [r["key"] for r in result["rows"]] == ["SHP-001/container_seal_notice/seal_no@1"]
    assert "source value" in result["answer"]["text"]


def test_trace_value_after_the_change_shows_the_source_was_replaced(changed):
    result = run(changed, "trace_value", **BL_SEAL_ARGS)
    last = result["rows"][-1]
    assert last["key"] == "SHP-001/container_seal_notice/seal_no@1"
    assert last["current"] is False
    assert last["latest_key"] == "SHP-001/container_seal_notice/seal_no@2"
    assert last["latest_raw"] == "RS47882505"
    assert result["rows"][0]["current"] is True
    assert "SHP-001/container_seal_notice/seal_no@2" in result["node_keys"]
    assert result["answer"]["text"].endswith(
        "That source value has since been replaced: the Container and Seal Notice now says "
        "RS47882505."
    )


def test_trace_value_after_corrections_is_up_to_date(corrected):
    result = run(corrected, "trace_value", **BL_SEAL_ARGS)
    assert [r["key"] for r in result["rows"]] == [
        "SHP-001/draft_bl/seal_no@2",
        "SHP-001/shipping_instruction/seal_no@2",
        "SHP-001/packing_list/seal_no@2",
        "SHP-001/container_seal_notice/seal_no@2",
    ]
    assert {r["raw"] for r in result["rows"]} == {"RS47882505"}
    assert "replaced" not in result["answer"]["text"]


# --- copies_of -------------------------------------------------------------------------------


def test_copies_of_the_seal_returns_the_five_issued_documents(pristine):
    result = run(pristine, "copies_of", **SEAL_ARGS)
    assert [r["document"] for r in result["rows"]] == ISSUED_ORDER
    assert [r["key"] for r in result["rows"]] == [
        f"SHP-001/{doc}/seal_no@1" for doc in ISSUED_ORDER
    ]
    assert {r["raw"] for r in result["rows"]} == {"RS19252914"}
    assert all(r["up_to_date"] for r in result["rows"])
    assert [r["hops"] for r in result["rows"]] == [2, 1, 2, 3, 2]
    assert result["rows"][3]["path"] == [
        "SHP-001/draft_bl/seal_no@1",
        "SHP-001/shipping_instruction/seal_no@1",
        "SHP-001/packing_list/seal_no@1",
        "SHP-001/container_seal_notice/seal_no@1",
    ]
    assert result["answer"]["text"] == (
        "5 documents of SHP-001 copy the seal number of the container and seal notice: "
        "Commercial Invoice (RS19252914), Packing List (RS19252914), Shipping Instruction "
        "(RS19252914), Draft B/L (RS19252914) and Health Certificate (RS19252914)."
    )


def test_copies_of_after_the_change_lists_the_stale_copies_of_the_old_source(changed):
    result = run(changed, "copies_of", **SEAL_ARGS)
    assert [r["document"] for r in result["rows"]] == ISSUED_ORDER
    assert [r["up_to_date"] for r in result["rows"]] == [False] * 5
    assert {r["source"] for r in result["rows"]} == {"SHP-001/container_seal_notice/seal_no@1"}
    assert {r["latest"] for r in result["rows"]} == {"SHP-001/container_seal_notice/seal_no@2"}
    assert {r["latest_raw"] for r in result["rows"]} == {"RS47882505"}
    assert result["answer"]["text"].endswith(
        "All of them still carry an older value; the Container and Seal Notice now says RS47882505."
    )


def test_copies_of_after_corrections_are_up_to_date_copies_of_the_new_value(corrected):
    result = run(corrected, "copies_of", **SEAL_ARGS)
    assert [r["key"] for r in result["rows"]] == [
        f"SHP-001/{doc}/seal_no@2" for doc in ISSUED_ORDER
    ]
    assert all(r["up_to_date"] for r in result["rows"])
    assert {r["raw"] for r in result["rows"]} == {"RS47882505"}


def test_copies_of_a_value_nothing_copies_has_no_rows(pristine):
    result = run(pristine, "copies_of", **BL_SEAL_ARGS)
    assert result["status"] == "no_rows"
    assert result["answer"]["text"] == (
        "No document of SHP-001 copies the seal number of the draft B/L."
    )


def test_copies_of_an_issued_value_lists_what_copies_it(pristine):
    result = run(
        pristine, "copies_of", ref="SHP-001", document_type="packing_list", field="seal_no"
    )
    assert [r["document"] for r in result["rows"]] == [
        "commercial_invoice",
        "shipping_instruction",
        "draft_bl",
        "health_certificate",
    ]


# --- compare_field ---------------------------------------------------------------------------


def test_compare_field_flags_the_document_that_disagrees(pristine):
    result = run(pristine, "compare_field", ref="SHP-003", field="net_weight_kg")
    assert result["rows"] == [
        {
            "document": doc,
            "role": role,
            "key": f"SHP-003/{doc}/net_weight_kg@1",
            "raw": raw,
            "norm": norm,
            "agrees": norm == "16300.00",
        }
        for doc, role, raw, norm in [
            ("loading_tally", "source", "16300.00", "16300.00"),
            ("commercial_invoice", "issued", "16450 kg", "16450.00"),
            ("packing_list", "issued", "16,300.00 KGS", "16300.00"),
            ("shipping_instruction", "issued", "16,300.000 KG", "16300.00"),
            ("health_certificate", "issued", "16300 kg", "16300.00"),
        ]
    ]
    assert result["answer"]["text"] == (
        "The documents of SHP-003 do not agree on the net weight: "
        "Commercial Invoice says 16450 kg, but the Loading Tally, the source, says 16300.00."
    )
    assert result["node_keys"] == [r["key"] for r in result["rows"]]


def test_compare_field_all_agree(pristine):
    result = run(pristine, "compare_field", ref="SHP-001", field="seal_no")
    assert [r["document"] for r in result["rows"]] == [
        "container_seal_notice",
        "commercial_invoice",
        "packing_list",
        "shipping_instruction",
        "draft_bl",
        "health_certificate",
    ]
    assert all(r["agrees"] for r in result["rows"])
    assert result["answer"]["text"] == (
        "All 6 documents of SHP-001 agree on the seal number: RS19252914."
    )


def test_compare_field_after_the_change_names_the_stale_documents(changed):
    result = run(changed, "compare_field", ref="SHP-001", field="seal_no")
    assert [r["document"] for r in result["rows"] if not r["agrees"]] == ISSUED_ORDER
    assert result["rows"][0]["document"] == "container_seal_notice" and result["rows"][0]["agrees"]
    # the source is the authority even though five stale copies outnumber it
    assert result["answer"]["text"] == (
        "The documents of SHP-001 do not agree on the seal number: Commercial Invoice says "
        "RS19252914, Packing List says RS19252914, Shipping Instruction says RS19252914, "
        "Draft B/L says RS19252914 and Health Certificate says RS19252914, "
        "but the Container and Seal Notice, the source, says RS47882505."
    )


# --- value_history ---------------------------------------------------------------------------


def test_value_history_of_an_unchanged_value(pristine):
    result = run(pristine, "value_history", **SEAL_ARGS)
    assert result["rows"] == [
        {
            "key": "SHP-001/container_seal_notice/seal_no@1",
            "rev": 1,
            "raw": "RS19252914",
            "current": True,
            "change": None,
            "at": None,
            "actor": None,
            "summary": None,
        }
    ]
    assert result["answer"]["text"] == (
        "The seal number of the container and seal notice of SHP-001 has not changed: "
        "it says RS19252914."
    )


def test_value_history_after_the_change_names_the_change(changed):
    result = run(changed, "value_history", **SEAL_ARGS)
    assert result["rows"] == [
        {
            "key": "SHP-001/container_seal_notice/seal_no@1",
            "rev": 1,
            "raw": "RS19252914",
            "current": False,
            "change": None,
            "at": None,
            "actor": None,
            "summary": None,
        },
        {
            "key": "SHP-001/container_seal_notice/seal_no@2",
            "rev": 2,
            "raw": "RS47882505",
            "current": True,
            "change": "CHG-0001",
            "at": "2026-12-05T09:30:00Z",
            "actor": "clerk",
            "summary": "Container and Seal Notice for SHP-001 changed the seal number",
        },
    ]
    assert result["path_keys"] == [
        "SHP-001/container_seal_notice/seal_no@2",
        "SHP-001/container_seal_notice/seal_no@1",
    ]
    assert result["answer"]["text"] == (
        "The seal number of the container and seal notice of SHP-001 has 2 revisions and now "
        "says RS47882505. Revision 2 (RS47882505) came from CHG-0001 on 2026-12-05T09:30:00Z "
        "by clerk: Container and Seal Notice for SHP-001 changed the seal number."
    )


def test_value_history_of_a_corrected_copy_names_the_corrections(corrected):
    result = run(
        corrected, "value_history", ref="SHP-001", document_type="draft_bl", field="seal_no"
    )
    assert [(r["rev"], r["raw"], r["change"]) for r in result["rows"]] == [
        (1, "RS19252914", None),
        (2, "RS47882505", "CHG-0002"),
    ]
    assert result["rows"][1]["summary"] == "Corrections for CHG-0001"


# --- compare_shipments -----------------------------------------------------------------------


def test_compare_shipments_lists_the_fields_that_differ(pristine):
    result = run(
        pristine,
        "compare_shipments",
        ref_a="SHP-001",
        ref_b="SHP-002",
        document_type="container_seal_notice",
    )
    assert result["rows"] == [
        {
            "field": "container_no",
            "a": "ZLMU 560262-4",
            "b": "ZJCU 700283-4",
            "a_key": "SHP-001/container_seal_notice/container_no@1",
            "b_key": "SHP-002/container_seal_notice/container_no@1",
        },
        {
            "field": "seal_no",
            "a": "RS19252914",
            "b": "RS81962859",
            "a_key": "SHP-001/container_seal_notice/seal_no@1",
            "b_key": "SHP-002/container_seal_notice/seal_no@1",
        },
    ]
    assert result["ref"] == "SHP-001"
    assert result["node_keys"] == [
        "SHP-001/container_seal_notice/container_no@1",
        "SHP-002/container_seal_notice/container_no@1",
        "SHP-001/container_seal_notice/seal_no@1",
        "SHP-002/container_seal_notice/seal_no@1",
    ]
    assert result["answer"]["text"] == (
        "SHP-001 and SHP-002 differ in 2 fields of the Container and Seal Notice: "
        "container number (ZLMU 560262-4 against ZJCU 700283-4) and seal number "
        "(RS19252914 against RS81962859)."
    )


def test_compare_shipments_booking_confirmation_differs_in_nine_fields(pristine):
    result = run(
        pristine,
        "compare_shipments",
        ref_a="SHP-001",
        ref_b="SHP-002",
        document_type="booking_confirmation",
    )
    assert [r["field"] for r in result["rows"]] == [
        "booking_no",
        "vessel",
        "voyage",
        "port_of_loading",
        "port_of_discharge",
        "etd",
        "shipper",
        "consignee",
        "notify_party",
    ]


# --- readiness -------------------------------------------------------------------------------


def test_readiness_for_all_shipments(pristine):
    result = run(pristine, "readiness", ref="all")
    assert result["ref"] is None
    assert [(r["ref"], r["status"]) for r in result["rows"]] == [
        ("SHP-001", "ready"),
        ("SHP-002", "ready"),
        ("SHP-003", "blocked"),
        ("SHP-004", "ready"),
        ("SHP-005", "blocked"),
        ("SHP-006", "ready"),
    ]
    assert result["rows"][2] == {
        "ref": "SHP-003",
        "status": "blocked",
        "open_errors": 2,
        "open_warnings": 0,
        "by_check": {"C1": 0, "C2": 1, "C3": 1, "C4": 0},
        "sentence": "Not ready: 1 value conflicts with another document and "
        "1 total does not match its lines.",
    }
    assert result["answer"]["text"] == (
        "6 shipments: 4 ready, 0 to review, 2 not ready (SHP-003, SHP-005)."
    )
    assert result["cypher"] == ""


def test_readiness_for_one_shipment_after_the_change_and_after_corrections(changed):
    result = run(changed, "readiness", ref="SHP-001")
    assert result["ref"] == "SHP-001"
    assert result["rows"][0]["status"] == "blocked"
    assert result["rows"][0]["by_check"]["C1"] == 5
    assert (
        result["answer"]["text"]
        == "SHP-001: Not ready: 5 documents still state the old seal number."
    )
    assert result["node_keys"] == [f"SHP-001/{doc}" for doc in ISSUED_ORDER]
    apply_corrections(changed, "SHP-001", now=fixed_clock)
    after = run(changed, "readiness", ref="SHP-001")
    assert after["rows"][0]["status"] == "ready"
    assert after["answer"]["text"] == "SHP-001: Ready: no open findings."
    assert after["node_keys"] == []


# --- reissue_list ----------------------------------------------------------------------------


def test_reissue_list_after_the_change_has_five_documents(changed):
    result = run(changed, "reissue_list", ref="SHP-001")
    assert [r["document"] for r in result["rows"]] == ISSUED_ORDER
    assert {(r["field"], r["says"], r["should_say"], r["check"]) for r in result["rows"]} == {
        ("seal_no", "RS19252914", "RS47882505", "C1")
    }
    assert {(r["version"], r["next_version"]) for r in result["rows"]} == {(1, 2)}
    assert [r["finding_key"] for r in result["rows"]] == [
        f"SHP-001/C1/{doc}/seal_no@1" for doc in ISSUED_ORDER
    ]
    assert result["node_keys"] == [f"SHP-001/{doc}/seal_no@1" for doc in ISSUED_ORDER]
    assert (
        result["answer"]["text"] == "SHP-001: 5 documents to re-issue, 5 items to change or check."
    )


def test_reissue_list_c2_c3_rows_carry_should_say_or_action(pristine):
    result = run(pristine, "reissue_list", ref="SHP-003")
    assert [(r["document"], r["check"], r["should_say"], r["action"]) for r in result["rows"]] == [
        ("commercial_invoice", "C2", "16300 kg", None),
        ("packing_list", "C3", None, "check line totals (line 2)"),
    ]
    c4 = run(pristine, "reissue_list", ref="SHP-005")
    assert [r["action"] for r in c4["rows"] if r["check"] == "C4"] == [
        "confirm container number with the carrier"
    ]


def test_reissue_list_is_empty_after_corrections(corrected):
    result = run(corrected, "reissue_list", ref="SHP-001")
    assert result["status"] == "no_rows"
    assert result["rows"] == []
    assert result["answer"]["text"] == "Nothing has to be re-issued for SHP-001."


# --- what_if ---------------------------------------------------------------------------------


def stale_set(result) -> set:
    return {(r["document"], r["field"]) for r in result["rows"] if r["check"] == "C1"}


@pytest.mark.parametrize("scenario", SCENARIOS[:2], ids=["SHP-001", "SHP-002"])
def test_what_if_reports_the_stale_set_of_the_real_change(pristine, scenario):
    expected = {(s["document_type"], s["field"]) for s in scenario["stale"]}
    got: set = set()
    for changed_field in scenario["changed_fields"]:
        result = run(
            pristine,
            "what_if",
            ref=scenario["shipment"],
            document_type=scenario["document_type"],
            field=changed_field["field"],
            new_raw=changed_field["new"],
        )
        assert result["status"] == "answered"
        assert result["preview"] is True
        assert result["cypher"] == ""
        got |= stale_set(result)
    assert got == expected


def test_what_if_seal_rows_and_answer(pristine):
    result = run(pristine, "what_if", **SEAL_ARGS, new_raw="RS47882505")
    assert result["preview"] is True
    assert result["ref"] == "SHP-001"
    assert result["arguments"]["new_raw"] == "RS47882505"
    assert [(r["document"], r["says"], r["should_say"], r["check"]) for r in result["rows"]] == [
        (doc, "RS19252914", "RS47882505", "C1") for doc in ISSUED_ORDER
    ]
    assert result["node_keys"] == [
        *[f"SHP-001/{doc}/seal_no@1" for doc in ISSUED_ORDER],
        "SHP-001/container_seal_notice/seal_no@1",
    ]
    assert "SHP-001/container_seal_notice/seal_no@2" not in result["path_keys"]
    assert result["answer"]["text"] == (
        "If the Container and Seal Notice seal number of SHP-001 became RS47882505, "
        "5 values would go stale: Commercial Invoice seal number, Packing List seal number, "
        "Shipping Instruction seal number, Draft B/L seal number and Health Certificate seal "
        "number. Nothing was saved."
    )


def test_what_if_on_an_issued_document_traces_to_the_source_first(pristine):
    result = run(pristine, "what_if", **BL_SEAL_ARGS, new_raw="RS47882505")
    assert result["status"] == "answered"
    assert stale_set(result) == {(doc, "seal_no") for doc in ISSUED_ORDER}
    assert result["answer"]["text"].startswith(
        "The Draft B/L seal number is copied from the Container and Seal Notice seal number, "
        "so the change is previewed there. If the Container and Seal Notice seal number"
    )


def test_what_if_leaves_the_store_untouched(writable):
    writable.flush()
    before = hash_store_files(writable)
    for scenario in SCENARIOS[:2]:
        field = scenario["changed_fields"][0]
        run(
            writable,
            "what_if",
            ref=scenario["shipment"],
            document_type=scenario["document_type"],
            field=field["field"],
            new_raw=field["new"],
        )
    run(writable, "what_if", **BL_SEAL_ARGS, new_raw="XX123456")
    assert hash_store_files(writable) == before
    assert writable.read("MATCH (c:Change) RETURN count(c) AS n") == [{"n": 0}]
    # the next real change still gets the first change number
    result = receive_change(
        writable, "SHP-001", change_text("SHP-001", "container_seal_notice"), now=fixed_clock
    )
    assert result.change_key == "CHG-0001"


def test_what_if_with_the_current_value_changes_nothing(pristine):
    result = run(pristine, "what_if", **SEAL_ARGS, new_raw="RS19252914")
    assert result["status"] == "no_rows"
    assert result["rows"] == []
    assert result["preview"] is True
    assert result["answer"]["text"] == (
        "The Container and Seal Notice seal number of SHP-001 already says RS19252914, "
        "so nothing would change."
    )


def test_what_if_unreadable_values_are_errors_not_exceptions(pristine):
    bad = run(
        pristine,
        "what_if",
        ref="SHP-001",
        document_type="booking_confirmation",
        field="etd",
        new_raw="not a date",
    )
    assert bad["status"] == "error"
    assert bad["rows"] == []
    multi = run(pristine, "what_if", **SEAL_ARGS, new_raw="a\nb")
    assert multi["status"] == "error"
    assert multi["answer"]["text"] == "The new value must be one line of text."
    blank = run(pristine, "what_if", **SEAL_ARGS, new_raw="   ")
    assert blank["answer"]["text"] == "The new value must be one line of text."


# --- keys the page can highlight -------------------------------------------------------------

BATTERY = [
    ("shipment_overview", {"ref": "SHP-003"}),
    ("open_findings", {"ref": "SHP-003", "check": "any"}),
    ("open_findings", {"ref": "SHP-005", "check": "any"}),
    ("explain_finding", {"finding_key": "SHP-003/C2/commercial_invoice/net_weight_kg@1"}),
    ("explain_finding", {"finding_key": "SHP-003/C3/packing_list/gross_weight_kg@1"}),
    ("explain_finding", {"finding_key": "SHP-005/C4/container_seal_notice/container_no@1"}),
    ("explain_finding", {"finding_key": "SHP-005/C2/draft_bl/voyage@1"}),
    (
        "trace_value",
        {"ref": "SHP-003", "document_type": "health_certificate", "field": "net_weight_kg"},
    ),
    ("copies_of", {"ref": "SHP-003", "document_type": "loading_tally", "field": "net_weight_kg"}),
    ("compare_field", {"ref": "SHP-003", "field": "net_weight_kg"}),
    ("value_history", {"ref": "SHP-003", "document_type": "packing_list", "field": "seal_no"}),
    ("reissue_list", {"ref": "SHP-003"}),
    ("readiness", {"ref": "SHP-005"}),
    ("readiness", {"ref": "all"}),
    (
        "what_if",
        {
            "ref": "SHP-004",
            "document_type": "booking_confirmation",
            "field": "vessel",
            "new_raw": "TEST VESSEL",
        },
    ),
    (
        "what_if",
        {
            "ref": "SHP-004",
            "document_type": "loading_tally",
            "field": "total_cartons",
            "new_raw": "1,000 CTNS",
        },
    ),
    (
        "what_if",
        {
            "ref": "SHP-003",
            "document_type": "loading_tally",
            "field": "net_weight_kg",
            "new_raw": "1,000.00 KGS",
        },
    ),
]
STATE_BATTERY = [
    ("shipment_overview", {"ref": "SHP-001"}),
    ("open_findings", {"ref": "SHP-001", "check": "C1"}),
    ("explain_finding", {"finding_key": "SHP-001/C1/draft_bl/seal_no@1"}),
    ("explain_finding", {"finding_key": "SHP-001/C1/commercial_invoice/seal_no@1"}),
    ("trace_value", BL_SEAL_ARGS),
    ("trace_value", SEAL_ARGS),
    ("copies_of", SEAL_ARGS),
    ("compare_field", {"ref": "SHP-001", "field": "seal_no"}),
    ("value_history", SEAL_ARGS),
    ("value_history", BL_SEAL_ARGS),
    ("reissue_list", {"ref": "SHP-001"}),
    ("readiness", {"ref": "SHP-001"}),
    ("what_if", {**SEAL_ARGS, "new_raw": "RS00000001"}),
]


def assert_keys_in_view(store, result) -> None:
    keys = result["node_keys"] + result["path_keys"]
    by_ref: dict = {}
    for key in keys:
        by_ref.setdefault(key.split("/")[0], set()).add(key)
    for ref, found in by_ref.items():
        missing = found - view_keys(store, ref)
        assert not missing, (result["tool"], result["arguments"], sorted(missing))
    assert set(result["path_keys"]) <= set(result["node_keys"])


def test_every_key_is_on_the_shipment_view_pristine(pristine):
    for name, arguments in BATTERY:
        result = run_tool(pristine, name, arguments)
        assert result["status"] in ("answered", "no_rows"), (name, arguments, result["answer"])
        assert_keys_in_view(pristine, result)


def test_every_key_is_on_the_shipment_view_in_every_state(writable):
    refs_seen = 0
    for state in ("pristine", "changed", "corrected"):
        if state == "changed":
            receive_change(
                writable,
                "SHP-001",
                change_text("SHP-001", "container_seal_notice"),
                now=fixed_clock,
            )
        elif state == "corrected":
            apply_corrections(writable, "SHP-001", now=fixed_clock)
        for name, arguments in STATE_BATTERY:
            result = run_tool(writable, name, arguments)
            assert result["status"] in ("answered", "no_rows", "error")
            if result["status"] != "error":
                assert_keys_in_view(writable, result)
                refs_seen += 1
    assert refs_seen > 30


def test_tally_change_state_keys_are_on_the_view(writable):
    receive_change(writable, "SHP-004", change_text("SHP-004", "loading_tally"), now=fixed_clock)
    findings = writable.read(
        "MATCH (f:Finding {status: 'open'}) WHERE f.key STARTS WITH 'SHP-004/' "
        "RETURN f.key AS key ORDER BY key"
    )
    assert findings
    for row in findings:
        result = run_tool(writable, "explain_finding", {"finding_key": row["key"]})
        assert result["status"] == "answered"
        assert_keys_in_view(writable, result)
    overview = run_tool(writable, "open_findings", {"ref": "SHP-004", "check": "any"})
    assert_keys_in_view(writable, overview)


# --- bad arguments ---------------------------------------------------------------------------


def assert_error(result, sentence: str) -> None:
    assert result["status"] == "error"
    assert result["route"] == "template"
    assert result["answer"]["text"] == sentence
    assert result["answer"]["segments"] == [{"text": sentence, "cites": []}]
    assert result["rows"] == [] and result["node_keys"] == [] and result["path_keys"] == []
    assert result["cypher"] == "" and result["params"] == {}
    assert list(result) == ASK_JSON_KEYS


def test_unknown_tool_raises_key_error(pristine):
    with pytest.raises(KeyError):
        run_tool(pristine, "no_such_tool", {})


def test_unknown_ref_is_an_error_status(pristine):
    for name in ("shipment_overview", "open_findings", "reissue_list", "readiness"):
        arguments = (
            {"ref": "SHP-999", "check": "any"} if name == "open_findings" else {"ref": "SHP-999"}
        )
        result = run_tool(pristine, name, arguments)
        assert_error(
            result,
            "There is no shipment SHP-999. Known shipments: "
            "SHP-001, SHP-002, SHP-003, SHP-004, SHP-005, SHP-006.",
        )
    assert (
        run(
            pristine,
            "compare_shipments",
            ref_a="SHP-001",
            ref_b="SHP-999",
            document_type="draft_bl",
        )["status"]
        == "error"
    )
    assert (
        run(
            pristine,
            "what_if",
            ref="SHP-999",
            document_type="booking_confirmation",
            field="vessel",
            new_raw="X",
        )["status"]
        == "error"
    )


def test_field_not_on_that_document_is_an_error_status(pristine):
    assert_error(
        run(
            pristine,
            "trace_value",
            ref="SHP-001",
            document_type="booking_confirmation",
            field="seal_no",
        ),
        "The Booking Confirmation of SHP-001 has no seal number.",
    )
    assert_error(
        run(pristine, "copies_of", ref="SHP-001", document_type="draft_bl", field="vessel_nope"),
        "vessel_nope is not a field name. Use one of: " + ", ".join(m.CANONICAL_FIELDS) + ".",
    )
    assert_error(
        run(
            pristine,
            "value_history",
            ref="SHP-001",
            document_type="sales_contract",
            field="container_no",
        ),
        "The Sales Contract of SHP-001 has no container number.",
    )
    assert_error(
        run(
            pristine,
            "what_if",
            ref="SHP-001",
            document_type="draft_bl",
            field="incoterm",
            new_raw="FOB",
        ),
        "The Draft B/L of SHP-001 has no Incoterm.",
    )
    assert_error(
        run(pristine, "compare_field", ref="SHP-001", field="not_a_field"),
        "not_a_field is not a field name. Use one of: " + ", ".join(m.CANONICAL_FIELDS) + ".",
    )


def test_other_bad_arguments_are_error_statuses(pristine):
    assert_error(
        run(pristine, "trace_value", ref="SHP-001", document_type="invoice", field="seal_no"),
        "invoice is not a document type. Use one of: " + ", ".join(m.DOCUMENT_TYPES) + ".",
    )
    assert_error(
        run(pristine, "open_findings", ref="SHP-001", check="C9"),
        "C9 is not a check. Use one of: C1, C2, C3, C4, any.",
    )
    assert_error(
        run(pristine, "explain_finding", finding_key="SHP-001/C1/nope@1"),
        "There is no finding SHP-001/C1/nope@1.",
    )
    assert_error(
        run(
            pristine,
            "compare_shipments",
            ref_a="SHP-001",
            ref_b="SHP-001",
            document_type="draft_bl",
        ),
        "Choose two different shipments to compare.",
    )
    assert_error(
        run(pristine, "readiness", ref="SHP-001", extra="x"),
        "The readiness tool needs exactly these arguments: ref.",
    )
    assert_error(
        run(pristine, "open_findings", ref="SHP-001"),
        "The open_findings tool needs exactly these arguments: ref, check.",
    )
    assert_error(
        run(pristine, "shipment_overview", ref=3),
        "The argument ref must be text.",
    )
    assert_error(
        run_tool(pristine, "shipment_overview", None),
        "The shipment_overview tool needs exactly these arguments: ref.",
    )
    assert_error(
        run(pristine, "readiness", ref="everything"),
        "There is no shipment everything. Known shipments: "
        "SHP-001, SHP-002, SHP-003, SHP-004, SHP-005, SHP-006.",
    )


def test_error_results_still_echo_the_arguments_and_tool(pristine):
    result = run(pristine, "open_findings", ref="SHP-001", check="C9")
    assert result["tool"] == "open_findings"
    assert result["arguments"] == {"ref": "SHP-001", "check": "C9"}
    assert result["ref"] == "SHP-001"


# --- speed -----------------------------------------------------------------------------------


def test_each_tool_is_under_200_ms_on_the_fixture_store(pristine):
    calls = {
        "shipment_overview": {"ref": "SHP-001"},
        "open_findings": {"ref": "SHP-003", "check": "any"},
        "explain_finding": {"finding_key": "SHP-003/C2/commercial_invoice/net_weight_kg@1"},
        "trace_value": BL_SEAL_ARGS,
        "copies_of": SEAL_ARGS,
        "compare_field": {"ref": "SHP-003", "field": "net_weight_kg"},
        "value_history": SEAL_ARGS,
        "reissue_list": {"ref": "SHP-003"},
        "readiness": {"ref": "all"},
        "compare_shipments": {
            "ref_a": "SHP-001",
            "ref_b": "SHP-002",
            "document_type": "booking_confirmation",
        },
        "what_if": {**SEAL_ARGS, "new_raw": "RS47882505"},
    }
    assert sorted(calls) == sorted(TOOL_NAMES)
    for name, arguments in calls.items():
        run_tool(pristine, name, arguments)  # warm the plan cache
        started = time.perf_counter()
        result = run_tool(pristine, name, arguments)
        elapsed = time.perf_counter() - started
        assert result["status"] == "answered", name
        assert elapsed < 0.2, (name, elapsed)


# --- docs/queries.cypher ---------------------------------------------------------------------

DOC_EXAMPLES = {
    "T1": ("shipment_overview", {"ref": "SHP-001"}),
    "T2": ("open_findings", {"ref": "SHP-003", "check": "any"}),
    "T3": (
        "explain_finding",
        {"finding_key": "SHP-003/C2/commercial_invoice/net_weight_kg@1"},
    ),
    "T4": ("trace_value", BL_SEAL_ARGS),
    "T5": ("copies_of", SEAL_ARGS),
    "T6": ("compare_field", {"ref": "SHP-003", "field": "net_weight_kg"}),
    "T7": ("value_history", SEAL_ARGS),
    "T8": (
        "compare_shipments",
        {"ref_a": "SHP-001", "ref_b": "SHP-002", "document_type": "booking_confirmation"},
    ),
}
_HEADER = re.compile(r"// (T\d+): (.+)")
RELATE_EXE = Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\relate\relate.exe"))


def template_queries() -> dict:
    """``{"T1": "<cypher on one line without the semicolon>", ...}`` of the Templates section."""
    text = QUERIES_FILE.read_text(encoding="utf-8")
    assert "// ===== Templates (Phase 7, shipset/ask_tools.py) =====" in text
    section = text.split("// ===== Templates (Phase 7, shipset/ask_tools.py) =====", 1)[1]
    queries: dict = {}
    name = None
    body: list = []
    for line in section.splitlines():
        header = _HEADER.fullmatch(line.strip())
        if header:
            name, body = header.group(1), []
        elif name is not None and line.strip() and not line.lstrip().startswith("//"):
            body.append(line.strip())
            if line.rstrip().endswith(";"):
                queries[name] = " ".join(body)[:-1]
                name = None
    return queries


def with_literals(cypher: str, params: dict) -> str:
    """The statement with each ``$name`` replaced by the single-quoted value, on one line."""
    filled = re.sub(r"\$(\w+)", lambda mo: "'" + params[mo.group(1)] + "'", cypher)
    return " ".join(line.strip() for line in filled.strip().splitlines())


def test_templates_section_holds_every_cypher_tool_statement():
    queries = template_queries()
    assert set(queries) >= set(DOC_EXAMPLES)
    for name, (tool_name, params) in DOC_EXAMPLES.items():
        tool = ask_tools._BY_NAME[tool_name]
        assert queries[name] == with_literals(tool.cypher, params), name
    cypher_tools = {t.name for t in TOOLS if t.cypher}
    assert cypher_tools == {tool for tool, _ in DOC_EXAMPLES.values()}
    assert len(cypher_tools) == 8


def test_templates_section_queries_are_pasteable_and_run(pristine):
    queries = template_queries()
    assert {"T9", "T10"} <= set(queries)
    for name, cypher in queries.items():
        assert '"' not in cypher and "$" not in cypher, name  # safe inside -c "..."
        rows = pristine.read(cypher)
        assert isinstance(rows, list)
    assert [r["status"] for r in pristine.read(queries["T9"])] == [
        "ready",
        "ready",
        "blocked",
        "ready",
        "blocked",
        "ready",
    ]
    assert len(pristine.read(queries["T5"])) == 5
    assert len(pristine.read(queries["T2"])) == 2


@pytest.mark.skipif(not RELATE_EXE.exists(), reason="the relate CLI is not installed")
def test_templates_section_runs_with_the_relate_cli_read_only(pristine):
    pristine.flush()
    for name, cypher in template_queries().items():
        done = subprocess.run(
            [str(RELATE_EXE), "-d", pristine.path, "--read-only", "--json", "-c", cypher],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert done.returncode == 0, (name, done.stdout[-300:], done.stderr[-300:])
        assert json.loads(done.stdout)["data"] is not None


# --- suggestions -----------------------------------------------------------------------------


def assert_runnable(store, chips: list) -> None:
    assert 0 < len(chips) <= 5
    names = {t.name for t in TOOLS}
    for chip in chips:
        assert sorted(chip) == ["arguments", "text", "tool"]
        assert chip["tool"] in names and chip["text"].endswith("?")
        result = run_tool(store, chip["tool"], chip["arguments"])
        assert result["status"] != "error", (chip, result["answer"]["text"])
        assert result["arguments"] == chip["arguments"]


def test_suggestions_on_a_clean_shipment(pristine):
    chips = suggestions(pristine, "SHP-001")
    assert [(c["text"], c["tool"]) for c in chips] == [
        ("Where does the draft B/L seal number come from?", "trace_value"),
        ("Which documents copy the seal number?", "copies_of"),
        ("Is SHP-001 ready to present?", "readiness"),
        ("What if the vessel changes?", "what_if"),
    ]
    assert chips[0]["arguments"] == BL_SEAL_ARGS
    assert chips[1]["arguments"] == SEAL_ARGS
    assert chips[3]["arguments"]["document_type"] == "booking_confirmation"
    assert chips[3]["arguments"]["field"] == "vessel"
    assert_runnable(pristine, chips)


def test_suggestions_with_open_stale_findings(changed):
    chips = suggestions(changed, "SHP-001")
    assert [(c["text"], c["tool"]) for c in chips] == [
        ("Why is the draft B/L seal number wrong?", "explain_finding"),
        ("What has to be re-issued?", "reissue_list"),
        ("Where does the draft B/L seal number come from?", "trace_value"),
        ("Which documents copy the seal number?", "copies_of"),
        ("Is SHP-001 ready to present?", "readiness"),
    ]
    assert chips[0]["arguments"] == {"finding_key": "SHP-001/C1/draft_bl/seal_no@1"}
    assert_runnable(changed, chips)


def test_suggestions_after_corrections_offer_the_history(corrected):
    chips = suggestions(corrected, "SHP-001")
    assert [(c["text"], c["tool"]) for c in chips][:2] == [
        ("What changed in SHP-001 today?", "value_history"),
        ("Where does the draft B/L seal number come from?", "trace_value"),
    ]
    assert chips[0]["arguments"] == SEAL_ARGS
    assert "What if the vessel changes?" in [c["text"] for c in chips]
    assert_runnable(corrected, chips)


def test_suggestions_for_other_open_findings(pristine):
    chips = suggestions(pristine, "SHP-003")
    assert [c["tool"] for c in chips] == [
        "explain_finding",
        "reissue_list",
        "open_findings",
        "trace_value",
        "copies_of",
    ]
    assert chips[0]["arguments"] == {"finding_key": "SHP-003/C2/commercial_invoice/net_weight_kg@1"}
    assert chips[2]["arguments"] == {"ref": "SHP-003", "check": "any"}
    assert_runnable(pristine, chips)
    assert_runnable(pristine, suggestions(pristine, "SHP-005"))


def test_suggestions_without_a_shipment_or_with_an_unknown_one(pristine):
    chips = suggestions(pristine, None)
    assert [c["tool"] for c in chips] == ["readiness", "compare_shipments"]
    assert chips[0]["arguments"] == {"ref": "all"}
    assert_runnable(pristine, chips)
    assert suggestions(pristine, "SHP-999") == []


def test_every_shipment_gets_runnable_suggestions(pristine):
    for ref in REFS:
        assert_runnable(pristine, suggestions(pristine, ref))


# --- row keys (the source of each row's citation) --------------------------------------------


def row_key_cases(store):
    """One answered run per tool, with the primary key each row is expected to cite."""
    return [
        ("shipment_overview", {"ref": "SHP-001"}, "SHP-001/booking_confirmation"),
        ("open_findings", {"ref": "SHP-003", "check": "any"}, None),
        ("trace_value", BL_SEAL_ARGS, "SHP-001/draft_bl/seal_no@1"),
        ("copies_of", SEAL_ARGS, "SHP-001/commercial_invoice/seal_no@1"),
        ("compare_field", {"ref": "SHP-003", "field": "net_weight_kg"}, None),
        ("value_history", SEAL_ARGS, "SHP-001/container_seal_notice/seal_no@1"),
        ("readiness", {"ref": "all"}, "SHP-001"),
        (
            "compare_shipments",
            {"ref_a": "SHP-001", "ref_b": "SHP-002", "document_type": "booking_confirmation"},
            None,
        ),
        ("what_if", {**SEAL_ARGS, "new_raw": "RS47882505"}, None),
    ]


def test_row_keys_are_one_node_key_per_row_for_every_tool(pristine):
    for name, arguments, first in row_key_cases(pristine):
        result = run(pristine, name, **arguments)
        keys = ask_tools.row_keys(name, result["rows"])
        assert len(keys) == len(result["rows"]) > 0, name
        assert all(isinstance(k, str) and k.startswith("SHP-") for k in keys), (name, keys)
        if first:
            assert keys[0] == first, name
        if name != "readiness":
            assert set(keys) <= set(result["node_keys"]) | set(result["path_keys"]), name


def test_row_keys_of_findings_point_at_the_wrong_value(changed):
    result = run(changed, "open_findings", ref="SHP-001", check="C1")
    keys = ask_tools.row_keys("open_findings", result["rows"])
    assert keys == [r["about"] for r in result["rows"]]
    assert "SHP-001/draft_bl/seal_no@1" in keys
    result = run(changed, "reissue_list", ref="SHP-001")
    keys = ask_tools.row_keys("reissue_list", result["rows"])
    assert "SHP-001/draft_bl/seal_no@1" in keys and len(keys) == len(result["rows"])
    explained = run(changed, "explain_finding", finding_key="SHP-001/C1/draft_bl/seal_no@1")
    assert ask_tools.row_keys("explain_finding", explained["rows"]) == [
        "SHP-001/draft_bl/seal_no@1"
    ]


def test_row_keys_unknown_tool_and_empty_rows():
    assert ask_tools.row_keys("trace_value", []) == []
    with pytest.raises(KeyError):
        ask_tools.row_keys("nope", [])
    assert ask_tools.row_keys("trace_value", [{"raw": "x"}]) == [None]
