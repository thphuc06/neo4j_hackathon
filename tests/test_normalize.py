"""Normalisation rules (SPEC 6.6) and the ISO 6346 container-number check."""

from __future__ import annotations

import pytest

from shipset import models as m
from shipset import normalize as normalize_module
from shipset.normalize import (
    NormalizationError,
    field_kind,
    iso6346_check_digit,
    iso6346_valid,
    normalize,
)

KINDS = {
    "identifier": ("booking_no", "voyage", "container_no", "seal_no", "incoterm", "currency"),
    "decimal": ("net_weight_kg", "gross_weight_kg", "invoice_amount"),
    "integer": ("total_cartons",),
    "date": ("etd",),
    "name": ("shipper", "consignee", "notify_party", "vessel", "goods_description"),
    "port": ("port_of_loading", "port_of_discharge"),
}


@pytest.mark.parametrize(("field", "kind"), [(f, k) for k, fields in KINDS.items() for f in fields])
def test_field_kind(field, kind):
    assert field_kind(field) == kind


def test_every_canonical_field_has_a_kind():
    assert sorted(f for fields in KINDS.values() for f in fields) == sorted(m.CANONICAL_FIELDS)


def test_unknown_field_kind_raises_key_error():
    with pytest.raises(KeyError):
        field_kind("colour")


