"""Insights for the clerk: readiness, re-issue list, what-if preview, replacement draft.

Phase 7 (SPEC 7.11), no model and no network. Everything here reads the graph through
``GraphStore`` and the checks of ``shipset.checks``; the only write path is the what-if preview,
which runs the real change flow in a transaction that is always rolled back
(``GraphStore.transaction(..., commit=False)``), so the store is byte-identical afterwards.

All user-facing sentences are the fixed templates below, filled with ``.format``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from shipset import change, checks, labels
from shipset import models as m
from shipset.generate import render_document
from shipset.ingest import document_key
from shipset.models import Finding, ParsedDocument, ParsedLine
from shipset.parse import parse_with_warnings
from shipset.store import GraphStore

# --- Cypher ----------------------------------------------------------------------------------

#: Every shipment with its documents (type and version); a shipment without documents has one
#: row with null ``type``.
READ_SHIPMENT_DOCUMENTS = (
    "MATCH (s:Shipment) "
    "OPTIONAL MATCH (s)-[:HAS_DOC]->(d:Document) "
    "RETURN s.ref AS ref, d.type AS type, d.version AS version "
    "ORDER BY ref"
)

READ_SHIPMENT_DOCUMENTS_OF = (
    "MATCH (s:Shipment {key: $ref}) "
    "OPTIONAL MATCH (s)-[:HAS_DOC]->(d:Document) "
    "RETURN s.ref AS ref, d.type AS type, d.version AS version "
    "ORDER BY ref"
)

#: The values by key (used only to fall back to a source value's own text).
READ_VALUES_BY_KEY = "MATCH (v:Value) WHERE v.key IN $keys RETURN v.key AS key, v.raw AS raw"

# --- Templates -------------------------------------------------------------------------------
# Every user-facing sentence is one of these. A pair holds the singular and the plural template.

STATUS_BLOCKED = "blocked"
STATUS_REVIEW = "review"
STATUS_READY = "ready"

READINESS_BLOCKED = "Not ready: {parts}."
READINESS_REVIEW = "Review: {parts}."
READINESS_READY = "Ready: no open findings."
READINESS_C1 = (
    "{count} document still states the old {fields}",
    "{count} documents still state the old {fields}",
)
READINESS_C2 = (
    "{count} value conflicts with another document",
    "{count} values conflict with other documents",
)
READINESS_C3 = (
    "{count} total does not match its lines",
    "{count} totals do not match their lines",
)
READINESS_C4 = (
    "{count} container number fails the ISO 6346 check digit",
    "{count} container numbers fail the ISO 6346 check digit",
)
READINESS_PARTS = {
    m.CHECK_C1: READINESS_C1,
    m.CHECK_C2: READINESS_C2,
    m.CHECK_C3: READINESS_C3,
    m.CHECK_C4: READINESS_C4,
}

#: The fixed note on every readiness entry (SPEC 7.11, research/ask-and-insight.md section 1).
READINESS_CONTEXT = (
    "The ICC Banking Commission (Technical Advisory Briefing No. 3, 27 June 2022) puts the "
    "share of documents refused on first presentation under documentary credits at "
    "65–80% globally and lists conflicting data between documents among the common "
    "discrepancies. Shipset checks that your documents agree with each other; it is not a "
    "bank's examination and cannot tell whether a bank would accept or refuse a set."
)

ACTION_C3 = "check line totals"
ACTION_C3_LINES = (
    "check line totals (line {numbers})",
    "check line totals (lines {numbers})",
)
ACTION_C4 = "confirm container number with the carrier"

REQUEST_HEADER = "Please re-issue these documents for {ref}:"
REQUEST_DOCUMENT = "{document} (version {version}, next version {next_version}):"
REQUEST_CHANGE = "  - {field}: change {says} to {should_say}"
REQUEST_ACTION = "  - {field} {says}: {action}"

UNKNOWN_SHIPMENT = "Unknown shipment {ref}."
UNKNOWN_DOCUMENT_TYPE = "{document_type} is not a document type."
DRAFT_NOT_SOURCE = "The {document} is not a source document, so no replacement can be drafted."
DRAFT_UNKNOWN_FIELD = "The {document} has no field {field}."
DRAFT_BAD_VALUE = "The {field} of the {document} must be one line of text."
DRAFT_UNWRITABLE = "The values given cannot be written into a {document} that reads back the same."
DRAFT_UNKNOWN_LINE = "The {document} has no line {no}."
DRAFT_BAD_LINE = "Line {no} of the {document} needs a whole number of cartons and one-line weights."
LINE_MEASURES = ("cartons", "net_kg", "gross_kg")

LIST_TAIL = "{head} and {last}"

_LINE_NO = re.compile(r"/line/(\d+)@")


# --- Helpers ---------------------------------------------------------------------------------


def _pair(pair: tuple[str, str], count: int, **fill: Any) -> str:
    """The singular or the plural template of ``pair``, filled with ``count`` and ``fill``."""
    return pair[0 if count == 1 else 1].format(count=count, **fill)


def _join(items: Sequence[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    if len(items) < 2:
        return "".join(items)
    return LIST_TAIL.format(head=", ".join(items[:-1]), last=items[-1])


def _finding_json(finding: Finding) -> dict:
    """Finding JSON, as ``api.py`` builds it: the dataclass plus check name and Cypher."""
    return {
        **asdict(finding),
        "check_name": m.CHECK_NAMES[finding.check],
        "cypher": checks.QUERIES[finding.check],
    }


# --- What-if preview -------------------------------------------------------------------------


def preview_change(store: GraphStore, ref: str, text: str) -> dict:
    """Change JSON of ``receive_change`` run as a dry run, plus ``"preview": True`` (SPEC 7.11).

    The change and its checks run inside one transaction that is always rolled back and never
    flushed: the store is byte-identical afterwards and the next real change still gets the
    change number the preview showed. Raises ``ValueError`` as the real change would.
    """
    document, _ = parse_with_warnings(text, ref)
    if len({line.no for line in document.lines}) != len(document.lines):
        raise ValueError("Document contains duplicate line numbers.")
    result = change.receive_change(store, ref, text, dry_run=True)
    return {
        "shipment_ref": result.shipment_ref,
        "document_type": result.document_type,
        "change_key": result.change_key,
        "summary": result.summary,
        "message": result.message,
        "noop": result.noop,
        "fields": [
            {"document_type": doc, "field": field, "old": old, "new": new}
            for doc, field, old, new in result.fields
        ],
        "lines": [{"document_type": doc, "no": no} for doc, no in result.lines],
        "new_findings": [_finding_json(f) for f in result.new_findings],
        "findings": [_finding_json(f) for f in result.findings],
        "preview": True,
    }


# --- Readiness -------------------------------------------------------------------------------


def _readiness_sentence(status: str, findings: Sequence[Finding]) -> str:
    """The fixed one-line summary: what is open, or that nothing is."""
    if status == STATUS_READY:
        return READINESS_READY
    parts = []
    for check in m.CHECK_IDS:
        found = [f for f in findings if f.check == check]
        if not found:
            continue
        fill: dict[str, str] = {}
        count = len(found)
        if check == m.CHECK_C1:
            count = len({f.document_type for f in found})
            fields = sorted({f.field for f in found}, key=m.CANONICAL_FIELDS.index)
            fill["fields"] = _join([checks.FIELD_NAMES[f] for f in fields])
        parts.append(_pair(READINESS_PARTS[check], count, **fill))
    template = READINESS_BLOCKED if status == STATUS_BLOCKED else READINESS_REVIEW
    return template.format(parts=_join(parts))


def _readiness_entry(ref: str, doc_types: Sequence[str], findings: Sequence[Finding]) -> dict:
    """Readiness JSON of one shipment from its documents and its open findings."""
    errors = sum(1 for f in findings if f.severity == m.SEVERITY_ERROR)
    warnings = sum(1 for f in findings if f.severity == m.SEVERITY_WARNING)
    if errors:
        status = STATUS_BLOCKED
    elif warnings:
        status = STATUS_REVIEW
    else:
        status = STATUS_READY
    present = set(doc_types)
    return {
        "ref": ref,
        "status": status,
        "open_errors": errors,
        "open_warnings": warnings,
        "by_check": {c: sum(1 for f in findings if f.check == c) for c in m.CHECK_IDS},
        "documents": [
            {
                "document_type": doc_type,
                "open": sum(1 for f in findings if f.document_type == doc_type),
            }
            for doc_type in m.DOCUMENT_TYPES
            if doc_type in present
        ],
        "sentence": _readiness_sentence(status, findings),
        "context": READINESS_CONTEXT,
    }


def readiness(store: GraphStore, ref: str | None = None) -> list[dict]:
    """Readiness JSON per shipment (SPEC 7.11): ``blocked``, ``review`` or ``ready``.

    One entry per shipment sorted by ref, or a one-element list for ``ref``. ``by_check`` always
    has all four checks and ``documents`` lists every document of the shipment with its open
    count, in SPEC 6.2 order. Raises ``ValueError`` for an unknown ``ref``.
    """
    if ref is None:
        rows = store.read(READ_SHIPMENT_DOCUMENTS)
    else:
        rows = store.read(READ_SHIPMENT_DOCUMENTS_OF, {"ref": ref})
        if not rows:
            raise ValueError(UNKNOWN_SHIPMENT.format(ref=ref))
    documents: dict[str, list[str]] = {}
    for row in rows:
        documents.setdefault(row["ref"], [])
        if row["type"] is not None:
            documents[row["ref"]].append(row["type"])
    open_findings: dict[str, list[Finding]] = {r: [] for r in documents}
    for finding in checks.run_checks(store, ref):
        open_findings.setdefault(finding.shipment_ref, []).append(finding)
    return [
        _readiness_entry(shipment, documents[shipment], open_findings[shipment])
        for shipment in sorted(documents)
    ]


# --- Re-issue list ---------------------------------------------------------------------------


def _c3_action(finding: Finding) -> str:
    """``check line totals`` plus the line numbers the check named, when it named any.

    The path of a C3 finding is the stated total, then the lines shown: the lines that differ
    from the upstream document (own and upstream, so some keys belong to another document), or,
    when the sum alone is wrong, every line of the document itself.
    """
    own = f"{finding.shipment_ref}/{finding.document_type}/line/"
    line_keys = finding.path_node_keys[1:]
    if all(key.startswith(own) for key in line_keys):
        return ACTION_C3
    matches = [_LINE_NO.search(key) for key in line_keys]
    numbers = sorted({int(found.group(1)) for found in matches if found})
    return _pair(ACTION_C3_LINES, len(numbers), numbers=_join([str(n) for n in numbers]))


def _should_say(finding: Finding, evidence_raw: dict[str, str]) -> str | None:
    """What a C1 or C2 value should say: the upstream value in the document's own format.

    This is ``finding.expected``, the text ``checks`` rendered with ``checks._render`` and
    corrections would write; if that format cannot render it, the evidence value's own text.
    """
    if finding.expected is not None:
        return finding.expected
    return evidence_raw.get(finding.evidence_keys[0]) if finding.evidence_keys else None


def _item(finding: Finding, evidence_raw: dict[str, str]) -> dict:
    """One re-issue row: the value to change, or the thing to check instead."""
    should_say = None
    action = None
    if finding.check in (m.CHECK_C1, m.CHECK_C2):
        should_say = _should_say(finding, evidence_raw)
    elif finding.check == m.CHECK_C3:
        action = _c3_action(finding)
    else:
        action = ACTION_C4
    return {
        "field": finding.field,
        "says": finding.says,
        "should_say": should_say,
        "check": finding.check,
        "finding_key": finding.key,
        "action": action,
    }


def _request_text(ref: str, documents: Sequence[dict]) -> str:
    """The fixed-template request the clerk pastes into their own email; empty if no documents."""
    if not documents:
        return ""
    out = [REQUEST_HEADER.format(ref=ref)]
    for entry in documents:
        out.append(
            REQUEST_DOCUMENT.format(
                document=entry["title"],
                version=entry["version"],
                next_version=entry["next_version"],
            )
        )
        for item in entry["items"]:
            fill = {
                "field": checks.FIELD_NAMES[item["field"]],
                "says": item["says"],
                "should_say": item["should_say"],
                "action": item["action"],
            }
            template = REQUEST_ACTION if item["action"] else REQUEST_CHANGE
            out.append(template.format(**fill))
    return "\n".join(out)


def reissue_list(store: GraphStore, ref: str) -> dict:
    """Re-issue JSON (SPEC 7.11): per document with open findings, what has to change.

    Documents are in SPEC 6.2 order; ``version`` is the current document version and
    ``next_version`` the one after the re-issue. C1 and C2 items carry ``should_say``, C3 and C4
    items carry ``action``; ``request_text`` lists every document and change (empty when there
    is nothing to re-issue). Shipset sends nothing. Raises ``ValueError`` for an unknown ``ref``.
    """
    rows = store.read(READ_SHIPMENT_DOCUMENTS_OF, {"ref": ref})
    if not rows:
        raise ValueError(UNKNOWN_SHIPMENT.format(ref=ref))
    versions = {row["type"]: row["version"] for row in rows if row["type"] is not None}
    findings = checks.run_checks(store, ref)
    missing = [
        f.evidence_keys[0]
        for f in findings
        if f.check in (m.CHECK_C1, m.CHECK_C2) and f.expected is None and f.evidence_keys
    ]
    evidence_raw: dict[str, str] = {}
    if missing:
        evidence_raw = {
            row["key"]: row["raw"] for row in store.read(READ_VALUES_BY_KEY, {"keys": missing})
        }
    documents = []
    for doc_type in m.DOCUMENT_TYPES:
        items = [_item(f, evidence_raw) for f in findings if f.document_type == doc_type]
        if not items:
            continue
        version = versions[doc_type]
        documents.append(
            {
                "document_type": doc_type,
                "title": checks.DOCUMENT_NAMES[doc_type],
                "version": version,
                "next_version": version + 1,
                "items": items,
            }
        )
    return {"ref": ref, "documents": documents, "request_text": _request_text(ref, documents)}


# --- Replacement source document -------------------------------------------------------------


def _line_replacements(
    lines: dict[Any, dict[str, Any]] | None, name: str
) -> dict[int, dict[str, str]]:
    """Validate ``{no: {cartons?, net_kg?, gross_kg?}}`` line replacements; raw strings out."""
    out: dict[int, dict[str, str]] = {}
    for no, measures in (lines or {}).items():
        try:
            number = int(no)
        except (TypeError, ValueError):
            raise ValueError(DRAFT_UNKNOWN_LINE.format(document=name, no=no)) from None
        clean: dict[str, str] = {}
        for measure, raw in (measures or {}).items():
            text = str(raw).strip() if raw is not None else ""
            if measure not in LINE_MEASURES or not text or "\n" in text or "\r" in text:
                raise ValueError(DRAFT_BAD_LINE.format(no=number, document=name))
            if measure == "cartons":
                digits = text.replace(",", "").replace(" ", "")
                if not digits.isdigit():
                    raise ValueError(DRAFT_BAD_LINE.format(no=number, document=name))
                text = digits
            clean[measure] = text
        out[number] = clean
    return out


def draft_source_document(
    store: GraphStore,
    ref: str,
    document_type: str,
    fields: dict[str, str],
    *,
    lines: dict[Any, dict[str, Any]] | None = None,
) -> str:
    """The current source document of ``ref`` as text, with ``fields`` replaced (SPEC 7.11).

    Reads the current values and lines from the graph, replaces the given fields (raw strings,
    written as given) and, with ``lines`` (``{no: {cartons, net_kg, gross_kg}}``, any subset),
    the given measures of existing lines, then renders the result with
    ``generate.render_document``, so the text parses back to the graph's fields plus the
    replacements and goes straight into the change flow. Raises ``ValueError`` with a fixed
    message for a document type that does not exist or is not a source document, a field the
    document does not state, a line it does not have, a value that is not one line of text, a
    missing document, or values that would not read back the same.
    """
    role = m.DOCUMENT_ROLE_BY_TYPE.get(document_type)
    if role is None:
        raise ValueError(UNKNOWN_DOCUMENT_TYPE.format(document_type=document_type))
    name = checks.DOCUMENT_NAMES[document_type]
    if role != m.ROLE_SOURCE:
        raise ValueError(DRAFT_NOT_SOURCE.format(document=name))
    known = labels.fields_of(document_type)
    replacements: dict[str, str] = {}
    for field, raw in fields.items():
        if field not in known:
            raise ValueError(DRAFT_UNKNOWN_FIELD.format(document=name, field=field))
        text = raw.strip() if isinstance(raw, str) else ""
        if not text or "\n" in text or "\r" in text:
            raise ValueError(
                DRAFT_BAD_VALUE.format(field=checks.FIELD_NAMES.get(field, field), document=name)
            )
        replacements[field] = text
    line_changes = _line_replacements(lines, name)

    doc_key = document_key(ref, document_type)
    if not store.read(change.READ_DOCUMENT, {"shipment": ref, "document": doc_key}):
        raise ValueError(change.NO_DOCUMENT.format(shipment=ref, document=name))
    current = {
        row["field"]: row["raw"]
        for row in store.read(change.READ_CURRENT_VALUES, {"document": doc_key})
    }
    values: dict[str, str] = {}
    for field in known:
        if field not in current:
            raise ValueError(
                change.NO_CURRENT_VALUE.format(
                    document=name, shipment=ref, field=checks.FIELD_NAMES.get(field, field)
                )
            )
        values[field] = replacements.get(field, current[field])
    rows = store.read(change.READ_CURRENT_LINES, {"document": doc_key})
    existing = {int(row["no"]) for row in rows}
    for number in line_changes:
        if number not in existing:
            raise ValueError(DRAFT_UNKNOWN_LINE.format(document=name, no=number))
    built = []
    for row in rows:
        new = line_changes.get(int(row["no"]), {})
        built.append(
            ParsedLine(
                no=int(row["no"]),
                description=row["description"],
                cartons=int(new.get("cartons", row["cartons"])),
                net_kg=new.get("net_kg", row["net_kg_raw"]),
                gross_kg=new.get("gross_kg", row["gross_kg_raw"]),
            )
        )
    doc_lines = tuple(built)
    document = ParsedDocument(
        shipment_ref=ref,
        type=document_type,
        role=role,
        title=labels.LAYOUTS[document_type].title,
        fields=values,
        lines=doc_lines,
    )
    text = render_document(document)
    try:
        again, _ = parse_with_warnings(text, ref)
    except ValueError as exc:
        raise ValueError(DRAFT_UNWRITABLE.format(document=name)) from exc
    if again.type != document_type or again.fields != values or again.lines != doc_lines:
        raise ValueError(DRAFT_UNWRITABLE.format(document=name))
    return text
