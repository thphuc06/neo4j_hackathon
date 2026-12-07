import pytest

from shipset.evidence import case_detail, list_cases, load_public_case, save_document
from shipset.store import GraphStore
from shipset.weight_evidence import (
    comparison_candidates,
    comparison_findings,
    save_reviewed_weights,
    save_weight_document,
)

_BILL = {
    "case_id": "DCA24FM023",
    "vessel": "President Eisenhower",
    "bay": "42",
    "name": "ntsb-dca24fm023-bill-of-lading.pdf",
    "source_sha256": "a" * 64,
    "observations": [{"container_id": "GESU6768428", "basis": "gross_cargo_weight",
                      "raw_amount": "27,615", "unit": "KGS", "page": 1,
                      "evidence": "GESU6768428 27,615 KGS"}],
}
_PLAN = {
    **_BILL,
    "name": "ntsb-dca24fm023-bay-42-loading-plan.pdf",
    "source_sha256": "b" * 64,
    "observations": [{"container_id": "GESU676842", "basis": "planned_vgm",
                      "raw_amount": "6.4", "unit": "MT", "page": 1,
                      "evidence": "GESU676842 6.4 MT"}],
}


def test_public_maritime_cases_keep_weight_and_aggregate_evidence(tmp_path):
    with GraphStore(str(tmp_path / "maritime")) as store:
        load_public_case(store)
        load_public_case(store)
        cases = {row["key"]: row["topic"] for row in list_cases(store)}
        ntsb = case_detail(store, "public:DCA24FM023")
        maib = case_detail(store, "public:MAIB-2-2020")

    assert cases["public:DCA24FM023"] == "weights"
    assert cases["public:MAIB-9-2008"] == "aggregate"
    assert ntsb["case"]["bay"] == "42"
    assert ntsb["aggregates"]
    by_document = {document["key"]: document for document in ntsb["documents"]}
    findings = {
        finding["container_no"]: finding
        for finding in ntsb["weight_findings"] + ntsb["weight_candidates"]
    }
    tcnu = findings["TCNU7936445"]
    assert tcnu["status"] == "candidate_below_cargo"
    assert tcnu["delta_kg"] == 20190
    assert tcnu["planned_vgm"]["kg"] == 6400 and tcnu["gross_cargo_weight"]["kg"] == 26590
    assert tcnu["planned_vgm"]["match"] == "clipped_tail_candidate"
    assert all(by_document[tcnu[role]["document_key"]]["source_url"] for role in (
        "planned_vgm", "gross_cargo_weight",
    ))
    clipped = next(node for node in ntsb["graph"]["nodes"]
                   if node["key"] == tcnu["planned_vgm"]["key"])
    assert not clipped["props"].get("container_no")
    assert all(edge["source"] != clipped["id"] or edge["type"] != "FOR_CONTAINER"
               for edge in ntsb["graph"]["edges"])
    assert {"ON_VESSEL", "HAS_BAY", "PLANNED_IN", "STATES_WEIGHT", "FOR_CONTAINER"} <= {
        edge["type"] for edge in ntsb["graph"]["edges"]
    }
    assert maib["aggregates"] and not maib["weights"] and not maib["weight_findings"]
    assert all(node["label"] != "EvidenceContainer" for node in maib["graph"]["nodes"])


def test_weight_review_relinks_plan_only_within_the_selected_case(tmp_path):
    with GraphStore(str(tmp_path / "weight-review")) as store:
        key = save_reviewed_weights(store, _PLAN)
        first = case_detail(store, key)
        assert first["weights"][0]["match"] == "unmatched"
        assert not first["weight_findings"]
        other = save_reviewed_weights(
            store, {**_BILL, "case_id": "OTHER", "source_sha256": "c" * 64},
        )
        assert not case_detail(store, other)["weight_findings"]
        assert not case_detail(store, key)["weight_findings"]
        with pytest.raises(ValueError, match="different bay"):
            save_reviewed_weights(store, {**_BILL, "bay": "30"})
        assert save_reviewed_weights(store, _BILL) == key
        assert save_reviewed_weights(store, _BILL) == key
        detail = case_detail(store, key)

    assert len(detail["documents"]) == len(detail["weights"]) == 2
    finding, = detail["weight_findings"]
    assert finding["planned_vgm"]["match"] == "iso6346_stem"
    assert finding["delta_kg"] == 21215


