"""``ParsedDocument`` to nodes and relationships (SPEC 7.2, 7.3, 7.4; FR-2, FR-3)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from shipset import labels, lineage
from shipset import models as m
from shipset.models import ParsedDocument
from shipset.normalize import PARTY_FIELDS, normalize
from shipset.parse import parse_shipment
from shipset.store import GraphStore

#: Creation order of documents within a shipment (SPEC 6.2 order; NFR-3).
_TYPE_ORDER: dict[str, int] = {t: i for i, t in enumerate(m.DOCUMENT_TYPES)}

#: ``Document.version``, ``Value.rev`` and ``Line.rev`` written by ``build``; changes raise them
#: (SPEC 7.3).
FIRST_VERSION = 1
FIRST_REV = 1

CREATE_SHIPMENT = "CREATE (:Shipment {key: $key, ref: $ref})"

CREATE_DOCUMENT = (
    "MATCH (s:Shipment {key: $shipment}) "
    "CREATE (s)-[:HAS_DOC]->(:Document {key: $key, type: $type, role: $role, "
    "version: $version, title: $title})"
)

CREATE_VALUES = (
    "MATCH (d:Document {key: $document}) "
    "UNWIND $values AS v "
    "CREATE (d)-[:STATES]->(:Value {key: v.key, field: v.field, raw: v.raw, norm: v.norm, "
    "rev: $rev, current: $current})"
)

MERGE_CONTAINER = "MERGE (c:Container {key: $key}) ON CREATE SET c.number = $number"

CREATE_LINES = (
    "MATCH (d:Document {key: $document}) "
    "UNWIND $lines AS l "
    "MERGE (p:Product {key: l.product}) ON CREATE SET p.name = l.product_name "
    "CREATE (d)-[:HAS_LINE]->(n:Line {key: l.key, no: l.no, rev: $rev, current: $current, "
    "description: l.description, cartons: l.cartons, net_kg: l.net_kg, gross_kg: l.gross_kg, "
    "net_kg_raw: l.net_kg_raw, gross_kg_raw: l.gross_kg_raw}) "
    "CREATE (n)-[:OF]->(p)"
)

LINK_PACKED_IN = (
    "MATCH (c:Container {key: $container}) "
    "UNWIND $lines AS line_key "
    "MATCH (l:Line {key: line_key}) "
    "CREATE (l)-[:PACKED_IN]->(c)"
)

CREATE_NAMES = (
    "MATCH (d:Document {key: $document}) "
    "UNWIND $parties AS n "
    "MERGE (p:Party {key: n.key}) ON CREATE SET p.name = n.key "
    "CREATE (d)-[:NAMES {as: n.as}]->(p)"
)

LINK_DERIVED_FROM = (
    "UNWIND $links AS link "
    "MATCH (v:Value {key: link.value}) "
    "MATCH (u:Value {key: link.upstream}) "
    "CREATE (v)-[:DERIVED_FROM]->(u)"
)


def document_key(shipment_ref: str, doc_type: str) -> str:
    """``SHP-001/draft_bl`` (SPEC 7.3)."""
    return f"{shipment_ref}/{doc_type}"


def value_key(shipment_ref: str, doc_type: str, field: str, rev: int = FIRST_REV) -> str:
    """``SHP-001/draft_bl/seal_no@1`` (SPEC 7.3)."""
    return f"{document_key(shipment_ref, doc_type)}/{field}@{rev}"


def line_key(shipment_ref: str, doc_type: str, no: int, rev: int = FIRST_REV) -> str:
    """``SHP-001/packing_list/line/1@1`` (SPEC 7.3)."""
    return f"{document_key(shipment_ref, doc_type)}/line/{no}@{rev}"


def product_name(description: str) -> str:
    """The normalised product description, for example ``FROZEN SQUID TUBES``."""
    return normalize("goods_description", description)


def product_key(description: str) -> str:
    """``PRD-`` plus the normalised description with hyphens for spaces."""
    return "PRD-" + product_name(description).replace(" ", "-")


def container_key(documents: Sequence[ParsedDocument]) -> str | None:
    """Normalised ``container_no`` of the shipment's container seal notice, or ``None``."""
    for document in documents:
        if document.type == m.DOC_CONTAINER_SEAL_NOTICE and "container_no" in document.fields:
            return normalize("container_no", document.fields["container_no"])
    return None


