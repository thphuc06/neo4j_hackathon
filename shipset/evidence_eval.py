"""Ground truth, scoring and live evaluation for the Phase 8 document corpus (work package 8C).

Without ``--live`` the module only validates the ground-truth files in ``data/variants/`` and prints
a summary; it never touches the network. With ``--live`` it runs the product extractors
(``document_extract.extract_document`` and ``weight_extract.extract_weight_document``) on the
rendered synthetic files and on the public pages in ``public.json``, scores every answer against the
ground truth and writes ``output/variants/report.md`` and ``report.json``.

The scoring functions read answers defensively. An answer in the older shape (no ``rejected``,
``references``, ``seal_party``, ``scope`` or ``warnings``) still scores; the parts it cannot show
are reported as "not returned" instead of failing.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from shipset.normalize import iso6346_valid, normalize

ROOT = Path(__file__).resolve().parent.parent
VARIANTS_DIR = ROOT / "data" / "variants"
TEMPLATES_ROOT = ROOT / "scripts" / "variant_docs"
OUTPUT_DIR = ROOT / "output" / "variants"
PUBLIC_CACHE = ROOT / "output" / "public"

DOCUMENT_TYPES = (
    "bill_of_lading",
    "shipping_instruction",
    "packing_list",
    "vgm_declaration",
    "equipment_interchange_receipt",
    "terminal_incident_report",
    "terminal_operations_email",
    "customs_examination_report",
    "weighbridge_ticket",
    "stowage_plan",
    "commercial_invoice",
    "unsupported",
)
REFERENCE_KINDS = (
    "bill_of_lading",
    "booking",
    "shipping_bill",
    "bill_of_entry",
    "invoice",
    "manifest",
    "other",
)
SEAL_PARTIES = ("carrier", "shipper", "customs", "terminal", "unknown")
WEIGHT_BASES = ("gross_cargo_weight", "planned_vgm", "verified_vgm", "weighed_gross_mass")
WEIGHT_SCOPES = ("container", "single_container_total")
RUN_PARTS = ("seals", "weights")
FORMATS = ("pdf", "scan")
KG_TOLERANCE = 1.0
MAX_DOWNLOAD_BYTES = 120 * 1024 * 1024
# Features the synthetic corpus must cover (SPEC section 8C and the work package brief).
REQUIRED_FEATURES = (
    "marks_column_seal",
    "multi_seal_parties",
    "narrative_prose",
    "european_decimals",
    "lbs",
    "vietnamese",
    "single_container_total",
    "no_container_facts",
    "wrong_check_digit",
    "non_iso_identifier",
)
MIN_SYNTHETIC_DOCUMENTS = 10

_CONTAINER_SHAPE = re.compile(r"[A-Z]{3}[UJZ][0-9]{7}")
_PLAIN_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_WARNING_ALIASES = {
    "check_digit": ("check_digit", "check digit", "check-digit"),
    "ambiguous_amount": ("ambiguous",),
}

SealFn = Callable[[bytes, str], dict]
WeightFn = Callable[[bytes, str, str], dict]


class GroundTruthError(ValueError):
    """A ground-truth file or the corpus as a whole is invalid."""


# ----------------------------------------------------------------------------- local number parsing


def parse_amount(raw: str) -> float:
    """Parse a printed number such as 1,258.00, 1.258,00, 1 258,5 or 12.345 into a float.

    A single separator followed by exactly three digits is read as thousands only when at most
    three digits precede it ('12.345'); otherwise it is a decimal ('27615.000').
    """
    text = str(raw).strip().replace(" ", " ").replace(" ", " ")
    if not re.fullmatch(r"[0-9][0-9 .,]*", text):
        raise ValueError(f"Not a number: {raw!r}")
    spaced = re.fullmatch(r"(\d{1,3}(?: \d{3})+)(?:[.,](\d+))?", text)
    if spaced:
        whole = spaced.group(1).replace(" ", "")
        return float(whole + ("." + spaced.group(2) if spaced.group(2) else ""))
    text = text.replace(" ", "")
    dots, commas = text.count("."), text.count(",")
    if dots and commas:
        decimal = "." if text.rfind(".") > text.rfind(",") else ","
        thousands = "," if decimal == "." else "."
        text = text.replace(thousands, "").replace(decimal, ".")
    elif dots + commas > 1:
        text = text.replace("." if dots else ",", "")
    elif dots + commas == 1:
        sep = "." if dots else ","
        whole, frac = text.split(sep)
        grouped = len(frac) == 3 and 1 <= len(whole) <= 3 and not whole.startswith("0")
        text = whole + frac if grouped else whole + "." + frac
    return float(text)


_KG_UNITS = {"kg", "kgs", "kgm", "kilo", "kilos", "kilogram", "kilograms"}
_TONNE_UNITS = {"t", "mt", "tne", "tonne", "tonnes", "metric ton", "metric tons", "tấn", "tan"}
_TON_UNITS = {"ton", "tons"}
_POUND_UNITS = {"lb", "lbs", "pound", "pounds"}
_POUND_KG = 0.45359237


def unit_factor(unit: str) -> float:
    """Return the kilograms in one printed unit; raise ValueError for an unknown unit."""
    key = unit.strip().casefold().rstrip(".")
    if key in _KG_UNITS:
        return 1.0
    if key in _TONNE_UNITS or key in _TON_UNITS:
        return 1000.0
    if key in _POUND_UNITS:
        return _POUND_KG
    raise ValueError(f"Unknown weight unit: {unit!r}")


def weight_to_kg(raw_amount: str, unit: str) -> float:
    """Convert a printed amount and unit to kilograms."""
    return parse_amount(raw_amount) * unit_factor(unit)


# ----------------------------------------------------------------------------- ground-truth loading


def _fail(where: str, message: str) -> None:
    raise GroundTruthError(f"{where}: {message}")


def _container_key(raw: Any) -> str:
    text = str(raw or "").strip()
    try:
        return normalize("container_no", text)
    except Exception:  # keep scoring even for an unexpected value
        return re.sub(r"[\s-]+", "", text).upper()


def _seal_key(raw: Any) -> str:
    text = str(raw or "").strip()
    try:
        key = normalize("seal_no", text)
    except Exception:
        key = re.sub(r"[\s-]+", "", text).upper()
    for prefix in ("SEALNO", "SEAL"):
        if key.startswith(prefix) and len(key) > len(prefix) + 2:
            return key[len(prefix):]
    return key


def _ref_key(raw: Any) -> str:
    return re.sub(r"[\s-]+", "", str(raw or "")).upper()


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_ground_truth(doc: dict, *, where: str, check_template: bool = True) -> dict:
    """Check one ground-truth document and return it; raise GroundTruthError when invalid."""
    if not isinstance(doc, dict):
        _fail(where, "must be a JSON object")
    for key in ("name", "template", "document_type", "references", "seals", "weights",
                "rejected_identifiers", "warnings", "notes"):
        if key not in doc:
            _fail(where, f"missing key {key!r}")
    if not isinstance(doc["name"], str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", doc["name"]):
        _fail(where, "name must be lower-case letters, digits and dashes")
    if doc["document_type"] not in DOCUMENT_TYPES:
        _fail(where, f"unknown document_type {doc['document_type']!r}")
    if not isinstance(doc["notes"], str) or not doc["notes"].strip():
        _fail(where, "notes must be a non-empty string")
    template = doc["template"]
    if template != "public" and check_template:
        if not isinstance(template, str) or not (TEMPLATES_ROOT / template).is_file():
            _fail(where, f"template file not found: {template!r}")
    for ref in _list(doc, "references", where):
        if not isinstance(ref, dict) or ref.get("kind") not in REFERENCE_KINDS:
            _fail(where, f"bad reference {ref!r}")
        if not isinstance(ref.get("value"), str) or not ref["value"].strip():
            _fail(where, f"bad reference value {ref!r}")

    warned = {(_container_key(w.get("container")), w.get("code")) for w in doc["warnings"]
              if isinstance(w, dict)}
    seen_pairs = set()
    containers = set()
    for row in _list(doc, "seals", where):
        if not isinstance(row, dict):
            _fail(where, f"bad seal row {row!r}")
        container = _container_key(row.get("container"))
        seal = _seal_key(row.get("seal"))
        if not container or not seal:
            _fail(where, f"seal row needs container and seal: {row!r}")
        party = row.get("party")
        if party is not None and party not in SEAL_PARTIES:
            _fail(where, f"unknown seal party {party!r}")
        if (container, seal) in seen_pairs:
            _fail(where, f"duplicate seal row {container} / {seal}")
        seen_pairs.add((container, seal))
        containers.add(container)
    for row in _list(doc, "weights", where):
        if not isinstance(row, dict):
            _fail(where, f"bad weight row {row!r}")
        container = _container_key(row.get("container"))
        if not container:
            _fail(where, f"weight row needs a container: {row!r}")
        if row.get("basis") not in WEIGHT_BASES:
            _fail(where, f"unknown weight basis {row.get('basis')!r}")
        if row.get("scope") not in WEIGHT_SCOPES:
            _fail(where, f"unknown weight scope {row.get('scope')!r}")
        if not _is_number(row.get("kg")) or row["kg"] <= 0:
            _fail(where, f"kg must be a positive number: {row!r}")
        if row.get("raw_amount") and row.get("unit"):
            try:
                computed = weight_to_kg(row["raw_amount"], row["unit"])
            except ValueError as error:
                _fail(where, f"{container}: {error}")
            if abs(computed - row["kg"]) > KG_TOLERANCE:
                _fail(where, f"{container}: {row['raw_amount']} {row['unit']} is "
                      f"{computed:.1f} kg, not {row['kg']}")
        containers.add(container)
    totals = [w for w in doc["weights"] if w["scope"] == "single_container_total"]
    if totals and len({_container_key(w["container"]) for w in doc["weights"]}) != 1:
        _fail(where, "single_container_total needs exactly one distinct container")
    for container in sorted(containers):
        if not _CONTAINER_SHAPE.fullmatch(container):
            _fail(where, f"{container} is not an ISO 6346 shape; list it under "
                  "rejected_identifiers instead")
        if not iso6346_valid(container) and (container, "check_digit") not in warned:
            _fail(where, f"{container} has a wrong check digit but no check_digit warning")
    for ident in _list(doc, "rejected_identifiers", where):
        if not isinstance(ident, str) or not ident.strip():
            _fail(where, f"bad rejected identifier {ident!r}")
        if _CONTAINER_SHAPE.fullmatch(_container_key(ident)):
            _fail(where, f"{ident} has a valid ISO shape and would not be rejected")
    for warning in doc["warnings"]:
        if not isinstance(warning, dict) or not warning.get("code"):
            _fail(where, f"bad warning {warning!r}")
        if _container_key(warning.get("container")) not in containers:
            _fail(where, f"warning for a container not in the document: {warning!r}")
    run = doc.get("run")
    if run is not None and (
        not isinstance(run, list) or not run or any(part not in RUN_PARTS for part in run)
    ):
        _fail(where, f"run must be a non-empty subset of {list(RUN_PARTS)}")
    basis = doc.get("weight_basis")
    if basis is not None and basis not in WEIGHT_BASES:
        _fail(where, f"unknown weight_basis {basis!r}")
    return doc


def _list(doc: dict, key: str, where: str) -> list:
    value = doc.get(key)
    if not isinstance(value, list):
        _fail(where, f"{key} must be a list")
    return value


def _validate_source(doc: dict, files: dict, where: str) -> dict:
    source = doc.get("source")
    if not isinstance(source, dict) or source.get("file") not in files:
        _fail(where, f"source.file must name an entry of 'files': {source!r}")
    pages = source.get("pages")
    if (not isinstance(pages, list) or not pages
            or any(type(p) is not int or p < 1 for p in pages)):
        _fail(where, "source.pages must be a list of 1-based page numbers")
    spec = files[source["file"]]
    url = spec.get("url", "")
    cache = spec.get("cache", "")
    if not url.startswith("https://"):
        _fail(where, "public file URL must be https")
    if not _PLAIN_FILENAME.fullmatch(cache) or not cache.lower().endswith(".pdf"):
        _fail(where, f"cache must be a plain .pdf file name: {cache!r}")
    doc["source"] = {
        "file": source["file"],
        "pages": pages,
        "url": url,
        "cache": cache,
        "local_fallbacks": list(spec.get("local_fallbacks", [])),
    }
    return doc


def load_ground_truth(path: Path) -> dict:
    """Load and validate one synthetic ground-truth JSON file."""
    path = Path(path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GroundTruthError(f"{path.name}: cannot read ({error})") from None
    where = path.name
    validate_ground_truth(doc, where=where)
    if doc["name"] != path.stem:
        _fail(where, f"name {doc['name']!r} must equal the file name")
    return doc


def load_public(path: Path) -> list:
    """Load and validate public.json; each document gains a resolved ``source``."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GroundTruthError(f"{path.name}: cannot read ({error})") from None
    files = data.get("files")
    documents = data.get("documents")
    if not isinstance(files, dict) or not isinstance(documents, list):
        raise GroundTruthError(f"{path.name}: needs 'files' (object) and 'documents' (list)")
    result = []
    for index, doc in enumerate(documents):
        where = f"{path.name}[{index}]"
        validate_ground_truth(doc, where=where, check_template=False)
        if doc["template"] != "public":
            _fail(where, "public documents must have template 'public'")
        result.append(_validate_source(doc, files, where))
    return result


