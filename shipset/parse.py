"""Text fixture to ``ParsedDocument`` (SPEC 6.3, 7.2)."""

from __future__ import annotations

from pathlib import Path

from shipset.models import ParsedDocument


def parse_document(text: str, shipment_ref: str, doc_type: str) -> ParsedDocument:
    """Parse one fixture's text into a ``ParsedDocument`` (SPEC 6.3, 7.5).

    Reads the header ``Label: value`` block and the ``|``-separated line table, mapping each
    document type's labels to the canonical fields of SPEC 6.5. Raw strings are kept as written.
    """
    raise NotImplementedError("SPEC 6.3 / 7.5: document parser is not implemented yet")


def parse_file(path: Path) -> ParsedDocument:
    """Parse ``fixtures/shipments/<ref>/<type>.txt``; ref and type come from the path."""
    raise NotImplementedError("SPEC 6.3 / 7.5: document parser is not implemented yet")


def parse_shipment(directory: Path) -> list[ParsedDocument]:
    """Parse every document of one shipment folder, in the order of SPEC 6.2."""
    raise NotImplementedError("SPEC 6.3 / 7.5: document parser is not implemented yet")
