"""Apply a source change and its corrections as transactions (SPEC 7.7; FR-5, FR-6).

``receive_change`` is transaction A: the replacement source document's changed values and lines
get new revisions that supersede the old ones, under a new ``Change`` node, and the findings
that follow are persisted in the same transaction. ``apply_corrections`` is transaction B: every
stale downstream value and line gets a corrected revision under a second ``Change`` node.
Both read and write inside one ``GraphStore.transaction``, so a failure leaves the store as it
was.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from shipset import checks, labels, lineage
from shipset import models as m
from shipset.ingest import document_key, line_key, product_key, product_name, value_key
from shipset.models import Finding, ParsedDocument
from shipset.normalize import PARTY_FIELDS, normalize
from shipset.parse import parse_document
from shipset.store import GraphStore

Clock = Callable[[], datetime]

#: Line properties compared to decide whether a line changed (normalised values).
LINE_MEASURES: tuple[str, ...] = ("cartons", "net_kg", "gross_kg")

# --- Cypher ----------------------------------------------------------------------------------

READ_DOCUMENT = (
    "MATCH (:Shipment {key: $shipment})-[:HAS_DOC]->(d:Document {key: $document}) "
    "RETURN d.type AS type, d.role AS role, d.version AS version"
)

READ_CURRENT_VALUES = (
    "MATCH (d:Document {key: $document})-[:STATES]->(v:Value {current: true}) "
    "RETURN v.key AS key, v.field AS field, v.raw AS raw, v.norm AS norm, v.rev AS rev "
    "ORDER BY field"
)

READ_CURRENT_LINES = (
    "MATCH (d:Document {key: $document})-[:HAS_LINE]->(l:Line {current: true}) "
    "RETURN l.key AS key, l.no AS no, l.rev AS rev, l.description AS description, "
    "l.cartons AS cartons, l.net_kg AS net_kg, l.gross_kg AS gross_kg, "
    "l.net_kg_raw AS net_kg_raw, l.gross_kg_raw AS gross_kg_raw "
    "ORDER BY no"
)

READ_CHANGE_KEYS = "MATCH (c:Change) RETURN c.key AS key"

CREATE_CHANGE = "CREATE (:Change {key: $key, at: $at, summary: $summary, actor: $actor})"

#: New revisions of values: each row names the value it supersedes.
SUPERSEDE_VALUES = (
    "MATCH (c:Change {key: $change}) "
    "UNWIND $values AS v "
    "MATCH (d:Document {key: $document})-[:STATES]->(old:Value {key: v.old}) "
    "SET old.current = false "
    "CREATE (d)-[:STATES]->(new:Value {key: v.key, field: v.field, raw: v.raw, norm: v.norm, "
    "rev: v.rev, current: true}), "
    "(new)-[:SUPERSEDES]->(old), (c)-[:INTRODUCED]->(new)"
)

#: New revisions of line items, with ``OF`` to the (merged) product of the new description.
SUPERSEDE_LINES = (
    "MATCH (c:Change {key: $change}) "
    "UNWIND $lines AS l "
    "MATCH (d:Document {key: $document})-[:HAS_LINE]->(old:Line {key: l.old}) "
    "MERGE (p:Product {key: l.product}) ON CREATE SET p.name = l.product_name "
    "SET old.current = false "
    "CREATE (d)-[:HAS_LINE]->(new:Line {key: l.key, no: l.no, rev: l.rev, current: true, "
    "description: l.description, cartons: l.cartons, net_kg: l.net_kg, gross_kg: l.gross_kg, "
    "net_kg_raw: l.net_kg_raw, gross_kg_raw: l.gross_kg_raw}), "
    "(new)-[:OF]->(p), (new)-[:SUPERSEDES]->(old), (c)-[:INTRODUCED]->(new)"
)

#: A new line revision is packed in the container of the revision it supersedes.
COPY_PACKED_IN = (
    "UNWIND $lines AS l "
    "MATCH (old:Line {key: l.old})-[:PACKED_IN]->(box:Container) "
    "MATCH (new:Line {key: l.key}) "
    "CREATE (new)-[:PACKED_IN]->(box)"
)

#: A party field that changes moves the document's ``NAMES {as}`` link to the new party.
RENAME_PARTY = (
    "MATCH (d:Document {key: $document})-[r:NAMES {as: $as}]->(:Party) "
    "DELETE r "
    "WITH DISTINCT d "
    "MERGE (p:Party {key: $party}) ON CREATE SET p.name = $party "
    "CREATE (d)-[:NAMES {as: $as}]->(p)"
)

BUMP_VERSION = "MATCH (d:Document {key: $document}) SET d.version = d.version + 1"

READ_VALUE = (
    "MATCH (d:Document)-[:STATES]->(v:Value {key: $key}) "
    "RETURN d.key AS document, d.type AS document_type, v.key AS key, v.field AS field, "
    "v.raw AS raw, v.norm AS norm, v.rev AS rev, v.current AS current"
)

READ_CURRENT_VALUE = (
    "MATCH (d:Document {key: $document})-[:STATES]->(v:Value {field: $field, current: true}) "
    "RETURN v.key AS key, v.norm AS norm"
)

#: The corrected revision of a stale value, copied from the current upstream value.
CORRECT_VALUE = (
    "MATCH (d:Document {key: $document})-[:STATES]->(old:Value {key: $old}) "
    "MATCH (u:Value {key: $upstream}) "
    "MATCH (c:Change {key: $change}) "
    "SET old.current = false "
    "CREATE (d)-[:STATES]->(new:Value {key: $key, field: $field, raw: $raw, norm: $norm, "
    "rev: $rev, current: true}), "
    "(new)-[:SUPERSEDES]->(old), (new)-[:DERIVED_FROM]->(u), (c)-[:INTRODUCED]->(new)"
)

#: Changes that introduced any of the given values or lines.
READ_INTRODUCED_BY = (
    "MATCH (c:Change)-[:INTRODUCED]->(x) WHERE x.key IN $keys RETURN DISTINCT c.key AS key"
)

RESOLVE_FINDINGS = (
    "MATCH (f:Finding {status: $open})-[:ABOUT]->(v:Value) WHERE v.key IN $keys "
    "SET f.status = $resolved"
)

#: (document, field) pairs and line numbers of one shipment that do not have exactly one current
#: revision (SPEC 7.3 rules, NFR-5); checked before every commit.
READ_CURRENT_VALUE_VIOLATIONS = (
    "MATCH (:Shipment {key: $shipment})-[:HAS_DOC]->(d:Document)-[:STATES]->(v:Value) "
    "WITH d.key AS document, v.field AS field, "
    "sum(CASE WHEN v.current THEN 1 ELSE 0 END) AS current "
    "WHERE current <> 1 "
    "RETURN document, field, current ORDER BY document, field"
)

READ_CURRENT_LINE_VIOLATIONS = (
    "MATCH (:Shipment {key: $shipment})-[:HAS_DOC]->(d:Document)-[:HAS_LINE]->(l:Line) "
    "WITH d.key AS document, l.no AS no, sum(CASE WHEN l.current THEN 1 ELSE 0 END) AS current "
    "WHERE current <> 1 "
    "RETURN document, no, current ORDER BY document, no"
)

# --- Templates -------------------------------------------------------------------------------

CHANGE_SUMMARY = "Received {document} for {shipment}: {what} changed"
CHANGE_MESSAGE = (
    "{change} supersedes {fields} value(s) and {lines} line(s) of the {document} of "
    "{shipment}; {stale} downstream value(s) are now stale."
)
CHANGE_NOOP_MESSAGE = (
    "The {document} of {shipment} has no changed value or line, so nothing was written."
)
CORRECTION_SUMMARY = "Corrections for {changes}"
NO_RECORDED_CHANGE = "no recorded change"
CORRECTION_MESSAGE = (
    "{change} corrects {fields} value(s) and {lines} line(s) in {documents} document(s) of "
    "{shipment}; {open} finding(s) remain open."
)
CORRECTION_NOOP_MESSAGE = "{shipment} has no stale value or line, so nothing was corrected."

#: Keys of a SUPERSEDE_LINES row (plan rows carry extra bookkeeping).
_LINE_ROW_KEYS = frozenset(
    (
        "old",
        "key",
        "no",
        "rev",
        "description",
        "cartons",
        "net_kg",
        "gross_kg",
        "net_kg_raw",
        "gross_kg_raw",
        "product",
        "product_name",
    )
)

# --- Results ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ChangeResult:
    """Outcome of ``receive_change``; plain values only, so it serialises as JSON."""

    shipment_ref: str
    document_type: str
    change_key: str | None  # None when nothing changed
    fields: tuple[tuple[str, str, str, str], ...]  # (document_type, field, old_raw, new_raw)
    lines: tuple[tuple[str, int], ...]  # (document_type, line no)
    findings: tuple[Finding, ...]  # every finding of the shipment after the change
    noop: bool
    message: str


@dataclass(frozen=True)
class CorrectionResult:
    """Outcome of ``apply_corrections``; plain values only, so it serialises as JSON."""

    shipment_ref: str
    change_key: str | None  # None when nothing was stale
    fields: tuple[tuple[str, str, str, str], ...]  # (document_type, field, old_raw, new_raw)
    lines: tuple[tuple[str, int], ...]  # (document_type, line no)
    resolved: tuple[Finding, ...]  # findings about the values these corrections superseded
    findings: tuple[Finding, ...]  # every finding of the shipment after the corrections
    noop: bool
    message: str


# --- Helpers ---------------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(clock: Clock) -> str:
    """ISO-8601 UTC with a ``Z`` suffix, to the second."""
    moment = clock()
    if moment.tzinfo is None:
        raise ValueError("the clock must return a timezone-aware datetime")
    text = moment.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    return text.replace("+00:00", "Z")


def _next_change_key(tx: Any) -> str:
    """``CHG-0001``, ``CHG-0002``, ...: one more than the highest number in the store."""
    numbers = [0]
    for row in tx.read(READ_CHANGE_KEYS, {}):
        prefix, _, digits = str(row["key"]).partition("-")
        if prefix == "CHG" and digits.isdigit():
            numbers.append(int(digits))
    return f"CHG-{max(numbers) + 1:04d}"


def _line_norms(line: Any) -> dict[str, Any]:
    """The normalised measures of a ``ParsedLine``, as stored on a ``Line`` node."""
    return {
        "cartons": line.cartons,
        "net_kg": normalize("net_weight_kg", line.net_kg),
        "gross_kg": normalize("gross_weight_kg", line.gross_kg),
    }


def _assert_one_current(tx: Any, shipment_ref: str) -> None:
    """Raise (and so roll back) unless every document field and line has one current revision."""
    params = {"shipment": shipment_ref}
    bad = tx.read(READ_CURRENT_VALUE_VIOLATIONS, params) + tx.read(
        READ_CURRENT_LINE_VIOLATIONS, params
    )
    if bad:
        raise RuntimeError(f"{shipment_ref}: not exactly one current revision: {bad}")


def _persist(tx: Any, shipment_ref: str) -> list[Finding]:
    """Run the checks inside the transaction and write their findings; return them."""
    findings = checks.run_checks(tx, shipment_ref)
    for cypher, params in checks.persist_statements(findings, shipment_ref):
        tx.execute(cypher, params)
    return findings


# --- Transaction A: receive a change ---------------------------------------------------------


@dataclass(frozen=True)
class _ChangePlan:
    values: tuple[dict, ...]  # SUPERSEDE_VALUES rows plus old_raw
    lines: tuple[dict, ...]  # SUPERSEDE_LINES rows


def _plan_change(reader: Any, document: ParsedDocument) -> _ChangePlan:
    """Compare the parsed document with its current values and lines in the store."""
    ref, doc_type = document.shipment_ref, document.type
    doc_key = document_key(ref, doc_type)
    found = reader.read(READ_DOCUMENT, {"shipment": ref, "document": doc_key})
    if not found:
        raise ValueError(f"{ref} has no {doc_type} document")
    if found[0]["role"] != m.ROLE_SOURCE or document.role != m.ROLE_SOURCE:
        raise ValueError(f"{doc_type} is not a source document; only source documents change")

    current = {row["field"]: row for row in reader.read(READ_CURRENT_VALUES, {"document": doc_key})}
    values = []
    for field, raw in document.fields.items():
        old = current.get(field)
        if old is None:
            raise ValueError(f"{doc_key} has no current {field!r} value to supersede")
        norm = normalize(field, raw)
        if norm == old["norm"]:
            continue
        rev = old["rev"] + 1
        values.append(
            {
                "old": old["key"],
                "old_raw": old["raw"],
                "key": value_key(ref, doc_type, field, rev),
                "field": field,
                "raw": raw,
                "norm": norm,
                "rev": rev,
            }
        )

    stored = {row["no"]: row for row in reader.read(READ_CURRENT_LINES, {"document": doc_key})}
    if {line.no for line in document.lines} != set(stored):
        raise ValueError(
            f"{doc_key}: the replacement has lines {sorted(x.no for x in document.lines)}, "
            f"the store has {sorted(stored)}; adding or removing lines is not supported"
        )
    lines = []
    for line in sorted(document.lines, key=lambda x: x.no):
        old = stored[line.no]
        norms = _line_norms(line)
        if all(norms[k] == old[k] for k in LINE_MEASURES):
            continue
        rev = old["rev"] + 1
        lines.append(
            {
                "old": old["key"],
                "key": line_key(ref, doc_type, line.no, rev),
                "no": line.no,
                "rev": rev,
                "description": line.description,
                **norms,
                "net_kg_raw": line.net_kg,
                "gross_kg_raw": line.gross_kg,
                "product": product_key(line.description),
                "product_name": product_name(line.description),
            }
        )
    return _ChangePlan(tuple(values), tuple(lines))


def _value_statements(
    change_key: str, doc_key: str, values: Sequence[dict]
) -> list[tuple[str, dict]]:
    """SUPERSEDE_VALUES plus the party re-links for one document's new value revisions."""
    if not values:
        return []
    rows = [{k: v for k, v in value.items() if k != "old_raw"} for value in values]
    statements = [(SUPERSEDE_VALUES, {"change": change_key, "document": doc_key, "values": rows})]
    for value in values:
        if value["field"] in PARTY_FIELDS:
            statements.append(
                (RENAME_PARTY, {"document": doc_key, "as": value["field"], "party": value["norm"]})
            )
    return statements


