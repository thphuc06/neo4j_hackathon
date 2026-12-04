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

#: Every earlier revision of a document's current lines, by line no (the line analogue of C1).
READ_LINE_HISTORY = (
    "MATCH (d:Document {key: $document})-[:HAS_LINE]->(l:Line {current: true})"
    "-[:SUPERSEDES*1..5]->(old:Line) "
    "RETURN l.no AS no, old.rev AS rev, old.cartons AS cartons, old.net_kg AS net_kg, "
    "old.gross_kg AS gross_kg "
    "ORDER BY no, rev"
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
    "RETURN v.key AS key, v.raw AS raw, v.norm AS norm"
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

#: Changes that introduced a revision newer than the upstream value a stale value still copies.
READ_SUPERSEDING_CHANGES = (
    "UNWIND $keys AS about "
    "MATCH (v:Value {key: about})-[:DERIVED_FROM*1..5]->(old:Value)"
    "<-[:SUPERSEDES*1..5]-(x:Value) "
    "WHERE old.norm = v.norm "
    "MATCH (c:Change)-[:INTRODUCED]->(x) "
    "RETURN DISTINCT c.key AS key"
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
# Every user-facing sentence is one of these, filled with ``.format``. A pair holds the
# singular and the plural template; ``_count`` chooses one.

CHANGE_SUMMARY = "{document} for {shipment} changed {what}"
CHANGE_MESSAGE = "{document} for {shipment} changed {what}; {stale}."
CHANGE_NOOP_MESSAGE = (
    "The {document} received for {shipment} matches the stored one, so nothing was written."
)
STALE_NONE = "no value in another document is stale"
STALE = ("{items} in {where} is now stale", "{items} in {where} are now stale")
STALE_WHERE = ("another document", "other documents")

CORRECTION_SUMMARY = "Corrections for {changes}"
CORRECTION_MESSAGE = "Corrected {items} in {documents} of {shipment}; {open}."
CORRECTION_SKIPPED_MESSAGE = (
    "Corrected {items} in {documents} of {shipment} and skipped {skipped}; {open}."
)
CORRECTION_NOOP_MESSAGE = "{shipment} has no stale value or line, so nothing was corrected."
CORRECTION_BLOCKED_MESSAGE = (
    "Nothing was corrected in {shipment} because its only stale value copies a value that "
    "disagrees with the source; {open}.",
    "Nothing was corrected in {shipment} because its {count} stale values copy values that "
    "disagree with the source; {open}.",
)
SKIPPED_SENTENCE = (
    "The {field} of the {document} was not corrected because the {upstream_document} it "
    "copies says {upstream_says}, not {source_says}."
)
OPEN_NONE = "no findings remain open"
OPEN = ("{count} finding remains open", "{count} findings remain open")

NO_DOCUMENT = "{shipment} has no {document}."
NOT_SOURCE = "The {document} is not a source document, so it cannot be received as a change."
NO_CURRENT_VALUE = "The {document} of {shipment} has no {field} to replace."
LINES_DIFFER = (
    "The {document} received for {shipment} has {received} but the stored one has {stored}; "
    "lines cannot be added or removed."
)

FIELD_PHRASE = "the {field}"
LINE_NUMBERS = ("line {numbers}", "lines {numbers}")
NO_LINES = "no lines"
VALUES = ("{count} value", "{count} values")
LINES = ("{count} line", "{count} lines")
DOCUMENTS = ("{count} document", "{count} documents")
LIST_TAIL = "{head} and {last}"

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
    summary: str | None  # the Change node's summary; None when nothing changed
    fields: tuple[tuple[str, str, str, str], ...]  # (document_type, field, old_raw, new_raw)
    lines: tuple[tuple[str, int], ...]  # (document_type, line no)
    findings: tuple[Finding, ...]  # every finding of the shipment after the change
    new_findings: tuple[Finding, ...]  # findings open after the change that were not before
    noop: bool
    message: str


@dataclass(frozen=True)
class CorrectionResult:
    """Outcome of ``apply_corrections``; plain values only, so it serialises as JSON."""

    shipment_ref: str
    change_key: str | None  # None when nothing was stale
    fields: tuple[tuple[str, str, str, str], ...]  # (document_type, field, old_raw, new_raw)
    lines: tuple[tuple[str, int], ...]  # (document_type, line no)
    skipped: tuple[tuple[str, str, str], ...]  # (document_type, field, sentence): left stale
    resolved: tuple[Finding, ...]  # every finding open before the corrections and not after
    findings: tuple[Finding, ...]  # every finding of the shipment after the corrections
    noop: bool
    message: str


# --- Helpers ---------------------------------------------------------------------------------


def _count(pair: tuple[str, str], count: int) -> str:
    """The singular or the plural template of ``pair``, filled with ``count``."""
    return pair[0 if count == 1 else 1].format(count=count)


def _join(items: Sequence[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    if len(items) < 2:
        return "".join(items)
    return LIST_TAIL.format(head=", ".join(items[:-1]), last=items[-1])


def _line_numbers(numbers: Sequence[int]) -> str:
    """``line 1``, ``lines 1 and 2``, or ``no lines``."""
    if not numbers:
        return NO_LINES
    pair = LINE_NUMBERS[0 if len(numbers) == 1 else 1]
    return pair.format(numbers=_join([str(n) for n in sorted(numbers)]))


def _items(values: int, lines: int) -> str:
    """``5 values``, ``1 line``, ``12 values and 1 line``."""
    parts = [_count(VALUES, values)] if values else []
    parts += [_count(LINES, lines)] if lines else []
    return _join(parts)


def _open_phrase(count: int) -> str:
    return OPEN_NONE if count == 0 else _count(OPEN, count)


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
    name = checks.DOCUMENT_NAMES[doc_type]
    if not found:
        raise ValueError(NO_DOCUMENT.format(shipment=ref, document=name))
    if found[0]["role"] != m.ROLE_SOURCE or document.role != m.ROLE_SOURCE:
        raise ValueError(NOT_SOURCE.format(document=name))

    current = {row["field"]: row for row in reader.read(READ_CURRENT_VALUES, {"document": doc_key})}
    values = []
    for field, raw in document.fields.items():
        old = current.get(field)
        if old is None:
            raise ValueError(
                NO_CURRENT_VALUE.format(
                    document=name, shipment=ref, field=checks.FIELD_NAMES.get(field, field)
                )
            )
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
            LINES_DIFFER.format(
                document=name,
                shipment=ref,
                received=_line_numbers([x.no for x in document.lines]),
                stored=_line_numbers(list(stored)),
            )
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


def _what_changed(plan: _ChangePlan) -> str:
    """``the seal number``, ``the vessel and the voyage number``, ``... and line 1``."""
    parts = [FIELD_PHRASE.format(field=checks.FIELD_NAMES[v["field"]]) for v in plan.values]
    if plan.lines:
        parts.append(_line_numbers([line["no"] for line in plan.lines]))
    return _join(parts)


def _stale_phrase(findings: Sequence[Finding], stale_lines: Sequence[tuple[str, tuple]]) -> str:
    """How many values and lines in how many other documents the change made stale."""
    values = [f for f in findings if f.check == m.CHECK_C1]
    lines = sum(len(rows) for _, rows in stale_lines)
    if not values and not lines:
        return STALE_NONE
    documents = {f.document_type for f in values} | {doc_type for doc_type, _ in stale_lines}
    pair = STALE[0 if len(values) + lines == 1 else 1]
    where = STALE_WHERE[0 if len(documents) == 1 else 1]
    return pair.format(items=_items(len(values), lines), where=where)


def receive_change(
    store: GraphStore,
    shipment_ref: str,
    text: str,
    *,
    actor: str = "clerk",
    now: Clock | None = None,
    dry_run: bool = False,
) -> ChangeResult:
    """SPEC 7.7 steps 1-4: supersede what a replacement source document changes, then check.

    With ``dry_run`` the same code runs in a transaction that is always rolled back: the result
    is what a real change would report and the store is left untouched.
    """
    clock = now or _utc_now
    document = parse_document(text, shipment_ref)
    doc_key = document_key(shipment_ref, document.type)
    preview = _plan_change(store, document)
    if not (preview.values or preview.lines):
        return ChangeResult(
            shipment_ref=shipment_ref,
            document_type=document.type,
            change_key=None,
            summary=None,
            fields=(),
            lines=(),
            findings=tuple(checks.run_checks(store, shipment_ref)),
            new_findings=(),
            noop=True,
            message=CHANGE_NOOP_MESSAGE.format(
                document=checks.DOCUMENT_NAMES[document.type], shipment=shipment_ref
            ),
        )

    def work(tx: Any) -> ChangeResult:
        plan = _plan_change(tx, document)  # again, inside the transaction
        before = {f.key for f in checks.run_checks(tx, shipment_ref)}
        change_key = _next_change_key(tx)
        name, what = checks.DOCUMENT_NAMES[document.type], _what_changed(plan)
        summary = CHANGE_SUMMARY.format(document=name, shipment=shipment_ref, what=what)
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
        stale_lines, _ = _stale_lines(tx, shipment_ref)
        return ChangeResult(
            shipment_ref=shipment_ref,
            document_type=document.type,
            change_key=change_key,
            summary=summary,
            fields=tuple((document.type, v["field"], v["old_raw"], v["raw"]) for v in plan.values),
            lines=tuple((document.type, line["no"]) for line in plan.lines),
            findings=tuple(findings),
            new_findings=tuple(f for f in findings if f.key not in before),
            noop=False,
            message=CHANGE_MESSAGE.format(
                document=name,
                shipment=shipment_ref,
                what=what,
                stale=_stale_phrase(findings, stale_lines),
            ),
        )

    return store.transaction(work, commit=not dry_run)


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
    stale: tuple[Finding, ...]  # C1 findings to correct, one per stale value, upstream first
    skipped: tuple[tuple[str, str, str], ...]  # (document type, field, sentence)
    lines: tuple[tuple[str, tuple[dict, ...]], ...]  # (document type, SUPERSEDE_LINES rows)
    line_sources: tuple[str, ...]  # upstream line revisions the stale lines have not followed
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
    }


def _same_measures(a: dict, b: dict) -> bool:
    return all(a[k] == b[k] for k in LINE_MEASURES)


def _stale_lines(reader: Any, ref: str) -> tuple[list[tuple[str, tuple[dict, ...]]], list[str]]:
    """Lines of aggregate documents made stale by a change, and the upstream revisions since.

    A line is stale when the upstream line with its ``no`` now differs from it but supersedes
    an earlier revision with the same measures (the line analogue of C1). The second list holds
    the keys of the upstream revisions newer than the one the stale line still matches.
    """
    found, sources = [], []
    for doc_type, upstream in _LINE_UPSTREAM.items():
        upstream_key = document_key(ref, upstream)
        ours = reader.read(READ_CURRENT_LINES, {"document": document_key(ref, doc_type)})
        theirs = {
            row["no"]: row for row in reader.read(READ_CURRENT_LINES, {"document": upstream_key})
        }
        history: dict[int, list[dict]] = {}
        for row in reader.read(READ_LINE_HISTORY, {"document": upstream_key}):
            history.setdefault(row["no"], []).append(row)
        rows = []
        for mine in ours:
            current = theirs.get(mine["no"])
            if current is None or _same_measures(mine, current):
                continue
            matched = [
                old["rev"] for old in history.get(mine["no"], []) if _same_measures(mine, old)
            ]
            if not matched:
                continue  # differs, but no change explains it: a C3 finding, not a stale line
            rows.append(_corrected_line(ref, doc_type, mine, current))
            sources.extend(
                line_key(ref, upstream, mine["no"], rev)
                for rev in range(max(matched) + 1, current["rev"] + 1)
            )
        if rows:
            found.append((doc_type, tuple(rows)))
    return found, sources


def _split_stale(
    reader: Any, ref: str, stale: Sequence[Finding]
) -> tuple[list[Finding], list[tuple[str, str, str]]]:
    """Split stale values (upstream first) into those to correct and those to skip.

    A value is corrected only when the value it copies will carry the new source norm: either
    it does already, or it is corrected first in the same plan. Otherwise the upstream value
    conflicts with the source, copying it would not help, and the finding stays open.
    """
    planned: dict[tuple[str, str], tuple[str, str]] = {}  # (doc type, field) -> (norm, raw)
    correct, skipped = [], []
    for finding in stale:
        source = _one(reader.read(READ_VALUE, {"key": finding.evidence_keys[0]}), "source value")
        upstream_type, upstream_field = lineage.LINEAGE[(finding.document_type, finding.field)]
        held = planned.get((upstream_type, upstream_field))
        if held is None:
            row = _one(
                reader.read(
                    READ_CURRENT_VALUE,
                    {"document": document_key(ref, upstream_type), "field": upstream_field},
                ),
                f"current {upstream_type}.{upstream_field}",
            )
            held = (row["norm"], row["raw"])
        if held[0] == source["norm"]:
            correct.append(finding)
            planned[(finding.document_type, finding.field)] = (source["norm"], source["raw"])
            continue
        sentence = SKIPPED_SENTENCE.format(
            field=checks.FIELD_NAMES[finding.field],
            document=checks.DOCUMENT_NAMES[finding.document_type],
            upstream_document=checks.DOCUMENT_NAMES[upstream_type],
            upstream_says=held[1],
            source_says=source["raw"],
        )
        skipped.append((finding.document_type, finding.field, sentence))
    return correct, skipped


def _plan_corrections(reader: Any, ref: str) -> _CorrectionPlan:
    """The stale values (C1, upstream first) to correct or skip, and the stale lines."""
    before = checks.run_checks(reader, ref)
    by_about: dict[str, Finding] = {}
    for finding in before:
        if finding.check == m.CHECK_C1:
            by_about.setdefault(finding.about_key, finding)
    stale = sorted(
        by_about.values(),
        key=lambda f: (_depth(f.document_type, f.field), f.document_type, f.field),
    )
    correct, skipped = _split_stale(reader, ref, stale)
    lines, line_sources = _stale_lines(reader, ref)
    return _CorrectionPlan(
        tuple(correct), tuple(skipped), tuple(lines), tuple(line_sources), tuple(before)
    )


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


def _blocked_message(shipment_ref: str, plan: _CorrectionPlan) -> str:
    """The message of a no-op: nothing stale, or every stale value skipped."""
    if not plan.skipped:
        return CORRECTION_NOOP_MESSAGE.format(shipment=shipment_ref)
    count = len(plan.skipped)
    return CORRECTION_BLOCKED_MESSAGE[0 if count == 1 else 1].format(
        shipment=shipment_ref, count=count, open=_open_phrase(len(plan.before))
    )


def _correction_message(
    shipment_ref: str,
    values: int,
    lines: int,
    documents: int,
    plan: _CorrectionPlan,
    findings: Sequence[Finding],
) -> str:
    """``Corrected 5 values in 5 documents of SHP-001; no findings remain open.``"""
    fill = {
        "items": _items(values, lines),
        "documents": _count(DOCUMENTS, documents),
        "shipment": shipment_ref,
        "open": _open_phrase(len(findings)),
    }
    if plan.skipped:
        return CORRECTION_SKIPPED_MESSAGE.format(skipped=_count(VALUES, len(plan.skipped)), **fill)
    return CORRECTION_MESSAGE.format(**fill)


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
            skipped=preview.skipped,
            resolved=(),
            findings=tuple(preview.before),
            noop=True,
            message=_blocked_message(shipment_ref, preview),
        )

    def work(tx: Any) -> CorrectionResult:
        plan = _plan_corrections(tx, shipment_ref)
        change_key = _next_change_key(tx)
        about = [f.about_key for f in plan.stale]
        rows = tx.read(READ_SUPERSEDING_CHANGES, {"keys": about})
        rows += tx.read(READ_INTRODUCED_BY, {"keys": list(plan.line_sources)})
        sources = sorted({r["key"] for r in rows})
        if not sources:
            raise RuntimeError(f"{shipment_ref}: stale values or lines without a recorded change")
        summary = CORRECTION_SUMMARY.format(changes=_join(sources))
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
        _assert_one_current(tx, shipment_ref)
        # persist_statements marks open findings that are gone as resolved and keeps them
        findings = _persist(tx, shipment_ref)
        still_open = {f.key for f in findings}
        resolved = tuple(f for f in plan.before if f.key not in still_open)
        return CorrectionResult(
            shipment_ref=shipment_ref,
            change_key=change_key,
            fields=tuple(
                (row["document_type"], row["field"], row["old_raw"], row["raw"])
                for row in corrected
            ),
            lines=tuple(line_nos),
            skipped=plan.skipped,
            resolved=resolved,
            findings=tuple(findings),
            noop=False,
            message=_correction_message(
                shipment_ref, len(corrected), len(line_nos), len(touched), plan, findings
            ),
        )

    return store.transaction(work)
