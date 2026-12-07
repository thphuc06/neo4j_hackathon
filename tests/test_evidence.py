import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from shipset.api import create_app
from shipset.document_extract import extract_document
from shipset.evidence import _status, case_detail, load_public_case, save_document
from shipset.store import GraphStore

_BILL = "OOLU2761862930"
_FIRST = "DFSU7485925"
_SECOND = "OOCU8650488"


def test_public_customs_case_preserves_the_contrary_operator_email(tmp_path):
    with GraphStore(str(tmp_path / "customs-evidence")) as store:
        load_public_case(store)
        load_public_case(store)
        detail = case_detail(store, f"public:{_BILL}")

    first, second = detail["containers"]
    assert (first["container_no"], first["status"]) == (_FIRST, "mismatch")
    assert (second["container_no"], second["status"]) == (_SECOND, "conflicting_observations")
    assert {c["seal_no"] for c in second["claims"] if c["role"] == "observed"} == {
        "OOLJVC6183", "OOLJVC6383",
    }
    assert len(detail["documents"]) == 6
    assert any(doc["source_url"].endswith("#page=88") for doc in detail["documents"])
    assert {edge["type"] for edge in detail["graph"]["edges"]} == {
        "HAS_EVIDENCE", "STATES_SEAL", "FOR_CONTAINER",
    }


def test_review_requires_a_matching_bill_and_retries_do_not_duplicate_claims(tmp_path):
    declared = {
        "bill_of_lading": _BILL,
        "name": "jnch-3383103-bill-of-lading.pdf",
        "document_type": "bill_of_lading",
        "source_sha256": "a" * 64,
        "observations": [
            {"container_no": _FIRST, "seal_no": "OOLJVC6382", "page": 1,
             "evidence": f"{_FIRST} / OOLJVC6382"},
        ],
    }
    observed = {
        **declared,
        "name": "jnch-3383103-terminal-incident-report.pdf",
        "document_type": "terminal_incident_report",
        "source_sha256": "b" * 64,
        "observations": [
            {"container_no": _FIRST, "seal_no": "OOLJVC6182", "page": 1,
             "evidence": f"{_FIRST} / OOLJVC6182"},
        ],
    }
    with TestClient(create_app(tmp_path / "store")) as client:
        url = "/api/evidence/cases"
        detail = client.post(url, json=declared).json()
        assert detail["linked_by"] == "reference"
        assert detail["containers"][0]["status"] == "incomplete"
        wrong_container = {**observed, "observations": [
            {"container_no": _SECOND, "seal_no": "OOLJVC6183", "page": 1,
             "evidence": f"{_SECOND} / OOLJVC6183"},
        ]}
        rejected = client.post(url, json=wrong_container)
        assert rejected.status_code == 400
        assert _SECOND in rejected.json()["detail"]
        assert client.post(url, json=observed).status_code == 200
        detail = client.post(url, json=observed).json()
        assert detail["containers"][0]["status"] == "mismatch"
        assert len(detail["documents"]) == 2
        assert len(detail["containers"][0]["claims"]) == 2
        reloaded = client.get(f"{url}/upload:{_BILL}").json()
        assert reloaded == {key: value for key, value in detail.items() if key != "linked_by"}
        assert client.get("/api/shipments").json() == []


# --- phase 8: documents from any issuer --------------------------------------------------------

_URL = "/api/evidence/cases"
_PAN_CONTAINER = "CMAU9491234"
_CARRIER_SEAL = "R6339271"
_CUSTOMS_SEAL = "4563361"


def seal(container, seal_no, *, party="unknown", label=None, page=1, evidence=None):
    return {"container_no": container, "seal_no": seal_no, "seal_party": party,
            "seal_label": label, "page": page, "evidence": evidence or f"{container} / {seal_no}"}


_counter = iter(range(1, 10_000))


def review(document_type, observations, *, references=None, bill=None, case_key=None, name=None):
    digest = f"{next(_counter):064x}"
    payload = {"document_type": document_type, "name": name or f"{document_type}.pdf",
               "source_sha256": digest, "observations": observations,
               "references": references or []}
    if bill is not None:
        payload["bill_of_lading"] = bill
    if case_key is not None:
        payload["case_key"] = case_key
    return payload


def post(client, payload, status=200):
    response = client.post(_URL, json=payload)
    assert response.status_code == status, response.text
    return response.json()


