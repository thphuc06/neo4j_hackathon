"""Raw string + field to normalised string (SPEC 6.6)."""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Callable

from shipset import labels

KIND_IDENTIFIER = "identifier"
KIND_DECIMAL = "decimal"
KIND_INTEGER = "integer"
KIND_DATE = "date"
KIND_NAME = "name"
KIND_PORT = "port"

#: Canonical field -> normalisation kind (SPEC 6.5, 6.6).
FIELD_KINDS: dict[str, str] = {
    "booking_no": KIND_IDENTIFIER,
    "voyage": KIND_IDENTIFIER,
    "container_no": KIND_IDENTIFIER,
    "seal_no": KIND_IDENTIFIER,
    "incoterm": KIND_IDENTIFIER,
    "currency": KIND_IDENTIFIER,
    "net_weight_kg": KIND_DECIMAL,
    "gross_weight_kg": KIND_DECIMAL,
    "invoice_amount": KIND_DECIMAL,
    "total_cartons": KIND_INTEGER,
    "etd": KIND_DATE,
    "shipper": KIND_NAME,
    "consignee": KIND_NAME,
    "notify_party": KIND_NAME,
    "vessel": KIND_NAME,
    "goods_description": KIND_NAME,
    "port_of_loading": KIND_PORT,
    "port_of_discharge": KIND_PORT,
}


class NormalizationError(ValueError):
    """A raw value that cannot be read as its field's kind."""

    def __init__(self, field: str, raw: str, kind: str) -> None:
        super().__init__(f"cannot read {field} value {raw!r} as {kind}")
        self.field = field
        self.raw = raw
        self.kind = kind


# A plain number, or one with comma thousands separators in groups of three. A decimal comma
# ("24,5") matches neither, so it is rejected rather than guessed.
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
_DECIMAL_RE = re.compile(rf"({_NUMBER}(?:\.\d+)?)\s*(?:KGS|KG)?\.?", re.IGNORECASE)
_CENT = Decimal("0.01")
_INTEGER_RE = re.compile(
    rf"({_NUMBER})\s*(?:CTNS|CTN|CARTONS|CARTON|PKGS|PKG|PACKAGES)?\.?", re.IGNORECASE
)

# Upper-case month name -> month number; English only, locale-independent. Kept here rather than
# derived from labels: labels holds only the twelve three-letter forms it renders (and privately),
# while reading also needs the full names and "SEPT".
_MONTH_NAMES: tuple[tuple[str, ...], ...] = (
    ("JAN", "JANUARY"),
    ("FEB", "FEBRUARY"),
    ("MAR", "MARCH"),
    ("APR", "APRIL"),
    ("MAY",),
    ("JUN", "JUNE"),
    ("JUL", "JULY"),
    ("AUG", "AUGUST"),
    ("SEP", "SEPT", "SEPTEMBER"),
    ("OCT", "OCTOBER"),
    ("NOV", "NOVEMBER"),
    ("DEC", "DECEMBER"),
)
_MONTHS: dict[str, int] = {
    name: number for number, names in enumerate(_MONTH_NAMES, start=1) for name in names
}

_DATE_ISO_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_DATE_DMY_RE = re.compile(r"(\d{1,2})[\s-]+([A-Z]+)\.?[\s-]+(\d{4})")  # 05 DEC 2026
_DATE_MDY_RE = re.compile(r"([A-Z]+)\.?\s+(\d{1,2}),?\s+(\d{4})")  # Dec 05, 2026

# Anything that is not a letter, digit or whitespace. "CO.,LTD" must give "CO LTD", so
# punctuation becomes a space rather than being deleted.
_PUNCTUATION_RE = re.compile(r"[^\w\s]|_")
#: Name fields that name a party; their company-suffix words map to the long forms.
PARTY_FIELDS: frozenset[str] = frozenset(("shipper", "consignee", "notify_party"))
_VESSEL_PREFIX_WORDS: tuple[tuple[str, ...], ...] = tuple(
    tuple(p.split()) for p in labels.VESSEL_PREFIXES
)

#: Upper-case port name or alias -> UN/LOCODE.
_PORT_BY_NAME: dict[str, str] = {name: code for code, (name, _) in labels.PORTS.items()}
_PORT_BY_NAME.update(labels.PORT_ALIASES)
_PORT_NAME_LOCODE_RE = re.compile(r"(.*?)\s*\(\s*([A-Z]{2}\s?[A-Z0-9]{3})\s*\)")  # Name (VNSGN)


def field_kind(field: str) -> str:
    """Return the normalisation kind of a canonical field; ``KeyError`` if unknown (SPEC 6.6)."""
    return FIELD_KINDS[field]


def normalize(field: str, raw: str) -> str:
    """Return the deterministic, idempotent ``norm`` of ``raw`` for ``field`` (SPEC 6.6)."""
    kind = field_kind(field)
    return _RULES[kind](field, raw)


def _identifier(raw: str) -> str:
    return re.sub(r"[\s-]+", "", raw).upper()


def _decimal(field: str, raw: str) -> str:
    match = _DECIMAL_RE.fullmatch(raw.strip())
    if match is None:
        raise NormalizationError(field, raw, KIND_DECIMAL)
    value = Decimal(match.group(1).replace(",", ""))
    try:
        return str(value.quantize(_CENT, rounding=ROUND_HALF_UP))
    except InvalidOperation:  # more digits than the decimal context holds
        raise NormalizationError(field, raw, KIND_DECIMAL) from None


