"""Render the synthetic variant documents to PDF and to a scan-look PNG.

Usage:
    .venv\\Scripts\\python scripts\\variant_docs\\render.py [--only NAME] [--no-scan] [--out DIR]

Reads data/variants/<name>.json (not public.json) for the list of documents and their template.
Writes <out>/<name>.pdf and <out>/<name>-scan.png, by default under output/variants/ (gitignored).
Playwright drives the installed Microsoft Edge (Chromium itself is not installed here).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
VARIANTS_DIR = ROOT / "data" / "variants"
DEFAULT_OUT = ROOT / "output" / "variants"
SCAN_SCALE = 1.5
# The sheet is A4 at 96 dpi: 210 mm x 297 mm.
VIEWPORT = {"width": 794, "height": 1123}
SCAN_MARGIN_PX = 36

_SCAN_CSS = """
html, body { background: #c9c9c5 !important; }
body { width: max-content; padding: %(margin)spx;
       filter: grayscale(1) contrast(1.12) brightness(0.97) blur(0.45px); }
.sheet { transform: rotate(%(angle).2fdeg); transform-origin: 50%% 50%%;
         box-shadow: 0 0 14px rgba(0, 0, 0, 0.35); }
"""


def scan_angle(name: str) -> float:
    """Return a stable rotation between 0.6 and 1.2 degrees, with an alternating sign."""
    digest = hashlib.sha256(name.encode("utf-8")).digest()
    magnitude = 0.6 + (digest[0] / 255.0) * 0.6
    return magnitude if digest[1] % 2 == 0 else -magnitude


def document_list(only: str = "") -> list:
    """Return [(name, template path)] from the ground-truth files, optionally one name."""
    documents = []
    for path in sorted(VARIANTS_DIR.glob("*.json")):
        if path.name == "public.json":
            continue
        truth = json.loads(path.read_text(encoding="utf-8"))
        if only and truth["name"] != only:
            continue
        documents.append((truth["name"], HERE / truth["template"]))
    if only and not documents:
        raise SystemExit(f"No document named {only!r} in {VARIANTS_DIR}.")
    return documents


def render_all(documents: list, out_dir: Path, scan: bool) -> list:
    """Render every document and return the paths written."""
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        try:
            for name, template in documents:
                if not template.is_file():
                    raise SystemExit(f"Missing template {template}.")
                url = template.as_uri()
                # Digital copy: print to a one-page A4 PDF.
                page = browser.new_page(viewport=VIEWPORT)
                page.goto(url, wait_until="load")
                page.emulate_media(media="print")
                pdf_path = out_dir / f"{name}.pdf"
                page.pdf(path=str(pdf_path), format="A4", print_background=True, margin={
                    "top": "0", "right": "0", "bottom": "0", "left": "0"})
                page.close()
                written.append(pdf_path)
                if not scan:
                    continue
                # Scanned copy: grayscale, slight rotation, slight blur, captured as a screenshot.
                page = browser.new_page(viewport=VIEWPORT, device_scale_factor=SCAN_SCALE)
                page.goto(url, wait_until="load")
                css = _SCAN_CSS % {"margin": SCAN_MARGIN_PX, "angle": scan_angle(name)}
                page.add_style_tag(content=css)
                png_path = out_dir / f"{name}-scan.png"
                page.screenshot(path=str(png_path), full_page=True)
                page.close()
                written.append(png_path)
        finally:
            browser.close()
    return written


def check_outputs(paths: list) -> list:
    """Return problems: empty files, PDFs that are not exactly one page."""
    problems = []
    for path in paths:
        if not path.is_file() or path.stat().st_size == 0:
            problems.append(f"{path.name}: missing or empty")
        elif path.suffix == ".pdf":
            try:
                from pypdf import PdfReader

                pages = len(PdfReader(str(path)).pages)
            except Exception as error:  # report, do not abort the run
                problems.append(f"{path.name}: unreadable PDF ({type(error).__name__})")
                continue
            if pages != 1:
                problems.append(f"{path.name}: {pages} pages, expected 1")
    return problems


def main(argv: list = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", default="", help="render one document by name")
    parser.add_argument("--no-scan", action="store_true", help="skip the scan-look PNG")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    args = parser.parse_args(argv)
    documents = document_list(args.only)
    written = render_all(documents, Path(args.out), scan=not args.no_scan)
    for path in written:
        print(f"{path.name:44s} {path.stat().st_size:>9,d} bytes")
    problems = check_outputs(written)
    for problem in problems:
        print("PROBLEM:", problem)
    print(f"{len(written)} files written to {args.out}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
