"""Seeded fixture and ground-truth generator (SPEC 6.1, 6.3, 6.4; FR-1)."""

from __future__ import annotations

from pathlib import Path

from shipset.models import ParsedDocument

SEED = 42


def generate_fixtures(out_dir: Path, seed: int = SEED) -> list[Path]:
    """Write SHP-001..SHP-006, the three change files and the ground truth; return the paths.

    SPEC 6.4: six shipments of nine documents, planted errors in SHP-003 and SHP-005,
    ``fixtures/changes/*.txt`` and ``fixtures/expected/*.json``. Deterministic for a given seed.
    """
    raise NotImplementedError("SPEC 6.4 / FR-1: fixture generator is not implemented yet")


def generate_scale_set(out_dir: Path, shipments: int = 200, seed: int = SEED) -> list[Path]:
    """Write the on-demand scale set used by the performance test (SPEC 6.4, NFR-4)."""
    raise NotImplementedError("SPEC 6.4 / NFR-4: scale set is not implemented yet")


def render_document(document: ParsedDocument) -> str:
    """Render a document as fixture text using its type's own labels (SPEC 6.3)."""
    raise NotImplementedError("SPEC 6.3: fixture rendering is not implemented yet")
