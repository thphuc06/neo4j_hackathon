"""Exercise the extraction contract with recorded JNCH identifiers and a fake API."""

from __future__ import annotations

import json
from base64 import b64decode
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from shipset.document_extract import (
    _SYSTEM_PROMPT,
    MAX_IMAGE_UPLOAD_BYTES,
    NO_SEALS_MESSAGE,
    extract_document,
)
from shipset.evidence_normalize import DOCUMENT_TYPES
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


def checked(answer):
    """The expected result of validating a reply whose rows are all valid."""
    rows = [
        {
            "seal_party": "unknown", "seal_label": None, "source_document": None, **row,
            "container": {
                "raw": row["container_no"], "normalized": row["container_no"], "kind": "full",
                "check_digit_ok": True, "reason": None,
            },
            "warnings": [],
        }
        for row in answer["observations"]
    ]
    bill = answer["bill_of_lading"]
    references = answer.get("references") or (
        [{"kind": "bill_of_lading", "value": bill}] if bill else []
    )
    return {
        "document_type": answer["document_type"],
        "bill_of_lading": bill,
        "references": [
            {**item, "normalized": item["value"].replace(" ", "")} for item in references
        ],
        "observations": rows,
        "rejected": [],
        "message": None,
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

    assert extract_document(content, mime, client=client) == checked(answer)

    request = client.messages.create.call_args.kwargs
    attachment = request["messages"][0]["content"][0]
    assert attachment["type"] == block_type
    assert attachment["source"]["media_type"] == mime
    assert b64decode(attachment["source"]["data"]) == content
    schema = request["output_config"]["format"]["schema"]
    assert schema["required"] == [
        "document_type", "bill_of_lading", "references", "observations"
    ]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["document_type"]["enum"] == list(DOCUMENT_TYPES)
    row = schema["properties"]["observations"]["items"]
    assert row["required"] == [
        "container_no", "seal_no", "seal_party", "seal_label", "page", "evidence",
        "source_document",
    ]
    assert row["additionalProperties"] is False
    assert {"type": "null"} in row["properties"]["seal_label"]["anyOf"]
    reference = schema["properties"]["references"]["items"]
    assert reference["required"] == ["kind", "value"]
    assert reference["additionalProperties"] is False


def test_terminal_report_can_omit_bl_and_preserve_the_observed_seal():
    answer = reply(
        "terminal_incident_report",
        seal_no="OOLJVC6182",
        evidence="DFSU7485925 / OOLJVC6382 / OOLJVC6182",
        page=2,
    )
    answer["bill_of_lading"] = None

    result = extract_document(PDF, "application/pdf", client=fake_client(answer))

    assert result == checked(answer)
    assert result["bill_of_lading"] is None
    assert result["references"] == []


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
    ("updates", "reason"),
    [
        ({"page": 2}, "only page 1"),
        ({"page": True}, "whole number"),
        ({"page": 0}, "whole number"),
        ({"evidence": "Container listed without a seal: DFSU7485925"}, "does not contain both"),
        ({"evidence": ""}, "must each be present"),
        ({"seal_no": "x" * 65}, "must each be present"),
        ({"seal_party": "forwarder"}, "seal party"),
        ({"container_no": "DFSU748592", "evidence": "DFSU748592 / OOLJVC6382"}, "partial ID"),
    ],
)
def test_a_bad_row_is_rejected_with_a_reason_and_the_document_still_returns(updates, reason):
    answer = reply()
    answer["observations"].append({
        "container_no": "OOCU8650488", "seal_no": "OOLJVC6383", "page": 1,
        "evidence": "OOCU8650488 / OOLJVC6383",
    })
    answer["observations"][0].update(updates)

    result = extract_document(PNG, "image/png", client=fake_client(answer))

    assert [row["container_no"] for row in result["observations"]] == ["OOCU8650488"]
    assert len(result["rejected"]) == 1
    assert reason in result["rejected"][0]["reason"]
    assert result["bill_of_lading"] == "OOLU2761862930"


@pytest.mark.parametrize(
    "answer",
    [
        {"document_type": "invoice_of_sorts", "bill_of_lading": None, "observations": []},
        {"document_type": "bill_of_lading", "bill_of_lading": None, "observations": "none"},
        {"document_type": "bill_of_lading", "bill_of_lading": None, "references": "none",
         "observations": []},
        {"document_type": "bill_of_lading", "bill_of_lading": None, "observations": ["x"]},
        {**reply(), "observations": [reply()["observations"][0]] * 101},
    ],
)
def test_only_a_wrong_overall_shape_fails_the_call(answer):
    with pytest.raises(ExtractError, match="invalid document extraction"):
        extract_document(PNG, "image/png", client=fake_client(answer))


