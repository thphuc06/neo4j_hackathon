"""WP 1C: document parser (SPEC 6.3, 7.5)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from shipset import generate, labels
from shipset import models as m
from shipset.models import ParsedDocument, ParsedLine
from shipset.normalize import iso6346_valid, normalize
from shipset.parse import (
    ParseError,
    ParseWarning,
    parse_document,
    parse_file,
    parse_shipment,
    parse_with_warnings,
)

SAMPLES = Path(__file__).parent / "data" / "parse" / "SHP-901"


def _doc(doc_type: str, role: str, title: str, fields: dict[str, str], lines=()):
    return ParsedDocument("SHP-901", doc_type, role, title, fields, tuple(lines))


EXPECTED: dict[str, ParsedDocument] = {
    m.DOC_CONTAINER_SEAL_NOTICE: _doc(
        "container_seal_notice",
        "source",
        "CONTAINER AND SEAL NOTICE",
        {"container_no": "ZQXU 482913-3", "seal_no": "SL4471209"},
    ),
    m.DOC_LOADING_TALLY: _doc(
        "loading_tally",
        "source",
        "LOADING TALLY SHEET",
        {
            "total_cartons": "1850",
            "net_weight_kg": "18500.00",
            "gross_weight_kg": "20115.50",
        },
        [
            ParsedLine(1, "Frozen Pangasius Fillets", 1000, "10000.00", "10850.00"),
            ParsedLine(2, "Frozen Breaded Shrimp", 850, "8500.00", "9265.50"),
        ],
    ),
    m.DOC_SALES_CONTRACT: _doc(
        "sales_contract",
        "source",
        "SALES CONTRACT",
        {
            "shipper": "Mekong Pearl Seafood Company Limited",
            "consignee": "Lowlands Frozen Foods Corporation",
            "goods_description": "Frozen Pangasius Fillets And Breaded Shrimp",
            "incoterm": "CIF",
            "currency": "USD",
            "invoice_amount": "96,320.00",
        },
    ),
    m.DOC_COMMERCIAL_INVOICE: _doc(
        "commercial_invoice",
        "issued",
        "COMMERCIAL INVOICE",
        {
            "shipper": "MEKONG PEARL SEAFOOD CO., LTD.",
            "consignee": "LOWLANDS FROZEN FOODS CORP.",
            "vessel": "M/V PACIFIC HERON",
            "voyage": "026E",
            "port_of_loading": "Ho Chi Minh City",
            "port_of_discharge": "Rotterdam",
            "etd": "Nov 14, 2026",
            "container_no": "ZQXU4829133",
            "seal_no": "SL4471209",
            "goods_description": "FROZEN PANGASIUS FILLETS AND BREADED SHRIMP",
            "total_cartons": "1850 CARTONS",
            "net_weight_kg": "18500 kg",
            "gross_weight_kg": "20115.5 kg",
            "incoterm": "CIF",
            "currency": "USD",
            "invoice_amount": "96,320.00",
        },
    ),
    m.DOC_PACKING_LIST: _doc(
        "packing_list",
        "issued",
        "PACKING LIST",
        {
            "container_no": "ZQXU 482913-3",
            "seal_no": "SL4471209",
            "total_cartons": "1,850 CTNS",
            "net_weight_kg": "18,500.00 KGS",
            "gross_weight_kg": "20,115.50 KGS",
        },
        [
            ParsedLine(1, "FROZEN PANGASIUS FILLETS", 1000, "10,000.00", "10,850.00"),
            ParsedLine(2, "FROZEN BREADED SHRIMP", 850, "8,500.00", "9,265.50"),
        ],
    ),
    m.DOC_SHIPPING_INSTRUCTION: _doc(
        "shipping_instruction",
        "issued",
        "SHIPPING INSTRUCTION",
        {
            "booking_no": "BKG7710342",
            "shipper": "MEKONG PEARL SEAFOOD COMPANY LIMITED",
            "consignee": "LOWLANDS FROZEN FOODS CORPORATION",
            "notify_party": "HARBOURLINE LOGISTICS PRIVATE LIMITED",
            "vessel": "PACIFIC HERON",
            "voyage": "026E",
            "port_of_loading": "VNSGN",
            "port_of_discharge": "NLRTM",
            "container_no": "ZQXU4829133",
            "seal_no": "SL4471209",
            "goods_description": "FROZEN PANGASIUS FILLETS AND BREADED SHRIMP",
            "total_cartons": "1850 CARTONS",
            "net_weight_kg": "18,500.000 KG",
            "gross_weight_kg": "20,115.500 KG",
        },
    ),
    m.DOC_DRAFT_BL: _doc(
        "draft_bl",
        "issued",
        "DRAFT BILL OF LADING",
        {
            "booking_no": "BKG7710342",
            "shipper": "MEKONG PEARL SEAFOOD CO., LTD.",
            "consignee": "LOWLANDS FROZEN FOODS CORP.",
            "notify_party": "HARBOURLINE LOGISTICS PTE. LTD.",
            "vessel": "PACIFIC HERON",
            "voyage": "026E",
            "port_of_loading": "Ho Chi Minh City (VNSGN)",
            "port_of_discharge": "Rotterdam (NLRTM)",
            "container_no": "ZQXU 482913-3",
            "seal_no": "SL4471209",
            "goods_description": "FROZEN PANGASIUS FILLETS AND BREADED SHRIMP",
            "total_cartons": "1,850 CTNS",
            "gross_weight_kg": "20,115.50 KGS",
        },
    ),
    m.DOC_HEALTH_CERTIFICATE: _doc(
        "health_certificate",
        "issued",
        "HEALTH CERTIFICATE",
        {
            "consignee": "Lowlands Frozen Foods Corporation",
            "goods_description": "Frozen Pangasius Fillets And Breaded Shrimp",
            "net_weight_kg": "18500 kg",
            "container_no": "ZQXU-482913-3",
            "seal_no": "SL4471209",
            "vessel": "M/V PACIFIC HERON",
        },
    ),
    m.DOC_BOOKING_CONFIRMATION: ParsedDocument(
        shipment_ref="SHP-901",
        type="booking_confirmation",
        role="source",
        title="BOOKING CONFIRMATION",
        fields={
            "booking_no": "BKG7710342",
            "vessel": "PACIFIC HERON",
            "voyage": "026E",
            "port_of_loading": "HO CHI MINH CITY, VIETNAM",
            "port_of_discharge": "ROTTERDAM, NETHERLANDS",
            "etd": "14 NOV 2026",
            "shipper": "MEKONG PEARL SEAFOOD CO., LTD.",
            "consignee": "LOWLANDS FROZEN FOODS CORP.",
            "notify_party": "HARBOURLINE LOGISTICS PTE. LTD.",
        },
        lines=(),
    ),
}


@pytest.mark.parametrize("doc_type", sorted(EXPECTED))
def test_hand_written_sample_parses_field_by_field(doc_type):
    expected = EXPECTED[doc_type]
    doc = parse_file(SAMPLES / f"{doc_type}.txt")
    assert doc.shipment_ref == expected.shipment_ref
    assert doc.type == expected.type
    assert doc.role == expected.role
    assert doc.title == expected.title
    for field, raw in expected.fields.items():
        assert doc.fields.get(field) == raw, field
    assert set(doc.fields) == set(expected.fields)
    assert doc.lines == expected.lines
    assert doc == expected


def test_sample_container_numbers_are_invented_and_valid():
    """Owner codes starting with Z are not issued to real owners; the check digit is right."""
    numbers = [d.fields["container_no"] for d in EXPECTED.values() if "container_no" in d.fields]
    assert len(numbers) == 6
    for raw in numbers:
        norm = normalize("container_no", raw)
        assert norm.startswith("Z") and norm[3] == "U", raw
        assert iso6346_valid(norm), raw
    for path in SAMPLES.glob("*.txt"):
        assert "TSHU" not in path.read_text(encoding="utf-8"), path


@pytest.mark.parametrize("doc_type", sorted(EXPECTED))
def test_hand_written_sample_has_no_warnings(doc_type):
    text = (SAMPLES / f"{doc_type}.txt").read_text(encoding="utf-8")
    doc, problems = parse_with_warnings(text, "SHP-901")
    assert problems == []
    assert doc == EXPECTED[doc_type]


def test_crlf_text_parses_like_lf():
    text = (SAMPLES / "packing_list.txt").read_text(encoding="utf-8")
    assert "\r" not in text
    assert parse_document(text.replace("\n", "\r\n"), "SHP-901") == EXPECTED[m.DOC_PACKING_LIST]


def test_parse_shipment_returns_documents_in_spec_order():
    docs = parse_shipment(SAMPLES)
    assert [d.type for d in docs] == list(m.DOCUMENT_TYPES)
    assert docs == [EXPECTED[t] for t in m.DOCUMENT_TYPES]


def test_parse_shipment_reads_only_the_types_present(tmp_path):
    folder = tmp_path / "SHP-777"
    folder.mkdir()
    for doc_type in (m.DOC_HEALTH_CERTIFICATE, m.DOC_BOOKING_CONFIRMATION):
        text = (SAMPLES / f"{doc_type}.txt").read_text(encoding="utf-8")
        (folder / f"{doc_type}.txt").write_text(text, encoding="utf-8")
    docs = parse_shipment(folder)
    assert [(d.shipment_ref, d.type) for d in docs] == [
        ("SHP-777", "booking_confirmation"),
        ("SHP-777", "health_certificate"),
    ]


def test_parse_file_rejects_a_stem_that_differs_from_the_title(tmp_path):
    folder = tmp_path / "SHP-777"
    folder.mkdir()
    path = folder / "draft_bl.txt"
    path.write_text((SAMPLES / "packing_list.txt").read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(ParseError, match="draft_bl.*packing_list"):
        parse_file(path)


# --- Error and warning cases -----------------------------------------------------------------


def _sample(doc_type: str) -> str:
    return (SAMPLES / f"{doc_type}.txt").read_text(encoding="utf-8")


def _replace(doc_type: str, old: str, new: str) -> str:
    text = _sample(doc_type)
    assert old in text
    return text.replace(old, new)


def test_unknown_title_is_an_error():
    text = _replace("booking_confirmation", "BOOKING CONFIRMATION", "BOOKING NOTE")
    with pytest.raises(ParseError, match="unknown document title 'BOOKING NOTE'"):
        parse_document(text, "SHP-901")


def test_empty_text_is_an_error():
    with pytest.raises(ParseError, match="no title"):
        parse_document("\n  \n", "SHP-901")


def test_title_is_the_first_non_blank_line():
    doc = parse_document("\n\n" + _sample("sales_contract"), "SHP-901")
    assert doc == EXPECTED[m.DOC_SALES_CONTRACT]


def test_missing_required_field_names_the_field_and_type():
    text = _replace("booking_confirmation", "ETD: 14 NOV 2026\n", "")
    with pytest.raises(ParseError, match="booking_confirmation.*'etd'"):
        parse_document(text, "SHP-901")


def test_missing_combined_line_names_its_first_field():
    text = _replace("shipping_instruction", "CNTR/SEAL: ZQXU4829133 / SL4471209\n", "")
    with pytest.raises(ParseError, match="shipping_instruction.*'container_no'"):
        parse_document(text, "SHP-901")


def test_missing_footer_field_is_an_error():
    text = _replace("packing_list", "Total Gross Weight: 20,115.50 KGS\n", "")
    with pytest.raises(ParseError, match="packing_list.*'gross_weight_kg'"):
        parse_document(text, "SHP-901")


@pytest.mark.parametrize(
    ("doc_type", "old", "new", "label"),
    [
        ("shipping_instruction", "ZQXU4829133 / SL4471209", "ZQXU4829133 SL4471209", "CNTR/SEAL"),
        ("draft_bl", "ZQXU 482913-3 / SL4471209", "A / B / C", "Container No./Seal No."),
        ("commercial_invoice", "USD 96,320.00", "USD96,320.00", "Total Amount"),
        ("commercial_invoice", "M/V PACIFIC HERON / 026E", "M/V PACIFIC HERON / ", "Vessel/Voyage"),
    ],
)
def test_bad_combined_line_names_the_label(doc_type, old, new, label):
    text = _replace(doc_type, old, new)
    with pytest.raises(ParseError, match=re.escape(repr(label))):
        parse_document(text, "SHP-901")


def test_table_row_with_wrong_cell_count_names_the_line_number():
    text = _replace("loading_tally", "850 | 8500.00 | 9265.50", "850 | 8500.00")
    with pytest.raises(ParseError, match=r"line 7\b.*4 cells"):
        parse_document(text, "SHP-901")


def test_table_row_with_non_integer_cartons_names_the_line_number():
    text = _replace("packing_list", "| 1000 |", "| 1000 CTNS |")
    with pytest.raises(ParseError, match=r"line 8\b.*'cartons'"):
        parse_document(text, "SHP-901")


def test_integer_cells_accept_thousands_separators():
    text = _replace("packing_list", "| 1000 |", "| 1,000 |")
    assert parse_document(text, "SHP-901").lines[0].cartons == 1000


def test_integer_cells_reject_misplaced_separators():
    text = _replace("packing_list", "| 1000 |", "| 10,00 |")
    with pytest.raises(ParseError, match="'cartons'"):
        parse_document(text, "SHP-901")


def test_missing_table_header_is_an_error():
    text = _replace("loading_tally", "Item | Product | Cartons | Net kg | Gross kg\n", "")
    with pytest.raises(ParseError, match="loading_tally.*table header"):
        parse_document(text, "SHP-901")


def test_misspelt_table_header_is_an_error():
    text = _replace("loading_tally", "| Net kg |", "| Net KG |")
    with pytest.raises(ParseError, match="table header"):
        parse_document(text, "SHP-901")


def test_field_stated_twice_is_an_error():
    text = _sample("container_seal_notice") + "Seal Number: SL0000001\n"
    with pytest.raises(ParseError, match="'seal_no'.*twice"):
        parse_document(text, "SHP-901")


def test_unknown_label_is_a_warning_not_an_error():
    text = _replace(
        "booking_confirmation", "Voyage: 026E\n", "Voyage: 026E\nRemarks: keep at -18 C\n"
    )
    doc, problems = parse_with_warnings(text, "SHP-901")
    assert doc == EXPECTED[m.DOC_BOOKING_CONFIRMATION]
    assert len(problems) == 1
    assert "line 7" in problems[0] and "Remarks" in problems[0]
    assert "booking_confirmation" in problems[0]


def test_parse_document_emits_each_warning():
    text = _sample("health_certificate") + "Remarks: none\nfree text without a label\n"
    with pytest.warns(ParseWarning) as caught:
        doc = parse_document(text, "SHP-901")
    assert doc == EXPECTED[m.DOC_HEALTH_CERTIFICATE]
    messages = [str(w.message) for w in caught]
    assert len(messages) == 2
    assert "Remarks" in messages[0] and "free text without a label" in messages[1]


def test_table_row_in_a_document_without_a_table_is_a_warning():
    text = _sample("container_seal_notice") + "\n1 | FROZEN SHRIMP | 10 | 1.00 | 2.00\n"
    _, problems = parse_with_warnings(text, "SHP-901")
    assert len(problems) == 1 and "FROZEN SHRIMP" in problems[0]


def test_raw_values_are_kept_apart_from_surrounding_whitespace():
    text = _replace(
        "booking_confirmation", "Vessel: PACIFIC HERON", "  Vessel :   PACIFIC  HERON  "
    )
    text = text.replace("Voyage: 026E", "Voyage: 026E\t")
    doc = parse_document(text, "SHP-901")
    assert doc.fields["vessel"] == "PACIFIC  HERON"
    assert doc.fields["voyage"] == "026E"
    assert doc.fields["etd"] == "14 NOV 2026"


def test_value_containing_the_label_separator_is_split_at_the_first_one():
    text = _replace("sales_contract", "Commodity: Frozen", "Commodity: Grade: Frozen")
    assert parse_document(text, "SHP-901").fields["goods_description"] == (
        "Grade: Frozen Pangasius Fillets And Breaded Shrimp"
    )


# --- Generated corpus (WP 1A) and round trip (WP 1A + 1B) ------------------------------------

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ERRORS_JSON = FIXTURES / "expected" / "errors.json"

#: Line-table column that adds up to each total field.
_LINE_COLUMN_OF_TOTAL = {
    "total_cartons": "cartons",
    "net_weight_kg": "net_kg",
    "gross_weight_kg": "gross_kg",
}


def _generated_documents() -> list[ParsedDocument]:
    """Every document of ``generate.build_shipments()``, by shipment, in SPEC 6.2 order."""
    docs = [doc for ref_docs in generate.build_shipments().values() for doc in ref_docs]
    assert len(docs) == 54
    return docs


def _line_facts(ref: str) -> list[dict[str, object]]:
    """The generator's canonical line items of ``ref``, before any planted error."""
    return generate.shipment_lines()[ref]