def _ordered_fields(document: ParsedDocument) -> list[str]:
    """The document's fields in layout order; any field outside the layout follows, sorted."""
    layout = [f for f in labels.fields_of(document.type) if f in document.fields]
    return layout + sorted(set(document.fields) - set(layout))


def document_statements(
    document: ParsedDocument, container: str | None = None
) -> list[tuple[str, dict]]:
    """Statements creating one document, its values, lines and parties (SPEC 7.3).

    ``container`` is the key of an existing ``Container`` node that every line is packed in.
    """
    ref, doc_type = document.shipment_ref, document.type
    doc_key = document_key(ref, doc_type)
    values = [
        {
            "key": value_key(ref, doc_type, field),
            "field": field,
            "raw": document.fields[field],
            "norm": normalize(field, document.fields[field]),
        }
        for field in _ordered_fields(document)
    ]
    lines = [
        {
            "key": line_key(ref, doc_type, line.no),
            "no": line.no,
            "description": line.description,
            "cartons": line.cartons,
            "net_kg": normalize("net_weight_kg", line.net_kg),
            "gross_kg": normalize("gross_weight_kg", line.gross_kg),
            "net_kg_raw": line.net_kg,
            "gross_kg_raw": line.gross_kg,
            "product": product_key(line.description),
            "product_name": product_name(line.description),
        }
        for line in sorted(document.lines, key=lambda line: line.no)
    ]
    statements = [
        (
            CREATE_DOCUMENT,
            {
                "shipment": ref,
                "key": doc_key,
                "type": doc_type,
                "role": document.role,
                "version": FIRST_VERSION,
                "title": document.title,
            },
        )
    ]
    if values:
        statements.append(
            (
                CREATE_VALUES,
                {"document": doc_key, "values": values, "rev": FIRST_REV, "current": True},
            )
        )
    parties = [
        {"key": value["norm"], "as": value["field"]}
        for value in values
        if value["field"] in PARTY_FIELDS
    ]
    if parties:
        statements.append((CREATE_NAMES, {"document": doc_key, "parties": parties}))
    if lines:
        statements.append(
            (
                CREATE_LINES,
                {"document": doc_key, "lines": lines, "rev": FIRST_REV, "current": True},
            )
        )
        if container is not None:
            keys = [line["key"] for line in lines]
            statements.append((LINK_PACKED_IN, {"container": container, "lines": keys}))
    return statements


def lineage_links(documents: Sequence[ParsedDocument]) -> list[dict[str, str]]:
    """``{"value", "upstream"}`` key pairs for every stated value with a stated upstream (7.4)."""
    stated = {(d.type, f) for d in documents for f in d.fields}
    links = []
    for document in documents:
        ref = document.shipment_ref
        for field in _ordered_fields(document):
            upstream = lineage.upstream_of(document.type, field)
            if upstream is None or upstream not in stated:
                continue
            links.append(
                {
                    "value": value_key(ref, document.type, field),
                    "upstream": value_key(ref, *upstream),
                }
            )
    return links


def ingest_shipment(store: GraphStore, documents: Sequence[ParsedDocument]) -> None:
    """Write one shipment, including ``DERIVED_FROM`` links from the lineage map (SPEC 7.4)."""
    refs = {document.shipment_ref for document in documents}
    if len(refs) != 1:
        raise ValueError(f"expected the documents of one shipment, got refs {sorted(refs)}")
    ref = refs.pop()
    documents = sorted(documents, key=lambda d: _TYPE_ORDER.get(d.type, len(_TYPE_ORDER)))
    container = container_key(documents)
    statements = [(CREATE_SHIPMENT, {"key": ref, "ref": ref})]
    if container is not None:
        statements.append((MERGE_CONTAINER, {"key": container, "number": container}))
    for document in documents:
        statements.extend(document_statements(document, container))
    links = lineage_links(documents)
    if links:
        statements.append((LINK_DERIVED_FROM, {"links": links}))
    store.write_tx(statements)


def ingest_fixtures(store: GraphStore, fixtures_dir: Path) -> int:
    """Parse and ingest every shipment under ``fixtures/shipments``; return how many (FR-2)."""
    shipments_dir = Path(fixtures_dir) / "shipments"
    if not shipments_dir.is_dir():
        raise FileNotFoundError(f"fixtures not found: {shipments_dir}")
    count = 0
    for directory in sorted(p for p in shipments_dir.iterdir() if p.is_dir()):
        documents = parse_shipment(directory)
        if documents:
            ingest_shipment(store, documents)
            count += 1
    return count
