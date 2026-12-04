"""Seeded fixture and ground-truth generator (SPEC 6.1, 6.3, 6.4; FR-1).

The generator first chooses canonical facts per shipment as *norms* (SPEC 6.6). Every document
then states each of its fields as ``labels.render_value(labels.format_of(type, field), norm)``,
so all documents of a clean shipment agree on the norm while their raw text differs.

All organisation and vessel names below are invented for this project; no person is named. Ports
are real public reference facts (``labels.PORTS``).
"""

from __future__ import annotations

import dataclasses
import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from shipset import labels, lineage
from shipset import models as m
from shipset import normalize as nz
from shipset.models import ParsedDocument, ParsedLine

SEED = 42
SHIPMENT_COUNT = 6

# --- Invented vocabulary ---------------------------------------------------------------------

#: Exporters (shippers). Norms: upper case, long suffix words.
SHIPPERS: tuple[str, ...] = (
    "BLUE HERON DELTA SEAFOOD COMPANY LIMITED",
    "LOTUS LANTERN AQUA FOODS JOINT STOCK COMPANY",
    "SEVEN TIDES FROZEN SEAFOOD CORPORATION",
)

#: Buyers (consignees).
BUYERS: tuple[str, ...] = (
    "NORTHWIND HARBOUR FOODS LIMITED",
    "KESTREL BAY IMPORTS INCORPORATED",
    "SILVERFIN TRADING PRIVATE LIMITED",
    "OAKMOOR COLD CHAIN COMPANY LIMITED",
    "PEBBLEWICK FINE FOODS CORPORATION",
)

#: Notify parties (customs brokers and agents at destination).
NOTIFY_PARTIES: tuple[str, ...] = (
    "QUAYSIDE CUSTOMS BROKERAGE LIMITED",
    "LIGHTHOUSE FREIGHT AGENCY INCORPORATED",
    "MARIGOLD CLEARING SERVICES COMPANY LIMITED",
    "HARBOURLIGHT LOGISTICS PRIVATE LIMITED",
)


@dataclass(frozen=True)
class Carrier:
    """An invented ocean carrier: its name, booking-number prefix and container owner code."""

    name: str
    booking_prefix: str
    owner_code: str  # ISO 6346 owner code plus category letter "U"


CARRIERS: tuple[Carrier, ...] = (
    Carrier("LOTUS MERIDIAN LINES CORPORATION", "LML", "ZLMU"),
    Carrier("JADE CURRENT SHIPPING COMPANY LIMITED", "JCS", "ZJCU"),
    Carrier("PELICAN ARC CONTAINER LINE LIMITED", "PAC", "ZPAU"),
)

VESSELS: tuple[str, ...] = (
    "LOTUS PEARL",
    "JADE HERON",
    "MEKONG DAWN",
    "AMBER SAMPAN",
    "CORAL LANTERN",
    "INDIGO EGRET",
    "SAFFRON TIDE",
    "BAMBOO COMET",
)


@dataclass(frozen=True)
class Product:
    """A product with a fixed carton size, so line weights are exact multiples."""

    name: str  # norm, upper case, starts with "FROZEN "
    net_per_carton: Decimal
    gross_per_carton: Decimal
    price_per_carton: Decimal  # in the shipment currency


PRODUCTS: tuple[Product, ...] = tuple(
    Product(name, Decimal(net), Decimal(gross), Decimal(price))
    for name, net, gross, price in (
        ("FROZEN PANGASIUS FILLETS", "10.00", "10.80", "31.50"),
        ("FROZEN BLACK TIGER SHRIMP", "12.00", "13.20", "118.80"),
        ("FROZEN WHITELEG SHRIMP", "10.00", "10.90", "82.50"),
        ("FROZEN SQUID TUBES", "10.00", "10.85", "46.20"),
        ("FROZEN BABY OCTOPUS", "12.00", "12.95", "63.60"),
        ("FROZEN BREADED PANGASIUS", "6.00", "6.55", "24.90"),
        ("FROZEN TUNA LOINS", "15.00", "16.10", "142.50"),
        ("FROZEN SNAKEHEAD FILLETS", "10.00", "10.75", "38.40"),
    )
)

