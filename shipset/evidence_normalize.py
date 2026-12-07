"""Deterministic normalisation of identifiers, references, seals and weights (no LLM, no network).

The reader copies values as printed. This module turns each raw value into a comparable one and
keeps the reasons a reviewer needs when a value cannot be trusted. See
``docs/document-generalization.md`` section 4.1.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

from shipset.normalize import iso6346_check_digit, normalize

CONTAINER_KINDS = ("full", "stem", "clipped", "invalid")
REFERENCE_KINDS = (
    "bill_of_lading", "booking", "shipping_bill", "bill_of_entry", "manifest", "invoice", "other",
)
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
#: What kind of claim a document type makes (section 2). ``None`` makes no claim.
AUTHORITY = {
    "bill_of_lading": "declared",
    "shipping_instruction": "declared",
    "packing_list": "declared",
    "vgm_declaration": "declared",
    "equipment_interchange_receipt": "observed",
    "terminal_incident_report": "observed",
    "terminal_operations_email": "observed",
    "customs_examination_report": "observed",
    "weighbridge_ticket": "measured",
    "stowage_plan": "planned",
    "commercial_invoice": "declared",
    "unsupported": None,
}
SEAL_PARTIES = ("carrier", "shipper", "customs", "terminal", "unknown")
MIN_NUMERIC_REFERENCE_DIGITS = 4

#: Reviewer-readable text for the warning codes that normalisation produces.
WARNING_TEXT = {
    "check_digit": "The ISO 6346 check digit does not match; confirm the container number.",
    "ambiguous_amount": "A single separator followed by three digits can mean thousands or "
                        "decimals; it was read as thousands. Confirm the amount.",
    "ambiguous_unit": "The unit 'tons' can mean metric, short or long tons; it was read as "
                      "1,000 kg per ton. Confirm the unit.",
}

_CATEGORIES = "UJZ"
_FULL = re.compile(r"[A-Z]{3}[UJZ][0-9]{7}")
_STEM = re.compile(r"[A-Z]{3}[UJZ][0-9]{6}")
_CLIPPED = re.compile(r"[A-Z]{2}[UJZ][0-9]{6}")
_LETTERS_DIGITS = re.compile(r"([A-Z]+)([0-9]+)")
_SEAL_PREFIX = re.compile(r"\s*(?:(?:SEAL|SEALS|NO|NUMBER|NR)\b\.?|[#:.])\s*")
_REFERENCE_EDGES = " .:;,#"
# A printed label before the identifier ("IGM no.", "B/L No:", "Booking #", "BE: ") and a date after
# it ("dated 05.08.2024"). The identifier itself is what Shipset compares.
_LABEL_WORDS = r"[A-Z][A-Z/]*(?: [A-Z][A-Z/]*){0,3}"
_REFERENCE_LABEL = re.compile(
    rf"^(?:(?:{_LABEL_WORDS} )?(?:NO|NUMBER|NUM|NR)\b\.?\s*[:#.]?|{_LABEL_WORDS}\s*#"
    rf"|{_LABEL_WORDS}\s*:(?=.*[0-9]))\s*(?=\S)", re.IGNORECASE)
_REFERENCE_DATE = re.compile(r"\s+(?:DATED|DATE|DT)\b[:.]?\s*\S.*$", re.IGNORECASE)


def container_identity(raw: str) -> dict:
    """Classify a container number as full, stem, clipped or invalid, with a reviewer reason."""
    text = re.sub(r"[^A-Z0-9]", "", normalize("container_no", str(raw)))
    result = {"raw": raw, "normalized": text, "kind": "invalid", "check_digit_ok": None,
              "reason": None}
    if not text:
        result["reason"] = "the identifier is empty"
        return result
    match = _LETTERS_DIGITS.fullmatch(text)
    if match is None:
        result["reason"] = "a container number is letters followed by digits, such as MSKU1234567"
        return result
    letters, digits = len(match.group(1)), len(match.group(2))
    if _FULL.fullmatch(text):
        result["kind"] = "full"
        result["check_digit_ok"] = iso6346_check_digit(text[:10]) == int(text[10])
    elif _STEM.fullmatch(text):
        result["kind"] = "stem"
    elif _CLIPPED.fullmatch(text):
        result["kind"] = "clipped"
    else:
        result["reason"] = _invalid_reason(match.group(1), letters, digits)
    return result


def _invalid_reason(prefix: str, letters: int, digits: int) -> str:
    reasons = []
    if letters == 4:
        if prefix[3] not in _CATEGORIES:
            reasons.append("category letter must be U, J or Z")
        if digits != 7:
            reasons.append(f"a full ID has 7 digits (found {digits})")
    elif letters == 3:
        if prefix[2] not in _CATEGORIES:
            reasons.append("category letter must be U, J or Z")
        if digits == 7:
            reasons.append("a full ID starts with 4 letters (found 3)")
        elif digits != 6:
            reasons.append(f"a clipped ID has 6 digits (found {digits})")
    else:
        reasons.append(f"a container ID starts with 3 owner letters and a category letter "
                       f"U, J or Z (found {letters} letters)")
    return "; ".join(reasons)


def normalize_reference(kind: str, raw: str) -> str:
    """Return a comparable reference: no label or date, upper case, no spaces, separators kept."""
    if kind not in REFERENCE_KINDS:
        raise ValueError(f"Unknown reference kind: {kind!r}.")
    text = " ".join(str(raw).split())
    text = _REFERENCE_DATE.sub("", _REFERENCE_LABEL.sub("", text, count=1))
    return re.sub(r"\s+", "", text).upper().strip(_REFERENCE_EDGES)


def reference_problem(kind: str, normalized: str) -> str | None:
    """Why a normalised reference cannot identify a shipment, or ``None`` when it can.

    An identifier needs a digit. A bare number of fewer than four digits, such as an invoice
    "01", is a line or page number rather than a shipment reference.
    """
    alnum = re.sub(r"[^A-Z0-9]", "", normalized.upper())
    name = kind.replace("_", " ")
    if len(alnum) < 2 or not any(ch.isdigit() for ch in alnum):
        return f"a {name} reference needs at least two characters including a digit"
    if alnum.isdigit() and len(alnum) < MIN_NUMERIC_REFERENCE_DIGITS:
        return (f"a {name} reference of digits only needs at least "
                f"{MIN_NUMERIC_REFERENCE_DIGITS} digits")
    return None


def reference_match_key(normalized: str) -> str:
    """The letters and digits of a normalised reference, for matching across documents.

    One packet can print a bill of lading as ``APSL/BNDNSA/008/24-25`` on one page and
    ``APSLBNDNSA0082425`` on another; both give the same key.
    """
    return re.sub(r"[^A-Z0-9]", "", normalized.upper())


def merge_references(references: list[dict]) -> list[dict]:
    """Drop references that repeat another one in a weaker form.

    An IGM is printed both bare ("2384497") and with its line ("2384497/01/0"). The line form
    names the shipment; the bare one names the whole vessel manifest. A reference printed with
    and without separators is kept once, in its separated form. Each item has ``kind`` and
    ``normalized``; the order of the rest is kept.
    """
    manifests = [item["normalized"] for item in references if item["kind"] == "manifest"]
    best: dict[tuple, str] = {}
    for item in references:
        slot = (item["kind"], reference_match_key(item["normalized"]))
        if len(item["normalized"]) > len(best.get(slot, "")):
            best[slot] = item["normalized"]
    kept, seen = [], set()
    for item in references:
        slot = (item["kind"], reference_match_key(item["normalized"]))
        if item["normalized"] != best[slot] or slot in seen:
            continue
        if item["kind"] == "manifest" and any(
                other.startswith(item["normalized"] + "/") for other in manifests):
            continue
        seen.add(slot)
        kept.append(item)
    return kept


def normalize_seal(raw: str) -> str:
    """Return a comparable seal number: no SEAL/NO/#/: prefix, spaces or dashes, upper case."""
    text = str(raw).upper()
    prefix = _SEAL_PREFIX.match(text)
    while prefix:
        text = text[prefix.end():]
        prefix = _SEAL_PREFIX.match(text)
    return normalize("seal_no", text)