def ref(kind, value):
    return {"kind": kind, "value": value}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "store")) as test_client:
        yield test_client


def test_observed_document_may_arrive_before_the_bill_and_its_case_stays_incomplete(client):
    observed = review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")], bill=_BILL)

    detail = post(client, observed)

    assert detail["linked_by"] == "reference"
    assert detail["case"]["key"] == f"upload:{_BILL}"
    assert [c["status"] for c in detail["containers"]] == ["incomplete"]
    declared = review("bill_of_lading", [seal(_FIRST, "OOLJVC6382")], bill=_BILL)
    assert post(client, declared)["containers"][0]["status"] == "mismatch"


def test_panchanama_with_a_customs_seal_matches_the_declared_line_seal(client):
    """The 2026-12-06 failure: two seals on one container were saved as conflicting."""
    bill = review("bill_of_lading", [seal(_PAN_CONTAINER, _CARRIER_SEAL, party="carrier")],
                  bill="SIM0001")
    post(client, bill)
    panchanama = review(
        "customs_examination_report",
        [
            seal(_PAN_CONTAINER, _CUSTOMS_SEAL, party="customs", label="Customs Bottle Seal no.",
                 page=2, evidence=f"stuffed in Container No. {_PAN_CONTAINER} having Customs "
                                  f"Bottle Seal no. {_CUSTOMS_SEAL}"),
            seal(_PAN_CONTAINER, _CARRIER_SEAL, party="carrier", page=2,
                 label="Shipping line Bottle Seal No.",
                 evidence=f"Container No. {_PAN_CONTAINER} having Customs Bottle Seal no. "
                          f"{_CUSTOMS_SEAL} and Shipping line Bottle Seal No. {_CARRIER_SEAL}"),
        ],
        bill="SIM0001",
    )

    detail = post(client, panchanama)

    container, = detail["containers"]
    assert container["status"] == "match"
    assert container["additional_seals"] == [_CUSTOMS_SEAL]
    flags = {(c["seal_no"], c["role"]): c["additional"] for c in container["claims"]}
    assert flags == {(_CARRIER_SEAL, "declared"): False, (_CARRIER_SEAL, "observed"): False,
                     (_CUSTOMS_SEAL, "observed"): True}
    observed = {c["seal_no"]: c for c in container["claims"] if c["role"] == "observed"}
    assert (observed[_CUSTOMS_SEAL]["party"], observed[_CUSTOMS_SEAL]["label"]) == (
        "customs", "Customs Bottle Seal no.")


def test_lta_bill_number_with_spaces_is_normalised_into_the_case_key(client):
    payload = review("bill_of_lading", [seal(_PAN_CONTAINER, "123456")], bill="ABC/123 - 000")

    detail = post(client, payload)

    assert detail["case"]["key"] == "upload:ABC/123-000"
    assert detail["case"]["bill_of_lading"] == "ABC/123-000"
    assert [r["key"] for r in detail["references"]] == ["bill_of_lading:ABC/123-000"]


def test_lta_container_with_a_wrong_category_letter_is_refused_with_its_reason(client):
    payload = review("bill_of_lading", [seal("YMHC111111", "123456")], bill="ABC/123 - 000")

    detail = post(client, payload, status=400)["detail"]

    assert "YMHC111111" in detail
    assert "category letter must be U, J or Z" in detail


def test_extracted_lta_document_flows_into_a_saved_case(client):
    answer = {
        "document_type": "bill_of_lading", "bill_of_lading": "ABC/123 - 000",
        "observations": [
            {"container_no": _PAN_CONTAINER, "seal_no": "123456", "page": 1,
             "evidence": f"{_PAN_CONTAINER} / 123456"},
            {"container_no": "YMHC111111", "seal_no": "123456", "page": 1,
             "evidence": "YMHC111111 / 123456"},
        ],
    }
    message = SimpleNamespace(stop_reason="end_turn",
                              content=[SimpleNamespace(type="text", text=json.dumps(answer))])
    fake = SimpleNamespace(messages=SimpleNamespace(create=Mock(return_value=message)))

    extracted = extract_document(b"%PDF-1.7", "application/pdf", client=fake)

    assert [r["container_no"] for r in extracted["observations"]] == [_PAN_CONTAINER]
    assert "category letter must be U, J or Z" in extracted["rejected"][0]["reason"]
    payload = {"document_type": extracted["document_type"], "name": "lta.pdf",
               "source_sha256": "c" * 64, "bill_of_lading": extracted["bill_of_lading"],
               "references": [{"kind": r["kind"], "value": r["value"]}
                              for r in extracted["references"]],
               "observations": [{k: row[k] for k in ("container_no", "seal_no", "seal_party",
                                                      "seal_label", "page", "evidence")}
                                for row in extracted["observations"]]}
    assert post(client, payload)["case"]["key"] == "upload:ABC/123-000"


