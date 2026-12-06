from fastapi.testclient import TestClient

from shipset.api import create_app
from shipset.evidence import case_detail, load_public_case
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
        assert client.post(url, json=observed).status_code == 400
        detail = client.post(url, json=declared).json()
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
        assert client.get(f"{url}/upload:{_BILL}").json() == detail
        assert client.get("/api/shipments").json() == []
