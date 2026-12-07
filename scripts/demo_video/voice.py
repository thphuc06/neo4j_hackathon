"""Speak the demo video's voice-over lines with Amazon Polly and measure each clip.

Usage::

    python scripts/demo_video/voice.py --out output/video/voice --voice-id Matthew

Reads ``VOICE`` from record.py, calls ``aws polly synthesize-speech`` (AWS CLI, signed in) once
per line whose text changed, and writes ``voice.json`` with each clip's file and length in ms.
Then record with ``--voice output/video/voice``. Needs ffmpeg on PATH to measure the clips.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from record import VOICE  # noqa: E402

DURATION = re.compile(r"Duration: (\d+):(\d+):(\d+\.\d+)")


def length_ms(path: Path) -> int:
    """The clip's length, read from ffmpeg's probe output."""
    probe = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path)],
                           capture_output=True, text=True)
    found = DURATION.search(probe.stderr)
    if not found:
        raise SystemExit(f"could not measure {path}")
    hours, minutes, seconds = found.groups()
    return round((int(hours) * 3600 + int(minutes) * 60 + float(seconds)) * 1000)


def main() -> None:
    """Synthesize changed lines and write the manifest."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("output/video/voice"))
    ap.add_argument("--voice-id", default="Matthew")
    ap.add_argument("--engine", default="generative")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    manifest_path = args.out / "voice.json"
    old = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    manifest = {}
    for key, text in VOICE.items():
        digest = hashlib.sha256(f"{args.engine}|{args.voice_id}|{text}".encode()).hexdigest()[:16]
        name = f"{key}.mp3"
        clip = args.out / name
        if old.get(key, {}).get("digest") != digest or not clip.is_file():
            subprocess.run(["aws", "polly", "synthesize-speech", "--engine", args.engine,
                            "--voice-id", args.voice_id, "--output-format", "mp3",
                            "--sample-rate", "24000", "--text", text, str(clip)],
                           check=True, capture_output=True)
        manifest[key] = {"file": name, "ms": length_ms(clip), "digest": digest, "text": text}
        print(f"{key}: {manifest[key]['ms'] / 1000:.1f} s")
    manifest_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    total = sum(item["ms"] for item in manifest.values()) / 1000
    print(f"{len(manifest)} lines, {total:.1f} s of speech")


if __name__ == "__main__":
    main()
