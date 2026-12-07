"""Record the Shipset demo video with Playwright: cursor, captions, camera zoom and title cards.

Start the app first, either ``python -m shipset serve --no-browser`` (live Ask with a key) or
``scripts/demo_video/serve_replay.py --replay <cassette>`` (recorded Ask, no key), then run::

    python scripts/demo_video/record.py --out output/video/shipset-demo.mp4

The script drives the real UI. Scenes follow docs/demo-video.md. Retake scenes with
``--scenes ripple,agent,fix`` (agent needs the change that ripple applies). When Ask is not
available, the agent scene falls back to a key-free suggested question.
Needs Playwright (requirements-dev.txt) and ffmpeg on PATH.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.async_api import Locator, Page, async_playwright

HERE = Path(__file__).resolve().parent
OVERLAY = (HERE / "overlay.js").read_text(encoding="utf-8")
W, H = 1280, 720
ASK_QUESTION = "Why is the draft B/L seal number wrong in SHP-001?"

HOOK_PAGES = """
<div class="dv-stack dv-in">
  <div class="dv-page" style="transform:rotate(-7deg)"></div>
  <div class="dv-page" style="transform:rotate(4deg)"></div>
  <div class="dv-page" style="transform:rotate(-1deg);background:#f8fafc"></div>
</div>
<div class="dv-big dv-in"><span id="n">0</span> pages</div>
<div class="dv-sub dv-in" style="animation-delay:.3s">
of public customs records for one shipment into Nhava Sheva, India</div>
"""

HOOK_SEALS = """
<div class="dv-mid dv-in">Somewhere inside, the paperwork disagrees.</div>
<div class="dv-row">
  <div class="dv-doc dv-in" style="animation-delay:.2s">
    <h4>Bill of lading <span class="pg">p. 107</span></h4>Container DFSU7485925
    <div class="dv-seal">OOLJVC6<i>3</i>82</div>
  </div>
  <div class="dv-doc dv-in" style="animation-delay:.5s">
    <h4>Terminal report <span class="pg">p. 89</span></h4>Container DFSU7485925
    <div class="dv-seal">OOLJVC6<i>1</i>82</div>
  </div>
</div>
<div class="dv-sub dv-in" style="animation-delay:1.1s">One digit. Eighteen pages apart.
Would you have caught it?</div>
"""

TITLE = """
<div class="dv-big dv-in">Shipset</div>
<div class="dv-mid dv-in" style="animation-delay:.25s;font-weight:600">Every shipping value,
traced to the page it came from.</div>
<div class="dv-sub dv-in" style="animation-delay:.6s">A lineage graph on Relate by Neo4j</div>
"""

SEARCH_STAT = """
<div class="dv-mid dv-in">A weight changes on SHP-004. Which documents are now wrong?</div>
<div class="dv-stat">
  <div class="dv-in" style="animation-delay:.4s"><div class="n dv-red">1 / 4</div>
  <div class="l">found by full-text search<br>for the old value</div></div>
  <div class="dv-in" style="animation-delay:1.2s"><div class="n dv-green">4 / 4</div>
  <div class="l">found by following<br>DERIVED_FROM in the graph</div></div>
</div>
<div class="dv-sub dv-in" style="animation-delay:2s">Documents restate values in other
formats and units. Text search misses them; lineage does not.</div>
"""

OUTRO = """
<div class="dv-big dv-in">Shipset</div>
<div class="dv-chips dv-in" style="animation-delay:.3s">
  <span>Relate directory store</span><span>Variable-length Cypher paths</span>
  <span>Transactional what-if preview</span><span>Full-text index</span>
  <span>Cited Ask agent</span><span>MCP access</span>
</div>
<div class="dv-stat" style="margin-top:36px">
  <div class="dv-in" style="animation-delay:.6s"><div class="n dv-green">4/4</div>
  <div class="l">planted errors found</div></div>
  <div class="dv-in" style="animation-delay:.8s"><div class="n dv-green">0</div>
  <div class="l">false positives</div></div>
  <div class="dv-in" style="animation-delay:1s"><div class="n dv-amber">30</div>
  <div class="l">scripted Ask checks</div></div>