def _line_statements(
    change_key: str, doc_key: str, lines: Sequence[dict]
) -> list[tuple[str, dict]]:
    """SUPERSEDE_LINES and COPY_PACKED_IN for one document's new line revisions."""
    if not lines:
        return []
    packing = [{"old": line["old"], "key": line["key"]} for line in lines]
    return [
        (SUPERSEDE_LINES, {"change": change_key, "document": doc_key, "lines": list(lines)}),
        (COPY_PACKED_IN, {"lines": packing}),
    ]


def _change_message(
    document: ParsedDocument, change_key: str, plan: _ChangePlan, findings: Sequence[Finding]
) -> str:
    stale = sum(1 for f in findings if f.check == m.CHECK_C1)
    return CHANGE_MESSAGE.format(
        change=change_key,
        fields=len(plan.values),
        lines=len(plan.lines),
        document=document.type,
        shipment=document.shipment_ref,
        stale=stale,
    )


def receive_change(
    store: GraphStore,
    shipment_ref: str,
    text: str,
    *,
    actor: str = "clerk",
    now: Clock | None = None,
) -> ChangeResult:
    """SPEC 7.7 steps 1-4: supersede what a replacement source document changes, then check."""
    clock = now or _utc_now
    document = parse_document(text, shipment_ref)
    doc_key = document_key(shipment_ref, document.type)
    preview = _plan_change(store, document)
    if not (preview.values or preview.lines):
        return ChangeResult(
            shipment_ref=shipment_ref,
            document_type=document.type,
            change_key=None,
            fields=(),
            lines=(),
            findings=tuple(checks.run_checks(store, shipment_ref)),
            noop=True,
            message=CHANGE_NOOP_MESSAGE.format(document=document.type, shipment=shipment_ref),
        )

    def work(tx: Any) -> ChangeResult:
        plan = _plan_change(tx, document)  # again, inside the transaction
        change_key = _next_change_key(tx)
        what = [v["field"] for v in plan.values] + [f"line {line['no']}" for line in plan.lines]
        summary = CHANGE_SUMMARY.format(
            document=document.type, shipment=shipment_ref, what=", ".join(what)
        )
        tx.execute(
            CREATE_CHANGE,
            {"key": change_key, "at": _timestamp(clock), "summary": summary, "actor": actor},
        )
        statements = _value_statements(change_key, doc_key, plan.values)
        statements += _line_statements(change_key, doc_key, plan.lines)
        statements.append((BUMP_VERSION, {"document": doc_key}))
        for cypher, params in statements:
            tx.execute(cypher, params)
        _assert_one_current(tx, shipment_ref)
        findings = _persist(tx, shipment_ref)
        return ChangeResult(
            shipment_ref=shipment_ref,
            document_type=document.type,
            change_key=change_key,
            fields=tuple((document.type, v["field"], v["old_raw"], v["raw"]) for v in plan.values),
            lines=tuple((document.type, line["no"]) for line in plan.lines),
            findings=tuple(findings),
            noop=False,
            message=_change_message(document, change_key, plan, findings),
        )

    return store.transaction(work)


