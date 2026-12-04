"""The four checks C1 to C4 (SPEC 7.6; FR-4, FR-15)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Protocol

from shipset import labels, lineage
from shipset import models as m
from shipset.models import Finding
from shipset.normalize import iso6346_valid
from shipset.store import GraphStore

_CENT = Decimal("0.01")
_CONTAINER_NO = "container_no"


class Reader(Protocol):
    """Anything that runs a read query: a ``GraphStore`` or an open transaction."""

    def read(self, cypher: str, params: dict | None = None) -> list[dict]: ...


#: Human names of document types, for messages.
DOCUMENT_NAMES: dict[str, str] = {
    m.DOC_BOOKING_CONFIRMATION: "Booking Confirmation",
    m.DOC_CONTAINER_SEAL_NOTICE: "Container and Seal Notice",
    m.DOC_LOADING_TALLY: "Loading Tally",
    m.DOC_SALES_CONTRACT: "Sales Contract",
    m.DOC_COMMERCIAL_INVOICE: "Commercial Invoice",
    m.DOC_PACKING_LIST: "Packing List",
    m.DOC_SHIPPING_INSTRUCTION: "Shipping Instruction",
    m.DOC_DRAFT_BL: "Draft B/L",
    m.DOC_HEALTH_CERTIFICATE: "Health Certificate",
}

#: Human names of canonical fields, for messages.
FIELD_NAMES: dict[str, str] = {
    "booking_no": "booking number",
    "vessel": "vessel",
    "voyage": "voyage number",
    "port_of_loading": "port of loading",
    "port_of_discharge": "port of discharge",
    "etd": "ETD",
    "shipper": "shipper",
    "consignee": "consignee",
    "notify_party": "notify party",
    "container_no": "container number",
    "seal_no": "seal number",
    "total_cartons": "total cartons",
    "net_weight_kg": "net weight",
    "gross_weight_kg": "gross weight",
    "goods_description": "goods description",
    "incoterm": "Incoterm",
    "invoice_amount": "invoice amount",
    "currency": "currency",
}

#: C1 (SPEC 7.6 reference query, extended to revision chains): a current value whose norm
#: equals a superseded upstream value; ``new`` is the current revision that replaced it.
C1_STALE = (
    "MATCH p = (new:Value {current: $current})-[:SUPERSEDES*1..5]->(old:Value)"
    "<-[:DERIVED_FROM*1..5]-(v:Value {current: $current}) "
    "WHERE v.key STARTS WITH $prefix AND v.norm = old.norm AND new.norm <> v.norm "
    "MATCH (d:Document)-[:STATES]->(v) "
    "MATCH (e:Document)-[:STATES]->(new) "
    "RETURN d.type AS document, v.key AS about, v.field AS field, v.raw AS says, "
    "e.type AS source_document, new.key AS source, new.raw AS source_says, "
    "new.norm AS source_norm, [n IN nodes(p) | n.key] AS nodes, "
    "[r IN relationships(p) | elementId(r)] AS edges"
)

#: C2: a current value that differs from the current head of the revision chain of the value it
#: is copied from, then pairs of source documents stating the same field differently (both
#: directions; one is dropped).
C2_CONFLICT = (
    "MATCH p = (v:Value {current: $current})-[:DERIVED_FROM]->(u:Value)"
    "<-[:SUPERSEDES*0..5]-(uc:Value {current: $current}) "
    "WHERE v.key STARTS WITH $prefix AND v.norm <> uc.norm "
    "MATCH (d:Document)-[:STATES]->(v) "
    "MATCH (e:Document)-[:STATES]->(uc) "
    "RETURN d.type AS document, v.key AS about, v.field AS field, v.raw AS says, "
    "e.type AS other_document, uc.key AS other, uc.raw AS other_says, uc.norm AS other_norm, "
    "[n IN nodes(p) | n.key] AS nodes, [r IN relationships(p) | elementId(r)] AS edges "
    "UNION ALL "
    "MATCH (s:Shipment)-[:HAS_DOC]->(d:Document {role: $source})-[:STATES]->"
    "(v:Value {current: $current}) "
    "WHERE d.key STARTS WITH $prefix "
    "MATCH (s)-[:HAS_DOC]->(e:Document {role: $source})-[:STATES]->"
    "(u:Value {current: $current}) "
    "WHERE u.field = v.field AND u.norm <> v.norm "
    "RETURN d.type AS document, v.key AS about, v.field AS field, v.raw AS says, "
    "e.type AS other_document, u.key AS other, u.raw AS other_says, u.norm AS other_norm, "
    "[v.key, u.key] AS nodes, [] AS edges"
)

#: C3: each document's current lines beside each total it states (sums are compared in Python,
#: to the cent, together with the upstream document's lines).
C3_TOTALS = (
    "MATCH (d:Document)-[:HAS_LINE]->(l:Line {current: $current}) "
    "WHERE d.key STARTS WITH $prefix "
    "MATCH (d)-[:STATES]->(t:Value {current: $current}) WHERE t.field IN $fields "
    "WITH d, t, l ORDER BY l.no "
    "WITH d, t, collect({key: l.key, no: l.no, cartons: l.cartons, net_kg: l.net_kg, "
    "gross_kg: l.gross_kg}) AS lines "
    "RETURN d.type AS document, t.key AS about, t.field AS field, t.raw AS says, "
    "t.norm AS norm, lines"
)

#: C4: the container seal notice's container number, and every current copy of it with the
#: same norm along ``DERIVED_FROM`` (the ISO 6346 check digit is computed in Python).
C4_CONTAINER = (
    "MATCH (d:Document {type: $document})-[:STATES]->"
    "(c:Value {field: $field, current: $current}) "
    "WHERE c.key STARTS WITH $prefix "
    "OPTIONAL MATCH p = (x:Value {current: $current})-[:DERIVED_FROM*1..5]->(c) "
    "WHERE x.norm = c.norm "
    "RETURN c.key AS about, c.raw AS says, c.norm AS norm, x.key AS copy, "
    "[r IN relationships(p) | elementId(r)] AS edges"
)

#: Check id -> the Cypher statement that produced its findings (NFR-8).
QUERIES: dict[str, str] = {
    m.CHECK_C1: C1_STALE,
    m.CHECK_C2: C2_CONFLICT,
    m.CHECK_C3: C3_TOTALS,
    m.CHECK_C4: C4_CONTAINER,
}

C1_MESSAGE = (
    "{document} still has the old {field} {says}; {source_document} now says {source_says}."
)
C2_MESSAGE = "{document} {field} says {says}, but {other_document} says {other_says}."
C3_MESSAGE_LINES = (
    "{document} {field} says {says} and its lines add up to {line_sum}; "
    "lines that differ from the {upstream}: {line_nos}."
)
C3_MESSAGE_SUM = "{document} {field} says {says}, but its lines add up to {line_sum}."
C4_MESSAGE = "{document} {field} {says} fails the ISO 6346 check digit."

#: Total field -> the ``Line`` property it sums (SPEC 7.3).
LINE_PROPERTY: dict[str, str] = {
    "total_cartons": "cartons",
    "net_weight_kg": "net_kg",
    "gross_weight_kg": "gross_kg",
}

_TYPE_ORDER: dict[str, int] = {t: i for i, t in enumerate(m.DOCUMENT_TYPES)}


def _prefix(shipment_ref: str | None) -> str:
    return "" if shipment_ref is None else f"{shipment_ref}/"


def _ref_of(key: str) -> str:
    return key.split("/", 1)[0]


def _finding_key(check: str, about_key: str) -> str:
    ref, rest = about_key.split("/", 1)
    return f"{ref}/{check}/{rest}"


def _render(doc_type: str, field: str, norm: str) -> str | None:
    """``norm`` written in the document's own format, or ``None`` if it cannot be rendered."""
    try:
        return labels.render_value(labels.format_of(doc_type, field), norm)
    except (KeyError, ValueError, IndexError):
        return None


