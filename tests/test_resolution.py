import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from shipset import resolution
from shipset.api import create_app
from shipset.evidence import case_detail, load_public_case
from shipset.resolution_adjudicate import adjudicate, packet
from shipset.store import GraphStore
from shipset.weight_evidence import save_reviewed_weights

_CASE = "public:DCA24FM023"
_ROW14 = "CNU793644"


def _bl(number, kg, key=None):
    return {"key": key or f"bl/{number}", "container_no": number, "kg": kg, "page": 1,
            "document_key": "bl"}


def _cell(stub, plan_kg=6400, slot_kg=None):
    slot = None if slot_kg is None else {
        "key": "slot", "slot": "0421492", "row": 14, "tier": 92, "kg": slot_kg,
        "raw_amount": f"{slot_kg / 1000:.1f}", "unit": "t", "page": 9, "document_key": "fig",
        "evidence": "Figure 6"}
    return {"key": "cell", "stub": stub, "plan_kg": plan_kg, "slot": slot}


def _fake_client(answer):
    reply = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=json.dumps(answer))],
        usage=SimpleNamespace(input_tokens=900, output_tokens=80),
    )
    return SimpleNamespace(messages=SimpleNamespace(create=Mock(return_value=reply)))


def _cells(detail):
    return {cell["stub"]: cell for cell in detail["resolution"]["cells"]}


def test_bay_labels_of_one_forty_foot_bay_share_a_canonical_bay():
    assert {resolution.canonical_bay(label) for label in ("41", "Bay 42", "43(fwd)")} == {"42"}
    assert resolution.canonical_bay("39") == "38"
    assert resolution.bay_aliases("41") == ["41", "42", "43"]
    assert resolution.canonical_bay("") is None
    assert resolution.slot_code("41", "08", 92) == "0420892"


def test_two_channels_link_review_or_reject():
    rows = [_bl("TCNU7936445", 26590), _bl("APHU7035710", 28395), _bl("MAGU5727701", 28195)]
    linked = resolution.score_cell(_cell("PHU703571", slot_kg=28300), rows)
    assert linked["outcome"] == "link" and linked["container_no"] == "APHU7035710"
    assert linked["score"] >= resolution.LINK_AT and not linked["flags"]

    contradicted = resolution.score_cell(_cell(_ROW14, slot_kg=28100), rows)
    assert contradicted["outcome"] == "review"
    assert contradicted["container_no"] == "TCNU7936445"
    assert "id_fits_but_slot_weight_contradicts" in contradicted["flags"]
    assert "28.1 t" in contradicted["reason"] and "26.59 t" in contradicted["reason"]

    unread = resolution.score_cell(_cell("AGU57277?", slot_kg=28100), rows)
    assert unread["outcome"] == "link" and unread["container_no"] == "MAGU5727701"

    no_slot = resolution.score_cell(_cell(_ROW14), rows)
    assert no_slot["outcome"] == "review" and "no_slot_weight" in no_slot["flags"]

    cohort = resolution.score_cell(_cell("PHU703571", plan_kg=28300, slot_kg=28300), rows)
    assert cohort["outcome"] == "review" and "outside_mis_entered_cohort" in cohort["flags"]

    nothing = resolution.score_cell(_cell("ZZZ000000", slot_kg=12000), rows)
    assert nothing["outcome"] == "none" and nothing["container_no"] is None


def test_verifier_needs_both_channels_and_no_rival():
    rows = [_bl("TCNU7936445", 26590), _bl("TCNU7936446", 28120), _bl("BEAU4025684", 28100)]
    ok, _ = resolution.verify_link(_cell("CNU793645", slot_kg=28100), "TCNU7936446", rows)
    assert ok
    ok, note = resolution.verify_link(_cell(_ROW14, slot_kg=28100), "TCNU7936445", rows)
    assert not ok and "contradicts" in note
    ok, note = resolution.verify_link(_cell(_ROW14), "TCNU7936445", rows)
    assert not ok and "No independent weight" in note
    ok, note = resolution.verify_link(_cell(_ROW14, slot_kg=28100), "NOPE1234567", rows)
    assert not ok
    rival = rows + [_bl("TCNU7936447", 28080)]
    ok, note = resolution.verify_link(_cell("CNU793645", slot_kg=28100), "TCNU7936446", rival)
    assert not ok and "TCNU7936447" in note


