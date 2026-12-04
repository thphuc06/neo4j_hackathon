"""Data contracts and shared constants (SPEC sections 6.2, 6.5, 7.5, 7.6).

Do not change the dataclasses without updating SPEC section 7.5.
"""

from __future__ import annotations

from dataclasses import dataclass

# --- Document types and roles (SPEC 6.2) -----------------------------------------------------

ROLE_SOURCE = "source"
ROLE_ISSUED = "issued"
DOCUMENT_ROLES: tuple[str, ...] = (ROLE_SOURCE, ROLE_ISSUED)

DOC_BOOKING_CONFIRMATION = "booking_confirmation"
DOC_CONTAINER_SEAL_NOTICE = "container_seal_notice"
DOC_LOADING_TALLY = "loading_tally"
DOC_SALES_CONTRACT = "sales_contract"
DOC_COMMERCIAL_INVOICE = "commercial_invoice"
DOC_PACKING_LIST = "packing_list"
DOC_SHIPPING_INSTRUCTION = "shipping_instruction"
DOC_DRAFT_BL = "draft_bl"
DOC_HEALTH_CERTIFICATE = "health_certificate"

#: Document type -> role, in the order of the SPEC 6.2 table.
DOCUMENT_ROLE_BY_TYPE: dict[str, str] = {
    DOC_BOOKING_CONFIRMATION: ROLE_SOURCE,
    DOC_CONTAINER_SEAL_NOTICE: ROLE_SOURCE,
    DOC_LOADING_TALLY: ROLE_SOURCE,
    DOC_SALES_CONTRACT: ROLE_SOURCE,
    DOC_COMMERCIAL_INVOICE: ROLE_ISSUED,
    DOC_PACKING_LIST: ROLE_ISSUED,
    DOC_SHIPPING_INSTRUCTION: ROLE_ISSUED,
    DOC_DRAFT_BL: ROLE_ISSUED,
    DOC_HEALTH_CERTIFICATE: ROLE_ISSUED,
}
DOCUMENT_TYPES: tuple[str, ...] = tuple(DOCUMENT_ROLE_BY_TYPE)

# --- Canonical fields (SPEC 6.5) -------------------------------------------------------------

CANONICAL_FIELDS: tuple[str, ...] = (
    "booking_no",
    "vessel",
    "voyage",
    "port_of_loading",
    "port_of_discharge",
    "etd",
    "shipper",
    "consignee",
    "notify_party",
    "container_no",
    "seal_no",
    "total_cartons",
    "net_weight_kg",
    "gross_weight_kg",
    "goods_description",
    "incoterm",
    "invoice_amount",
    "currency",
)

# --- Checks (SPEC 7.6) -----------------------------------------------------------------------

CHECK_C1 = "C1"  # stale value
CHECK_C2 = "C2"  # conflict between documents
CHECK_C3 = "C3"  # totals do not add up
CHECK_C4 = "C4"  # invalid container number
CHECK_IDS: tuple[str, ...] = (CHECK_C1, CHECK_C2, CHECK_C3, CHECK_C4)

CHECK_NAMES: dict[str, str] = {
    CHECK_C1: "Stale value",
    CHECK_C2: "Conflict",
    CHECK_C3: "Totals",
    CHECK_C4: "Invalid container number",
}

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITIES: tuple[str, ...] = (SEVERITY_ERROR, SEVERITY_WARNING)
CHECK_SEVERITY: dict[str, str] = {
    CHECK_C1: SEVERITY_ERROR,
    CHECK_C2: SEVERITY_ERROR,
    CHECK_C3: SEVERITY_ERROR,
    CHECK_C4: SEVERITY_WARNING,
}

#: ``Finding.status`` values on the graph node (SPEC 7.3).
FINDING_OPEN = "open"
FINDING_RESOLVED = "resolved"

# --- Data contracts (SPEC 7.5) ---------------------------------------------------------------


@dataclass(frozen=True)
class ParsedLine:
    """One line item of a parsed document."""

    no: int
    description: str
    cartons: int
    net_kg: str  # raw string as written
    gross_kg: str


@dataclass(frozen=True)
class ParsedDocument:
    """A fixture text file after parsing, before normalisation."""

    shipment_ref: str  # "SHP-001"
    type: str  # one of DOCUMENT_TYPES
    role: str  # "source" | "issued"
    title: str
    fields: dict[str, str]  # canonical field name -> raw value
    lines: tuple[ParsedLine, ...]


@dataclass(frozen=True)
class Finding:
    """Result of one check, with the path to highlight."""

    key: str
    shipment_ref: str
    check: str  # "C1" | "C2" | "C3" | "C4"
    severity: str  # "error" | "warning"
    field: str
    document_type: str
    says: str  # raw value found
    expected: str | None  # raw value it should be, when known
    message: str  # one sentence, built from a template
    about_key: str  # Value.key
    evidence_keys: tuple[str, ...]
    path_node_keys: tuple[str, ...]  # nodes to highlight, in order
    path_edge_ids: tuple[str, ...]  # relationship element ids to highlight