def _finding(
    check: str,
    doc_type: str,
    field: str,
    says: str,
    expected: str | None,
    message: str,
    about_key: str,
    evidence_keys: tuple[str, ...],
    path_node_keys: tuple[str, ...],
    path_edge_ids: tuple[str, ...],
) -> Finding:
    return Finding(
        key=_finding_key(check, about_key),
        shipment_ref=_ref_of(about_key),
        check=check,
        severity=m.CHECK_SEVERITY[check],
        field=field,
        document_type=doc_type,
        says=says,
        expected=expected,
        message=message,
        about_key=about_key,
        evidence_keys=evidence_keys,
        path_node_keys=path_node_keys,
        path_edge_ids=path_edge_ids,
    )


def check_stale(reader: Reader, shipment_ref: str | None = None) -> list[Finding]:
    """C1: a current value whose norm equals a superseded upstream value (SPEC 7.6)."""
    best: dict[str, dict] = {}
    for row in reader.read(C1_STALE, {"prefix": _prefix(shipment_ref), "current": True}):
        rank = (len(row["edges"]), row["source"])
        held = best.get(row["about"])
        if held is None or rank < (len(held["edges"]), held["source"]):
            best[row["about"]] = row
    findings = []
    for about, row in best.items():
        message = C1_MESSAGE.format(
            document=DOCUMENT_NAMES[row["document"]],
            field=FIELD_NAMES[row["field"]],
            says=row["says"],
            source_document=DOCUMENT_NAMES[row["source_document"]],
            source_says=row["source_says"],
        )
        findings.append(
            _finding(
                m.CHECK_C1,
                row["document"],
                row["field"],
                row["says"],
                _render(row["document"], row["field"], row["source_norm"]),
                message,
                about,
                (row["source"],),
                tuple(row["nodes"]),
                tuple(row["edges"]),
            )
        )
    return findings