LOADING_PORTS: tuple[str, ...] = ("VNSGN", "VNHPH", "VNDAD")
DISCHARGE_PORTS: tuple[str, ...] = tuple(code for code in labels.PORTS if code[:2] != "VN")
INCOTERMS: tuple[str, ...] = ("FOB", "CFR", "CIF")
CURRENCY = "USD"
CONTAINER_TYPE = "40' HIGH CUBE REEFER"
FIRST_ETD = date(2026, 11, 2)

_CENT = Decimal("0.01")

# --- The model -------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Line:
    product: Product
    cartons: int

    @property
    def net(self) -> str:
        return str((self.product.net_per_carton * self.cartons).quantize(_CENT))

    @property
    def gross(self) -> str:
        return str((self.product.gross_per_carton * self.cartons).quantize(_CENT))


@dataclass(frozen=True)
class _Shipment:
    ref: str
    facts: dict[str, str]  # canonical field -> norm
    lines: tuple[_Line, ...]


def shipment_ref(number: int) -> str:
    """The shipment reference for a 1-based shipment number, e.g. ``SHP-001``."""
    return f"SHP-{number:03d}"


def _number(ref: str) -> int:
    return int(ref.rsplit("-", 1)[1])


def carrier_of(ref: str) -> Carrier:
    """The invented carrier that moves shipment ``ref``."""
    return CARRIERS[(_number(ref) - 1) % len(CARRIERS)]


def _rng(seed: int, *parts: str) -> random.Random:
    return random.Random(":".join(("shipset", str(seed)) + parts))


def _container_no(rng: random.Random, owner_code: str) -> str:
    # normalize.iso6346_check_digit folds a remainder of 10 into 0; skipping every 0 keeps
    # remainder-10 serials out without re-implementing the check.
    while True:
        first10 = f"{owner_code}{rng.randrange(10**6):06d}"
        digit = nz.iso6346_check_digit(first10)
        if digit != 0:
            return f"{first10}{digit}"


def _voyage(rng: random.Random) -> str:
    return f"V{rng.randrange(100, 1000)}{rng.choice('EW')}"


def _seal_no(rng: random.Random) -> str:
    return f"RS{rng.randrange(10**7, 10**8)}"


def _totals(lines: tuple[_Line, ...]) -> dict[str, str]:
    return {
        "total_cartons": str(sum(line.cartons for line in lines)),
        "net_weight_kg": str(sum(Decimal(line.net) for line in lines)),
        "gross_weight_kg": str(sum(Decimal(line.gross) for line in lines)),
    }


def _plan(seed: int, ref: str) -> _Shipment:
    rng = _rng(seed, ref)
    carrier = carrier_of(ref)
    products = rng.sample(PRODUCTS, rng.randrange(2, 5))
    lines = tuple(_Line(p, rng.randrange(120, 521, 20)) for p in products)
    amount = sum(line.product.price_per_carton * line.cartons for line in lines)
    facts = {
        "booking_no": f"{carrier.booking_prefix}{rng.randrange(10**7, 10**8)}",
        "vessel": rng.choice(VESSELS),
        "voyage": _voyage(rng),
        "port_of_loading": rng.choice(LOADING_PORTS),
        "port_of_discharge": rng.choice(DISCHARGE_PORTS),
        "etd": (FIRST_ETD + timedelta(days=rng.randrange(50))).isoformat(),
        "shipper": rng.choice(SHIPPERS),
        "consignee": rng.choice(BUYERS),
        "notify_party": rng.choice(NOTIFY_PARTIES),
        "container_no": _container_no(rng, carrier.owner_code),
        "seal_no": _seal_no(rng),
        "goods_description": "FROZEN " + " AND ".join(p.name[len("FROZEN ") :] for p in products),
        "incoterm": rng.choice(INCOTERMS),
        "invoice_amount": str(Decimal(amount).quantize(_CENT)),
        "currency": CURRENCY,
    }
    facts.update(_totals(lines))
    return _Shipment(ref, {f: facts[f] for f in m.CANONICAL_FIELDS}, lines)


