"""Document layouts: the label and value format of every field in every document type.

Shared contract between the generator (renders text with it) and the parser (reads text with
it). SPEC 6.2, 6.3, 6.5. Owned by WP 1A after the first version.

Text layout of one fixture document, top to bottom::

    <title>                                   first line; identifies the document type
    <blank line>
    <Label>: <value>                          one line per entry of ``Layout.header``
    <blank line>                              only when the layout has a table
    <h1> | <h2> | ...                         table header row, ``LineTable.headers``
    <c1> | <c2> | ...                         one row per line item
    <blank line>                              only when the layout has a footer
    <Label>: <value>                          one line per entry of ``Layout.footer``

* A labelled line is split at the first ``": "``. Labels never contain ``": "``.
* A ``FieldLabel`` with several fields is one combined line: its values joined by
  ``separator`` (for example ``CNTR/SEAL: ABCU1234567 / SL0098123``).
* A ``FieldLabel`` with no fields is informational (document numbers and the like). The parser
  skips it without a warning. Any label not in the layout is a parse warning.
* Table cells are separated by ``" | "``; the header row matches ``LineTable.headers`` exactly.

Value formats
-------------
Every format renders a *normalised* value (``shipset.normalize.normalize``) back into raw text.
Invariant, enforced by tests: ``normalize(field, render_value(fmt, norm)) == norm`` for every
field and format used together in ``LAYOUTS``. Formats must therefore be lossless for the values
the generator produces. Examples show the norm on the left.

=====================  =====================================  ==================================
Format id              Example                                Used for
=====================  =====================================  ==================================
``ident``              ``SL0098123`` -> ``SL0098123``         seal, booking, voyage, codes
``container_compact``  ``ABCU1234567`` -> ``ABCU1234567``     container number
``container_spaced``   ``ABCU1234567`` -> ``ABCU 123456-7``   container number
``container_dashed``   ``ABCU1234567`` -> ``ABCU-123456-7``   container number
``int_plain``          ``1200`` -> ``1200``                   cartons
``int_ctns``           ``1200`` -> ``1,200 CTNS``             cartons
``int_cartons``        ``1200`` -> ``1200 CARTONS``           cartons
``kg_plain``           ``24500.00`` -> ``24500.00``           weights in tables
``kg_comma``           ``24500.00`` -> ``24,500.00``          weights in tables
``kg_kgs``             ``24500.00`` -> ``24,500.00 KGS``      weights
``kg_kg``              ``24500.50`` -> ``24500.5 kg``         weights, minimal decimals
``kg_3``               ``24500.00`` -> ``24,500.000 KG``      weights
``amount``             ``125400.00`` -> ``125,400.00``        money
``date_iso``           ``2026-12-05`` -> ``2026-12-05``       dates
``date_dmy``           ``2026-12-05`` -> ``05 DEC 2026``      dates
``date_mdy``           ``2026-12-05`` -> ``Dec 05, 2026``     dates
``name_upper_short``   (see below) -> ``SAIGON BLUE SEAFOOD CO., LTD.``   parties
``name_upper_long``    -> ``SAIGON BLUE SEAFOOD COMPANY LIMITED``          parties
``name_title_long``    -> ``Saigon Blue Seafood Company Limited``          parties
``vessel_upper``       ``SEA LOTUS`` -> ``SEA LOTUS``         vessel
``vessel_mv``          ``SEA LOTUS`` -> ``M/V SEA LOTUS``     vessel
``vessel_title``       ``SEA LOTUS`` -> ``Sea Lotus``         vessel
``text_upper``         -> ``FROZEN PANGASIUS FILLETS``        goods description
``text_title``         -> ``Frozen Pangasius Fillets``        goods description
``port_locode``        ``VNSGN`` -> ``VNSGN``                 ports
``port_name_country``  ``VNSGN`` -> ``HO CHI MINH CITY, VIETNAM``   ports
``port_name_title``    ``VNSGN`` -> ``Ho Chi Minh City``      ports
``port_name_locode``   ``VNSGN`` -> ``Ho Chi Minh City (VNSGN)``    ports
=====================  =====================================  ==================================

Party norms use the long suffix words (``COMPANY LIMITED``); ``name_upper_short`` rewrites them
with ``SHORT_SUFFIXES``. The port name formats read ``PORTS``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from shipset import models as m

# --- Format ids ------------------------------------------------------------------------------

FORMATS: tuple[str, ...] = (
    "ident",
    "container_compact",
    "container_spaced",
    "container_dashed",
    "int_plain",
    "int_ctns",
    "int_cartons",
    "kg_plain",
    "kg_comma",
    "kg_kgs",
    "kg_kg",
    "kg_3",
    "amount",
    "date_iso",
    "date_dmy",
    "date_mdy",
    "name_upper_short",
    "name_upper_long",
    "name_title_long",
    "vessel_upper",
    "vessel_mv",
    "vessel_title",
    "text_upper",
    "text_title",
    "port_locode",
    "port_name_country",
    "port_name_title",
    "port_name_locode",
)

# --- Shared vocabulary -----------------------------------------------------------------------

#: UN/LOCODE -> (port name, country), upper case. Real public reference facts (SPEC 6.1).
PORTS: dict[str, tuple[str, str]] = {
    "VNSGN": ("HO CHI MINH CITY", "VIETNAM"),
    "VNHPH": ("HAIPHONG", "VIETNAM"),
    "VNDAD": ("DA NANG", "VIETNAM"),
    "NLRTM": ("ROTTERDAM", "NETHERLANDS"),
    "DEHAM": ("HAMBURG", "GERMANY"),
    "USLAX": ("LOS ANGELES", "UNITED STATES"),
    "JPTYO": ("TOKYO", "JAPAN"),
    "KRPUS": ("BUSAN", "SOUTH KOREA"),
    "SGSIN": ("SINGAPORE", "SINGAPORE"),
    "AUSYD": ("SYDNEY", "AUSTRALIA"),
}

#: Extra port spellings that must normalise to a LOCODE, beyond the names in ``PORTS``.
PORT_ALIASES: dict[str, str] = {
    "SAIGON": "VNSGN",
    "HCMC": "VNSGN",
    "HAI PHONG": "VNHPH",
    "DANANG": "VNDAD",
    "PUSAN": "KRPUS",
}

#: Company-name tokens (after punctuation is removed) -> the long word used in the norm.
LONG_SUFFIXES: dict[str, str] = {
    "CO": "COMPANY",
    "LTD": "LIMITED",
    "JSC": "JOINT STOCK COMPANY",
    "CORP": "CORPORATION",
    "INC": "INCORPORATED",
    "PTE": "PRIVATE",
}

#: Long suffix phrase in a norm -> short form written by ``name_upper_short``.
SHORT_SUFFIXES: dict[str, str] = {
    "COMPANY LIMITED": "CO., LTD.",
    "JOINT STOCK COMPANY": "JSC",
    "CORPORATION": "CORP.",
    "INCORPORATED": "INC.",
    "PRIVATE LIMITED": "PTE. LTD.",
    "LIMITED": "LTD.",
}

#: Vessel-name prefixes dropped by normalisation (after punctuation is removed).
VESSEL_PREFIXES: tuple[str, ...] = ("MV", "M V")

# --- Layout structures -----------------------------------------------------------------------


@dataclass(frozen=True)
class FieldLabel:
    """One labelled line: the label text, the canonical fields it carries and their formats."""

    label: str
    fields: tuple[str, ...] = ()  # empty: informational line, no canonical field
    formats: tuple[str, ...] = ()  # one format id per field
    separator: str = " / "  # joins the values of a combined line


@dataclass(frozen=True)
class LineTable:
    """The line-item table: column headers, ``ParsedLine`` attribute per column, formats."""

    headers: tuple[str, ...]
    columns: tuple[str, ...]  # ParsedLine attribute names, same order as headers
    formats: tuple[str, ...]  # one format id per column; "" for ``no``


@dataclass(frozen=True)
class Layout:
    """How one document type is written."""

    doc_type: str
    title: str
    header: tuple[FieldLabel, ...]
    table: LineTable | None = None
    footer: tuple[FieldLabel, ...] = ()


def _f(label: str, field: str, fmt: str) -> FieldLabel:
    return FieldLabel(label, (field,), (fmt,))


def _info(label: str) -> FieldLabel:
    return FieldLabel(label)


_LINE_COLUMNS = ("no", "description", "cartons", "net_kg", "gross_kg")

# --- The table -------------------------------------------------------------------------------

LAYOUTS: dict[str, Layout] = {
    m.DOC_BOOKING_CONFIRMATION: Layout(
        doc_type=m.DOC_BOOKING_CONFIRMATION,
        title="BOOKING CONFIRMATION",
        header=(
            _info("Carrier"),
            _f("Booking No.", "booking_no", "ident"),
            _f("Vessel", "vessel", "vessel_upper"),
            _f("Voyage", "voyage", "ident"),
            _f("Port of Loading", "port_of_loading", "port_name_country"),
            _f("Port of Discharge", "port_of_discharge", "port_name_country"),
            _f("ETD", "etd", "date_dmy"),
            _f("Shipper", "shipper", "name_upper_short"),
            _f("Consignee", "consignee", "name_upper_short"),
            _f("Notify Party", "notify_party", "name_upper_short"),
        ),
    ),
    m.DOC_CONTAINER_SEAL_NOTICE: Layout(
        doc_type=m.DOC_CONTAINER_SEAL_NOTICE,
        title="CONTAINER AND SEAL NOTICE",
        header=(
            _info("Container Type"),
            _f("Container Number", "container_no", "container_spaced"),
            _f("Seal Number", "seal_no", "ident"),
        ),
    ),
    m.DOC_LOADING_TALLY: Layout(
        doc_type=m.DOC_LOADING_TALLY,
        title="LOADING TALLY SHEET",
        header=(_info("Tally Clerk"),),
        table=LineTable(
            headers=("Item", "Product", "Cartons", "Net kg", "Gross kg"),
            columns=_LINE_COLUMNS,
            formats=("", "text_title", "int_plain", "kg_plain", "kg_plain"),
        ),
        footer=(
            _f("Total Cartons", "total_cartons", "int_plain"),
            _f("Total Net (kg)", "net_weight_kg", "kg_plain"),
            _f("Total Gross (kg)", "gross_weight_kg", "kg_plain"),
        ),
    ),
    m.DOC_SALES_CONTRACT: Layout(
        doc_type=m.DOC_SALES_CONTRACT,
        title="SALES CONTRACT",
        header=(
            _info("Contract No."),
            _f("Seller", "shipper", "name_title_long"),
            _f("Buyer", "consignee", "name_title_long"),
            _f("Commodity", "goods_description", "text_title"),
            _f("Incoterms 2020", "incoterm", "ident"),
            _f("Currency", "currency", "ident"),
            _f("Contract Value", "invoice_amount", "amount"),
        ),
    ),
    m.DOC_COMMERCIAL_INVOICE: Layout(
        doc_type=m.DOC_COMMERCIAL_INVOICE,
        title="COMMERCIAL INVOICE",
        header=(
            _info("Invoice No."),
            _f("Seller", "shipper", "name_upper_short"),
            _f("Buyer", "consignee", "name_upper_short"),
            FieldLabel("Vessel/Voyage", ("vessel", "voyage"), ("vessel_mv", "ident")),
            _f("From", "port_of_loading", "port_name_title"),
            _f("To", "port_of_discharge", "port_name_title"),
            _f("Sailing On Or About", "etd", "date_mdy"),
            FieldLabel(
                "Container/Seal", ("container_no", "seal_no"), ("container_compact", "ident")
            ),
            _f("Description of Goods", "goods_description", "text_upper"),
            _f("Quantity", "total_cartons", "int_cartons"),
            _f("Net Weight", "net_weight_kg", "kg_kg"),
            _f("Gross Weight", "gross_weight_kg", "kg_kg"),
            _f("Incoterm", "incoterm", "ident"),
            FieldLabel("Total Amount", ("currency", "invoice_amount"), ("ident", "amount"), " "),
        ),
    ),
    m.DOC_PACKING_LIST: Layout(
        doc_type=m.DOC_PACKING_LIST,
        title="PACKING LIST",
        header=(
            _info("Packing List No."),
            _f("Container No.", "container_no", "container_spaced"),
            _f("Seal No.", "seal_no", "ident"),
        ),
        table=LineTable(
            headers=("No.", "Description", "Cartons", "Net Weight (KG)", "Gross Weight (KG)"),
            columns=_LINE_COLUMNS,
            formats=("", "text_upper", "int_plain", "kg_comma", "kg_comma"),
        ),
        footer=(
            _f("Total Cartons", "total_cartons", "int_ctns"),
            _f("Total Net Weight", "net_weight_kg", "kg_kgs"),
            _f("Total Gross Weight", "gross_weight_kg", "kg_kgs"),
        ),
    ),
    m.DOC_SHIPPING_INSTRUCTION: Layout(
        doc_type=m.DOC_SHIPPING_INSTRUCTION,
        title="SHIPPING INSTRUCTION",
        header=(
            _f("Booking Ref", "booking_no", "ident"),
            _f("Shipper", "shipper", "name_upper_long"),
            _f("Consignee", "consignee", "name_upper_long"),
            _f("Notify", "notify_party", "name_upper_long"),
            _f("Vessel", "vessel", "vessel_upper"),
            _f("Voyage No.", "voyage", "ident"),
            _f("POL", "port_of_loading", "port_locode"),
            _f("POD", "port_of_discharge", "port_locode"),
            FieldLabel("CNTR/SEAL", ("container_no", "seal_no"), ("container_compact", "ident")),
            _f("Description", "goods_description", "text_upper"),
            _f("No. of Packages", "total_cartons", "int_cartons"),
            _f("Net Weight", "net_weight_kg", "kg_3"),
            _f("Gross Weight", "gross_weight_kg", "kg_3"),
        ),
    ),
    m.DOC_DRAFT_BL: Layout(
        doc_type=m.DOC_DRAFT_BL,
        title="DRAFT BILL OF LADING",
        header=(
            _info("B/L No."),
            _f("Booking Number", "booking_no", "ident"),
            _f("Shipper", "shipper", "name_upper_short"),
            _f("Consignee", "consignee", "name_upper_short"),
            _f("Notify Party", "notify_party", "name_upper_short"),
            _f("Ocean Vessel", "vessel", "vessel_upper"),
            _f("Voy. No.", "voyage", "ident"),
            _f("Port of Loading", "port_of_loading", "port_name_locode"),
            _f("Port of Discharge", "port_of_discharge", "port_name_locode"),
            FieldLabel(
                "Container No./Seal No.", ("container_no", "seal_no"), ("container_spaced", "ident")
            ),
            _f("Description of Packages and Goods", "goods_description", "text_upper"),
            _f("Number of Packages", "total_cartons", "int_ctns"),
            _f("Gross Weight", "gross_weight_kg", "kg_kgs"),
        ),
    ),
    m.DOC_HEALTH_CERTIFICATE: Layout(
        doc_type=m.DOC_HEALTH_CERTIFICATE,
        title="HEALTH CERTIFICATE",
        header=(
            _info("Certificate No."),
            _f("Consignee", "consignee", "name_title_long"),
            _f("Product", "goods_description", "text_title"),
            _f("Net Weight", "net_weight_kg", "kg_kg"),
            _f("Container No.", "container_no", "container_dashed"),
            _f("Seal No.", "seal_no", "ident"),
            _f("Means of Transport", "vessel", "vessel_mv"),
        ),
    ),
}

#: Document title line -> document type.
TYPE_BY_TITLE: dict[str, str] = {layout.title: t for t, layout in LAYOUTS.items()}


def labelled_lines(doc_type: str) -> tuple[FieldLabel, ...]:
    """All labelled lines of a document type: header then footer."""
    layout = LAYOUTS[doc_type]
    return layout.header + layout.footer


def fields_of(doc_type: str) -> tuple[str, ...]:
    """Canonical fields a document type states, in layout order."""
    return tuple(f for entry in labelled_lines(doc_type) for f in entry.fields)


def format_of(doc_type: str, field: str) -> str:
    """The format id a document type uses for ``field``; ``KeyError`` if it does not state it."""
    for entry in labelled_lines(doc_type):
        if field in entry.fields:
            return entry.formats[entry.fields.index(field)]
    raise KeyError((doc_type, field))


# --- Rendering a norm in a format (added by WP 1A) -------------------------------------------

_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _title(text: str) -> str:
    return " ".join(word.capitalize() for word in text.split(" "))


def _short_name(norm: str) -> str:
    for long_form, short_form in SHORT_SUFFIXES.items():
        if norm == long_form or norm.endswith(" " + long_form):
            return norm[: len(norm) - len(long_form)] + short_form
    return norm


def _kg_minimal(norm: str) -> str:
    whole, _, cents = norm.partition(".")
    cents = cents.rstrip("0")
    return whole + ("." + cents if cents else "")


def _date_parts(norm: str) -> tuple[str, str, str]:
    year, month, day = norm.split("-")
    return year, _MONTHS[int(month) - 1], day


def _port_name(norm: str) -> str:
    return PORTS[norm][0]


_RENDERERS = {
    "ident": lambda n: n,
    "container_compact": lambda n: n,
    "container_spaced": lambda n: f"{n[:4]} {n[4:10]}-{n[10:]}",
    "container_dashed": lambda n: f"{n[:4]}-{n[4:10]}-{n[10:]}",
    "int_plain": lambda n: n,
    "int_ctns": lambda n: f"{int(n):,} CTNS",
    "int_cartons": lambda n: f"{n} CARTONS",
    "kg_plain": lambda n: n,
    "kg_comma": lambda n: f"{Decimal(n):,.2f}",
    "kg_kgs": lambda n: f"{Decimal(n):,.2f} KGS",
    "kg_kg": lambda n: f"{_kg_minimal(n)} kg",
    "kg_3": lambda n: f"{Decimal(n):,.3f} KG",
    "amount": lambda n: f"{Decimal(n):,.2f}",
    "date_iso": lambda n: n,
    "date_dmy": lambda n: "{2} {1} {0}".format(*_date_parts(n)),
    "date_mdy": lambda n: "{1} {2}, {0}".format(*_date_parts(n)).capitalize(),
    "name_upper_short": _short_name,
    "name_upper_long": lambda n: n,
    "name_title_long": _title,
    "vessel_upper": lambda n: n,
    "vessel_mv": lambda n: f"M/V {n}",
    "vessel_title": _title,
    "text_upper": lambda n: n,
    "text_title": _title,
    "port_locode": lambda n: n,
    "port_name_country": lambda n: f"{PORTS[n][0]}, {PORTS[n][1]}",
    "port_name_title": lambda n: _title(_port_name(n)),
    "port_name_locode": lambda n: f"{_title(_port_name(n))} ({n})",
}


def render_value(fmt: str, norm: str) -> str:
    """Render a normalised value as raw text in format ``fmt``; ``KeyError`` if unknown."""
    return _RENDERERS[fmt](norm)