def check_corpus(documents: list) -> list:
    """Return corpus-level problems: duplicates, coverage, the deliberate wrong check digit."""
    problems = []
    names = [d["name"] for d in documents]
    for name in sorted({n for n in names if names.count(n) > 1}):
        problems.append(f"duplicate document name {name!r}")
    synthetic = [d for d in documents if d["template"] != "public"]
    if len(synthetic) < MIN_SYNTHETIC_DOCUMENTS:
        problems.append(f"need at least {MIN_SYNTHETIC_DOCUMENTS} synthetic documents, "
                        f"found {len(synthetic)}")
    wrong = [
        (d["name"], c)
        for d in synthetic
        for c in sorted(_truth_containers(d))
        if not iso6346_valid(c)
    ]
    if len(wrong) != 1:
        problems.append(f"expected exactly one wrong-check-digit container, found {wrong}")
    if not any(d["rejected_identifiers"] for d in synthetic):
        problems.append("no synthetic document has a rejected non-ISO identifier")
    covered = {f for d in synthetic for f in d.get("features", [])}
    for feature in REQUIRED_FEATURES:
        if feature not in covered:
            problems.append(f"no synthetic document covers feature {feature!r}")
    return problems


def _truth_containers(doc: dict) -> set:
    found = {_container_key(row["container"]) for row in doc["seals"]}
    found |= {_container_key(row["container"]) for row in doc["weights"]}
    return found


