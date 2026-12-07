# Demo video: storyboard and recording

Target 1:45–1:58. Judges often start a video muted, so every beat carries a burned-in caption;
narration adds to the captions and never replaces them. The cut opens on the real problem,
not on our UI.

`scripts/demo_video/record.py` films the key-free cut end to end with a gliding cursor, click
ripples, camera zoom, spotlight, captions and title cards. It drives the real app; nothing in
the video is mocked except the title cards.

```sh
python -m shipset serve --no-browser          # in one terminal
python scripts/demo_video/record.py           # in another; writes output/video/shipset-demo.mp4
python scripts/demo_video/record.py --scenes ripple --out output/video/ripple.mp4   # retake one scene
```

With `--upload FILE` (repeat for a second document) the cut becomes hook → **upload** → search →
ripple → agent → fix → outro, and the upload scene replaces the seal and weight scenes. That is
the recommended cut: it shows a raw PDF turning into the graph. Run it against
`serve_replay.py` (below) so triage and extraction replay a recorded run.

Needs `requirements-dev.txt` (Playwright plus its Chromium) and ffmpeg on PATH. The script
captures Chromium's screencast at 1920×1080 from a 1280×720 layout and encodes H.264 at 30 fps.
The ripple scene saves a change and corrections, then clicks **Reset demo** at the end.

## Beats (cut with upload, 1:58)

| Time | Scene | On screen | Caption (burned in) |
|---|---|---|---|
| 0:00 | hook | Page counter, the one-digit seal difference, title | One digit. Eighteen pages apart. Would you have caught it? |
| 0:11 | upload | **Upload documents**, pick the packet, **Extract evidence** | Drop in the raw file: N pages |
| 0:17 | upload | Camera inside the dialog on the triage banner and the PDF preview opened at the kept page | Claude triages every page first. Read N pages; containers on page P |
| 0:22 | upload | Extracted seal rows with page and quote | Every seal comes back with its page and the quoted text |
| 0:27 | upload | Save: the case appears on the graph | Saved. The PDF is now nodes on a Relate graph |
| 0:31 | upload | Second file (terminal report or email), extract, save | Linked automatically by the bill of lading number |
| 0:44 | upload | Findings → Seal mismatch; path lights up, camera zooms | Seal mismatch. Declared on one page, observed on another |
| 0:58 | search | Stat card tagged "an exporter's own files, before they ship · synthetic data": text search 1 / 4 vs graph 4 / 4. From here on the cut uses the synthetic SHP fixtures, because public records hold no exporter drafts or revision notices | Text search misses them; lineage does not |
| 0:59 | ripple | Preview SHP-001 seal change, apply, re-issue list | A rolled-back Relate transaction previews the impact |
| 1:20 | agent | Live trace: plan, `open_findings`, two tools in parallel, its own Cypher, cited answer with the copy chain | It thinks out loud first … Three hops from the change |
| 1:46 | fix | Apply corrections → Ready | One click: corrections commit together |
| 1:52 | outro | Stats, Relate features, repo URL | — |

Without `--upload`, the seal scene (committed Nhava Sheva case) and the weight scene (NTSB case)
take the upload scene's place.

### Narration and details of the default beats

