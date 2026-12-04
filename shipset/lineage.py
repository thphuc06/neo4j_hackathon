"""The lineage map: for each issued (document type, field), its upstream (SPEC 7.4)."""

from __future__ import annotations

from shipset import models as m

_BC = m.DOC_BOOKING_CONFIRMATION
_CSN = m.DOC_CONTAINER_SEAL_NOTICE
_TALLY = m.DOC_LOADING_TALLY
_SC = m.DOC_SALES_CONTRACT
_CI = m.DOC_COMMERCIAL_INVOICE
_PL = m.DOC_PACKING_LIST
_SI = m.DOC_SHIPPING_INSTRUCTION
_BL = m.DOC_DRAFT_BL
_HC = m.DOC_HEALTH_CERTIFICATE


def _same(doc_type: str, upstream: str, fields: tuple[str, ...]) -> dict:
    return {(doc_type, f): (upstream, f) for f in fields}


#: ``(document_type, field)`` -> upstream ``(document_type, field)``. Every issued field has one
#: entry; source documents have none. Acyclic, at most three hops to a source (tests enforce it).
LINEAGE: dict[tuple[str, str], tuple[str, str]] = {
    **_same(_PL, _CSN, ("container_no", "seal_no")),
    **_same(_PL, _TALLY, ("total_cartons", "net_weight_kg", "gross_weight_kg")),
    **_same(
        _SI,
        _BC,
        (
            "booking_no",
            "shipper",
            "consignee",
            "notify_party",
            "vessel",
            "voyage",
            "port_of_loading",
            "port_of_discharge",
        ),
    ),
    **_same(
        _SI, _PL, ("container_no", "seal_no", "total_cartons", "net_weight_kg", "gross_weight_kg")
    ),
    **_same(_SI, _SC, ("goods_description",)),
    **_same(
        _BL,
        _SI,
        (
            "booking_no",
            "shipper",
            "consignee",
            "notify_party",
            "vessel",
            "voyage",
            "port_of_loading",
            "port_of_discharge",
            "container_no",
            "seal_no",
            "goods_description",
            "total_cartons",
            "gross_weight_kg",
        ),
    ),
    **_same(
        _CI,
        _SC,
        ("shipper", "consignee", "goods_description", "incoterm", "currency", "invoice_amount"),
    ),
    **_same(_CI, _BC, ("vessel", "voyage", "port_of_loading", "port_of_discharge", "etd")),
    **_same(
        _CI, _PL, ("container_no", "seal_no", "total_cartons", "net_weight_kg", "gross_weight_kg")
    ),
    **_same(_HC, _CI, ("consignee", "goods_description")),
    **_same(_HC, _PL, ("net_weight_kg", "container_no", "seal_no")),
    **_same(_HC, _SI, ("vessel",)),
}

#: Issued entries whose upstream is a total that must equal the sum of the upstream document's
#: line items (the packing-list totals over the loading-tally lines).
AGGREGATE: frozenset[tuple[str, str]] = frozenset(
    (_PL, f) for f in ("total_cartons", "net_weight_kg", "gross_weight_kg")
)


def _children() -> dict[tuple[str, str], tuple[tuple[str, str], ...]]:
    """Reverse ``LINEAGE``: upstream value -> the values copied from it, in ``LINEAGE`` order."""
    children: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for key, upstream in LINEAGE.items():
        children.setdefault(upstream, []).append(key)
    return {upstream: tuple(keys) for upstream, keys in children.items()}


_CHILDREN = _children()


def upstream_of(doc_type: str, field: str) -> tuple[str, str] | None:
    """Return the upstream ``(document_type, field)`` of an issued value, or ``None`` (SPEC 7.4)."""
    return LINEAGE.get((doc_type, field))


def is_aggregate(doc_type: str, field: str) -> bool:
    """Return whether the value's upstream is a total over the upstream document's lines."""
    return (doc_type, field) in AGGREGATE


def downstream_of(doc_type: str, field: str) -> tuple[tuple[str, str], ...]:
    """Return every issued value derived from this one, sorted by (depth, doc_type, field)."""
    found: list[tuple[int, str, str]] = []
    frontier = [(doc_type, field)]
    depth = 0
    while frontier:
        depth += 1
        frontier = [child for key in frontier for child in _CHILDREN.get(key, ())]
        found.extend((depth, d, f) for d, f in frontier)
    return tuple((d, f) for _, d, f in sorted(found))


def source_of(doc_type: str, field: str) -> tuple[str, str]:
    """Follow upstream to the source document's ``(document_type, field)``; ``KeyError`` if none."""
    key = (doc_type, field)
    while m.DOCUMENT_ROLE_BY_TYPE[key[0]] != m.ROLE_SOURCE:
        key = LINEAGE[key]
    return key


def assert_acyclic() -> None:
    """Raise ``ValueError`` if ``LINEAGE`` contains a cycle (SPEC 7.4: a test enforces this)."""
    for start in LINEAGE:
        seen = [start]
        key = start
        while key in LINEAGE:
            key = LINEAGE[key]
            if key in seen:
                chain = " <- ".join(f"{d}.{f}" for d, f in seen + [key])
                raise ValueError(f"lineage cycle: {chain}")
            seen.append(key)
