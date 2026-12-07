"""Page triage for long PDFs, checked with fake clients and small generated PDFs."""

import io
import json
import threading
import time
from base64 import b64decode
from types import SimpleNamespace

import pytest
from pypdf import PdfReader, PdfWriter

from shipset import page_triage
from shipset.extract import ExtractError
from shipset.page_triage import (
    DEFAULT_MODEL,
    MODEL_ENV,
    empty_result,
    restore_pages,
    select_pages,
    triage_pdf,
)


def make_pdf(pages):
    """A blank PDF whose page ``n`` is ``100 + n`` points wide, so a fake client can tell them."""
    writer = PdfWriter()
    for number in range(1, pages + 1):
        writer.add_blank_page(width=100 + number, height=200)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def widths(data):
    return [round(float(page.mediabox.width)) - 100 for page in PdfReader(io.BytesIO(data)).pages]


def verdict(page, containers=0, seals=False, weights=False, kind="unsupported"):
    return {"page": page, "document_type": kind, "container_count": containers,
            "seals_visible": seals, "container_weights_visible": weights}


class FakeTriage:
    """Answers each chunk from the widths of its pages; ``relevant`` maps page -> verdict fields."""

    def __init__(self, relevant, *, tokens=(100, 10), delay=0.0):
        self.relevant = relevant
        self.tokens = tokens
        self.delay = delay
        self.calls = []
        self.active = 0
        self.peak = 0
        self.lock = threading.Lock()
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        with self.lock:
            self.calls.append(kwargs)
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            content = kwargs["messages"][0]["content"][0]
            assert content["type"] == "document"
            originals = widths(b64decode(content["source"]["data"]))
            rows = [verdict(index, **self.relevant.get(original, {}))
                    for index, original in enumerate(originals, start=1)]
            text = json.dumps({"pages": rows})
        finally:
            with self.lock:
                self.active -= 1
        return SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=self.tokens[0], output_tokens=self.tokens[1]))


def test_select_pages_keeps_container_pages_with_seals_or_weights_in_order():
    verdicts = [verdict(1, 0, seals=True), verdict(2, 2, seals=True), verdict(3, 3),
                verdict(4, 1, weights=True), verdict(5, 0, weights=True)]
    assert select_pages(verdicts) == [2, 4]


def test_select_pages_caps_at_twenty_and_prefers_pages_naming_more_containers():
    verdicts = [verdict(page, containers=1, seals=True) for page in range(1, 31)]
    verdicts.append(verdict(31, containers=9, weights=True))
    chosen = select_pages(verdicts)
    assert len(chosen) == 20 and chosen == sorted(chosen)
    assert 31 in chosen and chosen[:-1] == list(range(1, 20))


@pytest.mark.parametrize("pages", [1, 4, 8])
def test_a_pdf_of_eight_pages_or_fewer_is_not_triaged(pages):
    client = FakeTriage({})
    assert triage_pdf(make_pdf(pages), client=client) is None
    assert client.calls == []


def test_anything_that_is_not_a_pdf_is_left_to_the_extractor():
    client = FakeTriage({})
    assert triage_pdf(b"\x89PNG\r\n\x1a\nimage", client=client) is None
    assert client.calls == []


def test_a_long_pdf_is_split_in_four_page_chunks_and_the_kept_pages_become_one_pdf():
    client = FakeTriage({49: {"containers": 2, "seals": True, "kind": "bill_of_lading"},
                         50: {"containers": 2, "weights": True, "kind": "bill_of_lading"},
                         7: {"containers": 5}}, delay=0.02)

    result = triage_pdf(make_pdf(90), client=client)

    assert len(client.calls) == 23
    sizes = sorted(len(widths(b64decode(c["messages"][0]["content"][0]["source"]["data"])))
                   for c in client.calls)
    assert sizes == [2] + [4] * 22
    assert 1 < client.peak <= 4
    assert result["pages"] == [49, 50]
    assert widths(result["data"]) == [49, 50]
    assert result["triage"] == {
        "pages_total": 90, "pages_sent": 2, "pages_kept": [49, 50], "model": DEFAULT_MODEL,
        "input_tokens": 2300, "output_tokens": 230,
    }
    by_page = {row["page"]: row for row in result["verdicts"]}
    assert len(by_page) == 90 and by_page[49]["document_type"] == "bill_of_lading"