def test_public_case_links_fourteen_cells_and_holds_row_fourteen(tmp_path):
    with GraphStore(str(tmp_path / "maritime")) as store:
        load_public_case(store)
        load_public_case(store)
        detail = case_detail(store, _CASE)
        decisions = store.read("MATCH (d:Decision) RETURN count(d) AS n")[0]["n"]
        slots = store.read("MATCH (s:SlotObservation) RETURN count(s) AS n")[0]["n"]

    summary = detail["resolution"]["summary"]
    assert summary["cells"] == 16 and summary["linked"] == 14 and summary["review"] == 2
    assert summary["linked_by"] == {resolution.RULE_METHOD: 14}
    assert decisions == 16 and slots == 49
    cells = _cells(detail)
    assert cells[_ROW14]["state"] == "review"
    assert cells["MAU470821"]["current"]["container_no"] == "CMAU4708219"
    assert cells["PZU478918"]["current"]["container_no"] == "APZU4789180"
    assert cells["PZU478918"]["slot"]["slot"] == "0421690"
    linked = {item["container_no"] for item in detail["weight_findings"]}
    assert len(linked) == 14 and "APZU4789180" in linked
    assert {item["container_no"] for item in detail["weight_candidates"]} == {
        "TCNU7936445", "CMAU4708219"}
    assert len(detail["resolution"]["slot_findings"]) == 16
    labels = {node["label"] for node in detail["graph"]["nodes"]}
    assert {"Decision", "SlotObservation"} <= labels
    assert {"FROM", "TO", "SAME_SLOT"} <= {edge["type"] for edge in detail["graph"]["edges"]}


def test_reviewer_decisions_supersede_and_never_edit(tmp_path):
    with GraphStore(str(tmp_path / "maritime")) as store:
        load_public_case(store)
        plan_key = _cells(case_detail(store, _CASE))[_ROW14]["key"]
        first = resolution.review_cell(store, _CASE, plan_key, action="confirm", note="checked")
        second = resolution.review_cell(store, _CASE, plan_key, action="reject")
        load_public_case(store)
        cell = _cells(case_detail(store, _CASE))[_ROW14]
        with pytest.raises(ValueError):
            resolution.review_cell(store, _CASE, plan_key, action="confirm",
                                   container_no="ZZZU0000000")

    assert first["seq"] == 2 and first["status"] == "confirmed"
    assert second["seq"] == 3 and second["status"] == "rejected"
    assert cell["state"] == "rejected" and cell["current"]["key"] == second["key"]
    history = cell["history"]
    assert [d["seq"] for d in history] == [3, 2, 1]
    assert history[1]["superseded_by"] == second["key"]
    assert history[2]["method"] == resolution.RULE_METHOD and history[2]["status"] == "proposed"
    assert "checked" in history[1]["reason"]


def test_bay_forty_one_plan_matches_a_bay_forty_two_case(tmp_path):
    bill = {"case_id": "BAY-ALIAS", "vessel": "Test Vessel", "bay": "42", "name": "bl.pdf",
            "source_sha256": "a" * 64,
            "observations": [{"container_id": "GESU6768428", "basis": "gross_cargo_weight",
                              "raw_amount": "27,615", "unit": "KGS", "page": 1,
                              "evidence": "GESU6768428 27,615 KGS"}]}
    plan = {**bill, "bay": "41", "name": "plan.pdf", "source_sha256": "b" * 64,
            "observations": [{"container_id": "ESU676842", "basis": "planned_vgm",
                              "raw_amount": "6.4", "unit": "MT", "page": 1,
                              "evidence": "ESU676842 6.4 MT"}]}
    with GraphStore(str(tmp_path / "upload")) as store:
        save_reviewed_weights(store, bill)
        key = save_reviewed_weights(store, plan)
        detail = case_detail(store, key)
    assert [item["container_no"] for item in detail["weight_candidates"]] == ["GESU6768428"]
    cell, = detail["resolution"]["cells"]
    assert cell["state"] == "review" and "no_slot_weight" in cell["rule"]["flags"]


