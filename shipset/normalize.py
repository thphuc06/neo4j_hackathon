"""Raw string + field to normalised string (SPEC 6.6)."""

from __future__ import annotations


def field_kind(field: str) -> str:
    """Return the normalisation kind of a canonical field.

    One of ``identifier``, ``decimal``, ``integer``, ``date``, ``name`` or ``port`` (SPEC 6.6).
    """
    raise NotImplementedError("SPEC 6.6: normalisation kinds are not implemented yet")


def normalize(field: str, raw: str) -> str:
    """Return the ``norm`` of ``raw`` for a canonical ``field`` (SPEC 6.6).

    Two values conflict when their norms differ, so this must be deterministic and idempotent.
    """
    raise NotImplementedError("SPEC 6.6: normalisation is not implemented yet")
