"""Evaluation against the ground truth and against text search (SPEC 10.1, 10.2).

``run_evaluation`` works on a temporary copy of the store, so the store it is given is only ever
read by ``shutil.copytree``, never opened.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from shipset import change
from shipset.checks import run_checks
from shipset.models import CHECK_C1, FINDING_OPEN, Finding
from shipset.search import search_values
from shipset.store import GraphStore

REPO_ROOT = Path(__file__).resolve().parent.parent

#: A word as the ``value_raw`` index splits text: a run of letters and digits (SPEC 10.2).
WORD = re.compile(r"[^\W_]+")
SEARCH_LIMIT = 50
NO = "no"

COUNT_OPEN_FINDINGS = (
    "MATCH (f:Finding {status: $open}) WHERE f.key STARTS WITH $prefix RETURN count(f) AS n"
)


def format_table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    """Rows as aligned plain text under ``headers``; the last column is not padded."""
    cells = [[str(c) for c in headers]] + [[str(c) for c in row] for row in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(len(headers))]
    lines = []
    for row in cells:
        padded = [cell.ljust(width) for cell, width in zip(row[:-1], widths)] + [row[-1]]
        lines.append("  ".join(padded).rstrip())
    return "\n".join(lines)


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _clear_read_only(func, path, _exc) -> None:  # type: ignore[no-untyped-def]
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _remove_tree(path: Path) -> None:
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_clear_read_only)
    else:
        shutil.rmtree(path, onerror=_clear_read_only)


def _error_key(finding: Finding) -> tuple[str, str, str, str]:
    return (finding.shipment_ref, finding.check, finding.document_type, finding.field)


def _recall_and_false_positives(findings: Sequence[Finding], errors: dict) -> tuple[dict, dict]:
    planted = sorted(
        (e["shipment"], e["check"], e["document_type"], e["field"]) for e in errors["errors"]
    )
    reported = {_error_key(f) for f in findings}
    missed = [list(key) for key in planted if key not in reported]
    found = len(planted) - len(missed)
    percent = round(100.0 * found / len(planted), 1) if planted else 100.0
    recall = {"planted": len(planted), "found": found, "percent": percent, "missed": missed}
    expected = set(planted)
    extra = sorted(f.key for f in findings if _error_key(f) not in expected)
    return recall, {"count": len(extra), "findings": extra}


def _pairs(items: Sequence[dict] | Sequence[Finding]) -> list[list[str]]:
    return sorted(
        [x.document_type, x.field] if isinstance(x, Finding) else [x["document_type"], x["field"]]
        for x in items
    )


def search_term(raw: str) -> str:
    """The longest word of ``raw`` as the full-text index splits it (first on a tie)."""
    words = WORD.findall(raw)
    return max(words, key=len) if words else ""


def _text_search(store: GraphStore, received: change.ChangeResult) -> list[dict]:
    """SPEC 10.2: per changed field, full-text search for the old value beside the C1 answer."""
    ref = received.shipment_ref
    rows = []
    for _doc_type, field, old_raw, _new_raw in sorted(received.fields, key=lambda f: f[1]):
        term = search_term(old_raw)
        hits = search_values(store, term, SEARCH_LIMIT)
        found = sorted({_document_of(h["key"]) for h in hits if h["current"]})
        stale = sorted(
            {
                _document_of(f.about_key)
                for f in received.findings
                if f.check == CHECK_C1 and f.field == field
            }
        )
        rows.append(
            {
                "shipment": ref,
                "field": field,
                "old_raw": old_raw,
                "term": term,
                "hits": len(hits),
                "truncated": len(hits) >= SEARCH_LIMIT,
                "documents_found": found,
                "superseded_hits": sorted(h["key"] for h in hits if not h["current"]),
                "stale_documents": stale,
                "missed": [d for d in stale if d not in found],
                "extra": [d for d in found if d not in stale],
                "authority_identified": NO,
                "corrected_value_proposed": NO,
            }
        )
    return rows


def _document_of(value_key: str) -> str:
    """``SHP-001/draft_bl`` from ``SHP-001/draft_bl/seal_no@1``."""
    return value_key.rsplit("/", 1)[0]


def _scenario(store: GraphStore, fixtures: Path, spec: dict) -> tuple[dict, list[dict]]:
    """Receive one scenario change, compare C1 with the expected stale set, then correct it."""
    ref = spec["shipment"]
    text = (fixtures / spec["file"]).read_text(encoding="utf-8")
    received = change.receive_change(store, ref, text)
    expected = _pairs(spec["stale"])
    reported = _pairs([f for f in received.findings if f.check == CHECK_C1])
    searched = _text_search(store, received)
    change.apply_corrections(store, ref)
    open_after = store.read(COUNT_OPEN_FINDINGS, {"prefix": f"{ref}/", "open": FINDING_OPEN})[0][
        "n"
    ]
    scenario = {
        "shipment": ref,
        "document_type": spec["document_type"],
        "change_key": received.change_key,
        "stale_expected": expected,
        "stale_reported": reported,
        "missing": [p for p in expected if p not in reported],
        "extra": [p for p in reported if p not in expected],
        "stale_match": reported == expected,
        "open_after_corrections": open_after,
    }
    return scenario, searched


def _targets(recall: dict, false_positives: dict, scenarios: Sequence[dict]) -> list[dict]:
    """The SPEC 10.1 table: metric, target, result and whether it was met."""
    matched = sum(1 for s in scenarios if s["stale_match"])
    rows = [
        (
            "Planted errors found (recall)",
            "100%",
            f"{recall['percent']:g}% ({recall['found']} of {recall['planted']})",
            recall["found"] == recall["planted"],
        ),
        (
            "False positives (findings matching no planted error)",
            "0",
            str(false_positives["count"]),
            false_positives["count"] == 0,
        ),
        (
            "Scenarios: reported stale set equals expected",
            f"{len(scenarios)} of {len(scenarios)}",
            f"{matched} of {len(scenarios)}",
            matched == len(scenarios),
        ),
    ]
    rows += [
        (
            f"Open findings after corrections: {s['shipment']}",
            "0",
            str(s["open_after_corrections"]),
            s["open_after_corrections"] == 0,
        )
        for s in scenarios
    ]
    return [dict(zip(("metric", "target", "result", "met"), row)) for row in rows]


def _evaluate_copy(store: GraphStore, fixtures: Path) -> dict:
    errors = _load(fixtures / "expected" / "errors.json")
    recall, false_positives = _recall_and_false_positives(run_checks(store), errors)
    specs = _load(fixtures / "expected" / "changes.json")["changes"]
    scenarios, text_search = [], []
    for spec in specs:
        scenario, searched = _scenario(store, fixtures, spec)
        scenarios.append(scenario)
        text_search.extend(searched)
    targets = _targets(recall, false_positives, scenarios)
    return {
        "passed": all(t["met"] for t in targets),
        "targets": targets,
        "recall": recall,
        "false_positives": false_positives,
        "scenarios": scenarios,
        "text_search": text_search,
    }


def run_evaluation(store_dir: str | Path, fixtures_dir: str | Path | None = None) -> dict:
    """SPEC 10.1 and 10.2 on a temporary copy of ``store_dir``; the copy is deleted after."""
    fixtures = Path(fixtures_dir) if fixtures_dir is not None else REPO_ROOT / "fixtures"
    scratch = Path(tempfile.mkdtemp(prefix="shipset-evaluate-"))
    try:
        copy = scratch / "store"
        shutil.copytree(Path(store_dir), copy)
        store = GraphStore(str(copy))
        try:
            return _evaluate_copy(store, fixtures)
        finally:
            store.close()
    finally:
        _remove_tree(scratch)


# --- Plain-text report -----------------------------------------------------------------------

TITLE_10_1 = "SPEC 10.1 Correctness against ground truth"
TITLE_10_2 = "SPEC 10.2 Text search for the old value, after the change and before corrections"
SEARCH_NOTE = (
    "Search term: the longest word of the old value as the source document wrote it, searched "
    "alone (LIMIT {limit}); a document counts as found when one of its current values matches."
)
HEADERS_10_1 = ("metric", "target", "result", "met")
HEADERS_10_2 = (
    "shipment",
    "field",
    "old value",
    "term",
    "stale found",
    "missed by search",
    "found, not stale",
    "authority identified",
    "corrected value proposed",
)
PASSED_LINE = "evaluate: every SPEC 10.1 target met"
FAILED_LINE = "evaluate: {n} SPEC 10.1 target(s) missed"


def _short(document_key: str, ref: str) -> str:
    """``draft_bl`` for a document of ``ref``, the full key for another shipment's."""
    shipment, _, doc_type = document_key.partition("/")
    return doc_type if shipment == ref else document_key


def _names(keys: Sequence[str], ref: str) -> str:
    return ", ".join(_short(k, ref) for k in keys) or "-"


def render_text(report: dict) -> str:
    """The SPEC 10.1 and 10.2 tables of ``run_evaluation`` as aligned plain text."""
    targets = [
        (t["metric"], t["target"], t["result"], "yes" if t["met"] else "no")
        for t in report["targets"]
    ]
    searches = [
        (
            r["shipment"],
            r["field"],
            r["old_raw"],
            r["term"],
            f"{len(r['stale_documents']) - len(r['missed'])} of {len(r['stale_documents'])}",
            _names(r["missed"], r["shipment"]),
            _names(r["extra"], r["shipment"]),
            r["authority_identified"],
            r["corrected_value_proposed"],
        )
        for r in report["text_search"]
    ]
    missed = sum(1 for t in report["targets"] if not t["met"])
    return "\n".join(
        [
            TITLE_10_1,
            format_table(HEADERS_10_1, targets),
            "",
            TITLE_10_2,
            SEARCH_NOTE.format(limit=SEARCH_LIMIT),
            format_table(HEADERS_10_2, searches),
            "",
            PASSED_LINE if missed == 0 else FAILED_LINE.format(n=missed),
        ]
    )