# --- Transaction B: apply corrections --------------------------------------------------------


def _depth(doc_type: str, field: str) -> int:
    """Number of lineage hops from ``(doc_type, field)`` up to its source value."""
    hops, key = 0, (doc_type, field)
    while key in lineage.LINEAGE:
        key = lineage.LINEAGE[key]
        hops += 1
    return hops


#: Document types whose totals derive from the upstream document's lines, with that upstream.
_LINE_UPSTREAM: dict[str, str] = {
    doc_type: lineage.LINEAGE[(doc_type, field)][0] for doc_type, field in sorted(lineage.AGGREGATE)
}


@dataclass(frozen=True)
class _CorrectionPlan:
    stale: tuple[Finding, ...]  # C1 findings, one per stale value, upstream first
    lines: tuple[tuple[str, tuple[dict, ...]], ...]  # (document type, SUPERSEDE_LINES rows)
    before: tuple[Finding, ...]  # every finding before the corrections


def _corrected_line(ref: str, doc_type: str, mine: dict, theirs: dict) -> dict:
    """A SUPERSEDE_LINES row: ``theirs`` (upstream) rendered in ``doc_type``'s table formats."""
    table = labels.LAYOUTS[doc_type].table
    formats = dict(zip(table.columns, table.formats))
    description = labels.render_value(formats["description"], product_name(theirs["description"]))
    rev = mine["rev"] + 1
    return {
        "old": mine["key"],
        "key": line_key(ref, doc_type, mine["no"], rev),
        "no": mine["no"],
        "rev": rev,
        "description": description,
        "cartons": theirs["cartons"],
        "net_kg": theirs["net_kg"],
        "gross_kg": theirs["gross_kg"],
        "net_kg_raw": labels.render_value(formats["net_kg"], theirs["net_kg"]),
        "gross_kg_raw": labels.render_value(formats["gross_kg"], theirs["gross_kg"]),
        "product": product_key(description),
        "product_name": product_name(description),
        "upstream_key": theirs["key"],
    }


