"""Check the extraction adapter against the NTSB evidence format using a fake client."""

import json
from base64 import b64decode
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from shipset.extract import ExtractError
from shipset.weight_extract import extract_weight_document


def client_for(row, *, basis_evidence):
    reply = SimpleNamespace(
        stop_reason="end_turn",
        content=[
            SimpleNamespace(
                type="text",
                text=json.dumps({"basis_evidence": basis_evidence, "observations": [row]}),
            )
        ],
    )
    return SimpleNamespace(messages=SimpleNamespace(create=Mock(return_value=reply)))


def test_original_cargo_amount_and_unit_are_preserved():
    row = {
        "container_id": "TCNU7936445",
        "raw_amount": "26590.000",
        "unit": "KGS",
        "page": 1,
        "evidence": "TCNU7936445 / 26590.000KGS",
    }
    client = client_for(row, basis_evidence="GROSS WEIGHT (19)")
    data = b"%PDF-1.7"

    result = extract_weight_document(
        data, "application/pdf", document_basis="gross_cargo_weight", client=client
    )

    assert result["observations"] == [{**row, "basis": "gross_cargo_weight"}]
    request = client.messages.create.call_args.kwargs
    attachment = request["messages"][0]["content"][0]
    assert attachment["type"] == "document"
    assert b64decode(attachment["source"]["data"]) == data
    schema = request["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False


def test_plan_tail_is_not_completed_and_requires_source_grounding():
    row = {
        "container_id": "CNU793644",
        "raw_amount": "6.4",
        "unit": "Mt",
        "page": 1,
        "evidence": "CNU793644 LAX TAO 6.4",
    }
    data = b"\x89PNG\r\n\x1a\nimage"
    result = extract_weight_document(
        data, "image/png", document_basis="planned_vgm", client=client_for(row, basis_evidence="Mt")
    )
    assert result["observations"] == [{**row, "basis": "planned_vgm"}]

    row["raw_amount"] = "6"
    with pytest.raises(ExtractError, match="invalid cargo weight evidence"):
        extract_weight_document(
            data,
            "image/png",
            document_basis="planned_vgm",
            client=client_for(row, basis_evidence="Mt"),
        )


def test_basis_and_media_are_checked_before_the_api_call():
    client = SimpleNamespace(messages=SimpleNamespace(create=Mock()))
    with pytest.raises(ValueError, match="weight basis"):
        extract_weight_document(
            b"%PDF-1.7", "application/pdf", document_basis="weight", client=client
        )
    with pytest.raises(ValueError, match="declared format"):
        extract_weight_document(
            b"%PDF-1.7", "image/png", document_basis="verified_vgm", client=client
        )
    client.messages.create.assert_not_called()