def _document(doc_type: str, ship: _Shipment) -> ParsedDocument:
    fields = {
        f: labels.render_value(labels.format_of(doc_type, f), ship.facts[f])
        for f in labels.fields_of(doc_type)
    }
    table = labels.LAYOUTS[doc_type].table
    lines: tuple[ParsedLine, ...] = ()
    if table is not None and doc_type in (m.DOC_LOADING_TALLY, m.DOC_PACKING_LIST):
        fmt = dict(zip(table.columns, table.formats))
        lines = tuple(
            ParsedLine(
                no=i,
                description=labels.render_value(fmt["description"], line.product.name),
                cartons=line.cartons,
                net_kg=labels.render_value(fmt["net_kg"], line.net),
                gross_kg=labels.render_value(fmt["gross_kg"], line.gross),
            )
            for i, line in enumerate(ship.lines, start=1)
        )
    return ParsedDocument(
        shipment_ref=ship.ref,
        type=doc_type,
        role=m.DOCUMENT_ROLE_BY_TYPE[doc_type],
        title=labels.LAYOUTS[doc_type].title,
        fields=fields,
        lines=lines,
    )


def _documents(ship: _Shipment) -> list[ParsedDocument]:
    return [_document(t, ship) for t in m.DOCUMENT_TYPES]


def _refs(count: int) -> list[str]:
    return [shipment_ref(n) for n in range(1, count + 1)]


def shipment_facts(seed: int = SEED, count: int = SHIPMENT_COUNT) -> dict[str, dict[str, str]]:
    """Canonical norms of every field per shipment, before any planted error."""
    return {ref: dict(_plan(seed, ref).facts) for ref in _refs(count)}


def shipment_lines(seed: int = SEED, count: int = SHIPMENT_COUNT) -> dict[str, list[dict]]:
    """Canonical line items per shipment (no, description, cartons, net_kg, gross_kg norms)."""
    return {
        ref: [
            {
                "no": no,
                "description": line.product.name,
                "cartons": line.cartons,
                "net_kg": line.net,
                "gross_kg": line.gross,
            }
            for no, line in enumerate(_plan(seed, ref).lines, start=1)
        ]
        for ref in _refs(count)
    }


def build_shipments(
    seed: int = SEED, count: int = SHIPMENT_COUNT, *, planted: bool = True
) -> dict[str, list[ParsedDocument]]:
    """The generator's model: per shipment ref, its nine documents in SPEC 6.2 order.

    With ``planted`` (the default) the SPEC 6.4 errors are in SHP-003 and SHP-005.
    """
    return _build(seed, count, planted)[0]


# --- Planted errors (SPEC 6.4) ---------------------------------------------------------------

REF_TOTALS_AND_CONFLICT = "SHP-003"
REF_CONTAINER_AND_CONFLICT = "SHP-005"


def _error(
    ref: str,
    check: str,
    doc_type: str,
    field: str,
    says: str,
    expected: str | None,
    line: int | None = None,
):
    return {
        "shipment": ref,
        "check": check,
        "document_type": doc_type,
        "field": field,
        "says": says,
        "expected": expected,
        "line": line,
    }


def _replace_field(
    ref: str, docs: list[ParsedDocument], doc_type: str, field: str, norm: str
) -> dict:
    """Make one document state ``norm`` for ``field``; return the C2 error it plants."""
    i = m.DOCUMENT_TYPES.index(doc_type)
    doc = docs[i]
    says = labels.render_value(labels.format_of(doc_type, field), norm)
    docs[i] = dataclasses.replace(doc, fields={**doc.fields, field: says})
    return _error(ref, m.CHECK_C2, doc_type, field, says, doc.fields[field])


