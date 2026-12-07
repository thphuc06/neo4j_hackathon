"""Build synthetic upload files and a rehearsal cassette for the upload scene, with no API key.

    python scripts/demo_video/build_upload_rehearsal.py

Writes output/video/rehearsal/: a 24-page packet PDF (a bill of lading buried on page 14 of a
notice), a one-page terminal email that reports a different seal for one container, and
upload-cassette.json. A stand-in for Claude reads the PDF text to answer the triage and
extraction calls, so the cassette fits these exact files. Everything in them is synthetic.
For the published video, record a real cassette with serve_replay.py --record instead.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from serve_replay import RecordingClient  # noqa: E402

OUT = ROOT / "output" / "video" / "rehearsal"
BL_NO = "SSLB250917"
CONTAINERS = [("VNTU6809150", "SL4417288"), ("XSHU3098766", "SL4417290"),
              ("QKLU2026149", "SL4417301")]
OBSERVED = ("XSHU3098766", "SL4417920")
BL_PAGE = 14
PAGES = 24

CSS = """
@page { size: A4; margin: 22mm 20mm; }
body { font: 11pt/1.5 Georgia, serif; color: #111; }
h1 { font-size: 15pt; text-align: center; margin: 0 0 4mm; }
h2 { font-size: 12pt; margin: 6mm 0 2mm; }
.page { page-break-after: always; }
.page:last-child { page-break-after: auto; }
table { border-collapse: collapse; width: 100%; margin-top: 4mm; font: 10pt Arial, sans-serif; }
td, th { border: 1px solid #333; padding: 2mm 3mm; text-align: left; }
.foot { position: fixed; bottom: 0; right: 0; font-size: 9pt; color: #555; }
"""

FILLER = (
    "Whereas the importer filed a bill of entry for the goods described in the annexure, and "
    "whereas the proper officer examined the declaration together with the documents relied "
    "upon, the facts recorded in this notice are set out for the importer's response. The "
    "importer is called upon to show cause, within thirty days, why the goods should not be "
    "held liable to confiscation and why a penalty should not be imposed. "
)


def packet_html() -> str:
    """A long notice with one bill of lading inside it."""
    pages = []
    for number in range(1, PAGES + 1):
        if number == 1:
            body = ("<h1>SHOW CAUSE NOTICE</h1><p>Synthetic demonstration file. "
                    "Not a real proceeding.</p>" + f"<p>{FILLER * 3}</p>")
        elif number == BL_PAGE:
            rows = "".join(
                f"<tr><td>{c}</td><td>{s}</td><td>40HC</td><td>18,420 kg</td></tr>"
                for c, s in CONTAINERS)
            body = (f"<h1>BILL OF LADING No. {BL_NO}</h1>"
                    "<p>Shipper: Example Agro Exports. Port of loading: Example Port. "
                    "Port of discharge: Sample Harbour.</p>"
                    "<table><tr><th>Container No.</th><th>Seal No.</th><th>Type</th>"
                    f"<th>Gross weight</th></tr>{rows}</table>")
        else:
            body = f"<h2>Paragraph {number}</h2><p>{FILLER * 4}</p>"
        pages.append(f'<section class="page">{body}<div class="foot">Page {number}</div></section>')
    return f"<html><head><style>{CSS}</style></head><body>{''.join(pages)}</body></html>"


def email_html() -> str:
    """A terminal email reporting a seal that differs from the bill of lading."""
    container, seal = OBSERVED
    return (
        f"<html><head><style>{CSS}</style></head><body>"
        "<p><b>From:</b> Gate Operations, Sample Harbour Terminal<br><b>Subject:</b> "
        f"Seal discrepancy, B/L {BL_NO}</p><p>Dear team,</p>"
        f"<p>At gate-in today, container {container} arrived with seal {seal} intact. "
        f"This does not match the seal declared on B/L {BL_NO}. Please advise.</p>"
        "<p>Regards,<br>Gate Operations (synthetic demonstration email)</p></body></html>"
    )


async def render(html: str, path: Path) -> None:
    """Print HTML to PDF with Chromium."""
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(**_launch())
        page = await browser.new_page()
        await page.set_content(html)
        await page.pdf(path=str(path), format="A4")
        await browser.close()


def _launch() -> dict:
    import os

    path = os.environ.get("SHIPSET_CHROMIUM", "")
    return {"executable_path": path, "args": ["--no-sandbox"]} if path else {}


def _pdf_pages(data: str) -> list[str]:
    from base64 import b64decode

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(b64decode(data)))
    return [page.extract_text() or "" for page in reader.pages]


def _message(answer: dict, model: str) -> SimpleNamespace:
    from anthropic.types import Message

    return Message.model_validate({
        "id": "msg_rehearsal", "type": "message", "role": "assistant", "model": model,
        "content": [{"type": "text", "text": json.dumps(answer)}], "stop_reason": "end_turn",
        "usage": {"input_tokens": 0, "output_tokens": 0},
    })


class StandIn:
    """Answers triage and extraction calls from the PDF text, like a very literal model."""

    def __init__(self) -> None:
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs: dict) -> SimpleNamespace:
        from shipset import page_triage

        content = kwargs["messages"][0]["content"]
        texts = _pdf_pages(content[0]["source"]["data"])
        if kwargs.get("system") == page_triage.SYSTEM:
            return _message({"pages": [_verdict(n, t) for n, t in enumerate(texts, 1)]},
                            kwargs["model"])
        return _message(_extraction(texts), kwargs["model"])


def _verdict(number: int, text: str) -> dict:
    found = [c for c, _ in CONTAINERS if c in text] or ([OBSERVED[0]] if OBSERVED[0] in text
                                                         else [])
    kind = ("bill_of_lading" if "BILL OF LADING" in text
            else "terminal_operations_email" if "Gate Operations" in text else "unsupported")
    return {"page": number, "document_type": kind, "container_count": len(found),
            "seals_visible": bool(found), "container_weights_visible": "kg" in text}


def _extraction(texts: list[str]) -> dict:
    whole = "\n".join(texts)
    if "BILL OF LADING" in whole:
        return {
            "document_type": "bill_of_lading", "bill_of_lading": BL_NO,
            "references": [{"kind": "bill_of_lading", "value": BL_NO}],
            "observations": [{
                "container_no": c, "seal_no": s, "seal_party": "carrier", "seal_label": "Seal No.",
                "page": 1, "evidence": f"{c} {s} 40HC 18,420 kg"} for c, s in CONTAINERS],
        }
    container, seal = OBSERVED
    return {
        "document_type": "terminal_operations_email", "bill_of_lading": BL_NO,
        "references": [{"kind": "bill_of_lading", "value": BL_NO}],
        "observations": [{
            "container_no": container, "seal_no": seal, "seal_party": "terminal",
            "seal_label": None, "page": 1,
            "evidence": f"container {container} arrived with seal {seal} intact"}],
    }


def main() -> int:
    """Render both files and record the cassette through the real triage and extraction."""
    from shipset import document_extract, page_triage

    OUT.mkdir(parents=True, exist_ok=True)
    packet, email = OUT / "sample-notice-packet.pdf", OUT / "terminal-email.pdf"
    asyncio.run(render(packet_html(), packet))
    asyncio.run(render(email_html(), email))
    cassette = OUT / "upload-cassette.json"
    cassette.unlink(missing_ok=True)
    client = RecordingClient(StandIn(), cassette)
    triage = page_triage.triage_pdf(packet.read_bytes(), client=client)
    document_extract.extract_document(triage["data"], "application/pdf", client=client)
    document_extract.extract_document(email.read_bytes(), "application/pdf", client=client)
    data = json.loads(cassette.read_text(encoding="utf-8"))
    for entry in data["calls"]:
        entry["seconds"] = 2.4
    data["scripted"] = True
    cassette.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"pages kept {triage['pages']} of {PAGES}; wrote {packet.name}, {email.name}, "
          f"{cassette.name} in {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