def _integer(field: str, raw: str) -> str:
    match = _INTEGER_RE.fullmatch(raw.strip())
    if match is None:
        raise NormalizationError(field, raw, KIND_INTEGER)
    return str(int(match.group(1).replace(",", "")))


def _date(field: str, raw: str) -> str:
    text = " ".join(raw.split()).upper()
    year = month = day = None
    match = _DATE_ISO_RE.fullmatch(text)
    if match:
        year, month, day = (int(g) for g in match.groups())
    else:
        match = _DATE_DMY_RE.fullmatch(text)
        if match:
            day, month, year = int(match.group(1)), _MONTHS.get(match.group(2)), int(match[3])
        else:
            match = _DATE_MDY_RE.fullmatch(text)
            if match:
                month, day, year = _MONTHS.get(match.group(1)), int(match[2]), int(match[3])
    if month is None:  # no pattern matched, or an unknown month name
        raise NormalizationError(field, raw, KIND_DATE)
    try:
        return date(year, month, day).isoformat()
    except ValueError:  # 31 FEB and the like
        raise NormalizationError(field, raw, KIND_DATE) from None


def _words(raw: str) -> list[str]:
    """Upper-case words of ``raw``; every punctuation mark separates words, like a space."""
    return _PUNCTUATION_RE.sub(" ", raw).upper().split()


def _name(field: str, raw: str) -> str:
    words = _words(raw)
    if field in PARTY_FIELDS:
        words = [labels.LONG_SUFFIXES.get(w, w) for w in words]
    elif field == "vessel":
        dropped = True
        while dropped:  # repeat until stable, so the result is idempotent
            dropped = False
            for prefix in _VESSEL_PREFIX_WORDS:
                if len(words) > len(prefix) and tuple(words[: len(prefix)]) == prefix:
                    words = words[len(prefix) :]
                    dropped = True
    return " ".join(words)


def _port(raw: str) -> str:
    text = " ".join(raw.split()).upper()
    code = _port_code(text)
    return text if code is None else code


def _port_code(text: str) -> str | None:
    """The LOCODE that upper-case, space-collapsed ``text`` names, or ``None``."""
    if text.replace(" ", "") in labels.PORTS:  # VNSGN, VN SGN
        return text.replace(" ", "")
    match = _PORT_NAME_LOCODE_RE.fullmatch(text)
    if match:
        code = match.group(2).replace(" ", "")
        named = _port_name_code(match.group(1)) if match.group(1) else code
        return code if code in labels.PORTS and named == code else None
    return _port_name_code(text)


def _port_name_code(text: str) -> str | None:
    """The LOCODE of ``NAME`` or ``NAME, COUNTRY`` (the country must match), or ``None``."""
    if text in _PORT_BY_NAME:
        return _PORT_BY_NAME[text]
    name, comma, country = text.rpartition(",")
    code = _PORT_BY_NAME.get(name.strip()) if comma else None
    if code is not None and labels.PORTS[code][1] == country.strip():
        return code
    return None


#: Normalisation kind -> rule taking ``(field, raw)``. A kind missing here raises ``KeyError``.
_RULES: dict[str, Callable[[str, str], str]] = {
    KIND_IDENTIFIER: lambda field, raw: _identifier(raw),
    KIND_DECIMAL: _decimal,
    KIND_INTEGER: _integer,
    KIND_DATE: _date,
    KIND_NAME: _name,
    KIND_PORT: lambda field, raw: _port(raw),
}


# --- ISO 6346 container numbers ---------------------------------------------------------------

_ISO6346_FIRST10_RE = re.compile(r"[A-Z]{4}[0-9]{6}")
_ISO6346_RE = re.compile(r"[A-Z]{3}[UJZ][0-9]{7}")  # owner code, category, serial, check digit


def _iso6346_letter_values() -> dict[str, int]:
    """A=10, B=12, ...: consecutive values from 10 that skip the multiples of 11."""
    values: dict[str, int] = {}
    value = 10
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        if value % 11 == 0:
            value += 1
        values[letter] = value
        value += 1
    return values


_ISO6346_LETTER_VALUES = _iso6346_letter_values()


def iso6346_check_digit(first10: str) -> int:
    """Return the ISO 6346 check digit of owner code, category and serial (10 characters)."""
    text = first10.upper()
    if not _ISO6346_FIRST10_RE.fullmatch(text):
        raise ValueError(f"not 4 letters and 6 digits: {first10!r}")
    total = sum(
        (_ISO6346_LETTER_VALUES[c] if c.isalpha() else int(c)) * 2**position
        for position, c in enumerate(text)
    )
    return total % 11 % 10  # a remainder of 10 gives 0


def iso6346_valid(number: str) -> bool:
    """Return whether ``number`` (raw or normalised) is a well-formed ISO 6346 container number."""
    if not isinstance(number, str):
        return False
    text = _identifier(number)
    if not _ISO6346_RE.fullmatch(text):
        return False
    return iso6346_check_digit(text[:10]) == int(text[10])