def _normalised_line(line: ParsedLine) -> dict[str, object]:
    return {
        "no": line.no,
        "description": normalize("goods_description", line.description),
        "cartons": line.cartons,
        "net_kg": normalize("net_weight_kg", line.net_kg),
        "gross_kg": normalize("gross_weight_kg", line.gross_kg),
    }


def _planted() -> tuple[dict[tuple[str, str, str], str], set[tuple[str, str, int, str]]]:
    """What ``fixtures/expected/errors.json`` moves away from the generator's facts.

    Returns the field norms the planted values must have, keyed by (ref, type, field), and the
    line cells to leave out, as (ref, type, line no, column). C2 is one document's value. C4 is
    an invalid container number in the shipment's facts, so every document states it. C3 is one
    line cell; the stated total keeps its fact.
    """
    errors = json.loads(ERRORS_JSON.read_text(encoding="utf-8"))["errors"]
    norms: dict[tuple[str, str, str], str] = {}
    cells: set[tuple[str, str, int, str]] = set()
    for e in errors:
        ref, check, doc_type, field = e["shipment"], e["check"], e["document_type"], e["field"]
        if check == m.CHECK_C2:
            norms[(ref, doc_type, field)] = normalize(field, e["says"])
        elif check == m.CHECK_C4:
            for t in m.DOCUMENT_TYPES:
                if field in labels.fields_of(t):
                    norms[(ref, t, field)] = normalize(field, e["says"])
        elif check == m.CHECK_C3:
            assert isinstance(e.get("line"), int), f"C3 error without a line number: {e}"
            cells.add((ref, doc_type, e["line"], _LINE_COLUMN_OF_TOTAL[field]))
        else:
            pytest.fail(f"errors.json: no round-trip rule for check {check!r}: {e}")
    return norms, cells


