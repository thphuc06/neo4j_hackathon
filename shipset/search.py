"""Full-text lookup for the comparison panel (SPEC 7.2, 10.2; FR-10)."""

from __future__ import annotations

from shipset.store import GraphStore


def search_values(store: GraphStore, term: str, limit: int = 25) -> list[dict]:
    """Search ``Value.raw`` through the ``value_raw`` full-text index.

    Returns rows with document, field and raw. Use single terms: quoted phrase queries are a
    syntax error in Relate 1.5.0 (SPEC section 3).
    """
    raise NotImplementedError("SPEC 7.8 / 10.2: full-text search is not implemented yet")