def _stale_lines(reader: Any, ref: str) -> list[tuple[str, tuple[dict, ...]]]:
    """Current lines of aggregate documents that differ from the upstream line with their no."""
    found = []
    for doc_type, upstream in _LINE_UPSTREAM.items():
        ours = reader.read(READ_CURRENT_LINES, {"document": document_key(ref, doc_type)})
        theirs = {
            row["no"]: row
            for row in reader.read(READ_CURRENT_LINES, {"document": document_key(ref, upstream)})
        }
        rows = tuple(
            _corrected_line(ref, doc_type, mine, theirs[mine["no"]])
            for mine in ours
            if mine["no"] in theirs and any(mine[k] != theirs[mine["no"]][k] for k in LINE_MEASURES)
        )
        if rows:
            found.append((doc_type, rows))
    return found


def _plan_corrections(reader: Any, ref: str) -> _CorrectionPlan:
    """The stale values (C1, upstream first) and stale lines of one shipment."""
    before = checks.run_checks(reader, ref)
    by_about: dict[str, Finding] = {}
    for finding in before:
        if finding.check == m.CHECK_C1:
            by_about.setdefault(finding.about_key, finding)
    stale = sorted(
        by_about.values(),
        key=lambda f: (_depth(f.document_type, f.field), f.document_type, f.field),
    )
    return _CorrectionPlan(tuple(stale), tuple(_stale_lines(reader, ref)), tuple(before))