def load_corpus(directory: Path = VARIANTS_DIR, *, only: str = "") -> list:
    """Load every ground-truth file (synthetic and public) and check the corpus as a whole."""
    directory = Path(directory)
    documents = []
    errors = []
    for path in sorted(directory.glob("*.json")):
        try:
            if path.name == "public.json":
                documents.extend(load_public(path))
            else:
                documents.append(load_ground_truth(path))
        except GroundTruthError as error:
            errors.append(str(error))
    if not errors:
        errors.extend(check_corpus(documents))
    if errors:
        raise GroundTruthError("\n".join(errors))
    if only:
        wanted = {n.strip() for n in only.split(",") if n.strip()}
        unknown = wanted - {d["name"] for d in documents}
        if unknown:
            raise GroundTruthError(f"No document named {', '.join(sorted(unknown))}.")
        documents = [d for d in documents if d["name"] in wanted]
    return documents


# ----------------------------------------------------------------------------- reading answers


def _rows(answer: Any, key: str = "observations") -> list:
    rows = answer.get(key) if isinstance(answer, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _answer_container(row: dict, *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return _container_key(value)
    identity = row.get("container")
    if isinstance(identity, dict):
        for key in ("raw", "normalized"):
            value = identity.get(key)
            if isinstance(value, str) and value.strip():
                return _container_key(value)
    return ""


def _answer_kg(row: dict) -> Optional[float]:
    """Return kilograms from the answer's ``kg``, else from its raw amount and unit."""
    value = row.get("kg")
    if value is not None and not isinstance(value, bool):
        try:
            return float(value)
        except (TypeError, ValueError):
            pass
    try:
        return weight_to_kg(str(row["raw_amount"]), str(row["unit"]))
    except (KeyError, ValueError):
        return None


def _seals_equivalent(a: str, b: str) -> bool:
    """Exact match, or the same digits with a short letter prefix dropped on one side."""
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    prefix = long_[: len(long_) - len(short)]
    return len(short) >= 4 and long_.endswith(short) and prefix.isalpha() and len(prefix) <= 3


def _ratio(num: int, den: int) -> Optional[float]:
    return None if den == 0 else num / den


# ----------------------------------------------------------------------------- scoring


def score_document_type(expected: str, seal_answer: Any, weight_answer: Any) -> dict:
    """Compare the answer's document_type with the expected one."""
    got_seal = seal_answer.get("document_type") if isinstance(seal_answer, dict) else None
    got_weight = weight_answer.get("document_type") if isinstance(weight_answer, dict) else None
    primary = got_seal if seal_answer is not None else got_weight
    return {
        "expected": expected,
        "seal": got_seal,
        "weight": got_weight,
        "ok": None if primary is None else primary == expected,
        "weight_ok": None if got_weight is None else got_weight == expected,
    }


def _answer_references(answer: Any) -> tuple:
    """Return (references, legacy) from one answer; legacy means only bill_of_lading was given."""
    if not isinstance(answer, dict):
        return [], False
    refs = [r for r in answer.get("references") or [] if isinstance(r, dict)]
    if "references" in answer:
        return refs, False
    bill = answer.get("bill_of_lading")
    if isinstance(bill, str) and bill.strip():
        return [{"kind": "bill_of_lading", "value": bill}], True
    return [], False


def score_references(expected: list, seal_answer: Any, weight_answer: Any) -> dict:
    """Score reference recall by normalised value; kind accuracy is reported for matches."""
    returned = []
    legacy = False
    available = False
    for answer in (seal_answer, weight_answer):
        refs, was_legacy = _answer_references(answer)
        returned.extend(refs)
        legacy = legacy or was_legacy
        if isinstance(answer, dict) and ("references" in answer or "bill_of_lading" in answer):
            available = True
    by_value = {}
    for ref in returned:
        by_value.setdefault(_ref_key(ref.get("value")), []).append(ref.get("kind"))
    found = 0
    kind_correct = 0
    missing = []
    for ref in expected:
        kinds = by_value.get(_ref_key(ref["value"]))
        if kinds is None:
            missing.append(ref)
            continue
        found += 1
        kind_correct += 1 if ref["kind"] in kinds else 0
    return {
        "expected": len(expected),
        "found": found,
        "recall": _ratio(found, len(expected)),
        "kind_correct": kind_correct,
        "missing": [r["value"] for r in missing],
        "returned": available,
        "legacy": legacy,
    }


def score_seals(expected: list, answer: Any) -> dict:
    """Score seal recall and precision on (container, seal), plus container and party."""
    got = []
    seen = set()
    for row in _rows(answer):
        container = _answer_container(row, "container_no")
        seal = _seal_key(row.get("seal_no"))
        if not container or not seal or (container, seal) in seen:
            continue
        seen.add((container, seal))
        party = row.get("seal_party")
        got.append({"container": container, "seal": seal, "party": party if party else None,
                    "used": False})
    party_returned = any(g["party"] is not None for g in got)
    matched = loose = 0
    missed = []
    party_scored = party_correct = 0
    party_wrong = []
    for want in expected:
        container, seal = _container_key(want["container"]), _seal_key(want["seal"])
        hit = next((g for g in got if not g["used"] and g["container"] == container
                    and g["seal"] == seal), None)
        if hit is None:
            hit = next((g for g in got if not g["used"] and g["container"] == container
                        and _seals_equivalent(g["seal"], seal)), None)
            loose += 1 if hit else 0
        if hit is None:
            missed.append({"container": container, "seal": seal})
            continue
        hit["used"] = True
        matched += 1
        if want.get("party") is not None and hit["party"] is not None:
            party_scored += 1
            if hit["party"] == want["party"]:
                party_correct += 1
            else:
                party_wrong.append({"container": container, "seal": seal,
                                    "expected": want["party"], "got": hit["party"]})
    extra = [{"container": g["container"], "seal": g["seal"]} for g in got if not g["used"]]
    want_containers = {_container_key(w["container"]) for w in expected}
    got_containers = {g["container"] for g in got}
    both = want_containers & got_containers
    party_applicable = any(w.get("party") is not None for w in expected)
    return {
        "expected": len(expected),
        "returned": len(got),
        "matched": matched,
        "loose": loose,
        "recall": _ratio(matched, len(expected)),
        "precision": _ratio(matched, len(got)),
        "missed": missed,
        "extra": extra,
        "clean": not missed and not extra,
        "containers": {
            "expected": len(want_containers),
            "returned": len(got_containers),
            "matched": len(both),
            "recall": _ratio(len(both), len(want_containers)),
            "precision": _ratio(len(both), len(got_containers)),
        },
        "party": {
            "applicable": party_applicable,
            "returned": party_returned,
            "scored": party_scored,
            "correct": party_correct,
            "accuracy": _ratio(party_correct, party_scored),
            "wrong": party_wrong,
        },
    }


def score_weights(expected: list, answer: Any, *, tolerance: float = KG_TOLERANCE,
                  partial: bool = False) -> dict:
    """Score weight rows by container, basis and kilograms within ``tolerance``.

    With ``partial`` the expected rows are a sample of a longer list: precision is not scored.
    """
    got = []
    for row in _rows(answer):
        got.append({
            "container": _answer_container(row, "container_id"),
            "basis": row.get("basis"),
            "kg": _answer_kg(row),
            "from_raw": row.get("kg") is None,
            "scope": row.get("scope"),
            "used": False,
        })
    scope_returned = any(g["scope"] for g in got)
    matched = scope_scored = scope_correct = 0
    missed = []
    wrong_kg = []
    scope_wrong = []
    for want in expected:
        container = _container_key(want["container"])
        same = [g for g in got if not g["used"] and g["container"] == container
                and (g["basis"] in (None, want["basis"]))]
        hit = next((g for g in same if g["kg"] is not None
                    and abs(g["kg"] - want["kg"]) <= tolerance), None)
        if hit is None:
            if same:
                wrong_kg.append({"container": container, "expected": want["kg"],
                                 "got": same[0]["kg"]})
            else:
                missed.append({"container": container, "expected": want["kg"]})
            continue
        hit["used"] = True
        matched += 1
        if hit["scope"]:
            scope_scored += 1
            if hit["scope"] == want["scope"]:
                scope_correct += 1
            else:
                scope_wrong.append({"container": container, "expected": want["scope"],
                                    "got": hit["scope"]})
    extra = [{"container": g["container"], "kg": g["kg"]} for g in got if not g["used"]]
    unmatched_truth = len(missed) + len(wrong_kg)
    return {
        "expected": len(expected),
        "returned": len(got),
        "matched": matched,
        "recall": _ratio(matched, len(expected)),
        "precision": None if partial else _ratio(matched, len(got)),
        "partial": partial,
        "missed": missed,
        "wrong_kg": wrong_kg,
        "extra": [] if partial else extra,
        "clean": unmatched_truth == 0 and (partial or not extra),
        "scope": {
            "applicable": any(w["scope"] != "container" for w in expected) or bool(got),
            "returned": scope_returned,
            "scored": scope_scored,
            "correct": scope_correct,
            "accuracy": _ratio(scope_correct, scope_scored),
            "wrong": scope_wrong,
        },
    }


def _rejected_entries(answer: Any) -> list:
    out = []
    for row in _rows(answer, "rejected"):
        ident = _answer_container(row, "container_no", "container_id")
        if not ident:
            ident = _container_key(row.get("container_no") or row.get("container_id"))
        out.append({"id": ident, "reason": str(row.get("reason") or ""),
                    "page": row.get("page")})
    return out


def score_rejected(expected: list, seal_answer: Any, weight_answer: Any) -> dict:
    """Check that each non-ISO identifier is rejected with a reason and not imported."""
    answers = [a for a in (seal_answer, weight_answer) if isinstance(a, dict)]
    returned = any("rejected" in a for a in answers)
    entries = [e for a in answers for e in _rejected_entries(a)]
    observed = {
        _answer_container(row, "container_no", "container_id")
        for a in answers
        for row in _rows(a)
    }
    found = []
    reasons = {}
    leaked = []
    for ident in expected:
        key = _container_key(ident)
        hits = [e for e in entries if e["id"] == key]
        if hits:
            found.append(ident)
            reasons[ident] = hits[0]["reason"]
        if key in observed:
            leaked.append(ident)
    expected_keys = {_container_key(i) for i in expected}
    unexpected = [e for e in entries if e["id"] not in expected_keys]
    return {
        "expected": len(expected),
        "found": len(found),
        "returned": returned,
        "reasons": reasons,
        "missing": [i for i in expected if i not in found],
        "leaked": leaked,
        "unexpected": unexpected,
        "ok": len(found) == len(expected) and not leaked,
    }


def _warning_texts(row: dict) -> list:
    texts = []
    for warning in row.get("warnings") or []:
        texts.append(json.dumps(warning, ensure_ascii=False) if isinstance(warning, dict)
                     else str(warning))
    return [t.casefold() for t in texts]


def score_warnings(expected: list, seal_answer: Any, weight_answer: Any) -> dict:
    """Check that each expected warning appears on a row of the right container."""
    answers = [a for a in (seal_answer, weight_answer) if isinstance(a, dict)]
    rows = [row for a in answers for row in _rows(a)]
    returned = any("warnings" in row or isinstance(row.get("container"), dict) for row in rows)
    found = 0
    missing = []
    for want in expected:
        key = _container_key(want["container"])
        code = want["code"]
        needles = _WARNING_ALIASES.get(code, (code.casefold(),))
        hit = False
        for row in rows:
            if _answer_container(row, "container_no", "container_id") != key:
                continue
            if any(n in text for text in _warning_texts(row) for n in needles):
                hit = True
            identity = row.get("container")
            if (code == "check_digit" and isinstance(identity, dict)
                    and identity.get("check_digit_ok") is False):
                hit = True
        if hit:
            found += 1
        else:
            missing.append(want)
    return {"expected": len(expected), "found": found, "returned": returned,
            "missing": [f"{w['container']}:{w['code']}" for w in missing]}


def run_parts(truth: dict) -> list:
    """Return which extractors apply to a document: 'seals' and/or 'weights'."""
    if truth.get("run"):
        return [p for p in RUN_PARTS if p in truth["run"]]
    parts = ["seals"]
    if truth["weights"] or truth.get("weight_basis"):
        parts.append("weights")
    return parts


def weight_bases(truth: dict) -> list:
    """Return the weight bases to request for a document, in a stable order."""
    bases = [b for b in WEIGHT_BASES if any(w["basis"] == b for w in truth["weights"])]
    if not bases and truth.get("weight_basis"):
        bases = [truth["weight_basis"]]
    return bases


def score_document(truth: dict, seal_answer: Any = None, weight_answer: Any = None) -> dict:
    """Score the answers for one document. An extractor that did not run has answer None."""
    scores = {
        "document_type": score_document_type(truth["document_type"], seal_answer, weight_answer),
        "references": score_references(truth["references"], seal_answer, weight_answer),
        "seals": None,
        "weights": None,
        "rejected": score_rejected(truth["rejected_identifiers"], seal_answer, weight_answer),
        "warnings": score_warnings(truth["warnings"], seal_answer, weight_answer),
    }
    if seal_answer is not None:
        scores["seals"] = score_seals(truth["seals"], seal_answer)
    if weight_answer is not None:
        scores["weights"] = score_weights(
            truth["weights"], weight_answer, partial=bool(truth.get("weights_partial")))
    failures, not_returned = _verdicts(truth, scores)
    scores["failures"] = failures
    scores["not_returned"] = not_returned
    scores["status"] = "fail" if failures else ("partial" if not_returned else "pass")
    return scores


def _verdicts(truth: dict, scores: dict) -> tuple:
    failures = []
    not_returned = []
    kind = scores["document_type"]
    if kind["ok"] is False:
        failures.append("document_type")
    seals, weights = scores["seals"], scores["weights"]
    if seals is not None:
        if not seals["clean"]:
            failures.append("seals")
        party = seals["party"]
        if party["applicable"] and not party["returned"]:
            not_returned.append("seal_party")
        elif party["accuracy"] is not None and party["accuracy"] < 1:
            failures.append("seal_party")
    if weights is not None:
        if not weights["clean"]:
            failures.append("weights")
        scope = weights["scope"]
        if weights["matched"] and not scope["returned"]:
            not_returned.append("scope")
        elif scope["accuracy"] is not None and scope["accuracy"] < 1:
            failures.append("scope")
    refs = scores["references"]
    if refs["expected"]:
        if not refs["returned"] or (refs["legacy"] and refs["found"] < refs["expected"]):
            not_returned.append("references")
        elif refs["found"] < refs["expected"]:
            failures.append("references")
    rejected = scores["rejected"]
    if rejected["expected"]:
        if not rejected["returned"]:
            not_returned.append("rejected")
        elif not rejected["ok"]:
            failures.append("rejected")
    warnings = scores["warnings"]
    if warnings["expected"]:
        if not warnings["returned"]:
            not_returned.append("warnings")
        elif warnings["found"] < warnings["expected"]:
            failures.append("warnings")
    return failures, not_returned


# ----------------------------------------------------------------------------- running extractors


def _scrub(text: str) -> str:
    key = os.environ.get("ANTHROPIC_API_KEY")
    return text.replace(key, "[hidden]") if key else text


def describe_error(error: BaseException) -> str:
    """Return a short one-line description of an extractor failure, with any key removed."""
    text = " ".join(f"{type(error).__name__}: {error}".split())
    return _scrub(text)[:300]


def answer_tokens(*answers: Any) -> Optional[dict]:
    """Sum token counts the answers report (usage, tokens or triage); None when none are given."""
    total_in = total_out = 0
    seen = False
    for answer in answers:
        if not isinstance(answer, dict):
            continue
        for key in ("usage", "tokens", "triage"):
            block = answer.get(key)
            if not isinstance(block, dict):
                continue
            for field, bucket in (("input_tokens", "in"), ("output_tokens", "out")):
                value = block.get(field)
                if type(value) is int:
                    seen = True
                    if bucket == "in":
                        total_in += value
                    else:
                        total_out += value
    return {"input": total_in, "output": total_out} if seen else None


def _merge_weight_answers(answers: list) -> dict:
    merged = {"observations": [], "rejected": []}
    for answer in answers:
        merged["observations"].extend(_rows(answer))
        merged["rejected"].extend(_rows(answer, "rejected"))
        for key in ("model", "document_type", "detected_basis", "references"):
            if key in answer and key not in merged:
                merged[key] = answer[key]
        if "rejected" not in answer:
            merged["_old_shape"] = True
    if merged.pop("_old_shape", False) and not merged["rejected"]:
        del merged["rejected"]
    return merged


def default_seal_fn(data: bytes, media_type: str) -> dict:
    """Call the product seal extractor (imported lazily)."""
    from shipset import document_extract

    return document_extract.extract_document(data, media_type)


def default_weight_fn(data: bytes, media_type: str, basis: str) -> dict:
    """Call the product weight extractor for one basis (imported lazily)."""
    from shipset import weight_extract

    return weight_extract.extract_weight_document(data, media_type, document_basis=basis)


def evaluate_document(
    truth: dict,
    data: bytes,
    media_type: str,
    *,
    seal_fn: SealFn = default_seal_fn,
    weight_fn: WeightFn = default_weight_fn,
    clock: Callable[[], float] = time.perf_counter,
    fmt: str = "pdf",
) -> dict:
    """Run the extractors that apply to one document and score them; never raises."""
    parts = run_parts(truth)
    answers = {}
    errors = {}
    seconds = {}
    if "seals" in parts:
        started = clock()
        try:
            answers["seals"] = seal_fn(data, media_type)
        except Exception as error:  # a failed document becomes a row, not an abort
            errors["seals"] = describe_error(error)
        seconds["seals"] = round(clock() - started, 2)
    if "weights" in parts:
        started = clock()
        collected = []
        for basis in weight_bases(truth):
            try:
                collected.append(weight_fn(data, media_type, basis))
            except Exception as error:
                errors["weights"] = describe_error(error)
        if collected and "weights" not in errors:
            answers["weights"] = collected[0] if len(collected) == 1 else _merge_weight_answers(
                collected)
        seconds["weights"] = round(clock() - started, 2)
    scores = score_document(truth, answers.get("seals"), answers.get("weights"))
    if errors:
        scores["status"] = "error"
    tokens = answer_tokens(answers.get("seals"), answers.get("weights"))
    return {
        "name": truth["name"],
        "format": fmt,
        "document_type": truth["document_type"],
        "status": scores["status"],
        "errors": errors,
        "seconds": {**seconds, "total": round(sum(seconds.values()), 2)},
        "tokens": tokens,
        "scores": scores,
        "answers": answers,
    }


def pdf_subset(pdf_bytes: bytes, pages: list) -> bytes:
    """Return a PDF holding only the given 1-based pages, using pypdf (no execution)."""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(pdf_bytes))
    total = len(reader.pages)
    writer = PdfWriter()
    for page in pages:
        if not 1 <= page <= total:
            raise ValueError(f"Page {page} is outside the {total}-page file.")
        writer.add_page(reader.pages[page - 1])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def download_pdf(url: str, *, max_bytes: int = MAX_DOWNLOAD_BYTES, timeout: int = 90) -> bytes:
    """Download a public PDF over https; the bytes are only ever opened with pypdf."""
    import urllib.request

    if not url.startswith("https://"):
        raise ValueError("Only https downloads are allowed.")
    request = urllib.request.Request(url, headers={"User-Agent": "shipset-evidence-eval/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("The download is larger than the allowed size.")
    if not data.startswith(b"%PDF-"):
        raise ValueError("The download is not a PDF.")
    return data


def resolve_public_pdf(source: dict, *, cache_dir: Path = PUBLIC_CACHE, root: Path = ROOT,
                       fetch: Callable[[str], bytes] = download_pdf) -> bytes:
    """Return a public PDF's bytes from the cache, a local copy, or a download (then cached)."""
    cached = Path(cache_dir) / source["cache"]
    candidates = [cached] + [Path(root) / rel for rel in source.get("local_fallbacks", [])]
    for path in candidates:
        if path.is_file() and path.stat().st_size > 0:
            data = path.read_bytes()
            if data.startswith(b"%PDF-"):
                return data
    data = fetch(source["url"])
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(data)
    return data


def document_input(truth: dict, fmt: str, *, out_dir: Path = OUTPUT_DIR,
                   cache_dir: Path = PUBLIC_CACHE, root: Path = ROOT,
                   fetch: Callable[[str], bytes] = download_pdf) -> tuple:
    """Return (bytes, media_type) for one document and format."""
    if truth["template"] == "public":
        source = truth["source"]
        data = resolve_public_pdf(source, cache_dir=cache_dir, root=root, fetch=fetch)
        return pdf_subset(data, source["pages"]), "application/pdf"
    suffix, media = (".pdf", "application/pdf") if fmt == "pdf" else ("-scan.png", "image/png")
    path = Path(out_dir) / f"{truth['name']}{suffix}"
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} is missing. Run: .venv\\Scripts\\python scripts\\variant_docs\\render.py")
    return path.read_bytes(), media


def run_live(
    documents: list,
    *,
    formats: tuple = FORMATS,
    out_dir: Path = OUTPUT_DIR,
    cache_dir: Path = PUBLIC_CACHE,
    root: Path = ROOT,
    seal_fn: SealFn = default_seal_fn,
    weight_fn: WeightFn = default_weight_fn,
    fetch: Callable[[str], bytes] = download_pdf,
    progress: Callable[[str], None] = lambda text: None,
) -> list:
    """Evaluate every document in every applicable format and return the result rows."""
    results = []
    for truth in documents:
        use = ("pdf",) if truth["template"] == "public" else tuple(formats)
        for fmt in use:
            label = f"{truth['name']} ({fmt})"
            try:
                data, media = document_input(truth, fmt, out_dir=out_dir, cache_dir=cache_dir,
                                             root=root, fetch=fetch)
            except Exception as error:  # a missing file is a row, not an abort
                results.append(_input_error(truth, fmt, describe_error(error)))
                progress(f"{label}: input error")
                continue
            result = evaluate_document(truth, data, media, seal_fn=seal_fn, weight_fn=weight_fn,
                                       fmt=fmt)
            results.append(result)
            progress(f"{label}: {result['status']} in {result['seconds']['total']} s")
    return results


def _input_error(truth: dict, fmt: str, message: str) -> dict:
    return {
        "name": truth["name"],
        "format": fmt,
        "document_type": truth["document_type"],
        "status": "error",
        "errors": {"input": message},
        "seconds": {"total": 0.0},
        "tokens": None,
        "scores": None,
        "answers": {},
    }


# ----------------------------------------------------------------------------- totals and report


def totals(results: list) -> dict:
    """Add up the per-document counts into micro-averaged totals."""
    sums = {key: 0 for key in (
        "type_ok", "type_scored", "seal_expected", "seal_returned", "seal_matched",
        "weight_expected", "weight_returned", "weight_matched", "weight_scored_precision",
        "weight_matched_precision",
        "party_correct", "party_scored", "scope_correct", "scope_scored",
        "rejected_expected", "rejected_found", "warning_expected", "warning_found")}
    counts = {"pass": 0, "partial": 0, "fail": 0, "error": 0}
    seconds = 0.0
    tokens_in = tokens_out = 0
    tokens_seen = False
    for row in results:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        seconds += row["seconds"].get("total", 0.0)
        if row.get("tokens"):
            tokens_seen = True
            tokens_in += row["tokens"]["input"]
            tokens_out += row["tokens"]["output"]
        scores = row.get("scores")
        if not scores:
            continue
        kind = scores["document_type"]
        if kind["ok"] is not None:
            sums["type_scored"] += 1
            sums["type_ok"] += 1 if kind["ok"] else 0
        if scores["seals"]:
            s = scores["seals"]
            sums["seal_expected"] += s["expected"]
            sums["seal_returned"] += s["returned"]
            sums["seal_matched"] += s["matched"]
            sums["party_correct"] += s["party"]["correct"]
            sums["party_scored"] += s["party"]["scored"]
        if scores["weights"]:
            w = scores["weights"]
            sums["weight_expected"] += w["expected"]
            sums["weight_returned"] += w["returned"]
            sums["weight_matched"] += w["matched"]
            if not w["partial"]:
                sums["weight_scored_precision"] += w["returned"]
                sums["weight_matched_precision"] += w["matched"]
            sums["scope_correct"] += w["scope"]["correct"]
            sums["scope_scored"] += w["scope"]["scored"]
        sums["rejected_expected"] += scores["rejected"]["expected"]
        sums["rejected_found"] += scores["rejected"]["found"]
        sums["warning_expected"] += scores["warnings"]["expected"]
        sums["warning_found"] += scores["warnings"]["found"]
    out = {
        "documents": len(results),
        "status": counts,
        "seconds": round(seconds, 1),
        "tokens": {"input": tokens_in, "output": tokens_out} if tokens_seen else None,
        **sums,
    }
    out["document_type_accuracy"] = _ratio(sums["type_ok"], sums["type_scored"])
    out["seal_recall"] = _ratio(sums["seal_matched"], sums["seal_expected"])
    out["seal_precision"] = _ratio(sums["seal_matched"], sums["seal_returned"])
    out["party_accuracy"] = _ratio(sums["party_correct"], sums["party_scored"])
    out["weight_recall"] = _ratio(sums["weight_matched"], sums["weight_expected"])
    out["weight_precision"] = _ratio(sums["weight_matched_precision"],
                                    sums["weight_scored_precision"])
    out["scope_accuracy"] = _ratio(sums["scope_correct"], sums["scope_scored"])
    return out


def _pct(value: Optional[float]) -> str:
    return "-" if value is None else f"{value * 100:.0f}%"


def _fraction(num: int, den: int) -> str:
    return "-" if den == 0 else f"{num}/{den}"


def _cell(value: Any) -> str:
    return str(value).replace("|", "/").replace("\n", " ")


def _seal_cell(seals: Optional[dict]) -> str:
    if not seals:
        return "not run"
    return f"{_fraction(seals['matched'], seals['expected'])} R, " \
           f"{_fraction(seals['matched'], seals['returned'])} P"


def _weight_cell(weights: Optional[dict]) -> str:
    if not weights:
        return "not run"
    precision = "n/a" if weights["partial"] else _fraction(weights["matched"], weights["returned"])
    return f"{_fraction(weights['matched'], weights['expected'])} R, {precision} P"


def _party_cell(seals: Optional[dict]) -> str:
    if not seals or not seals["party"]["applicable"]:
        return "-"
    party = seals["party"]
    if not party["returned"]:
        return "not returned"
    return _fraction(party["correct"], party["scored"])


def render_report_md(results: list, summary: dict, *, generated: str = "") -> str:
    """Render the evaluation as Markdown: a summary table, totals, then one table per document."""
    lines = ["# Shipset document generalization report", ""]
    if generated:
        lines += [f"Generated {generated}.", ""]
    lines += [
        "Recall (R) is matched expected rows over expected rows. Precision (P) is matched rows "
        "over returned rows. Seal rows match on normalised (container, seal). Weight rows match "
        f"on container and basis within {KG_TOLERANCE:g} kg. 'not returned' means the answer "
        "used the older shape without that field.",
        "",
        "## Summary",
        "",
        "| Document | Format | Status | Type | Seals | Party | Weights | Rejected | Warnings | s |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in results:
        scores = row.get("scores")
        if not scores:
            lines.append(f"| {row['name']} | {row['format']} | {row['status']} | - | - | - | - | "
                         f"- | - | {row['seconds']['total']} |")
            continue
        kind = scores["document_type"]
        type_cell = "-" if kind["ok"] is None else ("ok" if kind["ok"] else f"got {kind['seal']}")
        rejected = scores["rejected"]
        rej = "-" if not rejected["expected"] else (
            _fraction(rejected["found"], rejected["expected"]) if rejected["returned"]
            else "not returned")
        warn = scores["warnings"]
        wrn = "-" if not warn["expected"] else (
            _fraction(warn["found"], warn["expected"]) if warn["returned"] else "not returned")
        lines.append(
            f"| {row['name']} | {row['format']} | {row['status']} | {type_cell} | "
            f"{_seal_cell(scores['seals'])} | {_party_cell(scores['seals'])} | "
            f"{_weight_cell(scores['weights'])} | {rej} | {wrn} | {row['seconds']['total']} |")
    lines += ["", "## Totals", "", "| Measure | Result |", "|---|---|"]
    status = summary["status"]
    lines += [
        f"| Documents scored | {summary['documents']} (pass {status.get('pass', 0)}, "
        f"partial {status.get('partial', 0)}, fail {status.get('fail', 0)}, "
        f"error {status.get('error', 0)}) |",
        f"| Document type correct | {_fraction(summary['type_ok'], summary['type_scored'])} |",
        f"| Seal recall | {_fraction(summary['seal_matched'], summary['seal_expected'])} "
        f"({_pct(summary['seal_recall'])}) |",
        f"| Seal precision | {_fraction(summary['seal_matched'], summary['seal_returned'])} "
        f"({_pct(summary['seal_precision'])}) |",
        f"| Seal party accuracy | {_fraction(summary['party_correct'], summary['party_scored'])} "
        f"({_pct(summary['party_accuracy'])}) |",
        f"| Weight recall | {_fraction(summary['weight_matched'], summary['weight_expected'])} "
        f"({_pct(summary['weight_recall'])}) |",
        f"| Weight precision | "
        f"{_fraction(summary['weight_matched_precision'], summary['weight_scored_precision'])} "
        f"({_pct(summary['weight_precision'])}) |",
        f"| Weight scope accuracy | {_fraction(summary['scope_correct'], summary['scope_scored'])} "
        f"({_pct(summary['scope_accuracy'])}) |",
        f"| Rejected identifiers found | "
        f"{_fraction(summary['rejected_found'], summary['rejected_expected'])} |",
        f"| Warnings found | {_fraction(summary['warning_found'], summary['warning_expected'])} |",
        f"| Seconds | {summary['seconds']} |",
        "| Tokens | " + ("not reported" if not summary["tokens"] else
                          f"{summary['tokens']['input']} in, {summary['tokens']['output']} out")
        + " |",
        "",
        "## Documents",
    ]
    for row in results:
        lines += ["", f"### {row['name']} ({row['format']})", ""]
        lines += _document_table(row)
    return "\n".join(lines) + "\n"


def _document_table(row: dict) -> list:
    rows = [("Status", row["status"])]
    for part, message in row["errors"].items():
        rows.append((f"Error ({part})", message))
    scores = row.get("scores")
    seconds = row["seconds"]
    rows.append(("Seconds", ", ".join(f"{k} {v}" for k, v in seconds.items())))
    tokens = row.get("tokens")
    rows.append(("Tokens", "not reported" if not tokens
                 else f"{tokens['input']} in, {tokens['output']} out"))
    if scores:
        kind = scores["document_type"]
        rows.append(("Document type", f"expected {kind['expected']}, got {kind['seal']}"
                     + (f" (weights: {kind['weight']})" if kind["weight"] else "")))
        refs = scores["references"]
        if refs["expected"]:
            if not refs["returned"]:
                rows.append(("References", "not returned"))
            else:
                note = " (bill_of_lading only: older shape)" if refs["legacy"] else ""
                rows.append(("References", f"{refs['found']}/{refs['expected']} found"
                             + (f", missing {refs['missing']}" if refs["missing"] else "")
                             + note))
        seals = scores["seals"]
        if seals:
            rows.append(("Seals", _seal_cell(seals) + _list_note("missed", seals["missed"])
                         + _list_note("extra", seals["extra"])
                         + (f", {seals['loose']} matched without a letter prefix"
                            if seals["loose"] else "")
                         + f"; containers {_pct(seals['containers']['recall'])} R, "
                         f"{_pct(seals['containers']['precision'])} P"))
            if seals["party"]["applicable"]:
                rows.append(("Seal party", _party_cell(seals)
                             + _list_note("wrong", seals["party"]["wrong"])))
        weights = scores["weights"]
        if weights:
            rows.append(("Weights", _weight_cell(weights)
                         + _list_note("missed", weights["missed"])
                         + _list_note("wrong kg", weights["wrong_kg"])
                         + _list_note("extra", weights["extra"])))
            scope = weights["scope"]
            if weights["matched"]:
                rows.append(("Weight scope", "not returned" if not scope["returned"]
                             else _fraction(scope["correct"], scope["scored"])
                             + _list_note("wrong", scope["wrong"])))
        rejected = scores["rejected"]
        if rejected["expected"] or rejected["unexpected"]:
            if rejected["expected"]:
                text = ("not returned" if not rejected["returned"]
                        else _fraction(rejected["found"], rejected["expected"]))
                if rejected["reasons"]:
                    text += "; reasons: " + "; ".join(
                        f"{k}: {v}" for k, v in rejected["reasons"].items())
                text += _list_note("missing", rejected["missing"])
                text += _list_note("imported anyway", rejected["leaked"])
                rows.append(("Rejected", text))
            if rejected["unexpected"]:
                rows.append(("Other rejected rows", "; ".join(
                    f"{e['id']}: {e['reason']}" for e in rejected["unexpected"])))
        warnings = scores["warnings"]
        if warnings["expected"]:
            rows.append(("Warnings", "not returned" if not warnings["returned"]
                         else _fraction(warnings["found"], warnings["expected"])
                         + _list_note("missing", warnings["missing"])))
        if scores["failures"]:
            rows.append(("Failed checks", ", ".join(scores["failures"])))
        if scores["not_returned"]:
            rows.append(("Not returned", ", ".join(scores["not_returned"])))
    lines = ["| Check | Result |", "|---|---|"]
    lines += [f"| {_cell(k)} | {_cell(v)} |" for k, v in rows]
    return lines


def _list_note(label: str, items: list) -> str:
    if not items:
        return ""
    shown = ", ".join(json.dumps(i, ensure_ascii=False) if isinstance(i, dict) else str(i)
                      for i in items[:6])
    more = f" (+{len(items) - 6} more)" if len(items) > 6 else ""
    return f"; {label}: {shown}{more}"


def write_report(results: list, out_dir: Path = OUTPUT_DIR) -> tuple:
    """Write report.md and report.json under ``out_dir`` and return both paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = totals(results)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    md_path = out_dir / "report.md"
    json_path = out_dir / "report.json"
    md_path.write_text(render_report_md(results, summary, generated=stamp), encoding="utf-8")
    payload = {"generated": stamp, "totals": summary, "results": results}
    json_path.write_text(
        _scrub(json.dumps(payload, indent=2, ensure_ascii=False, default=str)) + "\n",
        encoding="utf-8")
    return md_path, json_path


# ----------------------------------------------------------------------------- command line


def summarize_corpus(documents: list, out_dir: Path = OUTPUT_DIR) -> str:
    """Return the offline summary printed when ``--live`` is not given."""
    lines = [f"{'name':28s} {'type':30s} seals weights rejected warnings  rendered"]
    for doc in documents:
        if doc["template"] == "public":
            rendered = "public"
        else:
            have = [(Path(out_dir) / f"{doc['name']}{s}").is_file() for s in (".pdf", "-scan.png")]
            rendered = "yes" if all(have) else "no"
        lines.append(
            f"{doc['name']:28s} {doc['document_type']:30s} {len(doc['seals']):5d} "
            f"{len(doc['weights']):7d} {len(doc['rejected_identifiers']):8d} "
            f"{len(doc['warnings']):8d}  {rendered}")
    synthetic = sum(1 for d in documents if d["template"] != "public")
    lines.append(f"{len(documents)} ground-truth documents ({synthetic} synthetic, "
                 f"{len(documents) - synthetic} public pages). All checks passed.")
    return "\n".join(lines)


def main(argv: Optional[list] = None) -> int:
    """Validate the ground truth, or with --live run and score the product extractors."""
    parser = argparse.ArgumentParser(prog="python -m shipset.evidence_eval", description=__doc__
                                     .strip().splitlines()[0])
    parser.add_argument("--live", action="store_true",
                        help="call the Anthropic API through the product extractors")
    parser.add_argument("--only", default="", help="comma-separated document names")
    parser.add_argument("--formats", default=",".join(FORMATS),
                        help="synthetic formats to run: pdf, scan or pdf,scan")
    parser.add_argument("--data-dir", default=str(VARIANTS_DIR))
    parser.add_argument("--out", default=str(OUTPUT_DIR))
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        documents = load_corpus(Path(args.data_dir), only=args.only)
    except GroundTruthError as error:
        print("Ground truth is invalid:")
        print(error)
        return 1
    if not args.live:
        print(summarize_corpus(documents, Path(args.out)))
        return 0
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("--live needs the ANTHROPIC_API_KEY environment variable.")
        return 2
    formats = tuple(f.strip() for f in args.formats.split(",") if f.strip())
    if not formats or any(f not in FORMATS for f in formats):
        print(f"--formats must be a subset of {','.join(FORMATS)}.")
        return 2
    results = run_live(documents, formats=formats, out_dir=Path(args.out), progress=print)
    md_path, json_path = write_report(results, Path(args.out))
    summary = totals(results)
    print(f"Wrote {md_path} and {json_path}")
    print(f"Status: {summary['status']}; seconds {summary['seconds']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