# (field, raw, expected norm). "SPEC" marks a row of the SPEC 6.6 table; "fmt" marks a format
# example of the labels.py docstring table (raw on the right, norm on the left).
CASES = [
    # identifier
    ("container_no", "MSKU 123456-7", "MSKU1234567"),  # SPEC
    ("container_no", "ABCU 123456-7", "ABCU1234567"),  # fmt container_spaced
    ("container_no", "ABCU-123456-7", "ABCU1234567"),  # fmt container_dashed
    ("container_no", "ABCU1234567", "ABCU1234567"),  # fmt container_compact
    ("container_no", "abcu 1234567", "ABCU1234567"),
    ("seal_no", "SL0098123", "SL0098123"),  # fmt ident
    ("seal_no", " sl-0098 123 ", "SL0098123"),
    ("booking_no", "bkg-2026 0001", "BKG20260001"),
    ("voyage", "012e", "012E"),
    ("incoterm", "fob", "FOB"),
    ("currency", "usd", "USD"),
    # decimal
    ("net_weight_kg", "24,500.00 KGS", "24500.00"),  # SPEC, fmt kg_kgs
    ("net_weight_kg", "24500.00", "24500.00"),  # fmt kg_plain
    ("net_weight_kg", "24,500.00", "24500.00"),  # fmt kg_comma
    ("gross_weight_kg", "24,500.000 KG", "24500.00"),  # fmt kg_3
    ("gross_weight_kg", "24500.5 kg", "24500.50"),  # fmt kg_kg
    ("gross_weight_kg", "24500kg", "24500.00"),
    ("net_weight_kg", "1,234,567.8", "1234567.80"),
    ("net_weight_kg", "0.125", "0.13"),  # half-up, not banker's rounding
    ("net_weight_kg", "0.135", "0.14"),
    ("invoice_amount", "125,400.00", "125400.00"),  # fmt amount
    ("invoice_amount", "125400", "125400.00"),
    # integer
    ("total_cartons", "1,200 CTNS", "1200"),  # SPEC, fmt int_ctns
    ("total_cartons", "1200", "1200"),  # fmt int_plain
    ("total_cartons", "1200 CARTONS", "1200"),  # fmt int_cartons
    ("total_cartons", "0120 ctns.", "120"),
    ("total_cartons", "0", "0"),
    # date
    ("etd", "05 DEC 2026", "2026-12-05"),  # SPEC, fmt date_dmy
    ("etd", "2026-12-05", "2026-12-05"),  # fmt date_iso
    ("etd", "Dec 05, 2026", "2026-12-05"),  # fmt date_mdy
    ("etd", "5 Dec 2026", "2026-12-05"),
    ("etd", "December 5, 2026", "2026-12-05"),
    ("etd", "05-DEC-2026", "2026-12-05"),
    ("etd", "Sept. 30, 2026", "2026-09-30"),
    # name: parties map suffix tokens to their long words
    ("shipper", "SAIGON BLUE SEAFOOD CO., LTD.", "SAIGON BLUE SEAFOOD COMPANY LIMITED"),  # fmt
    ("shipper", "Saigon Blue Seafood Company Limited", "SAIGON BLUE SEAFOOD COMPANY LIMITED"),
    ("shipper", "SAIGON BLUE SEAFOOD COMPANY LIMITED", "SAIGON BLUE SEAFOOD COMPANY LIMITED"),
    ("shipper", "Saigon  Blue Seafood Co.,Ltd", "SAIGON BLUE SEAFOOD COMPANY LIMITED"),  # SPEC
    ("consignee", "KESTRELMOOR FOODS PTE. LTD.", "KESTRELMOOR FOODS PRIVATE LIMITED"),
    ("consignee", "Quillfen Trading JSC", "QUILLFEN TRADING JOINT STOCK COMPANY"),
    ("notify_party", "Tarnwick Imports, Inc.", "TARNWICK IMPORTS INCORPORATED"),
    ("notify_party", "Orvane Brothers Corp.", "ORVANE BROTHERS CORPORATION"),
    # name: vessel drops a leading M/V
    ("vessel", "SEA LOTUS", "SEA LOTUS"),  # fmt vessel_upper
    ("vessel", "M/V SEA LOTUS", "SEA LOTUS"),  # fmt vessel_mv
    ("vessel", "Sea Lotus", "SEA LOTUS"),  # fmt vessel_title
    ("vessel", "MV. Sea Lotus", "SEA LOTUS"),
    ("vessel", "m.v. sea   lotus", "SEA LOTUS"),
    ("vessel", "MV MV", "MV"),  # a name never becomes empty
    ("vessel", "CO LTD", "CO LTD"),  # suffix words are for parties only
    # name: goods description
    ("goods_description", "FROZEN PANGASIUS FILLETS", "FROZEN PANGASIUS FILLETS"),  # fmt
    ("goods_description", "Frozen Pangasius Fillets", "FROZEN PANGASIUS FILLETS"),  # fmt
    (
        "goods_description",
        "Frozen pangasius fillets, IQF (skinless)",
        "FROZEN PANGASIUS FILLETS IQF SKINLESS",
    ),
    # port
    ("port_of_loading", "HO CHI MINH CITY", "VNSGN"),  # SPEC
    ("port_of_loading", "VNSGN", "VNSGN"),  # fmt port_locode
    ("port_of_loading", "HO CHI MINH CITY, VIETNAM", "VNSGN"),  # fmt port_name_country
    ("port_of_loading", "Ho Chi Minh City", "VNSGN"),  # fmt port_name_title
    ("port_of_loading", "Ho Chi Minh City (VNSGN)", "VNSGN"),  # fmt port_name_locode
    ("port_of_loading", "vnsgn", "VNSGN"),
    ("port_of_loading", "VN SGN", "VNSGN"),
    ("port_of_loading", "Saigon", "VNSGN"),  # alias
    ("port_of_loading", "HCMC", "VNSGN"),  # alias
    ("port_of_loading", "Hai Phong, Vietnam", "VNHPH"),  # alias with country
    ("port_of_loading", "Haiphong", "VNHPH"),
    ("port_of_discharge", "Rotterdam, Netherlands", "NLRTM"),
    ("port_of_discharge", "PUSAN", "KRPUS"),
    ("port_of_discharge", "Singapore (SGSIN)", "SGSIN"),
    ("port_of_discharge", "  los   angeles ", "USLAX"),
    # port, unrecognised: upper case with collapsed whitespace, so it shows as a conflict
    ("port_of_discharge", "Port  Kelang", "PORT KELANG"),
    ("port_of_discharge", "Rotterdam, Germany", "ROTTERDAM, GERMANY"),  # wrong country
    ("port_of_discharge", "Rotterdam (DEHAM)", "ROTTERDAM (DEHAM)"),  # name and code disagree
    ("port_of_discharge", "XXABC", "XXABC"),
]


@pytest.mark.parametrize(("field", "raw", "norm"), CASES)
def test_normalize(field, raw, norm):
    assert normalize(field, raw) == norm


@pytest.mark.parametrize(("field", "raw", "norm"), CASES)
def test_normalize_is_idempotent(field, raw, norm):
    assert normalize(field, normalize(field, raw)) == normalize(field, raw)