def _one(rows: list[dict], what: str) -> dict:
    if len(rows) != 1:
        raise RuntimeError(f"expected exactly one {what}, found {len(rows)}")
    return rows[0]


def _correct_value(tx: Any, ref: str, change_key: str, finding: Finding) -> dict:
    """Write the corrected revision of one stale value; return its plan row."""
    old = _one(tx.read(READ_VALUE, {"key": finding.about_key}), f"value {finding.about_key}")
    if not old["current"]:
        raise RuntimeError(f"{finding.about_key} is no longer current")
    field, doc_type = old["field"], old["document_type"]
    upstream_type, upstream_field = lineage.LINEAGE[(doc_type, field)]
    upstream = _one(
        tx.read(
            READ_CURRENT_VALUE,
            {"document": document_key(ref, upstream_type), "field": upstream_field},
        ),
        f"current {upstream_type}.{upstream_field}",
    )
    source = _one(tx.read(READ_VALUE, {"key": finding.evidence_keys[0]}), "source value")
    if finding.expected is None:
        raise ValueError(f"{finding.key} has no expected value to correct to")
    norm = normalize(field, finding.expected)
    if not norm == source["norm"] == upstream["norm"]:
        raise RuntimeError(
            f"{finding.key}: corrected norm {norm!r} differs from the source "
            f"{source['norm']!r} or the upstream {upstream['norm']!r}"
        )
    rev = old["rev"] + 1
    row = {
        "document": old["document"],
        "old": old["key"],
        "old_raw": old["raw"],
        "key": value_key(ref, doc_type, field, rev),
        "field": field,
        "raw": finding.expected,
        "norm": norm,
        "rev": rev,
        "upstream": upstream["key"],
        "change": change_key,
        "document_type": doc_type,
    }
    params = {k: v for k, v in row.items() if k not in ("old_raw", "document_type")}
    tx.execute(CORRECT_VALUE, params)
    if field in PARTY_FIELDS:
        tx.execute(RENAME_PARTY, {"document": old["document"], "as": field, "party": norm})
    return row