def test_every_generated_shipment_document_parses_without_warnings():
    shipments = FIXTURES / "shipments"
    paths = sorted(shipments.glob("*/*.txt"))
    assert len(paths) == 54
    for path in paths:
        text = path.read_text(encoding="utf-8")
        doc, problems = parse_with_warnings(text, path.parent.name)
        assert problems == [], path
        assert parse_file(path) == doc
    for folder in sorted(p for p in shipments.iterdir() if p.is_dir()):
        assert [d.type for d in parse_shipment(folder)] == list(m.DOCUMENT_TYPES), folder


def test_every_change_document_parses():
    paths = sorted((FIXTURES / "changes").glob("*.txt"))
    assert len(paths) == 3
    for path in paths:
        ref, _, doc_type = path.stem.partition(".")
        doc, problems = parse_with_warnings(path.read_text(encoding="utf-8"), ref)
        assert problems == [], path
        assert (doc.shipment_ref, doc.type, doc.role) == (ref, doc_type, m.ROLE_SOURCE), path


def test_round_trip_render_then_parse_gives_the_model_back():
    for doc in _generated_documents():
        text = generate.render_document(doc)
        parsed, problems = parse_with_warnings(text, doc.shipment_ref)
        assert problems == [], (doc.shipment_ref, doc.type)
        assert parsed == doc, (doc.shipment_ref, doc.type)