def test_equal_cargo_and_vgm_leaves_no_tare():
    number = "GESU6768428"
    source = {"container_no": number, "basis": "gross_cargo_weight",
              "raw_amount": "6,400", "unit": "KGS"}
    plan = {"container_no": number, "basis": "planned_vgm", "raw_amount": "6.4", "unit": "MT"}
    finding, = comparison_findings([source, plan])
    assert (finding["status"], finding["delta_kg"]) == ("planned_equals_cargo", 0)


def test_clipped_plan_tail_is_unconfirmed_and_requires_unique_sources():
    cargo = {"key": "cargo", "basis": "gross_cargo_weight", "container_no": "TCNU7936445",
             "raw_amount": "26,590", "unit": "KGS"}
    planned = {"key": "plan", "basis": "planned_vgm", "container_id": "CNU793644",
               "bay": "42", "raw_amount": "6.4", "unit": "MT"}
    candidate, = comparison_candidates([cargo, cargo, planned], "42")
    assert not comparison_findings([cargo, planned])
    assert candidate["delta_kg"] == 20190
    assert candidate["status"] == "candidate_below_cargo"
    assert candidate["planned_vgm"]["match"] == "clipped_tail_candidate"
    assert "container_no" not in candidate["planned_vgm"]
    assert not comparison_candidates([cargo, planned], "30")
    assert not comparison_candidates([cargo, {**cargo, "key": "another"}, planned], "42")


# --- phase 8: weights on shipment cases, new findings -------------------------------------------

_CCLU, _IMTU = "CCLU7072370", "IMTU3024492"
_BL_REF = [{"kind": "bill_of_lading", "value": "JNCH 2025/77"}]
_counter = iter(range(1, 10_000))


def weights_review(document_type, rows, *, references=None, case_key=None, vessel=None,
                   name=None, scope="container"):
    """A weight review payload; each row is (container, basis, amount, unit)."""
    payload = {
        "document_type": document_type, "name": name or f"{document_type}.pdf",
        "source_sha256": f"{next(_counter):064x}", "references": references or [],
        "observations": [{"container_id": container, "basis": basis, "raw_amount": amount,
                          "unit": unit, "page": 1, "scope": scope,
                          "evidence": f"{container} | {amount} {unit}"}
                         for container, basis, amount, unit in rows],
    }
    if case_key is not None:
        payload["case_key"] = case_key
    if vessel is not None:
        payload["vessel"] = vessel
    return payload


def seal_review(document_type, rows, references):
    return {"document_type": document_type, "name": f"{document_type}-seals.pdf",
            "source_sha256": f"{next(_counter):064x}", "references": references,
            "observations": [{"container_no": container, "seal_no": seal, "page": 1,
                              "evidence": f"{container} / {seal}"} for container, seal in rows]}


def statuses(detail):
    return sorted(f["status"] for f in detail["weight_findings"])


def tawakkal(store, *, vgm=("29590", "24290")):
    """The 2025 JNCH case: a B/L attachment and a panchanama weighment in one shipment."""
    save_document(store, seal_review(
        "bill_of_lading", [(_CCLU, "21314"), (_IMTU, "21315")], _BL_REF))
    bl = save_weight_document(store, weights_review(
        "bill_of_lading",
        [(_CCLU, "gross_cargo_weight", "25,800.00", "KGS"),
         (_IMTU, "gross_cargo_weight", "22,100.00", "KGS")], references=_BL_REF))
    weighment = save_weight_document(store, weights_review(
        "customs_examination_report",
        [(_CCLU, "weighed_gross_mass", vgm[0], "Kgs"),
         (_IMTU, "weighed_gross_mass", vgm[1], "Kgs")],
        references=_BL_REF))
    return bl, weighment