def apply_corrections(
    store: GraphStore,
    shipment_ref: str,
    *,
    actor: str = "clerk",
    now: Clock | None = None,
) -> CorrectionResult:
    """SPEC 7.7 step 5: correct every stale value and line in one transaction, then recheck."""
    clock = now or _utc_now
    preview = _plan_corrections(store, shipment_ref)
    if not (preview.stale or preview.lines):
        return CorrectionResult(
            shipment_ref=shipment_ref,
            change_key=None,
            fields=(),
            lines=(),
            resolved=(),
            findings=tuple(preview.before),
            noop=True,
            message=CORRECTION_NOOP_MESSAGE.format(shipment=shipment_ref),
        )

    def work(tx: Any) -> CorrectionResult:
        plan = _plan_corrections(tx, shipment_ref)
        change_key = _next_change_key(tx)
        upstream_lines = [row["upstream_key"] for _, rows in plan.lines for row in rows]
        evidence = [f.evidence_keys[0] for f in plan.stale if f.evidence_keys]
        sources = sorted(
            {r["key"] for r in tx.read(READ_INTRODUCED_BY, {"keys": evidence + upstream_lines})}
        )
        summary = CORRECTION_SUMMARY.format(changes=", ".join(sources) or NO_RECORDED_CHANGE)
        tx.execute(
            CREATE_CHANGE,
            {"key": change_key, "at": _timestamp(clock), "summary": summary, "actor": actor},
        )
        corrected = [_correct_value(tx, shipment_ref, change_key, f) for f in plan.stale]
        touched = {row["document"] for row in corrected}
        line_nos: list[tuple[str, int]] = []
        for doc_type, rows in plan.lines:
            doc_key = document_key(shipment_ref, doc_type)
            clean = [{k: v for k, v in row.items() if k in _LINE_ROW_KEYS} for row in rows]
            for cypher, params in _line_statements(change_key, doc_key, clean):
                tx.execute(cypher, params)
            touched.add(doc_key)
            line_nos.extend((doc_type, row["no"]) for row in rows)
        for doc_key in sorted(touched):
            tx.execute(BUMP_VERSION, {"document": doc_key})
        superseded = sorted(row["old"] for row in corrected)
        tx.execute(
            RESOLVE_FINDINGS,
            {"keys": superseded, "open": m.FINDING_OPEN, "resolved": m.FINDING_RESOLVED},
        )
        _assert_one_current(tx, shipment_ref)
        findings = _persist(tx, shipment_ref)
        resolved = tuple(f for f in plan.before if f.about_key in set(superseded))
        return CorrectionResult(
            shipment_ref=shipment_ref,
            change_key=change_key,
            fields=tuple(
                (row["document_type"], row["field"], row["old_raw"], row["raw"])
                for row in corrected
            ),
            lines=tuple(line_nos),
            resolved=resolved,
            findings=tuple(findings),
            noop=False,
            message=CORRECTION_MESSAGE.format(
                change=change_key,
                fields=len(corrected),
                lines=len(line_nos),
                documents=len(touched),
                shipment=shipment_ref,
                open=len(findings),
            ),
        )

    return store.transaction(work)