def test_lta_sample_normalises_the_bill_and_rejects_the_malformed_container():
    answer = {
        "document_type": "bill_of_lading",
        "bill_of_lading": "ABC/123 - 000",
        "observations": [
            {"container_no": "YMHC111111", "seal_no": "123456", "page": 1,
             "evidence": "YMHC111111 / 123456"},
        ],
    }

    result = extract_document(PDF, "application/pdf", client=fake_client(answer))

    assert result["document_type"] == "bill_of_lading"
    assert result["bill_of_lading"] == "ABC/123 - 000"
    assert result["references"] == [
        {"kind": "bill_of_lading", "value": "ABC/123 - 000", "normalized": "ABC/123-000"}
    ]
    assert result["observations"] == []
    rejected, = result["rejected"]
    assert (rejected["container_no"], rejected["seal_no"], rejected["page"]) == (
        "YMHC111111", "123456", 1
    )
    assert "category letter must be U, J or Z" in rejected["reason"]
    assert "7 digits" in rejected["reason"]


PANCHANAMA = {
    "document_type": "customs_examination_report",
    "bill_of_lading": None,
    "references": [{"kind": "other", "value": "Panchanama 1281541"}],
    "observations": [
        {
            "container_no": "CMAU9491234", "seal_no": "4563361", "seal_party": "customs",
            "seal_label": "Customs Bottle Seal no.", "page": 2,
            "evidence": "stuffed in Container No. CMAU9491234 having Customs Bottle Seal no. "
                        "4563361",
        },
        {
            "container_no": "CMAU9491234", "seal_no": "R6339271", "seal_party": "carrier",
            "seal_label": "Shipping line Bottle Seal No.", "page": 2,
            "evidence": "Container No. CMAU9491234 having Customs Bottle Seal no. 4563361 and "
                        "Shipping line Bottle Seal No. R6339271",
        },
    ],
}


def test_panchanama_gives_one_row_per_seal_with_its_party():
    result = extract_document(PDF, "application/pdf", client=fake_client(PANCHANAMA))

    assert result["document_type"] == "customs_examination_report"
    assert result["rejected"] == []
    assert [(row["seal_no"], row["seal_party"], row["seal_label"])
            for row in result["observations"]] == [
        ("4563361", "customs", "Customs Bottle Seal no."),
        ("R6339271", "carrier", "Shipping line Bottle Seal No."),
    ]
    assert {row["container"]["normalized"] for row in result["observations"]} == {"CMAU9491234"}
    assert result["references"][0]["kind"] == "other"


def test_a_wrong_check_digit_keeps_the_row_with_a_warning():
    answer = reply(container_no="DFSU7485926", evidence="DFSU7485926 / OOLJVC6382")

    result = extract_document(PNG, "image/png", client=fake_client(answer))

    row, = result["observations"]
    assert row["warnings"] == ["check_digit"]
    assert row["container"]["check_digit_ok"] is False


def test_seal_labels_are_stripped_from_the_comparison_but_kept_as_printed():
    answer = reply(seal_no="Seal No. OOLJVC6382", seal_label=" Seal No. ",
                   evidence="DFSU7485925 Seal No. OOLJVC6382")

    row, = extract_document(PNG, "image/png", client=fake_client(answer))["observations"]

    assert row["seal_no"] == "Seal No. OOLJVC6382"
    assert row["seal_label"] == "Seal No."


def test_first_bill_of_lading_reference_becomes_the_legacy_field():
    answer = reply()
    answer["bill_of_lading"] = None
    answer["references"] = [
        {"kind": "booking", "value": "BKG 1"},
        {"kind": "bill_of_lading", "value": "HBL 77"},
        {"kind": "bill_of_lading", "value": "MBL 88"},
        {"kind": "bill_of_lading", "value": "hbl77"},  # same B/L once normalised
    ]

    result = extract_document(PNG, "image/png", client=fake_client(answer))

    assert result["bill_of_lading"] == "HBL 77"
    assert [item["normalized"] for item in result["references"]] == ["BKG1", "HBL77", "MBL88"]


@pytest.mark.parametrize("document_type", ["commercial_invoice", "packing_list", "stowage_plan"])
def test_a_document_without_container_seals_returns_an_empty_list_and_a_message(document_type):
    answer = {"document_type": document_type, "bill_of_lading": None,
              "references": [{"kind": "invoice", "value": "INV-9"}], "observations": []}

    result = extract_document(PDF, "application/pdf", client=fake_client(answer))

    assert result["observations"] == [] and result["rejected"] == []
    assert result["message"].startswith("This ") and "no container-level" in result["message"]
    assert result["references"][0]["normalized"] == "INV-9"
    assert NO_SEALS_MESSAGE.split("{")[0] in result["message"]