def test_the_request_is_a_strict_low_effort_haiku_call_with_the_model_from_the_environment(
    monkeypatch,
):
    client = FakeTriage({})
    triage_pdf(make_pdf(9), client=client)
    request = client.calls[0]
    assert request["model"] == "claude-haiku-5-5"
    assert request["thinking"] == {"type": "disabled"}
    assert request["output_config"]["effort"] == "low"
    schema = request["output_config"]["format"]["schema"]
    item = schema["properties"]["pages"]["items"]
    assert schema["additionalProperties"] is False and item["additionalProperties"] is False
    assert item["required"] == list(item["properties"]) == [
        "page", "document_type", "container_count", "seals_visible",
        "container_weights_visible"]

    monkeypatch.setenv(MODEL_ENV, "claude-sonnet-5-5")
    other = FakeTriage({})
    result = triage_pdf(make_pdf(9), client=other)
    assert other.calls[0]["model"] == result["triage"]["model"] == "claude-sonnet-5-5"
    assert other.calls[0]["thinking"] == {"type": "between_tools"}


def test_no_relevant_page_gives_no_subset():
    result = triage_pdf(make_pdf(12), client=FakeTriage({3: {"containers": 4}}))
    assert result["pages"] == [] and result["data"] is None
    assert result["triage"]["pages_sent"] == 0 and result["triage"]["pages_total"] == 12
    empty = empty_result(12)
    assert empty["observations"] == [] and "Read 12 pages" in empty["message"]


def test_at_most_twenty_pages_are_sent():
    relevant = {page: {"containers": 1, "seals": True} for page in range(1, 31)}
    result = triage_pdf(make_pdf(30), client=FakeTriage(relevant))
    assert len(result["pages"]) == 20 == result["triage"]["pages_sent"]
    assert widths(result["data"]) == result["pages"]


def test_an_invalid_verdict_or_a_failed_call_is_a_safe_extract_error():
    def answering(rows):
        reply = SimpleNamespace(stop_reason="end_turn", content=[
            SimpleNamespace(type="text", text=json.dumps({"pages": rows}))])
        return SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: reply))

    for rows in (
        [verdict(9)],                      # outside the chunk
        [verdict(1), verdict(1)],          # duplicate page
        [{**verdict(1), "seals_visible": "yes"}],
        [{**verdict(1), "document_type": "contract"}],
        [{**verdict(1), "container_count": -1}],
        ["page 1"],
    ):
        with pytest.raises(ExtractError, match="invalid page triage"):
            triage_pdf(make_pdf(9), client=answering(rows))

    def broken(**kwargs):
        raise TimeoutError("slow")

    with pytest.raises(ExtractError, match=r"page triage failed \(TimeoutError\)"):
        triage_pdf(make_pdf(9), client=SimpleNamespace(messages=SimpleNamespace(create=broken)))


def test_unreadable_and_protected_pdfs_are_value_errors():
    with pytest.raises(ValueError, match="could not be read"):
        triage_pdf(b"%PDF-1.7 not really", client=FakeTriage({}))
    writer = PdfWriter()
    for _ in range(10):
        writer.add_blank_page(width=100, height=100)
    writer.encrypt("secret")
    out = io.BytesIO()
    writer.write(out)
    with pytest.raises(ValueError, match="password"):
        triage_pdf(out.getvalue(), client=FakeTriage({}))


def test_restore_pages_maps_subset_pages_to_the_original_pages():
    answer = {
        "document_type": "customs_examination_report",
        "observations": [{"container_no": "A", "seal_no": "1", "page": 1},
                         {"container_no": "B", "seal_no": "2", "page": 2},
                         {"container_no": "C", "seal_no": "3", "page": 3}],
        "rejected": [{"container_no": "D", "reason": "bad", "page": 2},
                     {"container_no": "E", "reason": "bad", "page": None}],
    }

    restored = restore_pages(answer, [49, 50])

    assert [(o["container_no"], o["page"]) for o in restored["observations"]] == [
        ("A", 49), ("B", 50)]
    assert [(r["container_no"], r["page"]) for r in restored["rejected"]] == [
        ("D", 50), ("E", None), ("C", None)]
    assert "not one of the pages that were read" in restored["rejected"][2]["reason"]
    assert restored["document_type"] == "customs_examination_report"
    assert answer["observations"][0]["page"] == 1


def test_the_module_imports_no_optional_dependency_until_it_is_used():
    assert "pypdf" not in vars(page_triage) and "anthropic" not in vars(page_triage)
