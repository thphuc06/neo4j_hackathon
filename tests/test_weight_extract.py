"""Check the weight extraction adapter and its row-level checks using a fake client."""

import json
from base64 import b64decode
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from shipset.extract import ExtractError
from shipset.weight_extract import _SYSTEM, WEIGHT_BASES, _schema, extract_weight_document

_PDF = b"%PDF-1.7"
_LTA_EVIDENCE = (
    "YMHC111111 / 123456 FCL ... GROSS WEIGHT (KGS) 10.3300M3 1,258.0000KGS FREIGHT PREPAID"
)


def reply_for(rows, *, document_type="bill_of_lading", basis_evidence="GROSS WEIGHT (19)",
              detected_basis=None, references=None):
    return SimpleNamespace(
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=1200, output_tokens=80),
        content=[
            SimpleNamespace(
                type="text",
                text=json.dumps({
                    "document_type": document_type,
                    "detected_basis": detected_basis,
                    "basis_evidence": basis_evidence,
                    "references": references or [],
                    "observations": rows,
                }),
            )
        ],
    )


def client_for(rows, **kwargs):
    reply = reply_for(rows, **kwargs)
    return SimpleNamespace(messages=SimpleNamespace(create=Mock(return_value=reply)))


def row(container, amount, unit="KGS", *, page=1, evidence=None, scope="container"):
    return {"container_id": container, "raw_amount": amount, "unit": unit, "page": page,
            "evidence": evidence or f"{container} / {amount}{unit}", "scope": scope}


def read(rows, basis="gross_cargo_weight", data=_PDF, media="application/pdf", **kwargs):
    return extract_weight_document(
        data, media, document_basis=basis, client=client_for(rows, **kwargs))


def test_original_cargo_amount_and_unit_are_preserved():
    source = row("TCNU7936445", "26590.000", "KGS")
    client = client_for([source], basis_evidence="GROSS WEIGHT (19)")

    result = extract_weight_document(
        _PDF, "application/pdf", document_basis="gross_cargo_weight", client=client
    )

    observation, = result["observations"]
    assert {key: observation[key] for key in source} == source
    assert observation["basis"] == "gross_cargo_weight"
    assert observation["kg"] == 26590
    assert observation["container"]["kind"] == "full"
    assert observation["warnings"] == []
    assert result["rejected"] == [] and result["message"] is None
    assert result["usage"]["input_tokens"] == 1200
    request = client.messages.create.call_args.kwargs
    attachment = request["messages"][0]["content"][0]
    assert attachment["type"] == "document"
    assert b64decode(attachment["source"]["data"]) == _PDF
    assert request["output_config"]["effort"] == "low"
    assert request["output_config"]["format"]["schema"]["additionalProperties"] is False


