"""The lineage map (SPEC 7.4): every issued value has one upstream, chains end at a source."""

from __future__ import annotations

import pytest

from shipset import labels, lineage
from shipset import models as m
from shipset.lineage import (
    AGGREGATE,
    LINEAGE,
    assert_acyclic,
    downstream_of,
    is_aggregate,
    source_of,
    upstream_of,
)

ISSUED = [t for t, role in m.DOCUMENT_ROLE_BY_TYPE.items() if role == m.ROLE_ISSUED]
SOURCES = [t for t, role in m.DOCUMENT_ROLE_BY_TYPE.items() if role == m.ROLE_SOURCE]


def _depth(key):
    depth = 0
    while key in LINEAGE:
        key = LINEAGE[key]
        depth += 1
    return depth


def test_lineage_is_acyclic():
    assert_acyclic()


@pytest.mark.parametrize("key", sorted(LINEAGE))
def test_every_chain_ends_at_a_source_document_within_three_hops(key):
    end = source_of(*key)
    assert m.DOCUMENT_ROLE_BY_TYPE[end[0]] == m.ROLE_SOURCE
    assert 1 <= _depth(key) <= 3


def test_maximum_depth_is_three():
    assert max(_depth(key) for key in LINEAGE) == 3


@pytest.mark.parametrize("doc_type", ISSUED)
def test_every_issued_field_has_a_lineage_entry(doc_type):
    missing = [f for f in labels.fields_of(doc_type) if (doc_type, f) not in LINEAGE]
    assert missing == []


@pytest.mark.parametrize(("key", "target"), sorted(LINEAGE.items()))
def test_lineage_keys_and_targets_are_stated_fields(key, target):
    (doc_type, field), (up_type, up_field) = key, target
    assert m.DOCUMENT_ROLE_BY_TYPE[doc_type] == m.ROLE_ISSUED
    assert field in labels.fields_of(doc_type)
    assert up_field in labels.fields_of(up_type)


def test_source_documents_have_no_entries():
    assert [k for k in LINEAGE if k[0] in SOURCES] == []


@pytest.mark.parametrize(
    ("issued", "upstream"),
    [  # the example rows of SPEC 7.4
        ((m.DOC_SHIPPING_INSTRUCTION, "vessel"), (m.DOC_BOOKING_CONFIRMATION, "vessel")),
        ((m.DOC_DRAFT_BL, "vessel"), (m.DOC_SHIPPING_INSTRUCTION, "vessel")),
        ((m.DOC_PACKING_LIST, "seal_no"), (m.DOC_CONTAINER_SEAL_NOTICE, "seal_no")),
        ((m.DOC_COMMERCIAL_INVOICE, "seal_no"), (m.DOC_PACKING_LIST, "seal_no")),
        ((m.DOC_HEALTH_CERTIFICATE, "seal_no"), (m.DOC_PACKING_LIST, "seal_no")),
        ((m.DOC_PACKING_LIST, "net_weight_kg"), (m.DOC_LOADING_TALLY, "net_weight_kg")),
        ((m.DOC_COMMERCIAL_INVOICE, "net_weight_kg"), (m.DOC_PACKING_LIST, "net_weight_kg")),
    ],
)
def test_upstream_of_spec_examples(issued, upstream):
    assert upstream_of(*issued) == upstream


def test_upstream_of_a_source_value_is_none():
    assert upstream_of(m.DOC_BOOKING_CONFIRMATION, "vessel") is None


def test_downstream_of_seal_notice_seal_is_every_document_that_copies_it():
    assert downstream_of(m.DOC_CONTAINER_SEAL_NOTICE, "seal_no") == (
        (m.DOC_PACKING_LIST, "seal_no"),
        (m.DOC_COMMERCIAL_INVOICE, "seal_no"),
        (m.DOC_HEALTH_CERTIFICATE, "seal_no"),
        (m.DOC_SHIPPING_INSTRUCTION, "seal_no"),
        (m.DOC_DRAFT_BL, "seal_no"),
    )