# --- the five linking rules, one test each -----------------------------------------------------


def test_rule_1_an_explicit_case_key_wins_and_must_exist(client):
    post(client, review("bill_of_lading", [seal(_FIRST, "OOLJVC6382")], bill=_BILL))
    other = review("bill_of_lading", [seal(_SECOND, "OOLJVC6383")], bill="OTHER-BL-1")
    post(client, other)

    chosen = review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")],
                    bill="OTHER-BL-1", case_key=f"upload:{_BILL}")
    detail = post(client, chosen)

    assert (detail["linked_by"], detail["case"]["key"]) == ("reviewer", f"upload:{_BILL}")
    missing = review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")],
                     case_key="upload:NOPE-123")
    assert "does not exist" in post(client, missing, status=400)["detail"]
    public = review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")],
                    case_key=f"public:{_BILL}")
    assert post(client, public, status=400)["detail"] == "The selected case does not exist."


def test_rule_2_a_bill_of_lading_reference_names_the_case_and_creates_it(client):
    payload = review("terminal_operations_email", [seal(_FIRST, "OOLJVC6182")],
                     references=[ref("booking", "BK-1"), ref("bill_of_lading", "oolu 2761862930")])

    detail = post(client, payload)

    assert (detail["linked_by"], detail["case"]["key"]) == ("reference", f"upload:{_BILL}")
    assert {r["key"] for r in detail["references"]} == {f"bill_of_lading:{_BILL}", "booking:BK-1"}
    types = {edge["type"] for edge in detail["graph"]["edges"]}
    assert {"HAS_REFERENCE", "CITES", "HAS_EVIDENCE", "STATES_SEAL"} <= types
    assert {n["label"] for n in detail["graph"]["nodes"]} >= {"EvidenceReference"}


def test_a_bill_printed_with_and_without_separators_is_one_case(client):
    packet = post(client, review(
        "customs_examination_report", [seal(_FIRST, "203132")],
        references=[ref("bill_of_lading", "APSLBNDNSA0082425"),
                    ref("bill_of_lading", "APSL/BNDNSA/008/24-25")]))
    assert packet["case"]["key"] == "upload:APSL/BNDNSA/008/24-25"
    assert [r["key"] for r in packet["references"]] == ["bill_of_lading:APSL/BNDNSA/008/24-25"]

    bill = post(client, review("bill_of_lading", [seal(_FIRST, "21314")],
                               references=[ref("bill_of_lading", "APSL/BNDNSA/008/24-25")]))
    assert (bill["linked_by"], bill["case"]["key"]) == ("reference", packet["case"]["key"])
    assert [c["status"] for c in bill["containers"]] == ["mismatch"]


def test_a_bill_without_separators_joins_the_case_that_holds_it_with_them(client):
    first = post(client, review("bill_of_lading", [seal(_FIRST, "21314")],
                                references=[ref("bill_of_lading", "APSL/BNDNSA/008/24-25")]))
    later = post(client, review("terminal_incident_report", [seal(_FIRST, "203132")],
                                references=[ref("bill_of_lading", "APSLBNDNSA0082425")]))

    assert (later["linked_by"], later["case"]["key"]) == ("reference", first["case"]["key"])
    assert [r["key"] for r in later["references"]] == ["bill_of_lading:APSL/BNDNSA/008/24-25"]
    assert [c["status"] for c in later["containers"]] == ["mismatch"]


