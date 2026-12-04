"""The lineage map: for each issued (document type, field), its upstream (SPEC 7.4)."""

from __future__ import annotations

#: ``(document_type, field)`` -> upstream ``(document_type, field)``.
#: Filled in Phase 1 from SPEC 7.4. The table must be acyclic. Sums over loading-tally lines
#: (``packing_list.net_weight_kg``) are not a single upstream field and need their own handling.
LINEAGE: dict[tuple[str, str], tuple[str, str]] = {}


def upstream_of(doc_type: str, field: str) -> tuple[str, str] | None:
    """Return the upstream ``(document_type, field)`` of an issued value, or ``None`` (SPEC 7.4)."""
    raise NotImplementedError("SPEC 7.4: lineage lookup is not implemented yet")


def assert_acyclic() -> None:
    """Raise ``ValueError`` if ``LINEAGE`` contains a cycle (SPEC 7.4: a test enforces this)."""
    raise NotImplementedError("SPEC 7.4: lineage cycle check is not implemented yet")