def _replace_line_gross(
    ref: str, docs: list[ParsedDocument], ship: _Shipment, line_no: int, delta: Decimal
) -> dict:
    """Change one packing-list line's gross weight only; return the C3 error it plants.

    SPEC 7.6: the finding is about the stated total, which is left as written, so ``says`` is
    that total, ``expected`` is null and ``line`` is the planted line number.
    """
    doc_type = m.DOC_PACKING_LIST
    i = m.DOCUMENT_TYPES.index(doc_type)
    doc = docs[i]
    table = labels.LAYOUTS[doc_type].table
    line_fmt = table.formats[table.columns.index("gross_kg")]
    wrong = str(Decimal(ship.lines[line_no - 1].gross) + delta)
    lines = tuple(
        dataclasses.replace(line, gross_kg=labels.render_value(line_fmt, wrong))
        if line.no == line_no
        else line
        for line in doc.lines
    )
    docs[i] = dataclasses.replace(doc, lines=lines)
    says = doc.fields["gross_weight_kg"]
    return _error(ref, m.CHECK_C3, doc_type, "gross_weight_kg", says, None, line_no)


def _typing_slip(text: str) -> str:
    """A plausible mistype of ``text``: swap the last adjacent digit pair that differs.

    ``V104E`` -> ``V140E``; ``V155W`` -> ``V515W``. With every digit equal (``V777E``) there
    is no such pair, so the last digit is struck one higher instead (``V778E``).
    """
    for i in range(len(text) - 2, -1, -1):
        a, b = text[i], text[i + 1]
        if a.isdigit() and b.isdigit() and a != b:
            return text[:i] + b + a + text[i + 2 :]
    i = max(i for i, c in enumerate(text) if c.isdigit())
    return text[:i] + str((int(text[i]) + 1) % 10) + text[i + 1 :]


def _invalid_container(ship: _Shipment) -> _Shipment:
    number = ship.facts["container_no"]
    bad = number[:-1] + str((int(number[-1]) + 1) % 10)
    if nz.iso6346_valid(bad):
        raise AssertionError(f"planted container number {bad} is valid")
    return dataclasses.replace(ship, facts={**ship.facts, "container_no": bad})


def _build(
    seed: int, count: int, planted: bool
) -> tuple[dict[str, list[ParsedDocument]], list[dict]]:
    model: dict[str, list[ParsedDocument]] = {}
    errors: list[dict] = []
    for ref in _refs(count):
        ship = _plan(seed, ref)
        if planted and ref == REF_CONTAINER_AND_CONFLICT:
            ship = _invalid_container(ship)
            doc_type = m.DOC_CONTAINER_SEAL_NOTICE
            says = labels.render_value(
                labels.format_of(doc_type, "container_no"), ship.facts["container_no"]
            )
            errors.append(_error(ref, m.CHECK_C4, doc_type, "container_no", says, None))
        docs = _documents(ship)
        if planted and ref == REF_TOTALS_AND_CONFLICT:
            wrong_net = str(Decimal(ship.facts["net_weight_kg"]) + Decimal("150.00"))
            errors.append(
                _replace_field(ref, docs, m.DOC_COMMERCIAL_INVOICE, "net_weight_kg", wrong_net)
            )
            errors.append(_replace_line_gross(ref, docs, ship, 2, Decimal("18.50")))
        if planted and ref == REF_CONTAINER_AND_CONFLICT:
            voyage = _typing_slip(ship.facts["voyage"])
            errors.append(_replace_field(ref, docs, m.DOC_DRAFT_BL, "voyage", voyage))
        model[ref] = docs
    errors.sort(key=lambda e: (e["shipment"], e["check"], e["document_type"], e["field"]))
    return model, errors


# --- Change scenarios (SPEC 6.4, 7.7) --------------------------------------------------------


@dataclass(frozen=True)
class _Change:
    ref: str
    document: ParsedDocument  # the replacement source document
    changed_fields: tuple[tuple[str, str, str], ...]  # (field, old raw, new raw), by field
    changed_lines: tuple[tuple[ParsedLine, ParsedLine], ...]  # (old, new), by line no
    stale_lines: tuple[tuple[str, int], ...]  # (document_type, no), sorted


#: Line attributes reported in ``changes.json`` (SPEC 7.7: lines are matched by ``no``).
_LINE_VALUES = ("cartons", "net_kg", "gross_kg")