def test_rule_3_a_shared_reference_joins_an_existing_case(client):
    first = post(client, review("terminal_operations_email", [seal(_FIRST, "OOLJVC6182")],
                                references=[ref("booking", "BKG 77")]))
    assert (first["linked_by"], first["case"]["key"]) == ("new", "upload-ref:booking:BKG77")
    assert first["case"]["title"] == "Booking BKG77"

    second = post(client, review("terminal_incident_report", [seal(_SECOND, "OOLJVC6183")],
                                 references=[ref("other", "X-9"), ref("booking", "bkg77")]))

    assert (second["linked_by"], second["case"]["key"]) == ("reference", "upload-ref:booking:BKG77")
    assert {c["container_no"] for c in second["containers"]} == {_FIRST, _SECOND}
    assert {r["key"] for r in second["references"]} == {"booking:BKG77", "other:X-9"}


def test_rule_3_references_in_two_cases_ask_the_reviewer(client):
    post(client, review("terminal_operations_email", [seal(_FIRST, "OOLJVC6182")],
                        references=[ref("booking", "B-1")]))
    post(client, review("terminal_operations_email", [seal(_SECOND, "OOLJVC6183")],
                        references=[ref("booking", "B-2")]))

    detail = post(client, review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")],
                                 references=[ref("booking", "B-1"), ref("booking", "B-2")]),
                  status=400)["detail"]

    assert "Choose the case this document belongs to." in detail


def test_rule_4_containers_find_the_unique_case(client):
    post(client, review("bill_of_lading", [seal(_FIRST, "OOLJVC6382"), seal(_SECOND, "OOLJVC6383")],
                        bill=_BILL))

    observed = post(client, review("terminal_incident_report", [seal(_SECOND, "OOLJVC6383")]))

    assert (observed["linked_by"], observed["case"]["key"]) == ("container", f"upload:{_BILL}")
    assert {c["container_no"]: c["status"] for c in observed["containers"]} == {
        _FIRST: "incomplete", _SECOND: "match"}


def test_rule_4_a_declared_document_joins_the_case_its_containers_cover(client):
    observed = post(client, review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")],
                                   references=[ref("booking", "BKG-5")]))

    declared = post(client, review("shipping_instruction",
                                   [seal(_FIRST, "OOLJVC6182"), seal(_SECOND, "OOLJVC6383")]))

    assert declared["linked_by"] == "container"
    assert declared["case"]["key"] == observed["case"]["key"]
    assert {c["container_no"]: c["status"] for c in declared["containers"]} == {
        _FIRST: "match", _SECOND: "incomplete"}


def test_rule_4_more_than_one_matching_case_asks_the_reviewer(client):
    post(client, review("bill_of_lading", [seal(_FIRST, "OOLJVC6382")], bill="BL-ONE-1"))
    post(client, review("bill_of_lading", [seal(_FIRST, "OOLJVC6382")], bill="BL-TWO-2"))

    detail = post(client, review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")]),
                  status=400)["detail"]

    assert "more than one case" in detail and "Choose the case" in detail


def test_rule_5_the_first_reference_makes_a_new_case_and_none_means_a_choice(client):
    created = post(client, review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")],
                                  references=[ref("shipping_bill", "SB 123456")]))
    assert created["linked_by"] == "new"
    assert created["case"]["key"] == "upload-ref:shipping_bill:SB123456"
    assert created["case"].get("bill_of_lading") is None
    assert created["containers"][0]["status"] == "incomplete"

    nothing = post(client, review("terminal_incident_report", [seal(_SECOND, "OOLJVC6183")]),
                   status=400)
    assert nothing["detail"] == "Choose the case this document belongs to."


def test_retrying_a_saved_file_keeps_its_case_and_how_it_was_linked(client):
    payload = review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")],
                     references=[ref("booking", "BKG-9")])
    first = post(client, payload)

    again = post(client, payload)

    assert (again["case"]["key"], again["linked_by"]) == (first["case"]["key"], "new")
    assert len(again["documents"]) == 1 and len(again["containers"][0]["claims"]) == 1
    elsewhere = {**payload, "references": [], "bill_of_lading": "OTHER-BL-9"}
    assert "another case" in post(client, elsewhere, status=400)["detail"]


def test_observed_containers_outside_the_declared_bill_are_still_refused(client):
    post(client, review("bill_of_lading", [seal(_FIRST, "OOLJVC6382")], bill=_BILL))

    detail = post(client, review("terminal_incident_report", [seal(_SECOND, "OOLJVC6183")],
                                 bill=_BILL), status=400)["detail"]

    assert _SECOND in detail and "bill of lading" in detail


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"document_type": "weighbridge_ticket"}, "not supported"),
        ({"document_type": "unsupported"}, "not supported"),
        ({"references": [ref("passport", "X123")]}, "known reference type"),
        ({"references": [ref("bill_of_lading", "A")]}, "valid bill of lading"),
        ({"name": "   "}, "needs a filename"),
    ],
)
def test_invalid_review_fields_are_refused_with_a_message(client, updates, message):
    payload = {**review("bill_of_lading", [seal(_FIRST, "OOLJVC6382")], bill=_BILL), **updates}

    assert message in post(client, payload, status=400)["detail"]