</div>
<div class="dv-sub dv-in" style="animation-delay:1.4s">github.com/thphuc06/neo4j_hackathon ·
runs without an API key</div>
"""


class Director:
    """Drive the page and keep the overlay in step with real mouse input."""

    def __init__(self, page: Page, base: str, uploads: list | None = None) -> None:
        self.page = page
        self.base = base.rstrip("/")
        self.uploads = [Path(path) for path in uploads or []]

    async def js(self, expr: str, arg=None):
        """Evaluate an overlay call."""
        return await self.page.evaluate(expr, arg)

    async def wait(self, ms: int) -> None:
        """Hold the shot."""
        await self.page.wait_for_timeout(ms)

    async def goto(self, path: str, settle: int = 2200) -> None:
        """Open an app URL behind a dark card so the load is not filmed."""
        await self.page.goto(self.base + path)
        await self.page.wait_for_load_state("networkidle")
        await self.wait(settle)

    async def say(self, html: str, sub: str = "", hold: int = 0) -> None:
        """Show a caption; empty html hides it."""
        await self.js("([h, s]) => __demo.caption(h, s)", [html, sub])
        if hold:
            await self.wait(hold)

    async def card(self, html: str, hold: int = 0) -> None:
        """Show a full-screen title card; empty html hides it."""
        await self.js("h => __demo.card(h)", html)
        if hold:
            await self.wait(hold)

    async def point(self, target: Locator, ms: int = 750) -> tuple:
        """Glide the cursor to the centre of target."""
        await target.scroll_into_view_if_needed()
        box = await target.bounding_box()
        if box is None:
            raise RuntimeError(f"not visible: {target}")
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        await asyncio.gather(
            self.js("([x, y, ms]) => __demo.move(x, y, ms)", [x, y, ms]),
            self.page.mouse.move(x, y, steps=12),
        )
        return x, y

    async def click(self, target: Locator, after: int = 600) -> None:
        """Move to target, show a ripple and click it."""
        x, y = await self.point(target)
        await self.wait(120)
        await self.js("([x, y]) => __demo.ripple(x, y)", [x, y])
        await self.page.mouse.click(x, y)
        await self.wait(after)

    async def type(self, target: Locator, text: str) -> None:
        """Click a field and type at a readable pace."""
        await self.click(target, after=200)
        await target.press_sequentially(text, delay=38)

    async def zoom(self, *targets: Locator, ms: int = 1000, pad: int = 24) -> None:
        """Zoom the camera onto the union of targets."""
        cam = await self.js("() => __demo.cam")
        boxes = []
        for target in targets:
            for item in await target.all():
                box = await item.bounding_box()
                if box and box["width"] > 0:
                    boxes.append(box)
        if not boxes:
            return
        k, tx, ty = cam["k"], cam["tx"], cam["ty"]
        x0 = (min(b["x"] for b in boxes) - tx) / k - pad
        y0 = (min(b["y"] for b in boxes) - ty) / k - pad
        x1 = (max(b["x"] + b["width"] for b in boxes) - tx) / k + pad
        y1 = (max(b["y"] + b["height"] for b in boxes) - ty) / k + pad
        rect = {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}
        await self.js("([r, ms]) => __demo.camera(r, ms)", [rect, ms])
        await self.wait(ms + 100)

    async def unzoom(self, ms: int = 800) -> None:
        """Return the camera to the full page."""
        await self.js("ms => __demo.camera(null, ms)", ms)
        await self.wait(ms + 100)

    async def spot(self, target: Locator | None) -> None:
        """Dim everything except target."""
        box = await target.bounding_box() if target is not None else None
        await self.js("r => __demo.spot(r)", box)


# --- scenes ------------------------------------------------------------------------------


async def scene_hook(d: Director) -> None:
    """0:00 Cold open: 111 pages, then the one-digit seal difference."""
    await d.card(HOOK_PAGES)
    await d.js("() => __demo.count('#n', 111, 1600)")
    await d.wait(1800)
    await d.card(HOOK_SEALS, hold=2200)
    await d.js("() => __demo.hit('.dv-seal')")
    await d.wait(3000)
    await d.card(TITLE, hold=2800)


async def scene_seal(d: Director) -> None:
    """0:13 Real case: click the seal finding and watch the evidence path light up."""
    page = d.page
    if not await page.locator(".workspace-finding").count() and "case=" not in page.url:
        await d.goto("/?case=public%3AOOLU2761862930")
    await d.card("")
    await d.js("() => __demo.cursor(true)")
    await d.say("Six records from that customs file, as one evidence graph.",
                "Source: Jawaharlal Nehru Custom House, public show-cause notice")
    await d.wait(2600)
    await d.click(page.locator("#tab-findings"), after=700)
    finding = page.locator(".workspace-finding", has_text="DFSU7485925")
    await d.say("Shipset finds the seal mismatch <b>without being told where to look</b>.")
    await d.click(finding, after=1400)
    await d.zoom(page.locator("#graph-canvas .is-lit"), ms=900, pad=60)
    await d.say("The bill of lading says <b>OOLJVC6382</b>.",
                "Three independent terminal records say OOLJVC6182.")
    await d.wait(3200)
    await d.unzoom()
    panel = page.locator("#pane-findings")
    await d.spot(panel)
    await d.say("Every claim links to the exact page in the source file.",
                "Pages 107, 89, 91 and 92")
    await d.wait(3000)
    await d.spot(None)
    other = page.locator(".workspace-finding", has_text="OOCU8650488")
    await d.click(other, after=1200)
    await d.say("When the terminal's own records disagree, Shipset keeps both.",
                "It flags the conflict instead of guessing.")
    await d.wait(3000)
    await d.say("")


async def scene_weight(d: Director) -> None:
    """0:42 Weight case: a stowage-plan VGM below the cargo weight, with a fuzzy ID join."""
    page = d.page
    await d.goto("/")
    await d.click(page.locator("#trace-vgm"), after=1800)
    await d.say("Same graph, a weight case from an NTSB investigation.",
                "Draft B/L cargo weight vs. the planned VGM in the stowage plan")
    await d.wait(2200)
    cargo = page.locator("#graph-canvas").get_by_text("Cargo · 26,590 kg", exact=True)
    plan = page.locator("#graph-canvas").get_by_text("Planned VGM · 6,400 kg", exact=True)
    if await cargo.count() and await plan.count():
        await d.zoom(cargo.first, plan.first, ms=900, pad=40)
        await d.say("The plan gives this container a VGM of <b>6.4 t</b>. Its cargo alone is "
                    "<b>26.6 t</b>.", "A plan value below the cargo weight is implausible.")
        await d.wait(3200)
        await d.unzoom()
    grid = page.locator("#pane-findings").get_by_text("Every visible character agrees")
    if await grid.count():
        await grid.first.scroll_into_view_if_needed()
        await d.spot(grid.first.locator("xpath=.."))
        await d.say("The plan clipped the container ID. Shipset compares it character by character",
                    "and marks the join <b>review only</b>, not proven.")
        await d.wait(3600)
        await d.spot(None)
    await d.say("")


async def _extract(d: Director, path: Path) -> None:
    """Open Upload, pick a file, extract, and wait for the review form."""
    page = d.page
    await d.click(page.locator("#open-evidence"), after=700)
    x, y = await d.point(page.locator("#evidence-file"), ms=600)
    await d.js("([x, y]) => __demo.ripple(x, y)", [x, y])
    await page.set_input_files("#evidence-file", str(path))
    await d.wait(400)
    await d.click(page.locator("#extract-evidence"), after=300)
    await page.locator("#evidence-review").wait_for(state="visible", timeout=180_000)
    await d.wait(600)


def _pdf_pages(path: Path) -> int:
    try:
        from pypdf import PdfReader

        return len(PdfReader(str(path)).pages)
    except Exception:
        return 0


async def scene_upload(d: Director) -> None:
    """0:11 From raw PDF to graph: triage, extraction with page refs, review, save, finding."""
    page = d.page
    files = d.uploads
    await d.goto("/")
    await d.card("")
    await d.js("() => __demo.cursor(true)")
    total = _pdf_pages(files[0])
    await d.say(f"Drop in the raw file{f': {total} pages' if total else ''}.",
                "Scanned, mixed documents, no template")
    await _extract(d, files[0])
    banner = page.locator("#evidence-triage")
    if await banner.is_visible():
        text = (await banner.text_content() or "").strip()
        await d.zoom(banner, page.locator("#evidence-preview"), ms=800, pad=16)
        await d.say(f"Claude triages every page first. <b>{text}</b>",
                    "Only those pages go to the detailed reading.")
        await d.wait(2600)
    rows = page.locator("#evidence-review-rows")
    await d.zoom(rows.locator("> *").nth(1), page.locator("#evidence-preview"), ms=800, pad=12)
    await d.say("Every seal comes back with its page and the quoted text,",
                "and a person reviews it before anything is saved.")
    await d.wait(2600)
    await d.unzoom(ms=500)
    await d.click(page.locator("#save-evidence"), after=1600)
    await d.say("Saved. The PDF is now nodes on a Relate graph.")
    await d.wait(1800)
    for path in files[1:]:
        await d.say("Add the terminal's report of the same container.")
        await _extract(d, path)
        await d.click(page.locator("#save-evidence"), after=1600)
        await d.say("Linked automatically by the bill of lading number.")
        await d.wait(1600)
    findings = page.locator("#tab-findings")
    await d.click(findings, after=700)
    finding = page.locator(".workspace-finding").first
    if await finding.count():
        await d.click(finding, after=1400)
        await d.zoom(page.locator("#graph-canvas .is-lit"), ms=900, pad=60)
        await d.say("<b>Seal mismatch.</b> Declared on one page, observed on another,",
                    "both cited back to the source files.")
        await d.wait(2800)
        await d.unzoom()
    await d.say("")


async def scene_search(d: Director) -> None:
    """1:00 Stat card: graph lineage vs. full-text search."""
    await d.js("() => __demo.cursor(false)")
    await d.card(SEARCH_STAT, hold=5200)


async def scene_ripple(d: Director) -> None:
    """0:54 Change flow: preview a seal change, apply it, see the re-issue list."""
    page = d.page
    await d.goto("/?demo=1")
    await d.card("")
    reset = page.locator("#reset-demo")
    if await reset.is_enabled():
        await reset.click()
        await d.wait(1500)
    await d.js("() => __demo.cursor(true)")
    await d.say("Now prevent it. A supplier changes one seal number on SHP-001.")
    await d.wait(1400)
    await d.click(page.locator("#preview-demo-seal"), after=2600)
    await d.zoom(page.locator("#graph-canvas .is-stale"), ms=900, pad=70)
    await d.say("A <b>rolled-back Relate transaction</b> previews the impact.",
                "Five documents would still show the old seal. Nothing is saved yet.")
    await d.wait(2600)
    await d.unzoom()
    await d.click(page.locator("#preview-apply"), after=1800)
    await d.click(page.locator("#tab-reissue"), after=900)
    await d.spot(page.locator("#pane-reissue"))
    await d.say("The clerk gets a re-issue list: which document, old seal, new seal.")
    await d.wait(2000)
    await d.spot(None)
    await d.say("")


HOPS = [
    {"label": "Draft B/L", "sub": "RS19252914", "tone": "bad"},
    {"label": "Shipping instr.", "sub": "RS19252914"},
    {"label": "Packing list", "sub": "RS19252914"},
    {"label": "Seal notice v1", "sub": "RS19252914"},
    {"label": "Seal notice v2", "sub": "RS47882505", "tone": "good", "arrow": "⇠"},
]


async def _settled(chip: Locator) -> None:
    """Wait until a trace step has finished running."""
    await chip.wait_for(timeout=60_000)
    for _ in range(600):
        if await chip.get_attribute("data-status") != "running":
            return
        await asyncio.sleep(0.1)


async def scene_agent(d: Director) -> None:
    """1:22 Ask agent: plan, parallel tools, its own Cypher, cited answer lighting the path."""
    page = d.page
    status = await page.evaluate("fetch('/api/ask/status').then(r => r.json())")
    await d.click(page.locator("#tab-ask"), after=500)
    if not status.get("available"):
        chip = page.locator("#ask-chips button").first
        await d.say("Suggested questions run the same graph checks with no API key.")
        await d.click(chip, after=4000)
        await d.say("")
        return
    await d.say("So why is the draft B/L wrong? Ask the agent.",
                "Claude Sonnet 5.5 with tools over the Relate graph")
    await d.type(page.locator("#ask-input"), ASK_QUESTION)
    await d.click(page.locator("#ask-submit"), after=200)
    await d.say("It thinks out loud first, then picks a graph tool.")
    chips = page.locator("#ask-out .trace-chip")
    await chips.first.wait_for(timeout=60_000)
    await d.zoom(page.locator("#ask-out .ask-trace"), ms=700, pad=12)
    await _settled(chips.first)
    await d.point(chips.first, ms=450)
    await d.say("Step 1: <b>5 documents</b> still carry the old seal.",
                "Hovering a step lights its rows on the graph.")
    await _settled(chips.nth(2))
    await d.zoom(page.locator("#ask-out .ask-trace"), ms=500, pad=12)
    await d.say("Step 2: two tools <b>in parallel</b>, and one is Cypher it wrote itself.")
    await d.wait(1800)
    await d.click(chips.nth(2), after=500)
    pre = page.locator("#ask-out .trace-detail pre").first
    await d.zoom(pre, ms=700, pad=14)
    await d.say("A variable-length <b>DERIVED_FROM*1..4</b> path, run read-only on Relate.")
    await d.wait(2800)
    await d.unzoom(ms=600)
    cites = page.locator("#ask-out .cite")
    await cites.first.wait_for(timeout=60_000)
    await d.zoom(page.locator("#graph-canvas .is-cited, #graph-canvas .is-lit"), ms=800, pad=50)
    await d.say("Every sentence cites the graph nodes behind it.")
    tour = asyncio.ensure_future(d.js("([h, t]) => __demo.chain(h, t, 650)",
                                      [HOPS, "copy chain"]))
    for index in range(min(await cites.count(), 5)):
        await d.point(cites.nth(index), ms=450)
        await d.wait(350)
    await tour
    await d.say("The B/L copied a copy of a copy. <b>Three hops</b> from the change.",
                "Text search can't see that. A graph walk can.")
    await d.wait(3200)
    await d.js("() => __demo.chain(null)")
    await d.unzoom()
    await d.say("")


async def scene_fix(d: Director) -> None:
    """1:50 Apply the corrections: SHP-001 back to Ready."""
    page = d.page
    await d.click(page.locator("#apply-corrections"), after=2000)
    await d.say("One click: corrections commit together, SHP-001 is <b>Ready</b>,",
                "and the old values stay in the graph for audit.")
    await d.wait(2600)
    await d.say("")


async def scene_outro(d: Director) -> None:
    """1:50 Outro card."""
    await d.js("() => __demo.cursor(false)")
    await d.card(OUTRO, hold=5800)


SCENES = ["hook", "upload", "seal", "weight", "search", "ripple", "agent", "fix", "outro"]
DEFAULT = ["hook", "seal", "weight", "search", "ripple", "agent", "fix", "outro"]
WITH_UPLOAD = ["hook", "upload", "search", "ripple", "agent", "fix", "outro"]


async def record(args: argparse.Namespace) -> Path:
    """Run the chosen scenes and capture CDP screencast frames."""
    frames: list[tuple[float, bytes]] = []
    async with async_playwright() as p:
        launch = {"args": ["--no-sandbox", "--hide-scrollbars",
                           f"--force-device-scale-factor={args.scale}"]}
        if args.chromium:
            launch["executable_path"] = args.chromium
        browser = await p.chromium.launch(**launch)
        context = await browser.new_context(viewport={"width": W, "height": H},
                                            device_scale_factor=args.scale)
        await context.add_init_script(OVERLAY)
        page = await context.new_page()
        cdp = await context.new_cdp_session(page)

        def on_frame(ev: dict) -> None:
            frames.append((ev["metadata"]["timestamp"], base64.b64decode(ev["data"])))
            asyncio.ensure_future(cdp.send("Page.screencastFrameAck",
                                           {"sessionId": ev["sessionId"]}))

        cdp.on("Page.screencastFrame", on_frame)
        d = Director(page, args.url, args.upload)
        # Open on the Nhava Sheva case behind a dark card, so the first frame is not the app.
        await d.goto("/?case=public%3AOOLU2761862930", settle=1500)
        await d.js("() => { __demo.cursor(false); __demo.card(' '); }")
        await d.wait(500)
        await cdp.send("Page.startScreencast", {
            "format": "jpeg", "quality": 92,
            "maxWidth": int(W * args.scale), "maxHeight": int(H * args.scale),
        })
        start = time.monotonic()
        for name in args.scenes:
            print(f"{time.monotonic() - start:6.1f} s  scene {name}", flush=True)
            await globals()[f"scene_{name}"](d)
        await d.wait(500)
        end = time.time()
        await cdp.send("Page.stopScreencast")
        if "ripple" in args.scenes:
            reset = page.locator("#reset-demo")
            if await reset.count() and await reset.is_enabled():
                await reset.click()
                await d.wait(1500)
        await browser.close()
    return encode(frames, Path(args.out), args.fps, end)


def encode(frames: list, out: Path, fps: int, end: float) -> Path:
    """Turn timestamped frames into a constant-frame-rate H.264 MP4."""
    if not frames:
        raise SystemExit("no frames captured")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="shipset-video-"))
    lines = []
    for i, (ts, data) in enumerate(frames):
        name = f"f{i:06d}.jpg"
        (tmp / name).write_bytes(data)
        nxt = frames[i + 1][0] if i + 1 < len(frames) else max(end, ts + 0.04)
        lines.append(f"file '{name}'\nduration {max(nxt - ts, 0.001):.4f}")
    lines.append(f"file 'f{len(frames) - 1:06d}.jpg'")
    (tmp / "list.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
           "-i", str(tmp / "list.txt"), "-vf", f"fps={fps},format=yuv420p",
           "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    shutil.rmtree(tmp, ignore_errors=True)
    span = end - frames[0][0]
    print(f"wrote {out} ({span:.1f} s, {len(frames)} frames)")
    return out


def main(argv: list | None = None) -> None:
    """Parse arguments and record."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default="output/video/shipset-demo.mp4")
    ap.add_argument("--scenes", default="",
                    help="comma-separated subset of: " + ", ".join(SCENES)
                    + " (default: the full cut, with upload in place of seal and weight "
                    "when --upload is given)")
    ap.add_argument("--upload", action="append", default=[],
                    help="file for the upload scene; repeat for a second document")
    ap.add_argument("--scale", type=float, default=1.5, help="1.5 gives 1920x1080")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--chromium", default=os.environ.get("SHIPSET_CHROMIUM", ""),
                    help="Chromium executable, if Playwright's own is not installed")
    args = ap.parse_args(argv)
    args.scenes = [s.strip() for s in args.scenes.split(",") if s.strip()] or (
        WITH_UPLOAD if args.upload else DEFAULT)
    if "upload" in args.scenes and not args.upload:
        ap.error("the upload scene needs --upload FILE")
    unknown = sorted(set(args.scenes) - set(SCENES))
    if unknown:
        ap.error("unknown scene: " + ", ".join(unknown))
    if shutil.which("ffmpeg") is None:
        sys.exit("ffmpeg not found on PATH")
    asyncio.run(record(args))


if __name__ == "__main__":
    main()
