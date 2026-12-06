import pytest

from shipset.evidence import case_detail, list_cases, load_public_case
from shipset.store import GraphStore
from shipset.weight_evidence import (
    comparison_candidates,
    comparison_findings,
    save_reviewed_weights,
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