def test_party_and_partial_ids_are_validated_on_save(client):
    bad_party = review("bill_of_lading", [seal(_FIRST, "OOLJVC6382", party="forwarder")],
                       bill=_BILL)
    assert "seal party" in post(client, bad_party, status=400)["detail"]
    stem = review("bill_of_lading", [seal("TCNU793644", "S1", evidence="TCNU793644 / S1")],
                  bill=_BILL)
    assert "four letters and seven digits" in post(client, stem, status=400)["detail"]


def test_old_payloads_without_references_party_or_label_still_save(client):
    payload = {"bill_of_lading": _BILL, "document_type": "bill_of_lading", "name": "bl.pdf",
               "source_sha256": "d" * 64,
               "observations": [{"container_no": _FIRST, "seal_no": "OOLJVC6382", "page": 1,
                                 "evidence": f"{_FIRST} / OOLJVC6382"}]}

    detail = post(client, payload)

    claim = detail["containers"][0]["claims"][0]
    assert (claim["party"], claim.get("label")) == ("unknown", None)
    assert detail["linked_by"] == "reference"


def test_graph_nodes_record_party_label_references_and_linking(client):
    detail = post(client, review(
        "customs_examination_report",
        [seal(_PAN_CONTAINER, _CUSTOMS_SEAL, party="customs", label="Customs Bottle Seal no.")],
        references=[ref("other", "PAN-1")]))

    nodes = {n["label"]: n["props"] for n in detail["graph"]["nodes"]}
    assert nodes["SealObservation"]["party"] == "customs"
    assert nodes["SealObservation"]["label"] == "Customs Bottle Seal no."
    assert nodes["EvidenceDocument"]["linked_by"] == "new"
    assert nodes["EvidenceReference"] == {"key": "other:PAN-1", "kind": "other",
                                          "value": "PAN-1"}


def test_a_document_cites_at_most_20_references(tmp_path):
    with GraphStore(str(tmp_path / "store")) as store:
        refs = [ref("other", f"REF-{i:02d}") for i in range(20)]
        saved = save_document(store, review("terminal_incident_report",
                                            [seal(_FIRST, "OOLJVC6182")], references=refs))
        detail = case_detail(store, saved["case_key"])
        assert len(detail["references"]) == 20
        with pytest.raises(ValueError, match="at most 20"):
            save_document(store, review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")],
                                        references=refs + [ref("other", "REF-99")]))


# --- _status: party-aware comparison of claims (section 4.5) ----------------------------------


def claim(role, seal_no, *, party="unknown", document="d1"):
    return {"role": role, "seal_no": seal_no, "party": party, "document_key": document}


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        # incomplete
        ([claim("declared", "A")], "incomplete"),
        ([claim("observed", "A")], "incomplete"),
        # the old rules called two seals on one container in one document a conflict
        ([claim("declared", "A", party="carrier"),
          claim("observed", "A", party="carrier", document="p"),
          claim("observed", "B", party="customs", document="p")], "match"),
        ([claim("declared", "A"), claim("observed", "A", document="p"),
          claim("observed", "B", document="p")], "mismatch"),  # B is an unknown-party seal
        # additional customs and terminal seals do not mismatch
        ([claim("declared", "A"), claim("observed", "A", document="p"),
          claim("observed", "T1", party="terminal", document="p")], "match"),
        # a declared seal that was never seen
        ([claim("declared", "A"), claim("declared", "B", party="shipper"),
          claim("observed", "A", document="p")], "mismatch"),
        # a carrier seal that is not declared
        ([claim("declared", "A"), claim("observed", "A", document="p"),
          claim("observed", "C", party="carrier", document="p")], "mismatch"),
        # prefixes and spacing do not matter
        ([claim("declared", "Seal No. ML-123"), claim("observed", "ml 123", document="p")],
         "match"),
        # conflicting observations: two documents, one bucket, different sets
        ([claim("declared", "A"), claim("observed", "A", document="p"),
          claim("observed", "B", document="q")], "conflicting_observations"),
        # different buckets in different documents are not compared with each other
        ([claim("declared", "A"), claim("observed", "A", party="carrier", document="p"),
          claim("observed", "B", party="customs", document="q")], "match"),
        # conflicting declarations beat conflicting observations
        ([claim("declared", "A", document="b1"), claim("declared", "Z", document="b2"),
          claim("observed", "A", document="p"), claim("observed", "B", document="q")],
         "conflicting_declarations"),
        # the same set in two documents is no conflict
        ([claim("declared", "A", document="b1"), claim("declared", "A", document="b2"),
          claim("observed", "A", document="p")], "match"),
    ],
)
def test_status_is_party_aware(claims, expected):
    assert _status(claims) == expected