| Time | Scene | On screen | Caption (burned in) | Narration |
|---|---|---|---|---|
| 0:00 | hook | Dark card, page stack, counter rolls to **111 pages** | — | “This is one shipment's customs file. A hundred and eleven pages.” |
| 0:05 | hook | Two document chips: B/L p. 107 `OOLJVC6382` vs terminal report p. 89 `OOLJVC6182`; the one differing digit flashes red | “One digit. Eighteen pages apart. Would you have caught it?” | “Somewhere inside, the bill of lading and the terminal disagree on the seal. By one digit.” |
| 0:09 | hook | Title: **Shipset**, every shipping value traced to the page it came from | — | “Shipset puts every value on a graph, linked to the page it came from.” |
| 0:13 | seal | Nhava Sheva evidence graph | Six records from that customs file, as one evidence graph | “Here are those six records in Relate.” |
| 0:17 | seal | Click the DFSU7485925 finding; path lights up, camera zooms onto it | Shipset finds the seal mismatch without being told where to look | “Shipset finds the mismatch on its own and lights the path.” |
| 0:24 | seal | Spotlight on the evidence list | Every claim links to the exact page in the source file | “Every claim cites a page: 107, 89, 91, 92.” |
| 0:28 | seal | Click OOCU8650488 | When the terminal's own records disagree, Shipset keeps both | “And when the sources disagree with each other, it says so instead of guessing.” |
| 0:33 | weight | **Trace VGM example**; zoom onto cargo 26,590 kg vs planned VGM 6,400 kg | The plan gives this container a VGM of 6.4 t. Its cargo alone is 26.6 t | “Same graph, a weight case from an NTSB investigation.” |
| 0:41 | weight | Spotlight on the character-by-character ID grid | …marks the join review only, not proven | “The plan clipped the container ID, so Shipset shows its working and flags it for review.” |
| 0:48 | search | Stat card: text search **1 / 4** vs graph **4 / 4** | Text search misses them; lineage does not | “Why a graph? Text search for the old weight finds one stale document. Lineage finds all four.” |
| 0:53 | ripple | Change walkthrough; **Preview SHP-001 seal change**; camera on amber nodes | A rolled-back Relate transaction previews the impact | “Now prevent it. A seal changes. Before saving, a rolled-back transaction shows five documents that would go stale.” |
| 1:07 | ripple | Apply change → Re-issue list | The clerk gets a re-issue list | “Apply, and the clerk gets exactly what to re-issue.” |
| 1:15 | agent | Type the question; camera on the live trace: plan text, `open_findings` (5 rows) | It thinks out loud first, then picks a graph tool | “Why is the B/L wrong? Ask the agent. It says what it will look up, then calls a graph tool.” |
| 1:24 | agent | Second turn: `explain_finding` and `run_cypher` in parallel; pin the Cypher step, zoom on the generated `DERIVED_FROM*1..4` query | Two tools in parallel, and one is Cypher it wrote itself | “Two tools at once, and one is Cypher it wrote: a variable-length lineage path, read-only on Relate.” |
| 1:33 | agent | Cited answer; cursor walks the citation chips while each node lifts on the graph; overlay strip builds the copy chain Draft B/L ← SI ← PL ← notice v1 ⇠ v2 | The B/L copied a copy of a copy. Three hops from the change | “Every sentence cites graph nodes. The B/L copied a copy of a copy, three hops from the change. Text search can't see that.” |
| 1:40 | fix | Apply corrections → green, Ready | One click: corrections commit together | “One click fixes all five, and keeps the old values for audit.” |
| 1:45 | outro | Stats and Relate features, repo URL | — | “Shipset. Built on Relate. Runs from a clone with no API key.” |

The automated cut runs about 1:52.

## The Ask agent scene: live, recorded or rehearsal

Contest rules require keyed features to appear working, so the final cut must show a real
model run. `scripts/demo_video/serve_replay.py` makes that repeatable:

1. **Record once** on the machine with `ANTHROPIC_API_KEY`:
   `python scripts/demo_video/serve_replay.py --record output/video/ask-cassette.json --copy-store`.
   In the browser open `/?demo=1`, preview and apply the SHP-001 seal change, then ask
   “Why is the draft B/L seal number wrong in SHP-001?”. Every Messages API response is saved
   with its latency. Stop the server. Read the answer: if the run is weak, delete the file
   and ask again.
2. **Film as often as needed**, no key or network:
   `python scripts/demo_video/serve_replay.py --replay output/video/ask-cassette.json --copy-store`,
   then `python scripts/demo_video/record.py`. Only the model responses are replayed; the
   agent loop, the tools, the Cypher run against the store, the trace and the graph highlights
   are the real code. `--pace 0.6` shortens the waits if the recorded run was slow.
3. **Rehearsal only:** `scripts/demo_video/cassettes/seal-why.rehearsal.json` holds model turns
   written by hand to match the real tools, so the scene can be blocked out without a key. Do
   not publish a cut made from it; re-record with step 1.

The agent scene expects the camera beats above: one tool in turn 1, two parallel tools with one
`run_cypher` in turn 2, then a cited answer. A real run that takes a different path still plays,
but re-check the captions. When the Relate CLI is not installed (cloud rehearsal), generated
Cypher runs in-process on the same store instead of through the Bolt reader.

