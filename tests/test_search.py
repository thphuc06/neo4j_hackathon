"""Full-text search over ``Value.raw`` (SPEC 7.2, 10.2; FR-10)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shipset.api import create_app
from shipset.ingest import ingest_fixtures
from shipset.search import search_values
from shipset.store import GraphStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """A store built from the committed fixtures, shared by the read-only tests below."""
    s = GraphStore(str(tmp_path_factory.mktemp("search") / "store"))
    s.apply_schema()
    ingest_fixtures(s, FIXTURES)
    yield s
    s.close()


def test_a_seal_number_is_found_in_every_document_that_states_it(built):
    rows = search_values(built, "RS19252914")
    assert sorted(rows, key=lambda r: r["key"]) == [
        {
            "document_type": doc_type,
            "field": "seal_no",
            "raw": "RS19252914",
            "key": f"SHP-001/{doc_type}/seal_no@1",
            "current": True,
        }
        for doc_type in (
            "commercial_invoice",
            "container_seal_notice",
            "draft_bl",
            "health_certificate",
            "packing_list",
            "shipping_instruction",
        )
    ]


def _raws(reader, term: str) -> set[str]:
    return {row["raw"] for row in search_values(reader, term)}


@pytest.mark.parametrize(
    ("term", "found", "not_found"),
    [
        # Punctuation splits words: "16,300.00 KGS" is the words 16, 300, 00 and kgs.
        ("300", {"16,300.00 KGS", "14,300.00 KGS"}, {"16300 kg"}),
        ("16300", {"16300 kg", "16300.00"}, {"16,300.00 KGS"}),
        ("kgs", {"16,300.00 KGS"}, {"16300 kg"}),
        # "ZPAU 043137-7" is the words zpau, 043137 and 7; the joined form is one other word.
        ("043137", {"ZPAU 043137-7", "ZPAU-043137-7"}, {"ZPAU0431377"}),
        ("ZPAU0431377", {"ZPAU0431377"}, {"ZPAU 043137-7"}),
        ("0431377", set(), {"ZPAU 043137-7", "ZPAU0431377"}),
        # "M/V JADE HERON" is m, v, jade and heron; case is ignored.
        ("heron", {"M/V JADE HERON", "JADE HERON"}, set()),
    ],
)
def test_raw_values_are_found_by_their_words_only(built, term, found, not_found):
    raws = _raws(built, term)
    assert found <= raws
    assert not (not_found & raws)


def test_limit_caps_the_hits(built):
    assert len(search_values(built, "kgs", limit=3)) == 3
    with pytest.raises(ValueError):
        search_values(built, "kgs", limit=0)


def test_a_blank_term_finds_nothing(built):
    assert search_values(built, "  ") == []


@pytest.fixture
def client(tmp_path):
    """Serve a disposable store through the in-process API test client."""
    path = tmp_path / "store"
    with GraphStore(str(path)) as store:
        store.apply_schema()
        ingest_fixtures(store, FIXTURES)
    with TestClient(create_app(path)) as test_client:
        yield test_client


def test_api_search_scopes_current_hits_by_shipment_and_field(client):
    broad = client.get("/api/search", params={"q": "kgs"})
    assert broad.status_code == 200
    params = {"q": "kgs", "shipment": "SHP-004", "field": "gross_weight_kg"}
    scoped = client.get("/api/search", params=params)
    assert scoped.status_code == 200
    assert scoped.json() == [
        hit
        for hit in broad.json()
        if hit["document"].startswith("SHP-004/") and hit["field"] == "gross_weight_kg"
    ]
    assert 0 < len(scoped.json()) < len(broad.json())


def test_api_search_keeps_stale_current_copies_and_excludes_the_superseded_source(client):
    ref = "SHP-001"
    path = f"/api/shipments/{ref}"
    params = {"q": "RS19252914", "shipment": ref, "field": "seal_no"}
    before = client.get("/api/search", params=params).json()
    assert len(before) == 6
    scenario = client.get(f"{path}/scenario")
    change = client.post(f"{path}/changes", json=scenario.json())
    assert change.status_code == 200

    after = client.get("/api/search", params=params)
    assert after.status_code == 200
    source = f"{ref}/container_seal_notice"
    assert {hit["document"] for hit in after.json()} == {
        hit["document"] for hit in before if hit["document"] != source
    }
    assert {hit["document"] for hit in after.json()} == {
        f"{ref}/{finding['document_type']}"
        for finding in change.json()["new_findings"]
        if finding["check"] == "C1"
    }