def _changed(old: ParsedDocument, new: ParsedDocument) -> tuple[tuple[str, str, str], ...]:
    return tuple(
        (f, old.fields[f], new.fields[f])
        for f in sorted(old.fields)
        if old.fields[f] != new.fields[f]
    )


def _changed_lines(
    old: ParsedDocument, new: ParsedDocument
) -> tuple[tuple[ParsedLine, ParsedLine], ...]:
    """Lines of ``new`` whose reported values differ from ``old``'s line with the same ``no``."""
    before = {line.no: line for line in old.lines}
    return tuple(
        (before[line.no], line)
        for line in sorted(new.lines, key=lambda line: line.no)
        if line.no in before
        and any(getattr(line, a) != getattr(before[line.no], a) for a in _LINE_VALUES)
    )


def _line_aggregators(doc_type: str) -> list[str]:
    """Issued document types with a line table whose totals aggregate ``doc_type``'s lines."""
    return sorted(
        {
            d
            for d, f in lineage.AGGREGATE
            if lineage.LINEAGE[(d, f)][0] == doc_type and labels.LAYOUTS[d].table is not None
        }
    )


def _stale_lines(
    doc_type: str, nos: list[int], docs: list[ParsedDocument]
) -> tuple[tuple[str, int], ...]:
    """``(document_type, no)`` of every downstream line made stale by changed lines ``nos``."""
    stale = set()
    for target in _line_aggregators(doc_type):
        have = {line.no for line in docs[m.DOCUMENT_TYPES.index(target)].lines}
        stale |= {(target, no) for no in nos if no in have}
    return tuple(sorted(stale))


def _changes(seed: int, model: dict[str, list[ParsedDocument]]) -> list[_Change]:
    out = []

    ref = "SHP-001"
    ship = _plan(seed, ref)
    rng = _rng(seed, ref, "change")
    seal = ship.facts["seal_no"]
    while seal == ship.facts["seal_no"]:
        seal = _seal_no(rng)
    new_ship = dataclasses.replace(ship, facts={**ship.facts, "seal_no": seal})
    out.append((ref, m.DOC_CONTAINER_SEAL_NOTICE, new_ship))

    ref = "SHP-002"
    ship = _plan(seed, ref)
    rng = _rng(seed, ref, "change")
    vessel = rng.choice([v for v in VESSELS if v != ship.facts["vessel"]])
    voyage = ship.facts["voyage"]
    while voyage == ship.facts["voyage"]:
        voyage = _voyage(rng)
    new_ship = dataclasses.replace(ship, facts={**ship.facts, "vessel": vessel, "voyage": voyage})
    out.append((ref, m.DOC_BOOKING_CONFIRMATION, new_ship))

    ref = "SHP-004"
    ship = _plan(seed, ref)
    first = ship.lines[0]
    lines = (dataclasses.replace(first, cartons=first.cartons + 40),) + ship.lines[1:]
    new_ship = dataclasses.replace(ship, facts={**ship.facts, **_totals(lines)}, lines=lines)
    out.append((ref, m.DOC_LOADING_TALLY, new_ship))

    changes = []
    for ref, doc_type, new_ship in out:
        old = model[ref][m.DOCUMENT_TYPES.index(doc_type)]
        new = _document(doc_type, new_ship)
        lines = _changed_lines(old, new)
        stale = _stale_lines(doc_type, [n.no for _, n in lines], model[ref])
        changes.append(_Change(ref, new, _changed(old, new), lines, stale))
    return changes


def _change_file(change: _Change) -> str:
    return f"changes/{change.ref}.{change.document.type}.txt"


def _stale(doc_type: str, fields: list[str]) -> list[dict[str, str]]:
    pairs = sorted({pair for f in fields for pair in lineage.downstream_of(doc_type, f)})
    return [{"document_type": d, "field": f} for d, f in pairs]


