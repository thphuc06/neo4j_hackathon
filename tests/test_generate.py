"""Fixture generator (SPEC 6.1-6.4, 10.1; PLAN WP 1A) and ``labels.render_value``."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from shipset import generate, labels, lineage
from shipset import models as m
from shipset.normalize import iso6346_valid, normalize

CLEAN = ("SHP-001", "SHP-002", "SHP-004", "SHP-006")


def _doc(model, ref, doc_type):
    return next(d for d in model[ref] if d.type == doc_type)


# Docstring examples of labels.py: (format id, norm, raw). Independent source of truth.
RENDER_EXAMPLES = [
    ("ident", "SL0098123", "SL0098123"),
    ("container_compact", "ABCU1234567", "ABCU1234567"),
    ("container_spaced", "ABCU1234567", "ABCU 123456-7"),
    ("container_dashed", "ABCU1234567", "ABCU-123456-7"),
    ("int_plain", "1200", "1200"),
    ("int_ctns", "1200", "1,200 CTNS"),
    ("int_cartons", "1200", "1200 CARTONS"),
    ("kg_plain", "24500.00", "24500.00"),
    ("kg_comma", "24500.00", "24,500.00"),
    ("kg_kgs", "24500.00", "24,500.00 KGS"),
    ("kg_kg", "24500.50", "24500.5 kg"),
    ("kg_kg", "24500.00", "24500 kg"),
    ("kg_kg", "24500.25", "24500.25 kg"),
    ("kg_3", "24500.00", "24,500.000 KG"),
    ("amount", "125400.00", "125,400.00"),
    ("date_iso", "2026-12-05", "2026-12-05"),
    ("date_dmy", "2026-12-05", "05 DEC 2026"),
    ("date_mdy", "2026-12-05", "Dec 05, 2026"),
    ("name_upper_short", "SAIGON BLUE SEAFOOD COMPANY LIMITED", "SAIGON BLUE SEAFOOD CO., LTD."),
    ("name_upper_short", "DELTA PEARL JOINT STOCK COMPANY", "DELTA PEARL JSC"),
    ("name_upper_short", "HARBOUR FOODS PRIVATE LIMITED", "HARBOUR FOODS PTE. LTD."),
    ("name_upper_short", "NORTH FOODS LIMITED", "NORTH FOODS LTD."),
    ("name_upper_short", "BLUE FOODS INCORPORATED", "BLUE FOODS INC."),
    ("name_upper_short", "OCEAN FOODS CORPORATION", "OCEAN FOODS CORP."),
    ("name_upper_long", "SAIGON BLUE COMPANY LIMITED", "SAIGON BLUE COMPANY LIMITED"),
    ("name_title_long", "SAIGON BLUE COMPANY LIMITED", "Saigon Blue Company Limited"),
    ("vessel_upper", "SEA LOTUS", "SEA LOTUS"),
    ("vessel_mv", "SEA LOTUS", "M/V SEA LOTUS"),
    ("vessel_title", "SEA LOTUS", "Sea Lotus"),
    ("text_upper", "FROZEN PANGASIUS FILLETS", "FROZEN PANGASIUS FILLETS"),
    ("text_title", "FROZEN PANGASIUS FILLETS", "Frozen Pangasius Fillets"),
    ("port_locode", "VNSGN", "VNSGN"),
    ("port_name_country", "VNSGN", "HO CHI MINH CITY, VIETNAM"),
    ("port_name_title", "VNSGN", "Ho Chi Minh City"),
    ("port_name_locode", "VNSGN", "Ho Chi Minh City (VNSGN)"),
]


@pytest.mark.parametrize(("fmt", "norm", "raw"), RENDER_EXAMPLES)
def test_render_value_matches_the_documented_examples(fmt, norm, raw):
    assert labels.render_value(fmt, norm) == raw


def test_every_format_has_a_documented_example():
    assert {fmt for fmt, _, _ in RENDER_EXAMPLES} == set(labels.FORMATS)


def test_render_value_rejects_an_unknown_format():
    with pytest.raises(KeyError):
        labels.render_value("roman_numerals", "12")


# --- The generator model -------------------------------------------------------------------


def test_model_has_six_shipments_of_nine_documents_in_spec_order():
    model = generate.build_shipments()
    assert list(model) == ["SHP-001", "SHP-002", "SHP-003", "SHP-004", "SHP-005", "SHP-006"]
    for ref, docs in model.items():
        assert [d.type for d in docs] == list(m.DOCUMENT_TYPES)
        for d in docs:
            assert d.shipment_ref == ref
            assert d.role == m.DOCUMENT_ROLE_BY_TYPE[d.type]
            assert d.title == labels.LAYOUTS[d.type].title
            assert list(d.fields) == list(labels.fields_of(d.type))


def test_only_tally_and_packing_list_have_lines():
    for docs in generate.build_shipments().values():
        for d in docs:
            has_lines = d.type in (m.DOC_LOADING_TALLY, m.DOC_PACKING_LIST)
            assert bool(d.lines) == has_lines
            if has_lines:
                assert 2 <= len(d.lines) <= 4
                assert [line.no for line in d.lines] == list(range(1, len(d.lines) + 1))


@pytest.mark.parametrize("ref", CLEAN)
def test_clean_raw_values_are_the_facts_rendered_in_each_documents_format(ref):
    facts = generate.shipment_facts()[ref]
    for d in generate.build_shipments()[ref]:
        for field, raw in d.fields.items():
            assert raw == labels.render_value(labels.format_of(d.type, field), facts[field])


@pytest.mark.parametrize("ref", CLEAN)
def test_tally_lines_add_up_to_the_stated_totals(ref):
    facts = generate.shipment_facts()[ref]
    tally = _doc(generate.build_shipments(), ref, m.DOC_LOADING_TALLY)
    assert sum(line.cartons for line in tally.lines) == int(facts["total_cartons"])
    assert sum(Decimal(line.net_kg) for line in tally.lines) == Decimal(facts["net_weight_kg"])
    assert sum(Decimal(line.gross_kg) for line in tally.lines) == Decimal(facts["gross_weight_kg"])


def test_model_is_deterministic_and_seed_dependent():
    assert generate.build_shipments() == generate.build_shipments(seed=42)
    assert generate.shipment_facts() != generate.shipment_facts(seed=7)


#: Real container owner codes (BIC prefixes) of major carriers and lessors. Never use these.
REAL_OWNER_CODES = {
    "MSKU", "MRKU", "MAEU", "MSCU", "MEDU", "CMAU", "CGMU", "HLXU", "HLBU", "OOLU", "OOCU",
    "EGHU", "EMCU", "EISU", "TGHU", "TCLU", "TCNU", "TEMU", "TRLU", "TGBU", "CSQU", "CBHU",
    "CCLU", "COSU", "ONEU", "NYKU", "KKFU", "MOLU", "ZIMU", "ZCSU", "YMLU", "YMMU", "WHLU",
    "WHSU", "PCIU", "HDMU", "SUDU", "APLU", "APZU", "TTNU", "SEGU", "GESU", "BMOU", "FCIU",
    "CAIU", "DFSU", "SZLU", "TLLU", "UACU", "KMTU", "SITU", "RCLU", "GLDU",
}  # fmt: skip

#: A container number in any of the fixture formats: compact, spaced or dashed.
CONTAINER_NUMBER = re.compile(r"(?<![A-Z0-9])([A-Z]{3}U)[ -]?\d{6}-?\d(?![0-9])")

REPO = Path(__file__).resolve().parent.parent


def _owner_code_is_invented(code):
    return code[0] == "Z" and code[3] == "U" and code not in REAL_OWNER_CODES


def test_container_owner_codes_are_invented():
    for facts in generate.shipment_facts(count=200).values():
        assert _owner_code_is_invented(facts["container_no"][:4]), facts["container_no"]


@pytest.mark.parametrize("root", ["fixtures", "tests/data/parse"])
def test_every_container_number_in_the_text_files_has_an_invented_owner_code(root):
    found = []
    for path in sorted((REPO / root).rglob("*.txt")):
        for match in CONTAINER_NUMBER.finditer(path.read_text(encoding="utf-8")):
            found.append((path.relative_to(REPO).as_posix(), match.group(0)))
    assert found
    real = [(name, number) for name, number in found if not _owner_code_is_invented(number[:4])]
    assert real == []


# --- Rendering a document --------------------------------------------------------------------


def _hand_doc(doc_type, fields, lines=()):
    return m.ParsedDocument(
        shipment_ref="SHP-002",
        type=doc_type,
        role=m.DOCUMENT_ROLE_BY_TYPE[doc_type],
        title=labels.LAYOUTS[doc_type].title,
        fields=fields,
        lines=tuple(lines),
    )


def test_render_document_writes_header_table_and_footer_in_layout_order():
    doc = _hand_doc(
        m.DOC_PACKING_LIST,
        {
            "container_no": "ZJCU 123456-0",
            "seal_no": "RS12345678",
            "total_cartons": "1,200 CTNS",
            "net_weight_kg": "12,000.00 KGS",
            "gross_weight_kg": "12,980.00 KGS",
        },
        [
            m.ParsedLine(1, "FROZEN SQUID TUBES", 200, "2,000.00", "2,170.00"),
            m.ParsedLine(2, "FROZEN WHITELEG SHRIMP", 1000, "10,000.00", "10,810.00"),
        ],
    )
    assert generate.render_document(doc) == (
        "PACKING LIST\n"
        "\n"
        "Packing List No.: PL-SHP-002\n"
        "Container No.: ZJCU 123456-0\n"
        "Seal No.: RS12345678\n"
        "\n"
        "No. | Description | Cartons | Net Weight (KG) | Gross Weight (KG)\n"
        "1 | FROZEN SQUID TUBES | 200 | 2,000.00 | 2,170.00\n"
        "2 | FROZEN WHITELEG SHRIMP | 1000 | 10,000.00 | 10,810.00\n"
        "\n"
        "Total Cartons: 1,200 CTNS\n"
        "Total Net Weight: 12,000.00 KGS\n"
        "Total Gross Weight: 12,980.00 KGS\n"
    )


def test_render_document_joins_combined_lines_with_their_separator():
    doc = _hand_doc(
        m.DOC_HEALTH_CERTIFICATE,
        {
            "consignee": "Kestrel Bay Imports Incorporated",
            "goods_description": "Frozen Squid Tubes",
            "net_weight_kg": "2000 kg",
            "container_no": "ZJCU-123456-0",
            "seal_no": "RS12345678",
            "vessel": "M/V JADE HERON",
        },
    )
    assert generate.render_document(doc) == (
        "HEALTH CERTIFICATE\n"
        "\n"
        "Certificate No.: HC-SHP-002\n"
        "Consignee: Kestrel Bay Imports Incorporated\n"
        "Product: Frozen Squid Tubes\n"
        "Net Weight: 2000 kg\n"
        "Container No.: ZJCU-123456-0\n"
        "Seal No.: RS12345678\n"
        "Means of Transport: M/V JADE HERON\n"
    )
    invoice = generate.render_document(
        _hand_doc(
            m.DOC_COMMERCIAL_INVOICE,
            {f: f.upper() for f in labels.fields_of(m.DOC_COMMERCIAL_INVOICE)},
        )
    )
    assert "\nVessel/Voyage: VESSEL / VOYAGE\n" in invoice
    assert "\nContainer/Seal: CONTAINER_NO / SEAL_NO\n" in invoice
    assert "\nTotal Amount: CURRENCY INVOICE_AMOUNT\n" in invoice
    assert "\r" not in invoice


def test_informational_lines_are_derived_from_the_shipment_ref():
    booking = generate.render_document(
        _hand_doc(
            m.DOC_BOOKING_CONFIRMATION,
            {f: "X" for f in labels.fields_of(m.DOC_BOOKING_CONFIRMATION)},
        )
    )
    assert booking.splitlines()[2] == "Carrier: JADE CURRENT SHIPPING CO., LTD."
    tally = generate.render_document(
        _hand_doc(m.DOC_LOADING_TALLY, {f: "1" for f in labels.fields_of(m.DOC_LOADING_TALLY)})
    )
    assert tally.splitlines()[2] == "Tally Clerk: Clerk TC-02"


# --- Planted errors and ground truth ---------------------------------------------------------

PLANTED = [
    ("SHP-003", "C2", "commercial_invoice", "net_weight_kg"),
    ("SHP-003", "C3", "packing_list", "gross_weight_kg"),
    ("SHP-005", "C2", "draft_bl", "voyage"),
    ("SHP-005", "C4", "container_seal_notice", "container_no"),
]


@pytest.fixture(scope="module")
def fixtures_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("fixtures")
    generate.generate_fixtures(out)
    return out


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _diff(planted_docs, clean_docs):
    fields, lines = set(), set()
    for p, c in zip(planted_docs, clean_docs):
        fields |= {(p.type, f) for f in p.fields if p.fields[f] != c.fields[f]}
        for pl, cl in zip(p.lines, c.lines):
            for attr in ("description", "cartons", "net_kg", "gross_kg"):
                if getattr(pl, attr) != getattr(cl, attr):
                    lines.add((p.type, pl.no, attr))
    return fields, lines


def test_errors_json_lists_exactly_the_planted_errors(fixtures_dir):
    data = _load(fixtures_dir / "expected" / "errors.json")
    assert data["seed"] == 42
    assert data["clean_shipments"] == list(CLEAN)
    keys = [(e["shipment"], e["check"], e["document_type"], e["field"]) for e in data["errors"]]
    assert keys == PLANTED
    lines = [(e["check"], e["line"]) for e in data["errors"]]
    assert lines == [("C2", None), ("C3", 2), ("C2", None), ("C4", None)]


def test_each_planted_error_touches_one_value_or_line_and_nothing_else():
    planted = generate.build_shipments()
    clean = generate.build_shipments(planted=False)
    for ref in CLEAN:
        assert planted[ref] == clean[ref]
    fields, lines = _diff(planted["SHP-003"], clean["SHP-003"])
    assert fields == {("commercial_invoice", "net_weight_kg")}
    assert len(lines) == 1
    assert next(iter(lines))[0::2] == ("packing_list", "gross_kg")
    fields, lines = _diff(planted["SHP-005"], clean["SHP-005"])
    container_docs = {t for t in m.DOCUMENT_TYPES if "container_no" in labels.fields_of(t)}
    assert fields == {("draft_bl", "voyage")} | {(t, "container_no") for t in container_docs}
    assert lines == set()


def test_planted_says_and_expected_are_raw_strings_of_that_document(fixtures_dir):
    model = generate.build_shipments()
    clean = generate.build_shipments(planted=False)
    errors = _load(fixtures_dir / "expected" / "errors.json")["errors"]
    by_key = {(e["shipment"], e["check"]): e for e in errors}

    for ref, check in (("SHP-003", "C2"), ("SHP-005", "C2")):
        e = by_key[(ref, check)]
        assert e["says"] == _doc(model, ref, e["document_type"]).fields[e["field"]]
        assert e["expected"] == _doc(clean, ref, e["document_type"]).fields[e["field"]]
        assert normalize(e["field"], e["says"]) != normalize(e["field"], e["expected"])

    # SPEC 7.6 reporting rules: a C3 finding is about the stated total; expected is null.
    e = by_key[("SHP-003", "C3")]
    assert e["says"] == "17,561.00 KGS"
    assert e["expected"] is None
    assert e["line"] == 2
    packing = _doc(model, "SHP-003", m.DOC_PACKING_LIST)
    assert e["says"] == packing.fields["gross_weight_kg"]
    text = (fixtures_dir / "shipments" / "SHP-003" / "packing_list.txt").read_text("utf-8")
    assert f"Total Gross Weight: {e['says']}\n" in text
    lines_sum = sum(Decimal(line.gross_kg.replace(",", "")) for line in packing.lines)
    assert normalize("gross_weight_kg", e["says"]) != f"{lines_sum:.2f}"
    tally = _doc(model, "SHP-003", m.DOC_LOADING_TALLY)
    assert normalize("gross_weight_kg", e["says"]) == tally.fields["gross_weight_kg"]
    differing = [
        p.no
        for p, t in zip(packing.lines, tally.lines)
        if normalize("gross_weight_kg", p.gross_kg) != t.gross_kg
    ]
    assert differing == [e["line"]]

    e = by_key[("SHP-005", "C4")]
    assert e["expected"] is None
    assert e["says"] == _doc(model, "SHP-005", e["document_type"]).fields["container_no"]


def test_planted_voyage_is_a_swap_of_two_adjacent_digits_of_the_real_one(fixtures_dir):
    errors = _load(fixtures_dir / "expected" / "errors.json")["errors"]
    e = next(e for e in errors if (e["shipment"], e["check"]) == ("SHP-005", "C2"))
    assert (e["expected"], e["says"]) == ("V104E", "V140E")
    says, real = e["says"], e["expected"]
    diff = [i for i, (a, b) in enumerate(zip(says, real)) if a != b]
    assert len(says) == len(real) and len(diff) == 2 and diff[1] == diff[0] + 1
    assert says[diff[0]] == real[diff[1]] and says[diff[1]] == real[diff[0]]
    assert says[diff[0]].isdigit() and says[diff[1]].isdigit()


def _planted_voyage(seed):
    docs = generate.build_shipments(seed=seed)["SHP-005"]
    real = generate.shipment_facts(seed=seed)["SHP-005"]["voyage"]
    return real, _doc({"SHP-005": docs}, "SHP-005", m.DOC_DRAFT_BL).fields["voyage"]


def test_planted_voyage_swaps_another_pair_when_the_last_digits_are_equal():
    assert _planted_voyage(12) == ("V155W", "V515W")


def test_planted_voyage_mistypes_the_last_digit_when_every_digit_is_the_same():
    assert _planted_voyage(38) == ("V777E", "V778E")


def test_every_container_number_is_valid_except_the_planted_one():
    model = generate.build_shipments()
    for ref, docs in model.items():
        for d in docs:
            if "container_no" in d.fields:
                valid = iso6346_valid(normalize("container_no", d.fields["container_no"]))
                assert valid == (ref != "SHP-005"), (ref, d.type)
    for facts in generate.shipment_facts(count=200).values():
        assert iso6346_valid(facts["container_no"])


def _iso6346_remainder(first10):
    values, v = {}, 10
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        v += v % 11 == 0
        values[letter] = v
        v += 1
    return sum((values.get(c) or int(c)) * 2**i for i, c in enumerate(first10)) % 11


def test_iso6346_remainder_helper_matches_a_known_number():
    assert _iso6346_remainder("CSQU305438") == 3  # the ISO 6346 worked example CSQU3054383


def test_no_container_serial_has_check_remainder_10():
    for facts in generate.shipment_facts(count=200).values():
        assert _iso6346_remainder(facts["container_no"][:10]) != 10


# --- Change scenarios ------------------------------------------------------------------------

CHANGES = [
    ("SHP-001", "container_seal_notice", ["seal_no"]),
    ("SHP-002", "booking_confirmation", ["vessel", "voyage"]),
    ("SHP-004", "loading_tally", ["gross_weight_kg", "net_weight_kg", "total_cartons"]),
]


def test_changes_json_describes_the_three_scenarios(fixtures_dir):
    data = _load(fixtures_dir / "expected" / "changes.json")
    assert data["seed"] == 42
    got = [
        (c["shipment"], c["document_type"], [f["field"] for f in c["changed_fields"]])
        for c in data["changes"]
    ]
    assert got == CHANGES
    model = generate.build_shipments()
    for c in data["changes"]:
        assert c["file"] == f"changes/{c['shipment']}.{c['document_type']}.txt"
        original = _doc(model, c["shipment"], c["document_type"])
        for f in c["changed_fields"]:
            assert f["old"] == original.fields[f["field"]]
            assert normalize(f["field"], f["old"]) != normalize(f["field"], f["new"])


def test_change_files_differ_from_the_original_only_in_the_changed_values(fixtures_dir):
    data = _load(fixtures_dir / "expected" / "changes.json")
    for c in data["changes"]:
        new = (fixtures_dir / c["file"]).read_text(encoding="utf-8").split("\n")
        old_path = fixtures_dir / "shipments" / c["shipment"] / f"{c['document_type']}.txt"
        old = old_path.read_text(encoding="utf-8").split("\n")
        assert len(new) == len(old)
        changed = [(o, n) for o, n in zip(old, new) if o != n]
        layout = labels.LAYOUTS[c["document_type"]]
        label = {f: e.label for e in labels.labelled_lines(c["document_type"]) for f in e.fields}
        expected_lines = {
            (f"{label[f['field']]}: {f['old']}", f"{label[f['field']]}: {f['new']}")
            for f in c["changed_fields"]
        }
        labelled = {pair for pair in changed if ": " in pair[0]}
        assert labelled == expected_lines
        rows = [pair for pair in changed if ": " not in pair[0]]
        assert len(rows) == (1 if layout.table else 0)


def test_stale_sets_are_the_lineage_downstream_of_the_changed_fields(fixtures_dir):
    for c in _load(fixtures_dir / "expected" / "changes.json")["changes"]:
        expected = sorted(
            {
                pair
                for f in c["changed_fields"]
                for pair in lineage.downstream_of(c["document_type"], f["field"])
            }
        )
        assert expected
        assert [(s["document_type"], s["field"]) for s in c["stale"]] == expected


def _change(fixtures_dir, ref):
    changes = _load(fixtures_dir / "expected" / "changes.json")["changes"]
    return next(c for c in changes if c["shipment"] == ref)


@pytest.mark.parametrize("ref", ["SHP-001", "SHP-002"])
def test_a_change_without_line_edits_lists_no_changed_or_stale_lines(fixtures_dir, ref):
    c = _change(fixtures_dir, ref)
    assert (c["changed_lines"], c["stale_lines"]) == ([], [])


def test_shp004_lists_the_changed_tally_line_in_the_tallys_own_format(fixtures_dir):
    # SPEC 6.4: the SHP-004 tally change adds 40 cartons to line 1 (see the change file).
    assert _change(fixtures_dir, "SHP-004")["changed_lines"] == [
        {
            "document_type": "loading_tally",
            "no": 1,
            "old": {"cartons": 120, "net_kg": "1200.00", "gross_kg": "1290.00"},
            "new": {"cartons": 160, "net_kg": "1600.00", "gross_kg": "1720.00"},
        }
    ]
    text = (fixtures_dir / "changes" / "SHP-004.loading_tally.txt").read_text("utf-8")
    assert "\n1 | Frozen Snakehead Fillets | 160 | 1600.00 | 1720.00\n" in text


def test_shp004_lists_the_packing_list_line_that_becomes_stale(fixtures_dir):
    # SPEC 7.7: packing-list totals aggregate the tally lines (lineage.AGGREGATE).
    assert _change(fixtures_dir, "SHP-004")["stale_lines"] == [
        {"document_type": "packing_list", "no": 1}
    ]


# --- Files -----------------------------------------------------------------------------------


def _tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_fixture_tree_has_54_documents_3_changes_and_2_expected_files(fixtures_dir):
    tree = _tree(fixtures_dir)
    shipments = [p for p in tree if p.startswith("shipments/")]
    assert len(shipments) == 54
    assert sorted({p.split("/")[1] for p in shipments}) == [f"SHP-00{n}" for n in range(1, 7)]
    assert {p.split("/")[2] for p in shipments} == {f"{t}.txt" for t in m.DOCUMENT_TYPES}
    assert sorted(p for p in tree if p.startswith("changes/")) == [
        f"changes/{ref}.{t}.txt" for ref, t, _ in CHANGES
    ]
    assert sorted(p for p in tree if p.startswith("expected/")) == [
        "expected/changes.json",
        "expected/errors.json",
    ]
    assert len(tree) == 59


def test_generate_fixtures_returns_every_path_it_writes(tmp_path):
    paths = generate.generate_fixtures(tmp_path)
    assert sorted(p.relative_to(tmp_path).as_posix() for p in paths) == sorted(_tree(tmp_path))


def test_two_runs_give_byte_identical_trees(tmp_path):
    generate.generate_fixtures(tmp_path / "a")
    generate.generate_fixtures(tmp_path / "b")
    assert _tree(tmp_path / "a") == _tree(tmp_path / "b")


def test_files_are_utf8_with_lf_endings_and_a_trailing_newline(fixtures_dir):
    for name, data in _tree(fixtures_dir).items():
        text = data.decode("utf-8")
        assert "\r" not in text, name
        assert text.endswith("\n") and not text.endswith("\n\n"), name
        if name.endswith(".json"):
            assert text == json.dumps(json.loads(text), indent=2, sort_keys=True) + "\n"


def test_document_text_is_the_rendered_model(fixtures_dir):
    for ref, docs in generate.build_shipments().items():
        for d in docs:
            path = fixtures_dir / "shipments" / ref / f"{d.type}.txt"
            assert path.read_text(encoding="utf-8") == generate.render_document(d)


# Hand-written Phase 7 fixtures that the generator does not produce (SPEC §7.12, §10.5).
HAND_WRITTEN = ("emails/", "ask_eval.json")


def test_repo_fixtures_equal_a_fresh_run(fixtures_dir):
    repo = Path(__file__).resolve().parent.parent / "fixtures"
    generated = {k: v for k, v in _tree(repo).items() if not k.startswith(HAND_WRITTEN)}
    assert generated == _tree(fixtures_dir)


def test_scale_set_writes_clean_shipments_only(tmp_path):
    paths = generate.generate_scale_set(tmp_path, shipments=12)
    assert len(paths) == 12 * 9
    assert sorted(_tree(tmp_path)) == sorted(p.relative_to(tmp_path).as_posix() for p in paths)
    clean = generate.build_shipments(count=12, planted=False)
    text = (tmp_path / "shipments" / "SHP-005" / "draft_bl.txt").read_text(encoding="utf-8")
    assert text == generate.render_document(_doc(clean, "SHP-005", m.DOC_DRAFT_BL))


# --- Normalisation: invariant, realistic variation, invented names --------------------------


def test_render_then_normalize_returns_the_norm_for_every_layout_field():
    used = {(t, f, labels.format_of(t, f)) for t in labels.LAYOUTS for f in labels.fields_of(t)}
    for facts in generate.shipment_facts(count=200).values():
        for doc_type, field, fmt in sorted(used):
            norm = facts[field]
            assert normalize(field, labels.render_value(fmt, norm)) == norm, (doc_type, field)


def test_line_cells_round_trip_and_agree_between_tally_and_packing_list():
    columns = {"description": "goods_description", "net_kg": "net_weight_kg"}
    columns["gross_kg"] = "gross_weight_kg"
    model = generate.build_shipments(count=200, planted=False)
    for docs in model.values():
        norms = []
        for doc_type in (m.DOC_LOADING_TALLY, m.DOC_PACKING_LIST):
            table = labels.LAYOUTS[doc_type].table
            fmt = dict(zip(table.columns, table.formats))
            doc = _doc(model, docs[0].shipment_ref, doc_type)
            rows = []
            for line in doc.lines:
                row = [line.cartons]
                for attr, field in columns.items():
                    raw = getattr(line, attr)
                    norm = normalize(field, raw)
                    assert labels.render_value(fmt[attr], norm) == raw
                    row.append(norm)
                rows.append(row)
            norms.append(rows)
        assert norms[0] == norms[1]


@pytest.mark.parametrize("ref", CLEAN)
def test_a_clean_shipment_states_one_norm_per_field(ref):
    docs = generate.build_shipments()[ref]
    norms = {}
    for d in docs:
        for field, raw in d.fields.items():
            norms.setdefault(field, set()).add(normalize(field, raw))
    assert all(len(values) == 1 for values in norms.values())
    assert set(norms) == set(m.CANONICAL_FIELDS)


def test_at_least_four_fields_differ_in_raw_text_but_normalise_equal():
    docs = generate.build_shipments()["SHP-001"]
    raws, norms = {}, {}
    for d in docs:
        for field, raw in d.fields.items():
            raws.setdefault(field, set()).add(raw)
            norms.setdefault(field, set()).add(normalize(field, raw))
    varied = [f for f in raws if len(raws[f]) > 1 and len(norms[f]) == 1]
    assert len(varied) >= 4, varied


def test_every_party_carrier_and_vessel_comes_from_the_invented_lists(fixtures_dir):
    allowed = {
        "shipper": set(generate.SHIPPERS),
        "consignee": set(generate.BUYERS),
        "notify_party": set(generate.NOTIFY_PARTIES),
        "vessel": set(generate.VESSELS),
    }
    carriers = {c.name for c in generate.CARRIERS}
    models = [generate.build_shipments(), generate.build_shipments(count=200, planted=False)]
    for model in models:
        for docs in model.values():
            for d in docs:
                for field, names in allowed.items():
                    if field in d.fields:
                        assert normalize(field, d.fields[field]) in names, (d.type, field)
    for path in (fixtures_dir / "shipments").rglob("booking_confirmation.txt"):
        line = path.read_text(encoding="utf-8").splitlines()[2]
        label, _, value = line.partition(": ")
        assert label == "Carrier"
        assert normalize("shipper", value) in carriers


#: Major ocean carriers, freight forwarders and seafood exporters. None may appear in test data.
REAL_NAMES = (
    # Ocean carriers
    "MAERSK", "MSC", "MEDITERRANEAN SHIPPING", "CMA CGM", "COSCO", "HAPAG", "EVERGREEN",
    "ONE", "OCEAN NETWORK EXPRESS", "HMM", "HYUNDAI MERCHANT MARINE", "YANG MING", "ZIM",
    "WAN HAI", "PIL", "PACIFIC INTERNATIONAL LINES", "OOCL", "APL", "HAMBURG SUD", "ANL",
    "SEALAND", "KMTC", "SITC", "X-PRESS FEEDERS", "MATSON", "NYK", "K LINE", "MITSUI",
    "SAMUDERA", "TS LINES", "RCL", "REGIONAL CONTAINER LINES", "GOLD STAR LINE", "UASC",
    "ARKAS", "CROWLEY", "VINALINES", "VIMC", "GEMADEPT", "VOSCO",
    # Freight forwarders and logistics groups
    "DHL", "KUEHNE", "SCHENKER", "DSV", "EXPEDITORS", "CEVA", "NIPPON EXPRESS", "DAMCO",
    "PANALPINA", "GEODIS", "BOLLORE", "ROBINSON", "FLEXPORT", "KERRY LOGISTICS", "YUSEN",
    "KINTETSU", "AGILITY", "SINOTRANS", "HELLMANN", "GEFCO", "DACHSER", "RHENUS", "FEDEX",
    "UPS", "TOLL GROUP", "VINAFCO", "TRANSIMEX", "SOTRANS", "SAFI",
    # Vietnamese seafood exporters
    "VINH HOAN", "MINH PHU",
)  # fmt: skip


def _real_name_pattern(name):
    """``name`` as a whole word, any case; spaces also match hyphens and runs of whitespace."""
    body = r"[\s-]+".join(re.escape(word) for word in name.split(" "))
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)


REAL_NAME_PATTERNS = [(name, _real_name_pattern(name)) for name in REAL_NAMES]


def test_real_name_patterns_match_whole_words_in_any_case():
    def hits(text):
        return [name for name, pattern in REAL_NAME_PATTERNS if pattern.search(text)]

    assert hits("Shipped by Msc on board") == ["MSC"]
    assert hits("HAPAG-LLOYD AG") == ["HAPAG"]
    assert hits("wan  hai lines") == ["WAN HAI"]
    assert hits("Carrier: one") == ["ONE"]
    assert hits("ZONE PILOT MSCU1234567 ZIMBABWE APLOMB") == []


def test_no_well_known_real_name_appears_in_any_fixture_or_test_data_file():
    files = [p for root in ("fixtures", "tests/data") for p in (REPO / root).rglob("*")]
    files = sorted(p for p in files if p.is_file())
    assert any(p.parent.name == "expected" for p in files)
    for path in files:
        text = path.read_text(encoding="utf-8")
        for name, pattern in REAL_NAME_PATTERNS:
            assert not pattern.search(text), (path.relative_to(REPO).as_posix(), name)