def parse_amount(raw: str) -> dict:
    """Read a printed number such as 1,258.00 or 1.258,00; flag a lone ``12.345`` as ambiguous."""
    text = str(raw).replace(" ", " ").replace(" ", " ").replace(" ", " ").strip()
    if not re.fullmatch(r"[0-9][0-9 .,]*", text):
        raise ValueError(f"Not a number: {raw!r}.")
    if " " in text and not re.fullmatch(r"[0-9]{1,3}(?: [0-9]{3})+(?:[.,][0-9]+)?", text):
        raise ValueError(f"Spaces must separate groups of three digits: {raw!r}.")
    text = text.replace(" ", "")
    ambiguous, reason = False, None
    dots, commas = text.count("."), text.count(",")
    if dots and commas:
        decimal_mark = "." if text.rfind(".") > text.rfind(",") else ","
        thousands_mark = "," if decimal_mark == "." else "."
        whole, _, fraction = text.rpartition(decimal_mark)
        if not fraction or text.count(decimal_mark) != 1 or not _grouped(whole, thousands_mark):
            raise ValueError(f"Inconsistent separators in {raw!r}.")
        text = whole.replace(thousands_mark, "") + "." + fraction
    elif dots + commas:
        mark = "." if dots else ","
        count = dots + commas
        whole, _, fraction = text.rpartition(mark)
        if count > 1:
            if not _grouped(text, mark):
                raise ValueError(f"Inconsistent separators in {raw!r}.")
            text = text.replace(mark, "")
        elif len(fraction) == 3 and 1 <= len(whole) <= 3 and not whole.startswith("0"):
            ambiguous = True
            reason = (f"'{raw.strip()}' has one separator followed by three digits; "
                      f"read as thousands ({whole}{fraction})")
            text = whole + fraction
        else:
            text = whole + "." + fraction
        if not text[-1:].isdigit():
            raise ValueError(f"Not a number: {raw!r}.")
    return {"value": Decimal(text), "ambiguous": ambiguous, "reason": reason}


