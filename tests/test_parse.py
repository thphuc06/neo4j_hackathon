"""WP 1C: document parser (SPEC 6.3, 7.5)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from shipset import models as m
from shipset.models import ParsedDocument, ParsedLine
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
        {"container_no": "TSHU 482913-5", "seal_no": "SL4471209"},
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
            "container_no": "TSHU4829135",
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
            "container_no": "TSHU 482913-5",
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
            "container_no": "TSHU4829135",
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
            "container_no": "TSHU 482913-5",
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
            "container_no": "TSHU-482913-5",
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
    text = _replace("shipping_instruction", "CNTR/SEAL: TSHU4829135 / SL4471209\n", "")
    with pytest.raises(ParseError, match="shipping_instruction.*'container_no'"):
        parse_document(text, "SHP-901")


def test_missing_footer_field_is_an_error():
    text = _replace("packing_list", "Total Gross Weight: 20,115.50 KGS\n", "")
    with pytest.raises(ParseError, match="packing_list.*'gross_weight_kg'"):
        parse_document(text, "SHP-901")


@pytest.mark.parametrize(
    ("doc_type", "old", "new", "label"),
    [
        ("shipping_instruction", "TSHU4829135 / SL4471209", "TSHU4829135 SL4471209", "CNTR/SEAL"),
        ("draft_bl", "TSHU 482913-5 / SL4471209", "A / B / C", "Container No./Seal No."),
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


def _require_fixture_dir(name: str) -> Path:
    folder = FIXTURES / name
    if not folder.is_dir():
        pytest.skip(f"WP 1A: fixtures/{name}/ does not exist yet")
    return folder


def _generated_documents() -> list[ParsedDocument]:
    """Every document of ``generate.build_shipments()``, skipping while 1A is unfinished."""
    from shipset import generate

    build = getattr(generate, "build_shipments", None)
    if build is None:
        pytest.skip("WP 1A: shipset.generate.build_shipments does not exist yet")
    try:
        built = build()
    except NotImplementedError:
        pytest.skip("WP 1A: shipset.generate.build_shipments raises NotImplementedError")
    docs = list(_flatten(built))
    if not docs:
        pytest.fail("generate.build_shipments() returned no documents")
    return docs


def _flatten(built) -> list[ParsedDocument]:
    if isinstance(built, ParsedDocument):
        return [built]
    items = built.values() if isinstance(built, dict) else built
    return [doc for item in items for doc in _flatten(item)]


def _render(doc: ParsedDocument) -> str:
    from shipset import generate

    try:
        return generate.render_document(doc)
    except NotImplementedError:
        pytest.skip("WP 1A: shipset.generate.render_document raises NotImplementedError")


def test_every_generated_shipment_document_parses_without_warnings():
    shipments = _require_fixture_dir("shipments")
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
    changes = _require_fixture_dir("changes")
    paths = sorted(changes.glob("*.txt"))
    assert len(paths) == 3
    for path in paths:
        ref, _, doc_type = path.stem.partition(".")
        doc, problems = parse_with_warnings(path.read_text(encoding="utf-8"), ref)
        assert problems == [], path
        assert (doc.shipment_ref, doc.type, doc.role) == (ref, doc_type, m.ROLE_SOURCE), path


def test_round_trip_render_then_parse_gives_the_model_back():
    for doc in _generated_documents():
        text = _render(doc)
        parsed, problems = parse_with_warnings(text, doc.shipment_ref)
        assert problems == [], (doc.shipment_ref, doc.type)
        assert parsed == doc, (doc.shipment_ref, doc.type)


def test_round_trip_keeps_the_normalised_values():
    from shipset.normalize import normalize

    docs = _generated_documents()
    try:
        normalize("seal_no", "SL0098123")
    except NotImplementedError:
        pytest.skip("WP 1B: shipset.normalize.normalize raises NotImplementedError")
    for doc in docs:
        parsed = parse_document(_render(doc), doc.shipment_ref)
        model_norms = {f: normalize(f, raw) for f, raw in doc.fields.items()}
        parsed_norms = {f: normalize(f, raw) for f, raw in parsed.fields.items()}
        assert parsed_norms == model_norms, (doc.shipment_ref, doc.type)
