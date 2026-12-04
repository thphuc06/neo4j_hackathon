"""``ParsedDocument`` to nodes and relationships (SPEC 7.2, 7.3, 7.4; FR-2, FR-3)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from shipset.models import ParsedDocument
from shipset.store import GraphStore


def document_statements(document: ParsedDocument) -> list[tuple[str, dict]]:
    """Return the Cypher statements that create one document and its values and lines (SPEC 7.3)."""
    raise NotImplementedError("SPEC 7.3: ingest statements are not implemented yet")


def ingest_shipment(store: GraphStore, documents: Sequence[ParsedDocument]) -> None:
    """Write one shipment, including ``DERIVED_FROM`` links from the lineage map (SPEC 7.4)."""
    raise NotImplementedError("SPEC 7.3 / 7.4: ingest is not implemented yet")


def ingest_fixtures(store: GraphStore, fixtures_dir: Path) -> int:
    """Parse and ingest every shipment under ``fixtures/shipments``; return how many (FR-2)."""
    raise NotImplementedError("SPEC 8 FR-2: fixture ingest is not implemented yet")
