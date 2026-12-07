"""Table-driven checks of the deterministic value normalisation (document-generalization 4.1)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from shipset import evidence_normalize as en

D = Decimal


@pytest.mark.parametrize(
    ("raw", "normalized", "kind", "check_ok"),
    [
        ("DFSU7485925", "DFSU7485925", "full", True),
        ("OOCU8650488", "OOCU8650488", "full", True),
        ("CMAU9491234", "CMAU9491234", "full", True),
        ("msku 123456-7", "MSKU1234567", "full", False),  # wrong check digit, still a full ID
        ("CMAU 949123-4", "CMAU9491234", "full", True),
        ("TCNU793644", "TCNU793644", "stem", None),  # 4 letters + 6 digits: check digit missing
        ("CNU793644", "CNU793644", "clipped", None),  # first letter cut off
    ],
)
def test_container_identity_accepts_full_stem_and_clipped_ids(raw, normalized, kind, check_ok):
    identity = en.container_identity(raw)

    assert identity == {"raw": raw, "normalized": normalized, "kind": kind,
                        "check_digit_ok": check_ok, "reason": None}


@pytest.mark.parametrize(
    ("raw", "reason_parts"),
    [
        ("YMHC111111", ["category letter must be U, J or Z", "7 digits"]),
        ("MSKU12345678", ["a full ID has 7 digits (found 8)"]),
        ("MSU1234567", ["starts with 4 letters"]),
        ("AB1234567", ["3 owner letters"]),
        ("1234567", ["letters followed by digits"]),
        ("MSKU", ["letters followed by digits"]),
        ("", ["empty"]),
        ("CNC793644", ["category letter must be U, J or Z"]),
    ],
)
def test_container_identity_explains_why_an_id_is_invalid(raw, reason_parts):
    identity = en.container_identity(raw)

    assert identity["kind"] == "invalid"
    assert identity["kind"] in en.CONTAINER_KINDS
    assert identity["check_digit_ok"] is None
    for part in reason_parts:
        assert part in identity["reason"]


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        ("bill_of_lading", "ABC/123 - 000", "ABC/123-000"),
        ("bill_of_lading", " oolu2761862930 ", "OOLU2761862930"),
        ("booking", "bkg 123 456", "BKG123456"),
        ("shipping_bill", "7 654 321.", "7654321"),
        ("other", "ref:", "REF"),
        # A printed label and a trailing date are not part of the identifier.
        ("manifest", "IGM no. 2384497 dated 05.08.2024", "2384497"),
        ("manifest", "IGM No.2384497", "2384497"),
        ("manifest", "IGM # 2384497/12", "2384497/12"),
        ("manifest", "IGM: 2384497", "2384497"),
        ("bill_of_lading", "B/L No. APSL/BNDNSA/008/24-25", "APSL/BNDNSA/008/24-25"),
        ("bill_of_lading", "Bill of lading no. HLCUSGN250100123", "HLCUSGN250100123"),
        ("bill_of_entry", "BE No: 123456 dt. 01/02/2024", "123456"),
        ("shipping_bill", "SB no 7654321 dated 3 Jan 2024", "7654321"),
        ("invoice", "Invoice No. INV-9", "INV-9"),
        ("booking", "BOOKING NUMBER: ZZ99", "ZZ99"),
        # An identifier that merely starts like a label word is kept whole.
        ("bill_of_lading", "NO123456", "NO123456"),
        ("bill_of_lading", "MEDUDATED1", "MEDUDATED1"),
        ("other", "Panchanama 1281541", "PANCHANAMA1281541"),
    ],
)
def test_normalize_reference(kind, raw, expected):
    assert en.normalize_reference(kind, raw) == expected
    assert en.normalize_reference(kind, expected) == expected


def test_manifest_is_a_reference_kind_with_a_case_title():
    from shipset import evidence

    assert "manifest" in en.REFERENCE_KINDS
    # A new case is titled from its first reference, so every kind needs a title.
    assert set(en.REFERENCE_KINDS) <= set(evidence._REFERENCE_TITLES)


def test_normalize_reference_rejects_an_unknown_kind():
    with pytest.raises(ValueError, match="Unknown reference kind"):
        en.normalize_reference("passport", "X1")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Seal No. 4563361", "4563361"),
        ("SEAL#: ML-123 456", "ML123456"),
        ("seal: r6339271", "R6339271"),
        ("No 123", "123"),
        ("# 55", "55"),
        ("OOLJVC6382", "OOLJVC6382"),
        ("NO123", "NO123"),  # no separator after NO: part of the seal itself
        ("ML 12 34", "ML1234"),
    ],
)
def test_normalize_seal(raw, expected):
    assert en.normalize_seal(raw) == expected
    assert en.normalize_seal(expected) == expected


@pytest.mark.parametrize(
    ("raw", "value", "ambiguous"),
    [
        ("1,258.00", D("1258.00"), False),
        ("1.258,00", D("1258.00"), False),
        ("1 258,5", D("1258.5"), False),
        ("1 258,5", D("1258.5"), False),
        ("1 258.500", D("1258.500"), False),
        ("1,234,567.89", D("1234567.89"), False),
        ("1.234.567", D("1234567"), False),
        ("1258", D("1258"), False),
        ("12,5", D("12.5"), False),
        ("0.250", D("0.250"), False),
        ("12.3456", D("12.3456"), False),
        ("12.345", D("12345"), True),
        ("12,345", D("12345"), True),
        ("1,258", D("1258"), True),
    ],
)
def test_parse_amount(raw, value, ambiguous):
    result = en.parse_amount(raw)

    assert result["value"] == value
    assert result["ambiguous"] is ambiguous
    assert (result["reason"] is not None) is ambiguous


@pytest.mark.parametrize("raw", ["", "abc", "1,2,3", "1.258,", "12 34", "1,258,00.5", "-5", "5 kg"])
def test_parse_amount_rejects_what_it_cannot_read(raw):
    with pytest.raises(ValueError):
        en.parse_amount(raw)


@pytest.mark.parametrize(
    ("unit", "factor", "ambiguous", "canonical"),
    [
        ("KGS", D(1), False, "kg"),
        ("kgm", D(1), False, "kg"),
        ("Kilogram", D(1), False, "kg"),
        ("MT", D(1000), False, "t"),
        ("tne", D(1000), False, "t"),
        ("Metric Tons", D(1000), False, "t"),
        ("tấn", D(1000), False, "t"),
        ("Lbs.", D("0.45359237"), False, "lb"),
        ("pounds", D("0.45359237"), False, "lb"),
        ("TONS", D(1000), True, "t"),
        ("ton", D(1000), True, "t"),
    ],
)
def test_unit_to_kg(unit, factor, ambiguous, canonical):
    assert en.unit_to_kg(unit) == {"factor": factor, "ambiguous": ambiguous,
                                   "canonical": canonical}


def test_unknown_units_are_rejected():
    with pytest.raises(ValueError, match="Unknown weight unit"):
        en.unit_to_kg("barrels")


@pytest.mark.parametrize(
    ("amount", "unit", "kg", "warnings"),
    [
        ("1,258.00", "KGS", D("1258.00"), []),
        ("1.258,00", "kg", D("1258.00"), []),
        ("6.4", "Mt", D("6400.0"), []),
        ("2,000", "lbs", D("907.18474000"), ["ambiguous_amount"]),
        ("12.345", "tons", D("12345000"), ["ambiguous_amount", "ambiguous_unit"]),
        ("12.345", "KGS", D("12345"), ["ambiguous_amount"]),
        ("2,5", "tấn", D("2500.0"), []),
    ],
)
def test_weight_kg_converts_and_warns(amount, unit, kg, warnings):
    result = en.weight_kg(amount, unit)

    assert result == {"kg": kg, "warnings": warnings}
    assert all(code in en.WARNING_TEXT for code in result["warnings"])


@pytest.mark.parametrize(("amount", "unit"), [("0", "kg"), ("5", "furlongs"), ("x", "kg")])
def test_weight_kg_rejects_bad_input(amount, unit):
    with pytest.raises(ValueError):
        en.weight_kg(amount, unit)


def test_document_types_follow_the_input_contract_table():
    assert en.DOCUMENT_TYPES[0] == "bill_of_lading"
    assert en.DOCUMENT_TYPES[-1] == "unsupported"
    assert len(en.DOCUMENT_TYPES) == 12
    assert set(en.AUTHORITY) == set(en.DOCUMENT_TYPES)
    assert en.AUTHORITY["customs_examination_report"] == "observed"
    assert en.AUTHORITY["weighbridge_ticket"] == "measured"
    assert en.AUTHORITY["stowage_plan"] == "planned"
    assert en.AUTHORITY["unsupported"] is None
    assert en.SEAL_PARTIES == ("carrier", "shipper", "customs", "terminal", "unknown")


@pytest.mark.parametrize("kind, value, ok", [
    ("invoice", "01", False),
    ("invoice", "123", False),
    ("invoice", "TE/01/2024-25", True),
    ("manifest", "2384497", True),
    ("other", "X-9", True),
    ("booking", "ABC", False),
    ("bill_of_lading", "APSL/BNDNSA/008/24-25", True),
])
def test_reference_problem_drops_line_numbers_and_words(kind, value, ok):
    assert (en.reference_problem(kind, value) is None) is ok


def test_merge_references_keeps_the_line_numbered_manifest():
    refs = [{"kind": "manifest", "normalized": "2384497"},
            {"kind": "bill_of_lading", "normalized": "B123"},
            {"kind": "manifest", "normalized": "2384497/01/0"},
            {"kind": "other", "normalized": "2384497"},
            {"kind": "manifest", "normalized": "23844"}]
    assert [r["normalized"] for r in en.merge_references(refs)] == [
        "B123", "2384497/01/0", "2384497", "23844"]


def test_merge_references_keeps_one_bill_in_its_separated_form():
    from shipset.evidence_normalize import merge_references, reference_match_key

    items = [{"kind": "bill_of_lading", "normalized": "APSLBNDNSA0082425"},
             {"kind": "manifest", "normalized": "2384497"},
             {"kind": "bill_of_lading", "normalized": "APSL/BNDNSA/008/24-25"},
             {"kind": "manifest", "normalized": "2384497/01/0"},
             {"kind": "invoice", "normalized": "APSLBNDNSA0082425"}]

    assert merge_references(items) == [items[2], items[3], items[4]]
    assert reference_match_key("apsl/bndnsa/008/24-25") == "APSLBNDNSA0082425"