def _expected_changes(seed: int, changes: list[_Change]) -> dict:
    return {
        "seed": seed,
        "changes": [
            {
                "shipment": c.ref,
                "document_type": c.document.type,
                "file": _change_file(c),
                "changed_fields": [
                    {"field": f, "old": old, "new": new} for f, old, new in c.changed_fields
                ],
                "stale": _stale(c.document.type, [f for f, _, _ in c.changed_fields]),
                "changed_lines": [
                    {
                        "document_type": c.document.type,
                        "no": new.no,
                        "old": {a: getattr(old, a) for a in _LINE_VALUES},
                        "new": {a: getattr(new, a) for a in _LINE_VALUES},
                    }
                    for old, new in c.changed_lines
                ],
                "stale_lines": [{"document_type": d, "no": no} for d, no in c.stale_lines],
            }
            for c in sorted(changes, key=lambda c: (c.ref, c.document.type))
        ],
    }


def _expected_errors(seed: int, refs: list[str], errors: list[dict]) -> dict:
    wrong = {e["shipment"] for e in errors}
    return {
        "seed": seed,
        "clean_shipments": [ref for ref in refs if ref not in wrong],
        "errors": errors,
    }


# --- Writing files ---------------------------------------------------------------------------


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _json(data: dict) -> str:
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def _write_shipments(out_dir: Path, model: dict[str, list[ParsedDocument]]) -> list[Path]:
    return [
        _write(out_dir / "shipments" / ref / f"{doc.type}.txt", render_document(doc))
        for ref, docs in model.items()
        for doc in docs
    ]


def generate_fixtures(out_dir: Path, seed: int = SEED) -> list[Path]:
    """Write SHP-001..SHP-006, the three change files and the ground truth; return the paths.

    SPEC 6.4: six shipments of nine documents, planted errors in SHP-003 and SHP-005,
    ``fixtures/changes/*.txt`` and ``fixtures/expected/*.json``. Deterministic for a given seed.
    """
    out_dir = Path(out_dir)
    model, errors = _build(seed, SHIPMENT_COUNT, planted=True)
    changes = _changes(seed, model)
    paths = _write_shipments(out_dir, model)
    for change in changes:
        paths.append(_write(out_dir / _change_file(change), render_document(change.document)))
    expected = out_dir / "expected"
    paths.append(
        _write(expected / "errors.json", _json(_expected_errors(seed, list(model), errors)))
    )
    paths.append(_write(expected / "changes.json", _json(_expected_changes(seed, changes))))
    return paths


def generate_scale_set(out_dir: Path, shipments: int = 200, seed: int = SEED) -> list[Path]:
    """Write the on-demand scale set used by the performance test (SPEC 6.4, NFR-4)."""
    return _write_shipments(Path(out_dir), build_shipments(seed, shipments, planted=False))


def _info_value(label: str, ref: str) -> str:
    """A deterministic invented value for an informational label, derived from the ref."""
    number = _number(ref)
    values = {
        "Carrier": labels.render_value("name_upper_short", carrier_of(ref).name),
        "Container Type": CONTAINER_TYPE,
        "Tally Clerk": f"Clerk TC-{number:02d}",
        "Contract No.": f"SC-{ref}",
        "Invoice No.": f"CI-{ref}",
        "Packing List No.": f"PL-{ref}",
        "B/L No.": f"{carrier_of(ref).booking_prefix}BL{number:06d}",
        "Certificate No.": f"HC-{ref}",
    }
    return values[label]


def _labelled(entry: labels.FieldLabel, document: ParsedDocument) -> str:
    if not entry.fields:
        return f"{entry.label}: {_info_value(entry.label, document.shipment_ref)}"
    return f"{entry.label}: " + entry.separator.join(document.fields[f] for f in entry.fields)


def render_document(document: ParsedDocument) -> str:
    """Render a document as fixture text using its type's own labels (SPEC 6.3)."""
    layout = labels.LAYOUTS[document.type]
    out = [layout.title, ""]
    out += [_labelled(entry, document) for entry in layout.header]
    if layout.table is not None:
        out += ["", " | ".join(layout.table.headers)]
        for line in document.lines:
            cells = [str(getattr(line, column)) for column in layout.table.columns]
            out.append(" | ".join(cells))
    if layout.footer:
        out.append("")
        out += [_labelled(entry, document) for entry in layout.footer]
    return "\n".join(out) + "\n"