def test_a_bill_and_a_weighment_share_one_shipment_case_with_plausible_tares(tmp_path):
    with GraphStore(str(tmp_path / "tawakkal")) as store:
        bl, weighment = tawakkal(store)
        detail = case_detail(store, bl["case_key"])

    assert bl == {"case_key": "upload:JNCH2025/77", "linked_by": "reference"}
    assert weighment == bl
    assert detail["case"]["key"] == "upload:JNCH2025/77"
    assert {c["container_no"] for c in detail["containers"]} == {_CCLU, _IMTU}
    assert all(c["claims"] for c in detail["containers"])
    by_basis = {(w["container_no"], w["basis"]): w["kg"] for w in detail["weights"]}
    assert by_basis == {(_CCLU, "gross_cargo_weight"): 25800, (_IMTU, "gross_cargo_weight"): 22100,
                        (_CCLU, "weighed_gross_mass"): 29590,
                        (_IMTU, "weighed_gross_mass"): 24290}
    assert statuses(detail) == []   # tares are 3790 and 2190 kg
    assert len(detail["documents"]) == 3
    edges = {edge["type"] for edge in detail["graph"]["edges"]}
    assert {"STATES_SEAL", "STATES_WEIGHT", "FOR_CONTAINER", "HAS_REFERENCE", "CITES"} <= edges
    nodes = {n["props"]["key"]: n for n in detail["graph"]["nodes"]}
    assert nodes[f"upload:JNCH2025/77/{_CCLU}"]["label"] == "EvidenceContainer"
    assert detail["case"].get("vessel") is None


def test_a_vgm_that_leaves_no_plausible_tare_is_flagged(tmp_path):
    with GraphStore(str(tmp_path / "implausible")) as store:
        bl, _ = tawakkal(store, vgm=("26000", "24290"))
        detail = case_detail(store, bl["case_key"])

    finding, = detail["weight_findings"]
    assert finding["status"] == "vgm_tare_implausible"
    assert (finding["container_no"], finding["delta_kg"]) == (_CCLU, 200)
    assert finding["tare_range_kg"] == [1500, 5000]
    assert finding["basis"] == "weighed_gross_mass"
    assert finding["gross_cargo_weight"]["kg"] == 25800 and finding["gross_mass"]["kg"] == 26000


def test_two_cargo_documents_that_differ_beyond_the_tolerance_disagree(tmp_path):
    with GraphStore(str(tmp_path / "disagree")) as store:
        first = save_weight_document(store, weights_review(
            "bill_of_lading", [(_CCLU, "gross_cargo_weight", "25,800.00", "KGS")],
            references=_BL_REF))
        near = weights_review(
            "packing_list", [(_CCLU, "gross_cargo_weight", "25,850.00", "KGS")],
            references=_BL_REF)
        save_weight_document(store, near)
        assert statuses(case_detail(store, first["case_key"])) == []   # 50 kg is not over 50 kg
        save_weight_document(store, weights_review(
            "shipping_instruction", [(_CCLU, "gross_cargo_weight", "26,000", "KGS")],
            references=_BL_REF))
        detail = case_detail(store, first["case_key"])

    assert statuses(detail) == ["cargo_weight_disagreement"] * 2
    finding = detail["weight_findings"][0]
    assert finding["basis"] == "gross_cargo_weight" and finding["container_no"] == _CCLU
    assert len({claim["document_key"] for claim in finding["claims"]}) == 2


def claim(number, basis, amount, unit="KGS", document="doc"):
    return {"key": f"{document}/{number}/{basis}", "document_key": document, "basis": basis,
            "container_no": number, "raw_amount": amount, "unit": unit}