def test_adjudicator_link_is_kept_only_when_the_verifier_agrees(tmp_path):
    with GraphStore(str(tmp_path / "maritime")) as store:
        load_public_case(store)
        cells = _cells(case_detail(store, _CASE))
        row14 = cells[_ROW14]["key"]
        client = _fake_client({"decision": "link", "candidate_id": "C1",
                               "relation": "SAME_CONTAINER", "evidence_ids": ["E1", "E3"],
                               "reason": "The stub matches C1."})
        held = adjudicate(store, _CASE, row14, client=client)
        request = client.messages.create.call_args.kwargs
        body = json.loads(request["messages"][0]["content"][0]["text"])

        clean = cells["PZU478918"]["key"]
        resolution.review_cell(store, _CASE, clean, action="reject")
        kept = adjudicate(store, _CASE, clean, client=_fake_client({
            "decision": "link", "candidate_id": "C1", "relation": "SAME_CONTAINER",
            "evidence_ids": ["E1", "E3", "E4"], "reason": "ID and slot weight agree."}))
        with pytest.raises(ValueError):
            adjudicate(store, _CASE, clean, client=_fake_client({}))
        detail = case_detail(store, _CASE)

    assert request["model"] == "claude-haiku-5-5"
    assert request["thinking"] == {"type": "disabled"}
    schema = request["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False
    assert body["evidence"]["E1"].endswith(_ROW14)
    assert "28.1 t" in body["evidence"][f"E{len(body['candidates']) + 3}"]
    assert held["status"] == "proposed" and held["verifier"]["accepted"] is False
    assert "contradicts" in held["verifier"]["note"]
    assert held["method"] == "llm:claude-haiku-5-5+verify"
    assert held["answer"]["tokens_in"] == 900
    assert kept["status"] == "confirmed" and kept["verifier"]["accepted"] is True
    assert detail["resolution"]["summary"]["linked_by"]["llm:claude-haiku-5-5+verify"] == 1


def test_packet_numbers_evidence_and_shows_both_channels():
    rows = [dict(_bl("TCNU7936445", 26590), segment="CNU793644", diffs=[], unread=0)]
    body, ids = packet({**_cell(_ROW14, slot_kg=28100), "bay": "42", "row": "14",
                        "level": 1}, rows)
    assert ids == ["E1", "E2", "E3", "E4"]
    assert body["candidates"][0]["bl_minus_slot_weight_t"] == -1.51
    assert "slot 0421492" in body["evidence"]["E2"]


def test_link_endpoints_review_and_adjudicate(tmp_path):
    calls = []

    def fake(store, case_key, plan_key):
        calls.append((case_key, plan_key))
        return resolution.record_adjudication(
            store, case_key, plan_key, method="llm:fake+verify", model="fake",
            answer={"decision": "needs_review", "evidence_ids": ["E1"], "reason": "Unsure."},
            container_no=None)

    with TestClient(create_app(tmp_path / "store", adjudicate=fake)) as client:
        detail = client.get(f"/api/evidence/cases/{_CASE}").json()
        plan_key = _cells(detail)[_ROW14]["key"]
        body = {"case_key": _CASE, "plan_key": plan_key}
        adjudicated = client.post("/api/evidence/links/adjudicate", json=body).json()
        reviewed = client.post("/api/evidence/links/review",
                               json={**body, "action": "confirm"}).json()
        bad = client.post("/api/evidence/links/review", json={**body, "action": "merge"})
        missing = client.post("/api/evidence/links/review",
                              json={**body, "plan_key": "nope", "action": "confirm"})

    assert calls == [(_CASE, plan_key)]
    assert adjudicated["decision"]["status"] == "proposed"
    assert reviewed["decision"]["status"] == "confirmed" and reviewed["decision"]["seq"] == 3
    assert _cells(reviewed["detail"])[_ROW14]["state"] == "linked"
    assert bad.status_code == 400 and missing.status_code == 400


def test_evidence_ask_sees_the_link_decision(tmp_path):
    from shipset.evidence_ask import _case_blocks

    with GraphStore(str(tmp_path / "maritime")) as store:
        load_public_case(store)
        detail = case_detail(store, _CASE)
    sources = {}
    blocks, _ = _case_blocks(detail, sources, number="TCNU7936445")
    decision_key = _cells(detail)[_ROW14]["current"]["key"]
    block = next(item for item in blocks if item["source"] == decision_key)
    assert "contradicts" not in sources[decision_key]["title"]
    assert "28.1 t" in json.dumps(block)
    whole, _ = _case_blocks(detail, {})
    assert sum(item["source"].endswith("/decision/1") for item in whole) == 2