# --- packets, junk references and manifests (2026-12-07 Tawakkal run) -------------------------

def test_a_packet_with_two_dated_examinations_gets_one_document_node_each(client):
    bill = post(client, review("bill_of_lading", [seal(_FIRST, "21314"), seal(_SECOND, "21315")],
                               references=[ref("bill_of_lading", "APSL/008")]))
    first = {**seal(_FIRST, "203132", page=39), "source_document": "Panchanama dated 05.08.2024"}
    second = [
        {**seal(_FIRST, "4649102", page=96), "source_document": "Panchanama dated 14.08.2025"},
        {**seal(_SECOND, "4649103", page=96), "source_document": "Panchanama  dated 14.08.2025"},
        {**seal(_SECOND, "5279213", party="customs", page=96),
         "source_document": "panchanama dated 14.08.2025"},
    ]
    payload = review("customs_examination_report", [*second, first],
                     references=[ref("bill_of_lading", "APSL/008")], name="scn.pdf")
    detail = post(client, payload)
    assert detail["case"]["key"] == bill["case"]["key"]
    parts = sorted((d for d in detail["documents"] if d["document_type"] != "bill_of_lading"),
                   key=lambda d: d["page"])
    assert [(d["name"], d["page"]) for d in parts] == [
        ("scn.pdf · Panchanama dated 05.08.2024", 39),
        ("scn.pdf · Panchanama dated 14.08.2025", 96),
    ]
    assert [d["key"] for d in parts] == [f"upload:{payload['source_sha256']}#{n}" for n in (1, 2)]
    # one file is one source: two dates in it are not conflicting observations
    statuses = {c["container_no"]: c["status"] for c in detail["containers"]}
    assert statuses == {_FIRST: "mismatch", _SECOND: "mismatch"}
    second_box = next(c for c in detail["containers"] if c["container_no"] == _SECOND)
    assert second_box["additional_seals"] == ["5279213"]
    # a retry of the same file finds its case and writes nothing new
    again = post(client, payload)
    assert again["documents"] == detail["documents"]


def test_a_file_with_one_titled_document_keeps_its_file_key(client):
    row = {**seal(_FIRST, "OOLJVC6382"), "source_document": "Bill of lading"}
    payload = review("bill_of_lading", [row], references=[ref("bill_of_lading", "B123")])
    detail = post(client, payload)
    assert [d["key"] for d in detail["documents"]] == [f"upload:{payload['source_sha256']}"]


def test_a_junk_reference_is_refused_on_review(client):
    response = client.post(_URL, json=review("terminal_operations_email",
                                             [seal(_FIRST, "OOLJVC6182")],
                                             references=[ref("invoice", "01")]))
    assert response.status_code == 400
    assert "invoice reference" in response.json()["detail"]


def test_a_bare_igm_cites_the_line_numbered_igm_of_its_case(client):
    first = post(client, review("terminal_operations_email", [seal(_FIRST, "OOLJVC6182")],
                                references=[ref("manifest", "2384497/01/0"),
                                            ref("manifest", "IGM no. 2384497")]))
    assert {r["key"] for r in first["references"]} == {"manifest:2384497/01/0"}
    second = post(client, review("terminal_incident_report", [seal(_FIRST, "OOLJVC6182")],
                                 references=[ref("manifest", "2384497"),
                                             ref("booking", "BKG 77")],
                                 case_key=first["case"]["key"]))
    assert {r["key"] for r in second["references"]} == {"manifest:2384497/01/0", "booking:BKG77"}