def test_unsupported_documents_import_nothing_even_if_the_model_returned_rows():
    answer = reply("unsupported")

    result = extract_document(PDF, "application/pdf", client=fake_client(answer))

    assert result["observations"] == [] and result["references"] == []
    assert result["bill_of_lading"] is None
    assert result["rejected"][0]["reason"] == "The document type is unsupported."
    assert "does not compare seals" in result["message"]


PROSE = ("Container XSHU3098766 also arrived with its line seal NR 556231 in place. "
         "Customs then applied seal CS 330918 to it.")


def prose_answer(evidence):
    answer = reply("terminal_operations_email", container_no="XSHU3098766",
                   seal_no="CS 330918", seal_party="customs", evidence=evidence)
    answer["bill_of_lading"] = None
    return answer


def test_a_seal_in_a_later_sentence_is_accepted_when_the_evidence_spans_both():
    answer = prose_answer(PROSE)

    result = extract_document(PNG, "image/png", client=fake_client(answer))

    row, = result["observations"]
    assert (row["container_no"], row["seal_no"], row["evidence"]) == (
        "XSHU3098766", "CS 330918", PROSE)
    assert result["rejected"] == []


def test_a_short_excerpt_of_the_seal_sentence_alone_is_still_rejected():
    answer = prose_answer("Customs then applied seal CS 330918 to it.")

    result = extract_document(PNG, "image/png", client=fake_client(answer))

    assert result["observations"] == []
    assert "does not contain both" in result["rejected"][0]["reason"]


def test_prompt_asks_for_the_span_from_the_container_to_a_later_seal():
    flat = " ".join(_SYSTEM_PROMPT.split())
    assert "quote the continuous span from the container mention through the seal number" in flat
    assert "at most 350 characters, with no ellipsis" in flat


def test_manifest_reference_keeps_the_printed_text_and_normalises_to_the_number():
    answer = reply("customs_examination_report")
    answer["bill_of_lading"] = None
    answer["references"] = [{"kind": "manifest", "value": "IGM no. 2384497 dated 05.08.2024"}]

    result = extract_document(PDF, "application/pdf", client=fake_client(answer))

    assert result["references"] == [{"kind": "manifest",
                                     "value": "IGM no. 2384497 dated 05.08.2024",
                                     "normalized": "2384497"}]


def test_schema_and_prompt_offer_the_manifest_kind_and_ask_for_the_identifier_only():
    from shipset.document_extract import _schema

    kinds = _schema()["properties"]["references"]["items"]["properties"]["kind"]["enum"]
    flat = " ".join(_SYSTEM_PROMPT.split())

    assert "manifest" in kinds
    assert "manifest (IGM or import general manifest number" in flat
    assert "Copy only the identifier itself" in flat
    assert "leave out its label and its date" in flat


def test_prompt_names_every_type_label_synonym_and_layout():
    flat = " ".join(_SYSTEM_PROMPT.split())
    for document_type in DOCUMENT_TYPES:
        assert document_type in flat
    for phrase in (
        "Seal No", "Seal#", "S/N", "Số chì", "Niêm phong", "Bottle seal", "OTL",
        "số chì hải quan", "số chì hãng tàu", "panchanama", "biên bản", "phiếu cân",
        "narrative prose", "own column", "marks", "one observation per seal", "seal_party",
        "seal_label", "references", "do not guess",
    ):
        assert phrase.lower() in flat.lower(), phrase
    # The sentences that made the JNCH documents classify and read correctly stay.
    assert "A dated formal letter addressed to customs reporting a seal incident" in flat
    assert "use the actual or observed column, not the declared or manifest column" in flat
    assert "silently fix an identifier, or guess unreadable characters" in flat


def test_truncation_and_provider_errors_are_safe_to_display():
    client = fake_client(reply(), stop_reason="max_tokens")
    with pytest.raises(ExtractError, match="complete document extraction"):
        extract_document(PDF, "application/pdf", client=client)

    client.messages.create.side_effect = RuntimeError("private document content")
    with pytest.raises(ExtractError, match=r"^The Anthropic document extraction call failed\.$"):
        extract_document(PDF, "application/pdf", client=client)


def test_junk_references_are_dropped_and_a_bare_igm_joins_its_line():
    from shipset.document_extract import _references

    found = _references([
        {"kind": "invoice", "value": "01"},
        {"kind": "manifest", "value": "2384497"},
        {"kind": "manifest", "value": "2384497/01/0"},
        {"kind": "invoice", "value": "TE/01/2024-25"},
    ], "APSL/BNDNSA/008/24-25")
    assert [(r["kind"], r["normalized"]) for r in found] == [
        ("bill_of_lading", "APSL/BNDNSA/008/24-25"),
        ("manifest", "2384497/01/0"),
        ("invoice", "TE/01/2024-25"),
    ]
