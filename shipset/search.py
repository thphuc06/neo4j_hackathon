"""Full-text lookup for the comparison panel (SPEC 7.2, 10.2; FR-10).

The ``value_raw`` index lowercases ``Value.raw`` and splits it into words of letters and digits,
so ``16,300.00 KGS`` is found by ``16``, ``300``, ``00`` or ``kgs``, never by ``16300``. Words
of a query are alternatives, and a quoted phrase is a syntax error (SPEC section 3): pass one
word.
"""

from __future__ import annotations

from typing import Protocol

#: Default number of hits; ``SEARCH`` requires a ``LIMIT`` (CLAUDE.md).
DEFAULT_LIMIT = 50

SEARCH_VALUES = (
    "MATCH (v:Value) "
    "SEARCH v IN (FULLTEXT INDEX value_raw FOR $q LIMIT $limit) SCORE AS score "
    "MATCH (d:Document)-[:STATES]->(v) "
    "RETURN d.type AS document_type, v.field AS field, v.raw AS raw, v.key AS key, "
    "v.current AS current "
    "ORDER BY score DESC, key"
)


class Reader(Protocol):
    """Anything that runs a read query: a ``GraphStore`` or an open transaction."""

    def read(self, cypher: str, params: dict | None = None) -> list[dict]: ...


def search_values(reader: Reader, term: str, limit: int = DEFAULT_LIMIT) -> list[dict]:
    """Full-text hits on ``Value.raw`` for one term: document_type, field, raw, key, current."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    term = term.strip()
    if not term:
        return []
    return reader.read(SEARCH_VALUES, {"q": term, "limit": int(limit)})


def search_documents(
    reader: Reader, term: str, *, shipment: str | None = None, field: str | None = None
) -> list[dict]:
    """Project current full-text hits, optionally scoped to a shipment and field."""
    documents = []
    # Filter after the index limit so the comparison uses the same candidates as evaluation.
    for hit in search_values(reader, term):
        document = hit["key"].rsplit("/", 1)[0]
        if (
            hit["current"]
            and (shipment is None or document.startswith(f"{shipment}/"))
            and (field is None or hit["field"] == field)
        ):
            documents.append({"document": document, "field": hit["field"], "raw": hit["raw"]})
    return documents
