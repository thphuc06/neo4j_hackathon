"""Apply a source change and its corrections as transactions (SPEC 7.7; FR-5, FR-6)."""

from __future__ import annotations

from typing import Any

from shipset.models import Finding
from shipset.store import GraphStore


def receive_change(
    store: GraphStore, shipment_ref: str, doc_type: str, text: str
) -> dict[str, Any]:
    """Steps 1 to 4 of SPEC 7.7: parse the replacement source document, run transaction A.

    Returns a change summary (change key, superseded values) and the new C1 findings.
    """
    raise NotImplementedError("SPEC 7.7 steps 1-4: receive_change is not implemented yet")


def apply_corrections(store: GraphStore, shipment_ref: str) -> list[Finding]:
    """Step 5 of SPEC 7.7: transaction B, corrections for stale values; return resolved findings."""
    raise NotImplementedError("SPEC 7.7 step 5: apply_corrections is not implemented yet")
