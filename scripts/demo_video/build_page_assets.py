"""Build page thumbnails and quote crops of a scanned packet for the demo video's cold open.

Usage::

    python -I scripts/demo_video/build_page_assets.py PACKET.pdf OUT_DIR \\
        --crop 42:50,300,1120,455:380,378,470,418 --crop 39:145,1212,945,1290:765,1216,842,1246

Each ``--crop`` is ``PAGE:x0,y0,x1,y1:hx0,hy0,hx1,hy1`` in pixels of that page's scanned image:
the area to cut and, inside it, the value to circle. Writes ``pages/pNNN.jpg`` thumbnails,
``crop-PAGE.jpg`` crops and ``assets.json`` with the highlight boxes relative to each crop.
Needs pypdf and Pillow, which the app does not. Run it with ``-I`` on downloaded files.
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

from PIL import Image
from pypdf import PdfReader

THUMB_WIDTH = 96


def page_image(reader: PdfReader, number: int) -> Image.Image:
    """The largest embedded image of a page (a scan), or a blank sheet."""
    images = reader.pages[number - 1].images
    if not images:
        return Image.new("RGB", (850, 1100), "white")
    biggest = max(images, key=lambda item: len(item.data))
    return Image.open(io.BytesIO(biggest.data)).convert("RGB")


def main() -> None:
    """Write thumbnails, crops and the manifest."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("pdf", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--crop", action="append", default=[])
    args = ap.parse_args()
    reader = PdfReader(str(args.pdf))
    (args.out / "pages").mkdir(parents=True, exist_ok=True)
    for number in range(1, len(reader.pages) + 1):
        image = page_image(reader, number)
        height = round(image.height * THUMB_WIDTH / image.width)
        image.resize((THUMB_WIDTH, height)).save(args.out / "pages" / f"p{number:03d}.jpg",
                                                 quality=62)
    crops = []
    for spec in args.crop:
        page, box, mark = spec.split(":")
        x0, y0, x1, y1 = (int(v) for v in box.split(","))
        hx0, hy0, hx1, hy1 = (int(v) for v in mark.split(","))
        name = f"crop-{int(page)}.jpg"
        page_image(reader, int(page)).crop((x0, y0, x1, y1)).save(args.out / name, quality=90)
        crops.append({"page": int(page), "file": name, "width": x1 - x0, "height": y1 - y0,
                      "mark": [(hx0 - x0) / (x1 - x0), (hy0 - y0) / (y1 - y0),
                               (hx1 - x0) / (x1 - x0), (hy1 - y0) / (y1 - y0)]})
    manifest = {"pages": len(reader.pages), "crops": crops}
    (args.out / "assets.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"{len(reader.pages)} thumbnails, {len(crops)} crops in {args.out}")


if __name__ == "__main__":
    main()
