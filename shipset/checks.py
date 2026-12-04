"""The four checks C1 to C4 (SPEC 7.6; FR-4, FR-15)."""

from __future__ import annotations

from collections.abc import Sequence

from shipset.models import Finding
from shipset.store import GraphStore


def check_stale(store: GraphStore, shipment_ref: str | None = None) -> list[Finding]:
    """C1: a current value whose norm equals a superseded upstream value (SPEC 7.6)."""
    raise NotImplementedError("SPEC 7.6 C1: stale-value check is not implemented yet")


def check_conflicts(store: GraphStore, shipment_ref: str | None = None) -> list[Finding]:
    """C2: same field, two documents, different norm, no supersession explains it (SPEC 7.6)."""
    raise NotImplementedError("SPEC 7.6 C2: conflict check is not implemented yet")


def check_totals(store: GraphStore, shipment_ref: str | None = None) -> list[Finding]:
    """C3: line sums differ from the stated total or from the upstream lines (SPEC 7.6)."""
    raise NotImplementedError("SPEC 7.6 C3: totals check is not implemented yet")


def check_container_numbers(store: GraphStore, shipment_ref: str | None = None) -> list[Finding]:
    """C4: ``container_no`` fails the ISO 6346 check digit (SPEC 7.6)."""
    raise NotImplementedError("SPEC 7.6 C4: container number check is not implemented yet")


def run_checks(store: GraphStore, shipment_ref: str | None = None) -> list[Finding]:
    """Run C1 to C4, drop a C2 finding when C1 explains the same value, return all (SPEC 7.6)."""
    raise NotImplementedError("SPEC 7.6: run_checks is not implemented yet")


def persist_findings(store: GraphStore, findings: Sequence[Finding]) -> None:
    """Store findings as ``Finding`` nodes with ABOUT and EVIDENCE links (SPEC 7.3; FR-15)."""
    raise NotImplementedError("SPEC 8 FR-15: finding persistence is not implemented yet")