def test_disagreement_tolerance_is_the_larger_of_50_kg_and_half_a_percent():
    number = "GESU6768428"

    def disagree(first, second, basis="gross_cargo_weight", other_basis=None):
        rows = [claim(number, basis, first, document="a"),
                claim(number, other_basis or basis, second, document="b")]
        return [f["status"] for f in comparison_findings(rows)]

    assert disagree("1,000", "1,050") == []                      # 50 kg
    assert disagree("1,000", "1,051") == ["cargo_weight_disagreement"]
    assert disagree("30,000", "30,150") == []                    # 0.5 % of 30,150 is 150.75
    assert disagree("30,000", "30,151") == ["cargo_weight_disagreement"]
    assert disagree("25,000", "26,000", basis="verified_vgm") == ["cargo_weight_disagreement"]
    # the same document twice, or different bases, never disagree
    same = [claim(number, "gross_cargo_weight", "1,000"), claim(number, "gross_cargo_weight", "9")]
    assert not comparison_findings(same)
    mixed = [claim(number, "gross_cargo_weight", "1,000", document="a"),
             claim(number, "planned_vgm", "1", "MT", document="b")]
    assert "cargo_weight_disagreement" not in [f["status"] for f in comparison_findings(mixed)]


def test_a_shipper_vgm_and_a_weighing_that_differ_are_a_weighing_disagreement():
    number = "GESU6768428"
    weighed = claim(number, "weighed_gross_mass", "29,590", document="customs")
    declared = claim(number, "verified_vgm", "28,000", document="shipper")
    finding, = comparison_findings([weighed, declared])
    assert finding["status"] == "vgm_weighing_disagreement"
    assert finding["basis"] is None and finding["delta_kg"] == 1590
    assert [c["basis"] for c in finding["claims"]] == ["verified_vgm", "weighed_gross_mass"]
    close = claim(number, "verified_vgm", "29,600", document="shipper")
    assert comparison_findings([weighed, close]) == []


def test_a_weighed_mass_without_a_plausible_tare_is_flagged_like_a_vgm():
    number = "GESU6768428"
    rows = [claim(number, "gross_cargo_weight", "20,000", document="a"),
            claim(number, "weighed_gross_mass", "20,500", document="b")]
    finding, = comparison_findings(rows)
    assert (finding["status"], finding["basis"], finding["delta_kg"]) == (
        "vgm_tare_implausible", "weighed_gross_mass", 500)
    assert finding["gross_mass"] is rows[1]


def test_the_tare_range_is_inclusive_and_ignores_unmatched_rows():
    number = "GESU6768428"

    def tare(cargo, vgm):
        rows = [claim(number, "gross_cargo_weight", cargo, document="a"),
                claim(number, "verified_vgm", vgm, document="b")]
        return [f["status"] for f in comparison_findings(rows)
                if f["status"] == "vgm_tare_implausible"]

    assert tare("20,000", "21,500") == [] and tare("20,000", "25,000") == []
    assert tare("20,000", "21,499") and tare("20,000", "25,001")
    assert tare("20,000", "19,000")                     # the VGM is below the cargo weight
    unmatched = {**claim(number, "verified_vgm", "1"), "container_no": None}
    assert not comparison_findings([claim(number, "gross_cargo_weight", "9"), unmatched])


