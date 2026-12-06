"""Exercise the extraction contract with recorded JNCH identifiers and a fake API."""

from __future__ import annotations

import json
from base64 import b64decode
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from shipset.document_extract import MAX_IMAGE_UPLOAD_BYTES, extract_document
from shipset.extract import ExtractError

JPEG = b"\xff\xd8\xffimage"
PNG = b"\x89PNG\r\n\x1a\nimage"
PDF = b"%PDF-1.7"


def reply(document_type="bill_of_lading", **row_updates):
    row = {
        "container_no": "DFSU7485925",
        "seal_no": "OOLJVC6382",
        "page": 1,
        "evidence": "DFSU7485925 / OOLJVC6382",
        **row_updates,
    }
    return {
        "document_type": document_type,
        "bill_of_lading": "OOLU2761862930",
        "observations": [row],
    }


def fake_client(result, *, stop_reason="end_turn"):
    message = SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="text", text=json.dumps(result))],
    )
    return SimpleNamespace(messages=SimpleNamespace(create=Mock(return_value=message)))


@pytest.mark.parametrize(
    ("content", "mime", "block_type"),
    [
        (JPEG, "image/jpeg", "image"),
        (PNG, "image/png", "image"),
        (PDF, "application/pdf", "document"),
    ],
)
def test_reads_inline_document_using_a_strict_schema(content, mime, block_type):
    answer = reply()
    client = fake_client(answer)

    assert extract_document(content, mime, client=client) == answer

    request = client.messages.create.call_args.kwargs
    attachment = request["messages"][0]["content"][0]
    assert attachment["type"] == block_type
    assert attachment["source"]["media_type"] == mime
    assert b64decode(attachment["source"]["data"]) == content
    schema = request["output_config"]["format"]["schema"]
    assert schema["required"] == ["document_type", "bill_of_lading", "observations"]
    assert schema["additionalProperties"] is False


def test_terminal_report_can_omit_bl_and_preserve_the_observed_seal():
    answer = reply(
        "terminal_incident_report",
        seal_no="OOLJVC6182",
        evidence="DFSU7485925 / OOLJVC6382 / OOLJVC6182",
        page=2,
    )
    answer["bill_of_lading"] = None

    assert extract_document(PDF, "application/pdf", client=fake_client(answer)) == answer


@pytest.mark.parametrize(
    ("data", "mime", "error"),
    [
        (PNG, "image/jpeg", "file contents"),
        (JPEG, "image/gif", "Upload"),
        (PNG + b"0" * MAX_IMAGE_UPLOAD_BYTES, "image/png", "upload limit"),
    ],
)
def test_bad_inputs_are_rejected_before_the_model(data, mime, error):
    client = fake_client(reply())

    with pytest.raises(ValueError, match=error):
        extract_document(data, mime, client=client)

    client.messages.create.assert_not_called()


@pytest.mark.parametrize(
    "updates",
    [
        {"page": 2},
        {"page": True},
        {"page": 0},
        {"evidence": "Container listed without a seal: DFSU7485925"},
        {"evidence": ""},
        {"seal_no": "x" * 65},
    ],
)
def test_invalid_model_observations_are_rejected(updates):
    with pytest.raises(ExtractError, match="invalid document extraction"):
        extract_document(PNG, "image/png", client=fake_client(reply(**updates)))


def test_truncation_and_provider_errors_are_safe_to_display():
    client = fake_client(reply(), stop_reason="max_tokens")
    with pytest.raises(ExtractError, match="complete document extraction"):
        extract_document(PDF, "application/pdf", client=client)

    client.messages.create.side_effect = RuntimeError("private document content")
    with pytest.raises(ExtractError, match=r"^The Anthropic document extraction call failed\.$"):
        extract_document(PDF, "application/pdf", client=client)
