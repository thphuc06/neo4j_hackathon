"""Constraints and indexes as Cypher strings (SPEC 7.3).

Every statement uses ``IF NOT EXISTS`` so applying the schema twice is harmless.
"""

from __future__ import annotations

#: Node labels of the graph model (SPEC 7.3). Each gets a unique ``key``.
NODE_LABELS: tuple[str, ...] = (
    "Shipment",
    "Document",
    "Value",
    "Line",
    "Product",
    "Party",
    "Container",
    "Finding",
    "Change",
)

#: Relationship types of the graph model (SPEC 7.3).
RELATIONSHIP_TYPES: tuple[str, ...] = (
    "HAS_DOC",
    "STATES",
    "DERIVED_FROM",
    "SUPERSEDES",
    "HAS_LINE",
    "OF",
    "PACKED_IN",
    "NAMES",
    "ABOUT",
    "EVIDENCE",
    "INTRODUCED",
)


def constraint_name(label: str) -> str:
    """Name of the unique-key constraint for ``label`` (for example ``shipment_key``)."""
    return f"{label.lower()}_key"


UNIQUE_KEY_CONSTRAINTS: tuple[str, ...] = tuple(
    f"CREATE CONSTRAINT {constraint_name(label)} IF NOT EXISTS "
    f"FOR (n:{label}) REQUIRE n.key IS UNIQUE"
    for label in NODE_LABELS
)

VALUE_FIELD_INDEX = "CREATE RANGE INDEX value_field IF NOT EXISTS FOR (v:Value) ON (v.field)"

VALUE_RAW_FULLTEXT_INDEX = (
    "CREATE FULLTEXT INDEX value_raw IF NOT EXISTS FOR (v:Value) ON EACH [v.raw]"
)

#: All schema statements, in the order they are applied.
SCHEMA_STATEMENTS: tuple[str, ...] = (
    *UNIQUE_KEY_CONSTRAINTS,
    VALUE_FIELD_INDEX,
    VALUE_RAW_FULLTEXT_INDEX,
)