def test_a_case_key_must_name_an_existing_shipment_case(tmp_path):
    rows = [(_CCLU, "gross_cargo_weight", "25,800.00", "KGS")]
    with GraphStore(str(tmp_path / "choose")) as store:
        with pytest.raises(ValueError, match="does not exist"):
            save_weight_document(store, weights_review(
                "bill_of_lading", rows, case_key="upload:NOPE"))
        vessel_case = save_reviewed_weights(store, {**_BILL, "vessel": "Ever Given"})
        with pytest.raises(ValueError, match="does not exist"):
            save_weight_document(store, weights_review(
                "bill_of_lading", rows, case_key=vessel_case))
        first = save_weight_document(store, weights_review("bill_of_lading", rows,
                                                           references=_BL_REF))
        explicit = save_weight_document(store, weights_review(
            "packing_list", rows, case_key=first["case_key"]))
        retry_payload = weights_review("vgm_declaration", [(_CCLU, "verified_vgm", "29,590", "KG")],
                                       case_key=first["case_key"])
        saved = save_weight_document(store, retry_payload)
        again = save_weight_document(store, retry_payload)
        other = save_weight_document(store, weights_review(
            "bill_of_lading", rows, references=[{"kind": "booking", "value": "BK 9"}]))
        with pytest.raises(ValueError, match="another case"):
            save_weight_document(store, {**retry_payload, "case_key": other["case_key"]})
        detail = case_detail(store, first["case_key"])

    assert explicit == {"case_key": first["case_key"], "linked_by": "reviewer"}
    assert saved == again == {"case_key": first["case_key"], "linked_by": "reviewer"}
    assert other == {"case_key": "upload-ref:booking:BK9", "linked_by": "new"}
    assert len(detail["weights"]) == 3 and len(detail["documents"]) == 3


def test_a_weight_document_joins_the_case_that_holds_one_of_its_references(tmp_path):
    rows = [(_CCLU, "gross_cargo_weight", "25,800.00", "KGS")]
    booking = {"kind": "booking", "value": "BK 9"}
    with GraphStore(str(tmp_path / "linking")) as store:
        first = save_weight_document(store, weights_review(
            "bill_of_lading", rows, references=[booking]))
        second = save_weight_document(store, weights_review(
            "packing_list", rows, references=[{"kind": "booking", "value": "bk9"},
                                              {"kind": "invoice", "value": "INV 5"}]))
        with pytest.raises(ValueError, match="Enter the vessel"):
            save_weight_document(store, weights_review("packing_list", rows))

    assert first == {"case_key": "upload-ref:booking:BK9", "linked_by": "new"}
    assert second == {"case_key": "upload-ref:booking:BK9", "linked_by": "reference"}


def test_weights_save_their_scope_warnings_and_check_digit_confirmation(tmp_path):
    with GraphStore(str(tmp_path / "warnings")) as store:
        saved = save_weight_document(store, weights_review(
            "bill_of_lading",
            [("YMLU1234560", "gross_cargo_weight", "12.345", "TONS")],
            references=_BL_REF, scope="single_container_total"))
        weight, = case_detail(store, saved["case_key"])["weights"]

    assert weight["scope"] == "single_container_total" and weight["kg"] == 12345000
    assert weight["warnings"] == ["check_digit", "ambiguous_amount", "ambiguous_unit"]
    assert weight["match"] == "check_digit" and weight["container_no"] == "YMLU1234560"


def test_review_rows_are_checked_before_anything_is_written(tmp_path):
    def attempt(rows, message, **kwargs):
        with pytest.raises(ValueError, match=message):
            save_weight_document(store, weights_review(
                "bill_of_lading", rows, references=_BL_REF, **kwargs))

    with GraphStore(str(tmp_path / "invalid")) as store:
        attempt([("YMHC111111", "gross_cargo_weight", "1,258", "KGS")],
                "Invalid container identifier.*category letter")
        attempt([("CNU793644", "gross_cargo_weight", "1,258", "KGS")], "Invalid container")
        attempt([("GESU6768428", "gross_cargo_weight", "abc", "KGS")], "Not a number")
        attempt([("GESU6768428", "gross_cargo_weight", "1,258", "stone")], "Unknown weight unit")
        attempt([("GESU6768428", "net", "1,258", "KGS")], "Unknown weight basis")
        attempt([("GESU6768428", "gross_cargo_weight", "1", "KGS"),
                 ("MSKU1234565", "gross_cargo_weight", "2", "KGS")],
                "lists more than one", scope="single_container_total")
        attempt([("GESU6768428", "gross_cargo_weight", "1", "KGS")], "scope", scope="x")
        assert store.read("MATCH (c:EvidenceCase {key: 'upload:JNCH2025/77'}) RETURN c") == []