def test_the_schema_is_strict_at_every_level_and_nullable_by_any_of():
    def objects(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                yield node
            for value in node.values():
                yield from objects(value)
        elif isinstance(node, list):
            for value in node:
                yield from objects(value)

    schema = _schema()
    found = list(objects(schema))
    assert len(found) == 3
    for item in found:
        assert item["additionalProperties"] is False
        assert item["required"] == list(item["properties"])
    assert schema["properties"]["detected_basis"]["anyOf"][1] == {"type": "null"}
    assert set(schema["properties"]["observations"]["items"]["properties"]["scope"]["enum"]) == {
        "container", "single_container_total"}


def test_plan_tail_is_not_completed_and_ungrounded_rows_are_rejected_not_fatal():
    source = row("CNU793644", "6.4", "Mt", evidence="CNU793644 LAX TAO 6.4")
    data = b"\x89PNG\r\n\x1a\nimage"
    result = read([source], "planned_vgm", data, "image/png", basis_evidence="Mt",
                  document_type="stowage_plan")
    observation, = result["observations"]
    assert observation["container_id"] == "CNU793644"
    assert observation["container"]["kind"] == "clipped"
    assert observation["kg"] == 6400 and observation["basis"] == "planned_vgm"

    result = read([{**source, "raw_amount": "6"}], "planned_vgm", data, "image/png",
                  basis_evidence="Mt", document_type="stowage_plan")
    assert result["observations"] == []
    rejected, = result["rejected"]
    assert rejected["container_id"] == "CNU793644"
    assert "does not contain both the container and the amount" in rejected["reason"]
    assert result["message"] is None


def test_partial_ids_are_accepted_only_for_planned_weights():
    tail = row("CNU793644", "6.4", "MT")
    assert read([tail], "planned_vgm")["observations"]
    result = read([tail], "gross_cargo_weight")
    assert result["observations"] == []
    assert "partial ID" in result["rejected"][0]["reason"]


def test_basis_and_media_are_checked_before_the_api_call():
    client = SimpleNamespace(messages=SimpleNamespace(create=Mock()))
    with pytest.raises(ValueError, match="weight basis"):
        extract_weight_document(_PDF, "application/pdf", document_basis="weight", client=client)
    with pytest.raises(ValueError, match="declared format"):
        extract_weight_document(_PDF, "image/png", document_basis="verified_vgm", client=client)
    client.messages.create.assert_not_called()


def test_lta_row_with_a_bad_identifier_goes_to_rejected_and_the_call_returns():
    """The 2026-12-06 failure: one malformed ID used to fail the whole file."""
    source = row("YMHC111111", "1,258.0000", "KGS", evidence=_LTA_EVIDENCE,
                 scope="single_container_total")

    result = read([source], basis_evidence="GROSS WEIGHT (KGS)")

    assert result["observations"] == []
    rejected, = result["rejected"]
    assert rejected == {
        "container_id": "YMHC111111", "raw_amount": "1,258.0000", "unit": "KGS", "page": 1,
        "reason": "Container number YMHC111111: category letter must be U, J or Z; "
                  "a full ID has 7 digits (found 6).",
    }
    assert result["message"] is None
    assert result["basis_evidence"] == "GROSS WEIGHT (KGS)"


def test_lta_single_container_shipment_total_is_kept_with_its_scope():
    evidence = _LTA_EVIDENCE.replace("YMHC111111", "YMLU1234563")
    source = row("YMLU1234563", "1,258.0000", "KGS", evidence=evidence,
                 scope="single_container_total")

    result = read([source], basis_evidence="GROSS WEIGHT (KGS)")

    observation, = result["observations"]
    assert observation["scope"] == "single_container_total"
    assert observation["kg"] == 1258
    assert observation["raw_amount"] == "1,258.0000" and observation["page"] == 1
    assert observation["warnings"] == [] and result["rejected"] == []


def test_a_shipment_total_is_refused_when_the_answer_lists_several_containers():
    rows = [
        row("YMLU1234563", "1,258.0000", scope="single_container_total"),
        row("MSKU1234565", "20,000.00"),
    ]

    result = read(rows)

    assert [item["container_id"] for item in result["observations"]] == ["MSKU1234565"]
    rejected, = result["rejected"]
    assert rejected["container_id"] == "YMLU1234563"
    assert "lists more than one" in rejected["reason"]


def test_a_rejected_row_still_counts_toward_the_distinct_containers():
    rows = [
        row("YMLU1234563", "1,258.0000", scope="single_container_total"),
        row("YMHC111111", "20,000.00"),
    ]
    result = read(rows)
    assert result["observations"] == []
    assert len(result["rejected"]) == 2


def test_check_digit_and_ambiguous_values_carry_warnings_the_reviewer_must_confirm():
    rows = [
        row("YMLU1234560", "12.345", "TONS"),
        row("MSKU1234565", "1.258,00", "KGM"),
        row("TEMU6111115", "1 258,5", "kg"),
    ]

    result = read(rows)

    first, second, third = result["observations"]
    assert first["warnings"] == ["check_digit", "ambiguous_amount", "ambiguous_unit"]
    assert first["container"]["check_digit_ok"] is False
    assert first["kg"] == 12345000
    assert (second["kg"], second["warnings"]) == (1258, [])
    assert (third["kg"], third["warnings"]) == (1258.5, [])


def test_bad_amounts_units_pages_and_text_are_row_level_rejections():
    rows = [
        row("MSKU1234565", "about 20", "KGS"),
        row("MSKU1234565", "20,000", "stone"),
        row("MSKU1234565", "20,000", "KGS", page=0),
        row("MSKU1234565", "20,000", "KGS", scope="cargo"),
        {**row("MSKU1234565", "20,000"), "evidence": ""},
        row("MSKU1234565", "20,000", "KGS", page=2),
    ]

    result = read(rows, data=b"\xff\xd8\xffjpeg", media="image/jpeg")

    assert result["observations"] == []
    reasons = [item["reason"] for item in result["rejected"]]
    assert len(reasons) == 6
    assert "Not a number" in reasons[0] and "Unknown weight unit" in reasons[1]
    assert "page number" in reasons[2] and "scope" in reasons[3]
    assert "present text" in reasons[4] and "only page 1" in reasons[5]


def test_a_detected_basis_that_differs_from_the_selected_one_warns_without_failing():
    result = read([row("MSKU1234565", "20,000")], "verified_vgm", detected_basis="planned_vgm")

    assert result["observations"][0]["basis"] == "verified_vgm"
    assert result["detected_basis"] == "planned_vgm"
    assert result["warnings"] == ["detected_basis"]
    assert "planned VGM" in result["basis_warning"] and "verified VGM" in result["basis_warning"]
    same = read([row("MSKU1234565", "20,000")], detected_basis="gross_cargo_weight")
    assert same["warnings"] == [] and same["basis_warning"] is None
    unsure = read([row("MSKU1234565", "20,000")])
    assert unsure["detected_basis"] is None and unsure["warnings"] == []


def test_references_and_the_bill_of_lading_come_back_normalised():
    refs = [{"kind": "bill_of_lading", "value": "ABC/123 - 000"},
            {"kind": "booking", "value": "BK 77"}]

    result = read([row("MSKU1234565", "20,000")], references=refs)

    assert [(r["kind"], r["normalized"]) for r in result["references"]] == [
        ("bill_of_lading", "ABC/123-000"), ("booking", "BK77")]
    assert result["bill_of_lading"] == "ABC/123 - 000"


def test_an_invoice_with_no_container_weights_returns_an_empty_list_and_a_message():
    result = read([], document_type="commercial_invoice", basis_evidence=None)
    assert result["observations"] == [] and result["rejected"] == []
    assert "commercial invoice" in result["message"]
    assert result["document_type"] == "commercial_invoice"


def test_an_unsupported_document_rejects_its_rows_with_a_reason():
    result = read([row("MSKU1234565", "20,000")], document_type="unsupported", references=[
        {"kind": "booking", "value": "BK77"}])
    assert result["observations"] == [] and result["references"] == []
    assert result["rejected"][0]["reason"] == "The document type is unsupported."
    assert "does not compare weights" in result["message"]


def test_a_malformed_model_answer_still_fails_the_whole_call():
    def fails(payload=None, text=None):
        body = text if text is not None else json.dumps(payload)
        reply = SimpleNamespace(stop_reason="end_turn", content=[
            SimpleNamespace(type="text", text=body)])
        client = SimpleNamespace(messages=SimpleNamespace(create=Mock(return_value=reply)))
        with pytest.raises(ExtractError, match="invalid cargo weight evidence"):
            extract_weight_document(_PDF, "application/pdf", document_basis="gross_cargo_weight",
                                    client=client)

    good = {"document_type": "bill_of_lading", "detected_basis": None, "basis_evidence": None,
            "references": [], "observations": []}
    fails({**good, "observations": "none"})
    fails({**good, "observations": ["row"]})
    fails({**good, "document_type": "contract"})
    fails({**good, "detected_basis": "net_weight"})
    fails({k: v for k, v in good.items() if k != "observations"})
    fails({**good, "references": "BK77"})
    fails(text="not json")


def test_a_failed_call_is_a_safe_extract_error():
    client = SimpleNamespace(messages=SimpleNamespace(create=Mock(side_effect=TimeoutError("x"))))
    with pytest.raises(ExtractError, match=r"weight extraction failed \(TimeoutError\)"):
        extract_weight_document(_PDF, "application/pdf", document_basis="verified_vgm",
                                client=client)


def test_the_prompt_names_the_document_types_synonyms_and_the_copy_rule():
    for word in ("Trọng lượng cả bì", "G.W.", "VGM", "Weighment", "phiếu cân", "panchanama",
                 "Khối lượng", "the weight on another"):
        assert word in _SYSTEM
    assert "do not convert" in _SYSTEM.lower() or "without conversion" in _SYSTEM
    assert "guess" in _SYSTEM
    client = client_for([])
    extract_weight_document(_PDF, "application/pdf", document_basis="weighed_gross_mass",
                            client=client)
    request = client.messages.create.call_args.kwargs
    assert request["system"] == _SYSTEM
    assert "weighed_gross_mass" in request["messages"][0]["content"][1]["text"]
    assert "Container + goods" in request["messages"][0]["content"][1]["text"]
    assert set(WEIGHT_BASES) == {"gross_cargo_weight", "planned_vgm", "verified_vgm",
                                 "weighed_gross_mass"}


def test_a_customs_weighment_table_is_read_as_container_plus_goods_weights():
    """JNCH panchanama: the verified mass is the weighment column, not the declared one."""
    rows = [
        row("CCLU7072370", "29590", "Kgs",
            evidence="CCLU7072370 | 25800 | 29590 | 3860 | 25730", page=2),
        row("IMTU3024492", "24290", "Kgs",
            evidence="IMTU3024492 | 22100 | 24290 | 2190 | 22100", page=2),
    ]

    result = read(rows, "verified_vgm", document_type="customs_examination_report",
                  basis_evidence="Gross Weight (Container + goods) on Weighment (Kgs)",
                  detected_basis="verified_vgm")

    assert [(o["container_id"], o["kg"]) for o in result["observations"]] == [
        ("CCLU7072370", 29590), ("IMTU3024492", 24290)]
    assert result["warnings"] == [] and result["rejected"] == []