def _grouped(text: str, mark: str) -> bool:
    """Whether ``text`` is digit groups of three split by ``mark`` after a 1-3 digit head."""
    return re.fullmatch(rf"[0-9]{{1,3}}(?:{re.escape(mark)}[0-9]{{3}})+", text) is not None


_KG = ("kg", "kgs", "kgm", "kilo", "kilos", "kilogram", "kilograms")
_TONNE = ("t", "mt", "tne", "tonne", "tonnes", "metric ton", "metric tons", "metric tonne",
          "metric tonnes", "tấn")
_POUND = ("lb", "lbs", "pound", "pounds")
_UNITS = {
    **dict.fromkeys(_KG, (Decimal(1), False, "kg")),
    **dict.fromkeys(_TONNE, (Decimal(1000), False, "t")),
    **dict.fromkeys(("ton", "tons"), (Decimal(1000), True, "t")),
    **dict.fromkeys(_POUND, (Decimal("0.45359237"), False, "lb")),
}


def unit_to_kg(unit: str) -> dict:
    """Return the kg factor of a printed weight unit; unknown units raise ValueError."""
    key = unicodedata.normalize("NFC", " ".join(str(unit).split())).lower().rstrip(".")
    known = _UNITS.get(key)
    if known is None:
        raise ValueError(f"Unknown weight unit: {unit!r}.")
    factor, ambiguous, canonical = known
    return {"factor": factor, "ambiguous": ambiguous, "canonical": canonical}


def weight_kg(raw_amount: str, unit: str) -> dict:
    """Convert a printed amount and unit to kilograms, with warnings the reviewer must confirm."""
    amount = parse_amount(raw_amount)
    factor = unit_to_kg(unit)
    kg = amount["value"] * factor["factor"]
    if kg <= 0:
        raise ValueError("Weights must be greater than zero.")
    warnings = []
    if amount["ambiguous"]:
        warnings.append("ambiguous_amount")
    if factor["ambiguous"]:
        warnings.append("ambiguous_unit")
    return {"kg": kg, "warnings": warnings}