def check_conflicts(reader: Reader, shipment_ref: str | None = None) -> list[Finding]:
    """C2: a copy differs from its upstream, or two source documents differ (SPEC 7.6)."""
    findings: dict[str, Finding] = {}
    params = {"prefix": _prefix(shipment_ref), "current": True, "source": m.ROLE_SOURCE}
    for row in reader.read(C2_CONFLICT, params):
        if not row["edges"] and _TYPE_ORDER[row["document"]] < _TYPE_ORDER[row["other_document"]]:
            continue  # source pair: report about the later document only
        message = C2_MESSAGE.format(
            document=DOCUMENT_NAMES[row["document"]],
            field=FIELD_NAMES[row["field"]],
            says=row["says"],
            other_document=DOCUMENT_NAMES[row["other_document"]],
            other_says=row["other_says"],
        )
        finding = _finding(
            m.CHECK_C2,
            row["document"],
            row["field"],
            row["says"],
            _render(row["document"], row["field"], row["other_norm"]),
            message,
            row["about"],
            (row["other"],),
            tuple(row["nodes"]),
            tuple(row["edges"]),
        )
        findings.setdefault(finding.key, finding)
    return list(findings.values())


def _amount(line: dict, prop: str) -> Decimal | None:
    value = line.get(prop)
    return None if value is None else Decimal(str(value))


def _sum_norm(field: str, total: Decimal) -> str:
    if field == "total_cartons":
        return str(int(total))
    return str(total.quantize(_CENT))


def check_totals(reader: Reader, shipment_ref: str | None = None) -> list[Finding]:
    """C3: line sums differ from the stated total or from the upstream lines (SPEC 7.6)."""
    params = {"prefix": _prefix(shipment_ref), "fields": list(LINE_PROPERTY), "current": True}
    rows = reader.read(C3_TOTALS, params)
    lines_of = {(_ref_of(row["about"]), row["document"]): row["lines"] for row in rows}
    findings = []
    for row in rows:
        doc_type, field, about = row["document"], row["field"], row["about"]
        prop = LINE_PROPERTY[field]
        lines = sorted(row["lines"], key=lambda line: line["no"])
        line_sum = sum((_amount(line, prop) or Decimal(0) for line in lines), Decimal(0))
        differing: list[dict] = []
        upstream_lines: list[dict] = []
        upstream_name = ""
        upstream = lineage.upstream_of(doc_type, field)
        if lineage.is_aggregate(doc_type, field) and upstream is not None:
            upstream_name = DOCUMENT_NAMES[upstream[0]]
            theirs = {line["no"]: line for line in lines_of.get((_ref_of(about), upstream[0]), [])}
            ours = {line["no"]: line for line in lines}
            for no in sorted(set(ours) | set(theirs)):
                mine, other = ours.get(no), theirs.get(no)
                if mine is None or other is None or _amount(mine, prop) != _amount(other, prop):
                    if mine is not None:
                        differing.append(mine)
                    if other is not None:
                        upstream_lines.append(other)
        if line_sum == Decimal(row["norm"]) and not differing and not upstream_lines:
            continue
        nos = sorted({line["no"] for line in differing + upstream_lines})
        sum_norm = _sum_norm(field, line_sum)
        message = (C3_MESSAGE_LINES if nos else C3_MESSAGE_SUM).format(
            document=DOCUMENT_NAMES[doc_type],
            field=FIELD_NAMES[field],
            says=row["says"],
            line_sum=_render(doc_type, field, sum_norm) or sum_norm,
            upstream=upstream_name,
            line_nos=", ".join(str(no) for no in nos),
        )
        shown = differing + upstream_lines if nos else lines
        findings.append(
            _finding(
                m.CHECK_C3,
                doc_type,
                field,
                row["says"],
                None,
                message,
                about,
                (),
                (about, *(line["key"] for line in shown)),
                (),
            )
        )
    return findings


def _doc_type_of(value_key: str) -> str:
    return value_key.split("/")[1]