def test_downstream_of_booking_vessel_sorted_by_depth_then_document():
    assert downstream_of(m.DOC_BOOKING_CONFIRMATION, "vessel") == (
        (m.DOC_COMMERCIAL_INVOICE, "vessel"),
        (m.DOC_SHIPPING_INSTRUCTION, "vessel"),
        (m.DOC_DRAFT_BL, "vessel"),
        (m.DOC_HEALTH_CERTIFICATE, "vessel"),
    )


def test_downstream_of_a_leaf_is_empty():
    assert downstream_of(m.DOC_DRAFT_BL, "seal_no") == ()


@pytest.mark.parametrize(("key", "upstream"), sorted(LINEAGE.items()))
def test_every_value_is_downstream_of_its_upstream(key, upstream):
    assert key in downstream_of(*upstream)


def test_downstream_of_repeated_calls_agree():
    first = downstream_of(m.DOC_BOOKING_CONFIRMATION, "shipper")
    assert first == downstream_of(m.DOC_BOOKING_CONFIRMATION, "shipper")
    assert first == (
        (m.DOC_SHIPPING_INSTRUCTION, "shipper"),
        (m.DOC_DRAFT_BL, "shipper"),
    )


@pytest.mark.parametrize(
    ("start", "source"),
    [
        ((m.DOC_DRAFT_BL, "seal_no"), (m.DOC_CONTAINER_SEAL_NOTICE, "seal_no")),
        ((m.DOC_DRAFT_BL, "goods_description"), (m.DOC_SALES_CONTRACT, "goods_description")),
        ((m.DOC_HEALTH_CERTIFICATE, "consignee"), (m.DOC_SALES_CONTRACT, "consignee")),
        ((m.DOC_HEALTH_CERTIFICATE, "vessel"), (m.DOC_BOOKING_CONFIRMATION, "vessel")),
        ((m.DOC_COMMERCIAL_INVOICE, "etd"), (m.DOC_BOOKING_CONFIRMATION, "etd")),
        ((m.DOC_PACKING_LIST, "total_cartons"), (m.DOC_LOADING_TALLY, "total_cartons")),
        ((m.DOC_BOOKING_CONFIRMATION, "vessel"), (m.DOC_BOOKING_CONFIRMATION, "vessel")),
    ],
)
def test_source_of(start, source):
    assert source_of(*start) == source


def test_source_of_an_issued_field_without_lineage_raises_key_error():
    with pytest.raises(KeyError):
        source_of(m.DOC_DRAFT_BL, "etd")  # the draft B/L does not state an ETD


def test_aggregate_entries_are_the_packing_list_totals():
    assert AGGREGATE == {
        (m.DOC_PACKING_LIST, "total_cartons"),
        (m.DOC_PACKING_LIST, "net_weight_kg"),
        (m.DOC_PACKING_LIST, "gross_weight_kg"),
    }
    assert is_aggregate(m.DOC_PACKING_LIST, "net_weight_kg") is True
    assert is_aggregate(m.DOC_COMMERCIAL_INVOICE, "net_weight_kg") is False


@pytest.mark.parametrize("key", sorted(AGGREGATE))
def test_aggregate_upstream_document_has_line_items(key):
    assert key in LINEAGE
    assert labels.LAYOUTS[LINEAGE[key][0]].table is not None


def test_assert_acyclic_reports_a_cycle(monkeypatch):
    # booking.vessel <- draft_bl.vessel closes draft_bl <- SI <- booking into a loop.
    key = (m.DOC_BOOKING_CONFIRMATION, "vessel")
    monkeypatch.setitem(lineage.LINEAGE, key, (m.DOC_DRAFT_BL, "vessel"))
    with pytest.raises(ValueError, match="cycle"):
        assert_acyclic()
