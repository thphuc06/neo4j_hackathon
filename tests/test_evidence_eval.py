"""Tests for the document generalization corpus and its scoring (work package 8C).

Nothing here calls the network or the Anthropic API.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from shipset import evidence_eval as ev
from shipset.normalize import iso6346_valid, normalize

ROOT = Path(__file__).resolve().parent.parent
VARIANTS = ROOT / "data" / "variants"


@pytest.fixture(scope="module")
def corpus() -> list:
    return ev.load_corpus(VARIANTS)


def by_name(corpus: list, name: str) -> dict:
    return next(d for d in corpus if d["name"] == name)


# ----------------------------------------------------------------------------- number parsing


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1,258.00", 1258.0),
        ("1.258,00", 1258.0),
        ("1 258,5", 1258.5),
        ("12.345", 12345.0),
        ("12,345", 12345.0),
        ("18.420,500", 18420.5),
        ("4,380.500", 4380.5),
        ("27615.000", 27615.0),
        ("44,092.5", 44092.5),
        ("21,35", 21.35),
        ("1.258.000", 1258000.0),
        ("0.500", 0.5),
        ("7", 7.0),
    ],
)
def test_parse_amount(raw: str, expected: float) -> None:
    assert ev.parse_amount(raw) == pytest.approx(expected)


@pytest.mark.parametrize("raw", ["", "abc", "1,2,x", "-5"])
def test_parse_amount_rejects_text(raw: str) -> None:
    with pytest.raises(ValueError):
        ev.parse_amount(raw)


@pytest.mark.parametrize(
    "amount, unit, kg",
    [
        ("100", "KGS", 100.0),
        ("21,35", "tấn", 21350.0),
        ("6.4", "Mt", 6400.0),
        ("41,226", "LBS", 18699.8),
        ("2", "tonnes", 2000.0),
    ],
)
def test_weight_to_kg(amount: str, unit: str, kg: float) -> None:
    assert ev.weight_to_kg(amount, unit) == pytest.approx(kg, abs=0.1)


def test_unknown_unit_is_rejected() -> None:
    with pytest.raises(ValueError):
        ev.weight_to_kg("5", "stone")


# ----------------------------------------------------------------------------- ground truth


def test_corpus_loads_and_covers_the_brief(corpus: list) -> None:
    synthetic = [d for d in corpus if d["template"] != "public"]
    assert len(synthetic) >= 10
    assert ev.check_corpus(corpus) == []
    assert len({d["name"] for d in corpus}) == len(corpus)
    covered = {f for d in synthetic for f in d["features"]}
    assert set(ev.REQUIRED_FEATURES) <= covered
    assert {d["document_type"] for d in synthetic} >= {
        "bill_of_lading", "packing_list", "vgm_declaration", "equipment_interchange_receipt",
        "customs_examination_report", "terminal_operations_email", "commercial_invoice",
        "shipping_instruction",
    }


def test_every_ground_truth_file_loads_on_its_own() -> None:
    files = sorted(VARIANTS.glob("*.json"))
    assert len(files) >= 12
    for path in files:
        if path.name == "public.json":
            assert len(ev.load_public(path)) >= 5
        else:
            assert ev.load_ground_truth(path)["name"] == path.stem


def test_exactly_one_wrong_check_digit_and_a_rejected_identifier(corpus: list) -> None:
    synthetic = [d for d in corpus if d["template"] != "public"]
    wrong = [(d["name"], c) for d in synthetic for c in ev._truth_containers(d)
             if not iso6346_valid(c)]
    assert wrong == [("eir-gate-in", "QKLU4582137")]
    eir = by_name(corpus, "eir-gate-in")
    assert eir["warnings"] == [{"container": "QKLU4582137", "code": "check_digit"}]
    si = by_name(corpus, "si-non-iso")
    assert si["rejected_identifiers"] == ["QKLC123456"]
    assert not ev._CONTAINER_SHAPE.fullmatch("QKLC123456")


def test_all_other_containers_are_valid_iso(corpus: list) -> None:
    for doc in corpus:
        for container in ev._truth_containers(doc):
            if container != "QKLU4582137":
                assert iso6346_valid(container), (doc["name"], container)


def test_synthetic_templates_contain_their_ground_truth(corpus: list) -> None:
    for doc in corpus:
        if doc["template"] == "public":
            continue
        html = (ev.TEMPLATES_ROOT / doc["template"]).read_text(encoding="utf-8")
        text = re.sub(r"[^A-Z0-9]", "", re.sub(r"<[^>]+>", " ", html).upper())
        assert "SPECIMEN" in html.upper() and "FICTITIOUS" in html.upper(), doc["name"]
        for row in doc["seals"]:
            assert normalize("container_no", row["container"]) in text, (doc["name"], row)
            assert normalize("seal_no", row["seal"]) in text, (doc["name"], row)
        for row in doc["weights"]:
            assert normalize("container_no", row["container"]) in text, (doc["name"], row)
        for ident in doc["rejected_identifiers"]:
            assert normalize("container_no", ident) in text, (doc["name"], ident)
        for ref in doc["references"]:
            assert re.sub(r"[^A-Z0-9]", "", ref["value"].upper()) in text, (doc["name"], ref)


def test_weight_raw_values_match_their_kilograms(corpus: list) -> None:
    for doc in corpus:
        for row in doc["weights"]:
            if row.get("raw_amount"):
                kg = ev.weight_to_kg(row["raw_amount"], row["unit"])
                assert abs(kg - row["kg"]) <= 1.0, (doc["name"], row)


def test_public_pages_match_the_recorded_cases(corpus: list) -> None:
    public = {d["name"]: d for d in corpus if d["template"] == "public"}
    neena = [public[n] for n in ("jnch-neena-bl", "jnch-neena-incident", "jnch-neena-followup")]
    assert [d["source"]["pages"] for d in neena] == [[106], [88], [90]]
    jnch = json.loads((ROOT / "data" / "jnch-3383103.json").read_text(encoding="utf-8"))
    records = {r["id"]: r for r in jnch["records"]}
    expected = {
        "jnch-neena-bl": records["bill-of-lading"]["seals"],
        "jnch-neena-incident": records["terminal-incident-report"]["observed_seals"],
        "jnch-neena-followup": records["terminal-follow-up"]["observed_seals"],
    }
    for name, seals in expected.items():
        got = {row["container"]: row["seal"] for row in public[name]["seals"]}
        assert got == seals, name
    easy = public["jnch-easysmart-panchanama"]
    assert easy["source"]["pages"] == [49, 50]
    assert easy["source"]["url"].endswith("Final%20SCN%20EASYSMART_RUDs.pdf")
    assert {(s["container"], s["seal"], s["party"]) for s in easy["seals"]} == {
        ("CMAU9491234", "4563361", "customs"), ("CMAU9491234", "R6339271", "carrier")}
    lta = public["lta-sample-bl"]
    assert lta["source"]["pages"] == [1]
    assert "SampleBL(label).pdf" in lta["source"]["url"]
    assert lta["rejected_identifiers"] == ["YMHC111111"]
    assert lta["references"] == [{"kind": "bill_of_lading", "value": "ABC/123-000"}]
    assert lta["shipment_total_kg"] == 1258
    ntsb = public["ntsb-draft-bl"]
    assert ntsb["weights_partial"] is True and len(ntsb["weights"]) <= 5
    audited = json.loads((ROOT / "data" / "ntsb-dca24fm023.json").read_text(encoding="utf-8"))
    audited_kg = {o["container_id"]: float(o["raw_amount"]) for o in audited["observations"]
                  if o["source_id"] == "ntsb-dca24fm023-bill-of-lading"}
    for row in ntsb["weights"]:
        assert audited_kg[row["container"]] == row["kg"]


def test_public_documents_hold_no_bytes() -> None:
    data = json.loads((VARIANTS / "public.json").read_text(encoding="utf-8"))
    assert all(spec["url"].startswith("https://") for spec in data["files"].values())
    assert max(path.stat().st_size for path in VARIANTS.glob("*.json")) < 20_000


def _doc(**changes) -> dict:
    base = {
        "name": "t", "template": "public", "document_type": "bill_of_lading", "references": [],
        "seals": [{"container": "XSHU1234565", "seal": "AB1234", "party": "carrier"}],
        "weights": [], "rejected_identifiers": [], "warnings": [], "notes": "x",
    }
    base.update(changes)
    return base


@pytest.mark.parametrize(
    "changes",
    [
        {"document_type": "invoice"},
        {"seals": [{"container": "XSHU1234560", "seal": "AB1", "party": None}]},
        {"seals": [{"container": "YMHC111111", "seal": "AB1", "party": None}]},
        {"seals": [{"container": "XSHU1234565", "seal": "AB1", "party": "owner"}]},
        {"rejected_identifiers": ["XSHU1234565"]},
        {"references": [{"kind": "po", "value": "1"}]},
        {"warnings": [{"container": "VNTU3456784", "code": "check_digit"}]},
        {"weights": [{"container": "XSHU1234565", "basis": "gross_cargo_weight", "kg": 5,
                      "scope": "container", "raw_amount": "9", "unit": "kg"}]},
        {"weights": [
            {"container": "XSHU1234565", "basis": "gross_cargo_weight", "kg": 5,
             "scope": "single_container_total"},
            {"container": "VNTU3456784", "basis": "gross_cargo_weight", "kg": 5,
             "scope": "container"}]},
        {"notes": ""},
        {"run": ["labels"]},
        {"template": "templates/nope.html"},
    ],
)
def test_validation_rejects_bad_truth(changes: dict) -> None:
    with pytest.raises(ev.GroundTruthError):
        ev.validate_ground_truth(_doc(**changes), where="t")


def test_validation_accepts_a_wrong_check_digit_only_with_its_warning() -> None:
    ok = _doc(
        seals=[{"container": "XSHU1234560", "seal": "AB1", "party": None}],
        warnings=[{"container": "XSHU1234560", "code": "check_digit"}],
    )
    assert ev.validate_ground_truth(ok, where="t")


def test_loader_reports_a_broken_file(tmp_path: Path) -> None:
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ev.GroundTruthError, match="broken.json"):
        ev.load_corpus(tmp_path)


def test_loader_requires_name_to_match_the_file(tmp_path: Path, corpus: list) -> None:
    doc = copy.deepcopy(by_name(corpus, "bl-column-table"))
    (tmp_path / "other.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ev.GroundTruthError, match="file name"):
        ev.load_ground_truth(tmp_path / "other.json")


def test_only_selects_documents(corpus: list) -> None:
    only = ev.load_corpus(VARIANTS, only="eir-gate-in, lta-sample-bl")
    assert [d["name"] for d in only] == ["eir-gate-in", "lta-sample-bl"]
    with pytest.raises(ev.GroundTruthError, match="No document named nope"):
        ev.load_corpus(VARIANTS, only="nope")


# ----------------------------------------------------------------------------- scoring: seals


def new_seal_answer() -> dict:
    return {
        "document_type": "bill_of_lading",
        "bill_of_lading": "NMLHCM250417",
        "references": [{"kind": "bill_of_lading", "value": "NML HCM 250417"},
                       {"kind": "booking", "value": "BK-88213"}],
        "observations": [
            {"container_no": "XSHU 2345671", "seal_no": "NM 774201", "seal_party": "carrier",
             "page": 1, "evidence": "e", "container": {"normalized": "XSHU2345671"},
             "warnings": []},
            {"container_no": "VNTU2345678", "seal_no": "NM774202", "seal_party": "carrier",
             "page": 1, "evidence": "e", "container": {"normalized": "VNTU2345678"},
             "warnings": []},
        ],
        "rejected": [],
    }


def old_seal_answer() -> dict:
    return {
        "document_type": "bill_of_lading",
        "bill_of_lading": "NMLHCM250417",
        "observations": [
            {"container_no": "XSHU2345671", "seal_no": "NM774201", "page": 1, "evidence": "e"},
            {"container_no": "VNTU2345678", "seal_no": "NM774202", "page": 1, "evidence": "e"},
        ],
    }


def test_seal_scoring_perfect_new_shape(corpus: list) -> None:
    truth = by_name(corpus, "bl-column-table")
    score = ev.score_seals(truth["seals"], new_seal_answer())
    assert (score["matched"], score["recall"], score["precision"]) == (2, 1.0, 1.0)
    assert score["clean"] and score["containers"]["recall"] == 1.0
    assert score["party"]["applicable"] is False


def test_seal_scoring_party_accuracy_and_loose_prefix(corpus: list) -> None:
    truth = by_name(corpus, "waybill-3x2-seals")
    answer = {"observations": [
        {"container_no": "ZPRU5001233", "seal_no": "CS 118820", "seal_party": "carrier"},
        {"container_no": "ZPRU5001233", "seal_no": "SH 55021", "seal_party": "carrier"},
        {"container_no": "ZPRU6119046", "seal_no": "118821", "seal_party": "carrier"},
        {"container_no": "ZPRU6119046", "seal_no": "SH55022", "seal_party": "shipper"},
    ]}
    score = ev.score_seals(truth["seals"], answer)
    assert score["matched"] == 4 and score["loose"] == 1
    assert score["recall"] == pytest.approx(4 / 6) and score["precision"] == 1.0
    assert score["party"]["scored"] == 4 and score["party"]["correct"] == 3
    assert score["party"]["wrong"][0]["expected"] == "shipper"
    assert {m["container"] for m in score["missed"]} == {"WBKU7002456"}


def test_seal_scoring_extra_rows_and_wrong_container(corpus: list) -> None:
    truth = by_name(corpus, "bl-column-table")
    answer = old_seal_answer()
    answer["observations"][1]["container_no"] = "VNTU2345679"
    answer["observations"].append(
        {"container_no": "XSHU2345671", "seal_no": "NM774201", "page": 1, "evidence": "dup"})
    score = ev.score_seals(truth["seals"], answer)
    assert score["matched"] == 1 and score["returned"] == 2 and not score["clean"]
    assert score["extra"] == [{"container": "VNTU2345679", "seal": "NM774202"}]
    assert score["missed"] == [{"container": "VNTU2345678", "seal": "NM774202"}]


def test_seal_scoring_empty_expectation(corpus: list) -> None:
    truth = by_name(corpus, "invoice-no-containers")
    clean = ev.score_seals(truth["seals"], {"observations": []})
    assert clean["clean"] and clean["recall"] is None and clean["precision"] is None
    wrong = ev.score_seals(truth["seals"], old_seal_answer())
    assert not wrong["clean"] and wrong["precision"] == 0.0


def test_old_shape_answer_reports_not_returned(corpus: list) -> None:
    truth = by_name(corpus, "waybill-3x2-seals")
    answer = {"document_type": "bill_of_lading", "bill_of_lading": "CSWB-0090417",
              "observations": [{"container_no": s["container"], "seal_no": s["seal"]}
                               for s in truth["seals"]]}
    score = ev.score_document(truth, seal_answer=answer)
    assert score["seals"]["clean"]
    assert score["seals"]["party"]["returned"] is False
    assert "seal_party" in score["not_returned"] and "references" in score["not_returned"]
    assert score["failures"] == [] and score["status"] == "partial"


def test_full_new_shape_answer_passes(corpus: list) -> None:
    truth = by_name(corpus, "bl-column-table")
    weight = {
        "document_type": "bill_of_lading", "detected_basis": "gross_cargo_weight",
        "references": new_seal_answer()["references"],
        "observations": [
            {"basis": "gross_cargo_weight", "container_id": "XSHU2345671",
             "raw_amount": "18,420.000", "unit": "KGS", "scope": "container", "kg": 18420.0},
            {"basis": "gross_cargo_weight", "container_id": "VNTU2345678",
             "raw_amount": "19,036.500", "unit": "KGS", "scope": "container", "kg": 19036.5},
        ],
        "rejected": [],
    }
    score = ev.score_document(truth, new_seal_answer(), weight)
    assert score["status"] == "pass", score
    assert score["references"]["found"] == 2 and score["references"]["kind_correct"] == 2


# ----------------------------------------------------------------------------- scoring: weights


def test_weight_scoring_tolerance_and_old_shape_fallback(corpus: list) -> None:
    truth = by_name(corpus, "vgm-lbs")
    answer = {"observations": [
        {"basis": "verified_vgm", "container_id": "NQTU9012341", "raw_amount": "41,226",
         "unit": "LBS"},
        {"basis": "verified_vgm", "container_id": "NQTU1182969", "kg": 20000.9, "unit": "LBS"},
    ]}
    # the first row has no kg (old shape): the raw amount and unit give 18,699.8 kg
    score = ev.score_weights(truth["weights"], answer)
    assert score["matched"] == 2 and score["clean"]
    assert score["scope"]["returned"] is False
    off = ev.score_weights(truth["weights"], {"observations": [
        {"basis": "verified_vgm", "container_id": "NQTU9012341", "kg": 18702.0},
        {"basis": "verified_vgm", "container_id": "NQTU1182969", "kg": 20000.0},
    ]})
    assert off["matched"] == 1 and off["wrong_kg"] == [
        {"container": "NQTU9012341", "expected": 18699.8, "got": 18702.0}]


def test_weight_scoring_basis_must_agree(corpus: list) -> None:
    truth = by_name(corpus, "bl-single-total")
    wrong_basis = {"observations": [
        {"basis": "planned_vgm", "container_id": "WBKU4417021", "kg": 4380.5,
         "scope": "single_container_total"}]}
    assert ev.score_weights(truth["weights"], wrong_basis)["matched"] == 0


def test_weight_scope_scoring(corpus: list) -> None:
    truth = by_name(corpus, "bl-single-total")
    row = {"basis": "gross_cargo_weight", "container_id": "WBKU4417021", "kg": 4380.5}
    total = dict(row, scope="single_container_total")
    good = ev.score_weights(truth["weights"], {"observations": [total]})
    bad = ev.score_weights(truth["weights"], {"observations": [dict(row, scope="container")]})
    assert good["scope"]["accuracy"] == 1.0
    assert bad["scope"]["accuracy"] == 0.0 and bad["scope"]["wrong"][0]["got"] == "container"
    assert "scope" in ev.score_document(truth, None, {"document_type": "bill_of_lading",
        "observations": [dict(row, scope="container")]})["failures"]


def test_partial_truth_ignores_precision(corpus: list) -> None:
    truth = by_name(corpus, "ntsb-draft-bl")
    observations = [{"basis": "gross_cargo_weight", "container_id": w["container"],
                     "kg": w["kg"], "scope": "container"} for w in truth["weights"]]
    observations.append({"basis": "gross_cargo_weight", "container_id": "MAGU5437620",
                         "kg": 26054.0, "scope": "container"})
    score = ev.score_weights(truth["weights"], {"observations": observations}, partial=True)
    assert score["recall"] == 1.0 and score["precision"] is None and score["clean"]
    strict = ev.score_weights(truth["weights"], {"observations": observations})
    assert strict["precision"] == pytest.approx(5 / 6) and not strict["clean"]


# ----------------------------------------------------------------------------- scoring: other


def test_rejected_found_leaked_and_not_returned(corpus: list) -> None:
    truth = by_name(corpus, "si-non-iso")
    ids = truth["rejected_identifiers"]
    found = ev.score_rejected(ids, {"rejected": [
        {"container_no": "QKLC 123456", "seal_no": "TL40120", "page": 1,
         "reason": "category letter must be U, J or Z"}], "observations": []}, None)
    assert found["ok"] and found["reasons"]["QKLC123456"].startswith("category letter")
    leaked = ev.score_rejected(ids, {"rejected": [{"container_no": "QKLC123456", "reason": "x"}],
                                     "observations": [{"container_no": "QKLC123456"}]}, None)
    assert leaked["leaked"] == ["QKLC123456"] and not leaked["ok"]
    old = ev.score_rejected(ids, {"observations": []}, {"observations": []})
    assert old["returned"] is False and old["missing"] == ids
    weight_side = ev.score_rejected(ids, None, {"rejected": [
        {"container_id": "QKLC123456", "raw_amount": "21,004.000", "unit": "KGS", "page": 1,
         "reason": "not ISO"}]})
    assert weight_side["ok"]
    extra = ev.score_rejected([], {"rejected": [{"container_no": "ZZ1", "reason": "r"}]}, None)
    assert extra["unexpected"][0]["reason"] == "r" and extra["ok"]


def test_warnings_by_text_alias_and_identity(corpus: list) -> None:
    eir = by_name(corpus, "eir-gate-in")
    by_text = {"observations": [{"container_no": "QKLU4582137", "seal_no": "XQ902144",
                                 "warnings": ["check_digit"]}]}
    assert ev.score_warnings(eir["warnings"], by_text, None)["found"] == 1
    by_identity = {"observations": [{"container_no": "QKLU4582137", "seal_no": "XQ902144",
                                     "container": {"check_digit_ok": False}}]}
    assert ev.score_warnings(eir["warnings"], by_identity, None)["found"] == 1
    none = {"observations": [{"container_no": "QKLU4582137", "seal_no": "XQ902144",
                              "warnings": []}]}
    result = ev.score_warnings(eir["warnings"], none, None)
    assert result["found"] == 0 and result["returned"] and result["missing"] == [
        "QKLU4582137:check_digit"]
    old = ev.score_warnings(eir["warnings"], {"observations": [
        {"container_no": "QKLU4582137", "seal_no": "XQ902144"}]}, None)
    assert old["returned"] is False
    vgm = by_name(corpus, "vgm-lbs")
    weights = {"observations": [{"container_id": "NQTU9012341",
                                 "warnings": ["Ambiguous amount: confirm 41,226"]}]}
    assert ev.score_warnings(vgm["warnings"], None, weights)["found"] == 1
    other_container = {"observations": [{"container_id": "NQTU1182969",
                                         "warnings": ["ambiguous"]}]}
    assert ev.score_warnings(vgm["warnings"], None, other_container)["found"] == 0


def test_reference_scoring_legacy_and_new() -> None:
    expected = [{"kind": "bill_of_lading", "value": "ABC/123-000"},
                {"kind": "booking", "value": "BK-1"}]
    legacy = ev.score_references(expected, {"bill_of_lading": "ABC/123 - 000"}, None)
    assert legacy["legacy"] and legacy["found"] == 1 and legacy["missing"] == ["BK-1"]
    new = ev.score_references(expected, {"references": [
        {"kind": "bill_of_lading", "value": "abc/123 - 000"},
        {"kind": "other", "value": "BK 1"}]}, None)
    assert new["found"] == 2 and new["kind_correct"] == 1 and not new["legacy"]
    nothing = ev.score_references(expected, {"observations": []}, None)
    assert nothing["returned"] is False


def test_document_type_scoring() -> None:
    assert ev.score_document_type("bill_of_lading", {"document_type": "unsupported"}, None)[
        "ok"] is False
    assert ev.score_document_type("bill_of_lading", None, {"document_type": "bill_of_lading"})[
        "ok"] is True
    assert ev.score_document_type("bill_of_lading", {"observations": []}, None)["ok"] is None


def test_lta_style_answer_scores_as_a_pass(corpus: list) -> None:
    truth = by_name(corpus, "lta-sample-bl")
    seal = {"document_type": "bill_of_lading", "references": [
        {"kind": "bill_of_lading", "value": "ABC/123 - 000"}], "observations": [],
        "rejected": [{"container_no": "YMHC111111", "seal_no": "123456", "page": 1,
                      "reason": "category letter must be U, J or Z"}]}
    weight = {"document_type": "bill_of_lading", "observations": [],
              "rejected": [{"container_id": "YMHC111111", "raw_amount": "1,258", "unit": "kg",
                            "page": 1, "reason": "category letter must be U, J or Z"}]}
    score = ev.score_document(truth, seal, weight)
    assert score["status"] == "pass", score
    # the old LTA answer kept the invalid number as an observation: a failure
    old = ev.score_document(truth, {"document_type": "bill_of_lading",
                                    "bill_of_lading": "ABC/123 - 000",
                                    "observations": [{"container_no": "YMHC111111",
                                                      "seal_no": "123456"}]}, None)
    assert "seals" in old["failures"] and "rejected" in old["not_returned"]


# ----------------------------------------------------------------------------- running


INVOICE_REFS = [{"kind": "invoice", "value": "INV-2025-0731"},
                {"kind": "other", "value": "PO-44871"}]


def fake_seal(answer: dict):
    return lambda data, media: answer


def test_evaluate_document_with_fakes(corpus: list) -> None:
    truth = by_name(corpus, "bl-column-table")
    ticks = iter(range(0, 100, 3))
    result = ev.evaluate_document(
        truth, b"data", "application/pdf",
        seal_fn=fake_seal(dict(new_seal_answer(), usage={"input_tokens": 10, "output_tokens": 4})),
        weight_fn=lambda data, media, basis: {"document_type": "bill_of_lading",
                                             "observations": [], "usage": {"input_tokens": 5}},
        clock=lambda: float(next(ticks)),
    )
    assert result["status"] == "fail"  # no weight rows came back
    assert result["scores"]["failures"] == ["weights"]
    assert result["seconds"] == {"seals": 3.0, "weights": 3.0, "total": 6.0}
    assert result["tokens"] == {"input": 15, "output": 4}


def test_evaluate_document_survives_extractor_errors(corpus: list, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-value")

    def boom(data: bytes, media: str) -> dict:
        raise RuntimeError("bad call with sk-secret-value inside")

    truth = by_name(corpus, "bl-column-table")
    result = ev.evaluate_document(truth, b"x", "application/pdf", seal_fn=boom,
                                  weight_fn=lambda d, m, b: {"observations": []})
    assert result["status"] == "error"
    assert "RuntimeError" in result["errors"]["seals"]
    assert "sk-secret-value" not in json.dumps(result, default=str)
    assert "[hidden]" in result["errors"]["seals"]


def test_run_parts_and_bases(corpus: list) -> None:
    assert ev.run_parts(by_name(corpus, "invoice-no-containers")) == ["seals"]
    assert ev.run_parts(by_name(corpus, "bl-column-table")) == ["seals", "weights"]
    assert ev.run_parts(by_name(corpus, "ntsb-draft-bl")) == ["weights"]
    assert ev.run_parts(by_name(corpus, "lta-sample-bl")) == ["seals", "weights"]
    assert ev.weight_bases(by_name(corpus, "lta-sample-bl")) == ["gross_cargo_weight"]
    assert ev.weight_bases(by_name(corpus, "vgm-lbs")) == ["verified_vgm"]


def test_multiple_bases_merge_into_one_answer(corpus: list) -> None:
    truth = copy.deepcopy(by_name(corpus, "bl-column-table"))
    truth["weights"][1]["basis"] = "verified_vgm"
    truth["run"] = ["weights"]
    seen = []

    def weight(data: bytes, media: str, basis: str) -> dict:
        seen.append(basis)
        row = next(w for w in truth["weights"] if w["basis"] == basis)
        return {"observations": [{"basis": basis, "container_id": row["container"],
                                  "kg": row["kg"], "scope": "container"}], "rejected": []}

    result = ev.evaluate_document(truth, b"x", "application/pdf", weight_fn=weight)
    assert seen == ["gross_cargo_weight", "verified_vgm"]
    assert result["scores"]["weights"]["matched"] == 2


def test_pdf_subset_and_public_resolution(tmp_path: Path) -> None:
    pypdf = pytest.importorskip("pypdf")
    import io

    writer = pypdf.PdfWriter()
    for _ in range(4):
        writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    pdf = buffer.getvalue()
    subset = ev.pdf_subset(pdf, [2, 4])
    assert len(pypdf.PdfReader(io.BytesIO(subset)).pages) == 2
    with pytest.raises(ValueError, match="outside"):
        ev.pdf_subset(pdf, [5])

    calls = []
    source = {"url": "https://example.test/a.pdf", "cache": "a.pdf",
              "local_fallbacks": ["local/a.pdf"]}

    def fetch(url: str) -> bytes:
        calls.append(url)
        return pdf

    cache_dir = tmp_path / "cache"
    assert ev.resolve_public_pdf(source, cache_dir=cache_dir, root=tmp_path, fetch=fetch) == pdf
    assert calls == ["https://example.test/a.pdf"] and (cache_dir / "a.pdf").is_file()
    assert ev.resolve_public_pdf(source, cache_dir=cache_dir, root=tmp_path, fetch=fetch) == pdf
    assert len(calls) == 1  # second call came from the cache
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "a.pdf").write_bytes(pdf)
    other = dict(source, cache="b.pdf")
    assert ev.resolve_public_pdf(other, cache_dir=cache_dir, root=tmp_path, fetch=fetch) == pdf
    assert len(calls) == 1  # the local fallback copy was used
    (tmp_path / "local" / "a.pdf").write_bytes(b"not a pdf")
    third = dict(source, cache="c.pdf")
    ev.resolve_public_pdf(third, cache_dir=cache_dir, root=tmp_path, fetch=fetch)
    assert len(calls) == 2  # a non-PDF fallback is ignored


def test_download_refuses_plain_http() -> None:
    with pytest.raises(ValueError, match="https"):
        ev.download_pdf("http://example.test/a.pdf")


def test_run_live_reports_missing_inputs_as_rows(corpus: list, tmp_path: Path) -> None:
    docs = [by_name(corpus, "bl-column-table"), by_name(corpus, "invoice-no-containers")]
    messages = []
    results = ev.run_live(docs, out_dir=tmp_path, progress=messages.append,
                          seal_fn=fake_seal({"observations": []}),
                          weight_fn=lambda d, m, b: {"observations": []})
    assert [r["status"] for r in results] == ["error"] * 4
    assert "render.py" in results[0]["errors"]["input"]
    (tmp_path / "invoice-no-containers.pdf").write_bytes(b"%PDF-1.4 fake")
    (tmp_path / "invoice-no-containers-scan.png").write_bytes(b"\x89PNG fake")
    results = ev.run_live(docs[1:], out_dir=tmp_path, progress=messages.append,
                          seal_fn=fake_seal({"document_type": "commercial_invoice",
                                             "references": INVOICE_REFS, "observations": [],
                                             "rejected": []}))
    assert [(r["format"], r["status"]) for r in results] == [("pdf", "pass"), ("scan", "pass")]
    assert messages


def test_report_files(corpus: list, tmp_path: Path) -> None:
    truth = by_name(corpus, "invoice-no-containers")
    ok = ev.evaluate_document(truth, b"x", "application/pdf", seal_fn=fake_seal(
        {"document_type": "commercial_invoice", "references": INVOICE_REFS,
         "observations": [], "rejected": []}))
    bad = ev.evaluate_document(by_name(corpus, "bl-column-table"), b"x", "image/png",
                               seal_fn=fake_seal(old_seal_answer()),
                               weight_fn=lambda d, m, b: (_ for _ in ()).throw(ValueError("no")),
                               fmt="scan")
    md_path, json_path = ev.write_report([ok, bad], tmp_path)
    text = md_path.read_text(encoding="utf-8")
    assert "## Summary" in text and "## Totals" in text
    assert "### invoice-no-containers (pdf)" in text and "### bl-column-table (scan)" in text
    assert "Error (weights)" in text and "not returned" in text
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["totals"]["documents"] == 2
    assert data["totals"]["status"]["error"] == 1 and data["totals"]["status"]["pass"] == 1
    assert data["totals"]["seal_matched"] == 2


def test_totals_micro_average(corpus: list) -> None:
    truth = by_name(corpus, "waybill-3x2-seals")
    half = {"observations": [{"container_no": s["container"], "seal_no": s["seal"],
                              "seal_party": s["party"]} for s in truth["seals"][:3]]}
    row = ev.evaluate_document(truth, b"x", "application/pdf", seal_fn=fake_seal(half),
                               weight_fn=lambda d, m, b: {"observations": []})
    summary = ev.totals([row])
    assert summary["seal_expected"] == 6 and summary["seal_matched"] == 3
    assert summary["seal_recall"] == 0.5 and summary["seal_precision"] == 1.0
    assert summary["party_accuracy"] == 1.0 and summary["weight_recall"] == 0.0


# ----------------------------------------------------------------------------- command line


def test_cli_offline_summary(capsys) -> None:
    assert ev.main([]) == 0
    out = capsys.readouterr().out
    assert "waybill-3x2-seals" in out and "All checks passed" in out
    assert ev.main(["--only", "eir-gate-in"]) == 0
    assert capsys.readouterr().out.count("eir-gate-in") >= 1


def test_cli_live_needs_a_key_and_never_prints_it(capsys, monkeypatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert ev.main(["--live"]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().out


def test_cli_rejects_unknown_document_and_format(capsys, monkeypatch) -> None:
    assert ev.main(["--only", "nope"]) == 1
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    assert ev.main(["--live", "--formats", "gif"]) == 2
    assert "sk-test-not-real" not in capsys.readouterr().out