def check_container_numbers(reader: Reader, shipment_ref: str | None = None) -> list[Finding]:
    """C4: the container seal notice's ``container_no`` fails ISO 6346 (SPEC 7.6)."""
    groups: dict[str, list[dict]] = {}
    params = {
        "prefix": _prefix(shipment_ref),
        "current": True,
        "document": m.DOC_CONTAINER_SEAL_NOTICE,
        "field": _CONTAINER_NO,
    }
    for row in reader.read(C4_CONTAINER, params):
        groups.setdefault(row["about"], []).append(row)
    findings = []
    for about, rows in groups.items():
        first = rows[0]
        if iso6346_valid(first["norm"]):
            continue
        copies = sorted(
            {row["copy"] for row in rows if row["copy"] is not None},
            key=lambda key: (_TYPE_ORDER.get(_doc_type_of(key), len(_TYPE_ORDER)), key),
        )
        edges: dict[str, None] = {}
        for row in sorted(rows, key=lambda r: (len(r["edges"] or []), r["copy"] or "")):
            edges.update(dict.fromkeys(row["edges"] or []))
        doc_type = m.DOC_CONTAINER_SEAL_NOTICE
        message = C4_MESSAGE.format(
            document=DOCUMENT_NAMES[doc_type],
            field=FIELD_NAMES[_CONTAINER_NO],
            says=first["says"],
        )
        findings.append(
            _finding(
                m.CHECK_C4,
                doc_type,
                _CONTAINER_NO,
                first["says"],
                None,
                message,
                about,
                tuple(copies),
                (about, *copies),
                tuple(edges),
            )
        )
    return findings


def run_checks(reader: Reader, shipment_ref: str | None = None) -> list[Finding]:
    """Run C1 to C4 for one shipment or all (``None``); C1 wins for the same value (SPEC 7.6)."""
    stale = check_stale(reader, shipment_ref)
    explained = {f.about_key for f in stale}
    others = (
        check_conflicts(reader, shipment_ref)
        + check_totals(reader, shipment_ref)
        + check_container_numbers(reader, shipment_ref)
    )
    findings = stale + [f for f in others if f.check == m.CHECK_C4 or f.about_key not in explained]
    return sorted(findings, key=lambda f: (f.shipment_ref, f.check, f.about_key))


# --- Persisting findings (SPEC 7.3; FR-15) ---------------------------------------------------

#: Open findings of the shipment that are no longer reported become resolved; they are kept, with
#: their ``ABOUT`` and ``EVIDENCE`` links, as history (FR-15).
RESOLVE_UNREPORTED_FINDINGS = (
    "MATCH (f:Finding {status: $open}) WHERE f.key STARTS WITH $prefix AND NOT f.key IN $keys "
    "SET f.status = $resolved"
)

MERGE_FINDINGS = (
    "UNWIND $findings AS x "
    "MERGE (f:Finding {key: x.key}) "
    "SET f.check = x.check, f.severity = x.severity, f.message = x.message, "
    "f.status = $open, f.expected = x.expected"
)

#: A reported finding's evidence is replaced with the current evidence.
UNLINK_EVIDENCE = "MATCH (f:Finding)-[r:EVIDENCE]->(:Value) WHERE f.key IN $keys DELETE r"

LINK_ABOUT = (
    "UNWIND $links AS x "
    "MATCH (f:Finding {key: x.finding}) MATCH (v:Value {key: x.value}) "
    "MERGE (f)-[:ABOUT]->(v)"
)

LINK_EVIDENCE = (
    "UNWIND $links AS x "
    "MATCH (f:Finding {key: x.finding}) MATCH (v:Value {key: x.value}) "
    "MERGE (f)-[:EVIDENCE]->(v)"
)


def persist_statements(findings: Sequence[Finding], shipment_ref: str) -> list[tuple[str, dict]]:
    """Statements resolving unreported open findings and merging ``findings`` open (FR-15)."""
    keys = [f.key for f in findings]
    statements: list[tuple[str, dict]] = [
        (
            RESOLVE_UNREPORTED_FINDINGS,
            {
                "prefix": f"{shipment_ref}/",
                "keys": keys,
                "open": m.FINDING_OPEN,
                "resolved": m.FINDING_RESOLVED,
            },
        )
    ]
    if not findings:
        return statements
    nodes = [
        {
            "key": f.key,
            "check": f.check,
            "severity": f.severity,
            "message": f.message,
            "expected": f.expected,  # None removes the property
        }
        for f in findings
    ]
    about = [{"finding": f.key, "value": f.about_key} for f in findings]
    evidence = [{"finding": f.key, "value": k} for f in findings for k in f.evidence_keys]
    statements.append((MERGE_FINDINGS, {"findings": nodes, "open": m.FINDING_OPEN}))
    statements.append((LINK_ABOUT, {"links": about}))
    statements.append((UNLINK_EVIDENCE, {"keys": keys}))
    if evidence:
        statements.append((LINK_EVIDENCE, {"links": evidence}))
    return statements


def persist_findings(store: GraphStore, findings: Sequence[Finding], shipment_ref: str) -> None:
    """Write the shipment's findings in one transaction, keeping resolved ones (FR-15)."""
    store.write_tx(persist_statements(findings, shipment_ref))
