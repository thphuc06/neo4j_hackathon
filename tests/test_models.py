import dataclasses

import pytest

from shipset import models
from shipset.models import Finding, ParsedDocument, ParsedLine


def test_document_types_and_roles():
    assert len(models.DOCUMENT_TYPES) == 9
    sources = [t for t, r in models.DOCUMENT_ROLE_BY_TYPE.items() if r == models.ROLE_SOURCE]
    assert sources == [
        "booking_confirmation",
        "container_seal_notice",
        "loading_tally",
        "sales_contract",
    ]
    assert set(models.DOCUMENT_ROLE_BY_TYPE.values()) == set(models.DOCUMENT_ROLES)


def test_canonical_fields():
    assert len(models.CANONICAL_FIELDS) == 18
    assert len(set(models.CANONICAL_FIELDS)) == 18
    for name in ("container_no", "seal_no", "net_weight_kg", "invoice_amount"):
        assert name in models.CANONICAL_FIELDS


def test_check_ids():
    assert models.CHECK_IDS == ("C1", "C2", "C3", "C4")
    assert set(models.CHECK_NAMES) == set(models.CHECK_IDS) == set(models.CHECK_SEVERITY)
    assert models.CHECK_SEVERITY["C4"] == models.SEVERITY_WARNING
    assert {models.CHECK_SEVERITY[c] for c in ("C1", "C2", "C3")} == {models.SEVERITY_ERROR}


def test_parsed_document_is_frozen_and_complete():
    line = ParsedLine(no=1, description="Frozen shrimp", cartons=10, net_kg="100", gross_kg="110")
    doc = ParsedDocument(
        shipment_ref="SHP-001",
        type="packing_list",
        role="issued",
        title="Packing List",
        fields={"seal_no": "SL0098123"},
        lines=(line,),
    )
    assert doc.lines[0].cartons == 10
    with pytest.raises(dataclasses.FrozenInstanceError):
        doc.type = "draft_bl"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        line.cartons = 1  # type: ignore[misc]


def test_finding_fields_match_spec():
    names = [f.name for f in dataclasses.fields(Finding)]
    assert names == [
        "key",
        "shipment_ref",
        "check",
        "severity",
        "field",
        "document_type",
        "says",
        "expected",
        "message",
        "about_key",
        "evidence_keys",
        "path_node_keys",
        "path_edge_ids",
    ]
    f = Finding(
        key="SHP-001/C1/x",
        shipment_ref="SHP-001",
        check="C1",
        severity="error",
        field="seal_no",
        document_type="draft_bl",
        says="A",
        expected=None,
        message="m",
        about_key="k",
        evidence_keys=(),
        path_node_keys=(),
        path_edge_ids=(),
    )
    assert f.expected is None
    with pytest.raises(dataclasses.FrozenInstanceError):
        f.check = "C2"  # type: ignore[misc]