## The upload scene

The same cassette mechanism covers page triage and extraction. Record on the machine with the
key, uploading the same files in the same order you will film:

```sh
python scripts/demo_video/serve_replay.py --record output/video/upload-cassette.json --copy-store
#   in the browser: Upload documents → packet PDF → Extract → Save; then the second file
python scripts/demo_video/serve_replay.py --copy-store --pace 0.6 \
    --replay output/video/upload-cassette.json --replay output/video/ask-cassette.json
python scripts/demo_video/record.py --upload path/to/packet.pdf --upload path/to/terminal.pdf
```

`--copy-store` starts each take from a fresh copy, with an empty upload store beside it, so
the case is built on camera every time. `--pace 0.6` replays model waits at 60 % of the
recorded time, like a speed-up in an editor; the real latency is in the cassette.

Which files: the hook talks about the 111-page Nhava Sheva dossier, so the strongest cut uploads
that PDF (the copy in `output/pdf/`), or the Tawakkal packet with the hook's numbers changed to
match. If one packet upload does not raise the seal mismatch on its own, upload the B/L pages and
the terminal pages as two files. Show only public records and keep the key off screen.

Rehearsal without a key: `python scripts/demo_video/build_upload_rehearsal.py` writes a synthetic
24-page notice with a B/L on page 14, a terminal email with a different seal, and a matching
cassette in `output/video/rehearsal/`. A stand-in that reads the PDF text answers the calls.
Never publish a cut made from it.

## Tawakkal cold open and voice-over

The submitted cut opens on the real Tawakkal packet (`--hook tawakkal`): a wall of its 115 page
thumbnails, then the two scanned lines that disagree (seal 21314 on the B/L page 42, 203132 on the
panchanama page 39). Build the images once, from the downloaded PDF, with pypdf and Pillow:

```sh
python -I scripts/demo_video/build_page_assets.py output/pdf/generalization/round2/tawakkal-scn.pdf \
    output/video/assets --crop 42:50,300,1120,455:380,378,470,418 \
    --crop 39:145,1212,945,1290:601,1216,682,1248
```

Narration lines live in `VOICE` in `record.py`. `voice.py` speaks them with Amazon Polly (AWS
CLI signed in; generative voice Matthew by default) and measures each clip:

```sh
python scripts/demo_video/voice.py --out output/video/voice
python scripts/demo_video/record.py --hook tawakkal --voice output/video/voice \
    --speed-note "model waits sped up 10x" --upload .../tawakkal-scn.pdf \
    --upload .../tawakkal-bl-p41-42.pdf
```

With `--voice` each scene holds its shot until its line ends, lines never overlap, and the
recorder writes `*-voiced.mp4` beside the silent cut. The final cut replays the cassettes at
`--pace 0.1`, so the triage overlay says so on screen. The rules cap the video at 2 minutes.

## Editing notes

- Music bed: `python scripts/demo_video/music.py output/video/shipset-demo-voiced.mp4 --cuts
  T,U,S,R,A,F,O` (the scene starts the recorder prints, from the title on) synthesizes a bed from
  sine tones, so it is the team's own work as the rules require. It ducks under the narration and
  normalizes to -16 LUFS in `*-voiced-music.mp4`. `--level` sets the music gain.
- If a beat runs long, retake just that scene with `--scenes` and splice; each scene starts
  from a clean URL.

## Tools considered

- [Clipwise](https://kwakseongjae.github.io/clipwise) (MIT, Node): YAML-scripted Playwright
  recorder with cursor, auto-zoom and device frames. Closest match, but adds a Node toolchain.
- [tourcast](https://pypi.org/project/tourcast/) (MIT, Python 3.11+): YAML tours, synthetic
  cursor and crop zoom; no captions. Our Python 3.9 floor rules it out as a dependency.
- [Remotion](https://www.remotion.dev/docs/license/faq): React video, free for individuals and
  teams of up to three. Good for animated title cards; overkill for one screen recording.

`record.py` borrows their ideas (synthetic cursor, eased camera, CDP screencast frames) in
about 400 lines of Python with no new dependency.