UNREADABLE = [
    ("net_weight_kg", ""),
    ("net_weight_kg", "about 24 tonnes"),
    ("net_weight_kg", "24,5 kg"),  # decimal comma: not guessed
    ("gross_weight_kg", "24.500.00"),
    ("invoice_amount", "NaN"),
    ("invoice_amount", "9" * 40),
    ("total_cartons", ""),
    ("total_cartons", "12.5"),
    ("total_cartons", "1,20 CTNS"),
    ("total_cartons", "1200 PALLETS"),
    ("etd", "05/12/2026"),  # day/month order is never guessed
    ("etd", "12/05/2026"),
    ("etd", "31 FEB 2026"),
    ("etd", "2026-13-01"),
    ("etd", "5 Decem 2026"),
    ("etd", "next Tuesday"),
]


@pytest.mark.parametrize(("field", "raw"), UNREADABLE)
def test_unreadable_value_raises_normalization_error(field, raw):
    with pytest.raises(NormalizationError) as caught:
        normalize(field, raw)
    assert isinstance(caught.value, ValueError)
    assert field in str(caught.value)
    assert repr(raw) in str(caught.value)


def test_normalize_unknown_field_raises_key_error():
    with pytest.raises(KeyError):
        normalize("colour", "blue")


def test_normalize_field_of_unknown_kind_raises_key_error(monkeypatch):
    # A kind with no rule must fail loudly, not fall through to another kind's rule.
    monkeypatch.setitem(normalize_module.FIELD_KINDS, "colour", "colour")
    with pytest.raises(KeyError):
        normalize("colour", "Saigon")


def test_party_fields_are_public():
    assert normalize_module.PARTY_FIELDS == frozenset({"shipper", "consignee", "notify_party"})
    assert isinstance(normalize_module.PARTY_FIELDS, frozenset)


def test_month_table_leaves_no_loop_names_in_the_module():
    assert not hasattr(normalize_module, "_number")
    assert not hasattr(normalize_module, "_names")


# --- ISO 6346 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first10", "digit"),
    [
        # Worked example in https://en.wikipedia.org/wiki/ISO_6346 (sum 6185, remainder 3).
        ("CSQU305438", 3),
        # Same sum with the last serial digit 8 -> 0: 6185 - 8 * 512 = 2089, 2089 mod 11 = 10,
        # and a remainder of 10 gives check digit 0.
        ("CSQU305430", 0),
        # Hand sums with the letter values A=10 B=12 C=13 K=21 L=23 U=32 V=34 Z=38, serial 0.
        ("ABCU000000", 1),  # 10 + 24 + 52 + 256 = 342, mod 11 = 1
        ("KLVZ000000", 1),  # 21 + 46 + 136 + 304 = 507, mod 11 = 1
        ("ZZZZ000000", 9),  # 38 * 15 = 570, mod 11 = 9
    ],
)
def test_iso6346_check_digit(first10, digit):
    assert iso6346_check_digit(first10) == digit


@pytest.mark.parametrize("first10", ["CSQU30543", "CSQ1305438", "CSQU30543X", ""])
def test_iso6346_check_digit_rejects_malformed_input(first10):
    with pytest.raises(ValueError):
        iso6346_check_digit(first10)


@pytest.mark.parametrize(
    "number",
    [
        "CSQU3054383",  # https://en.wikipedia.org/wiki/ISO_6346, worked example
        # From python-stdnum tests/test_iso6346.doctest ("Test with valid numbers"),
        # https://github.com/arthurdejong/python-stdnum/blob/master/tests/test_iso6346.doctest
        "TCNU7200794",
        "TOLU4734787",
        "GYOU4047990",
        # Raw forms of the Wikipedia example, as documents write them.
        "csqu3054383",
        "CSQU 305438-3",
        "CSQU-305438-3",
        "CSQU3054300",  # remainder 10 gives check digit 0 (see above)
    ],
)
def test_iso6346_valid(number):
    assert iso6346_valid(number) is True


@pytest.mark.parametrize(
    "number",
    [
        "CSQU3054384",  # wrong check digit (python-stdnum invalid example)
        "CSQU305438",  # too short (python-stdnum invalid example)
        "CSQU3054Z83",  # letter in the serial (python-stdnum invalid example)
        "CSQA3054383",  # 4th letter is not U, J or Z
        "CSQU30543830",  # too long
        "CSQU3054380",  # check digit 0 where 3 is due
        "",
        None,
        3054383,
    ],
)
def test_iso6346_invalid(number):
    assert iso6346_valid(number) is False