def test_round_trip_normalises_to_the_generator_facts():
    facts = generate.shipment_facts()
    planted_norms, skipped_cells = _planted()
    used_norms: set[tuple[str, str, str]] = set()
    used_cells: set[tuple[str, str, int, str]] = set()
    for doc in _generated_documents():
        ref, where = doc.shipment_ref, (doc.shipment_ref, doc.type)
        parsed = parse_document(generate.render_document(doc), ref)

        assert set(parsed.fields) == set(labels.fields_of(doc.type)), where
        want = {}
        for field in parsed.fields:
            key = (ref, doc.type, field)
            want[field] = planted_norms.get(key, facts[ref][field])
            used_norms.update({key} & planted_norms.keys())
        got = {f: normalize(f, raw) for f, raw in parsed.fields.items()}
        assert got == want, where

        want_lines = _line_facts(ref) if labels.LAYOUTS[doc.type].table is not None else []
        got_lines = [_normalised_line(line) for line in parsed.lines]
        assert len(got_lines) == len(want_lines), where
        for want_line, got_line in zip(want_lines, got_lines):
            for column in list(want_line):
                cell = (ref, doc.type, want_line["no"], column)
                if cell in skipped_cells:
                    used_cells.add(cell)
                    del want_line[column], got_line[column]
            assert got_line == want_line, where

    assert used_norms == set(planted_norms), "errors.json names a value no document states"
    assert used_cells == skipped_cells, "errors.json names a line cell no document has"
