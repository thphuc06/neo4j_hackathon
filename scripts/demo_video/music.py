"""Synthesize the demo video's music bed, timed to its scene cuts, and mix it under the voice.

Usage::

    python scripts/demo_video/music.py output/video/shipset-demo-voiced.mp4 \\
        --cuts 11.6,15.3,57.4,62.8,82.8,106.7,112.6

The music is generated here from sine tones (no samples, no third-party audio), so it is the
team's own work, as the hackathon rules require. ``--cuts`` are the scene starts the recorder
prints: title, upload, search, ripple, agent, fix, outro. The bed is quiet in the cold open, hits
on the title, drops out for the search stat and resolves on the outro. ffmpeg ducks it under
the narration, normalizes to -16 LUFS and writes ``*-music.mp4`` beside the input; the
input is left untouched.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

RATE = 48000
BPM = 100
BEAT = 60 / BPM
BAR = 4 * BEAT
# A minor: i - VI - III - VII, two bars each.
CHORDS = [(57, 60, 64), (53, 57, 60), (48, 52, 55), (55, 59, 62)]
DURATION = re.compile(r"Duration: (\d+):(\d+):(\d+\.\d+)")


def hz(note: float) -> float:
    """MIDI note number to frequency."""
    return 440.0 * 2 ** ((note - 69) / 12)


def video_length(path: Path) -> float:
    """The input's length in seconds, from ffmpeg's probe output."""
    probe = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path)],
                           capture_output=True, text=True)
    found = DURATION.search(probe.stderr)
    if not found:
        raise SystemExit(f"could not measure {path}")
    hours, minutes, seconds = found.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def ramp(t: np.ndarray, points: list[tuple[float, float]]) -> np.ndarray:
    """A gain curve through (time, gain) points."""
    times, gains = zip(*points)
    return np.interp(t, times, gains)


def add(buf: np.ndarray, start: float, sound: np.ndarray, pan: float = 0.0) -> None:
    """Mix a mono sound into the stereo buffer at a time, panned -1..1."""
    i = int(start * RATE)
    if i >= buf.shape[1]:
        return
    sound = sound[: buf.shape[1] - i]
    buf[0, i: i + len(sound)] += sound * (1 - pan) / 2
    buf[1, i: i + len(sound)] += sound * (1 + pan) / 2


def pad_note(freq: float, seconds: float, bright: float) -> np.ndarray:
    """A soft, slightly detuned pad voice with a slow attack and release."""
    t = np.arange(int(seconds * RATE)) / RATE
    tone = sum(np.sin(2 * np.pi * freq * cents * t) for cents in (0.9977, 1.0, 1.0023)) / 3
    tone += bright * 0.25 * np.sin(2 * np.pi * 2 * freq * t)
    tone += bright * 0.08 * np.sin(2 * np.pi * 3 * freq * t)
    env = np.minimum(1, t / 0.6) * np.minimum(1, (seconds - t) / 0.9)
    return tone * env


def pluck(freq: float) -> np.ndarray:
    """A short plucked note."""
    t = np.arange(int(0.9 * RATE)) / RATE
    return (np.sin(2 * np.pi * freq * t) * np.exp(-t * 7)
            + 0.35 * np.sin(2 * np.pi * 2 * freq * t) * np.exp(-t * 12)) * np.minimum(1, t / 0.004)


def bass(freq: float) -> np.ndarray:
    """A round bass note."""
    t = np.arange(int(1.1 * RATE)) / RATE
    tone = np.sin(2 * np.pi * freq * t) + 0.2 * np.sin(2 * np.pi * 2 * freq * t)
    return tone * np.exp(-t * 2.6) * np.minimum(1, t / 0.01)


def kick() -> np.ndarray:
    """A soft kick: a fast downward sine sweep."""
    t = np.arange(int(0.35 * RATE)) / RATE
    phase = 2 * np.pi * np.cumsum(45 + 70 * np.exp(-t * 30)) / RATE
    return np.sin(phase) * np.exp(-t * 14)


def boom() -> np.ndarray:
    """A low impact for scene hits."""
    t = np.arange(int(2.5 * RATE)) / RATE
    phase = 2 * np.pi * np.cumsum(38 + 40 * np.exp(-t * 8)) / RATE
    return np.sin(phase) * np.exp(-t * 1.8)


def render(length: float, cuts: list[float]) -> np.ndarray:
    """The stereo bed, shaped by the scene cuts."""
    title, upload, search, ripple, agent, fix, outro = cuts
    n = int(length * RATE)
    t = np.arange(n) / RATE
    pads = np.zeros((2, n))
    pulse = np.zeros((2, n))
    arps = np.zeros((2, n))
    chord_len = 2 * BAR
    for k in range(int(length / chord_len) + 1):
        start = k * chord_len
        chord = CHORDS[0] if start >= outro - chord_len / 2 else CHORDS[k % len(CHORDS)]
        bright = 0.3 if start < title else 1.0
        for j, note in enumerate(chord):
            voice = pad_note(hz(note - 12), chord_len + 0.9, bright) * 0.22
            add(pads, start, voice, pan=(j - 1) * 0.5)
        add(pads, start, pad_note(hz(chord[0] - 24), chord_len + 0.9, 0.5) * 0.18)
        for beat in range(8):
            at = start + beat * BEAT
            add(pulse, at, kick() * 0.5)
            if beat % 4 in (0, 2):
                add(pulse, at, bass(hz(chord[0] - 24)) * 0.35)
            if beat % 4 == 1:
                add(pulse, at + BEAT / 2, bass(hz(chord[0] - 24)) * 0.2)
            pattern = (0, 1, 2, 1, 2, 0, 2, 1)
            for half in (0, 1):
                note = chord[pattern[(beat * 2 + half) % 8]] + (12 if half else 0)
                add(arps, at + half * BEAT / 2, pluck(hz(note)) * 0.16, pan=0.6 if half else -0.6)
    # Section shaping: quiet open, swell into the title, drop for the search stat, lift at fix.
    pad_gain = ramp(t, [(0, 0.0), (1.5, 0.55), (title - 0.2, 1.0), (title + 0.5, 0.85),
                        (outro, 0.85), (length - 3.5, 0.85), (length, 0.0)])
    pulse_gain = ramp(t, [(0, 0), (upload - 1, 0), (upload + 2, 0.85), (search - 0.3, 0.85),
                          (search + 0.4, 0.15), (ripple - 0.5, 0.15), (ripple + 1, 0.9),
                          (fix, 0.9), (fix + 1, 1.0), (outro + 0.3, 1.0), (outro + 2.5, 0),
                          (length, 0)])
    arp_gain = ramp(t, [(0, 0), (title - 0.1, 0), (title + 0.6, 0.7), (search - 0.3, 0.8),
                        (search + 0.4, 0.0), (ripple - 0.5, 0.0), (ripple + 1, 0.8),
                        (agent, 0.8), (agent + 1, 1.0), (outro + 1, 1.0), (length - 1, 0),
                        (length, 0)])
    bed = pads * pad_gain + pulse * pulse_gain + arps * arp_gain
    for at in (title, search, outro):
        add(bed, at, boom() * 0.9)
    return bed / np.max(np.abs(bed)) * 0.89


def write_wav(path: Path, bed: np.ndarray) -> None:
    """Write a 16-bit stereo WAV."""
    pcm = (bed.T * 32767).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(pcm.tobytes())


def mix(video: Path, music: Path, level: float) -> Path:
    """Duck the music under the video's narration and mux the result."""
    out = video.with_name(video.stem + "-music.mp4")
    graph = (f"[1:a]aecho=0.8:0.6:90|170:0.22|0.12,volume={level}[m];"
             "[0:a]aresample=48000,pan=stereo|c0=c0|c1=c0,asplit[v][key];"
             "[m][key]sidechaincompress=threshold=0.03:ratio=5:attack=40:release=450[duck];"
             "[v][duck]amix=inputs=2:normalize=0:duration=first,"
             "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a]")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-i", str(music),
                    "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "160k", str(out)], check=True)
    return out


def main() -> None:
    """Render the bed for a cut and mix it in."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("video", type=Path)
    ap.add_argument("--cuts", required=True, help="title,upload,search,ripple,agent,fix,outro")
    ap.add_argument("--level", type=float, default=0.3, help="music gain before ducking")
    args = ap.parse_args()
    cuts = [float(v) for v in args.cuts.split(",")]
    if len(cuts) != 7:
        raise SystemExit("--cuts needs 7 times")
    music = args.video.with_name(args.video.stem + "-bed.wav")
    write_wav(music, render(video_length(args.video), cuts))
    print(f"wrote {music}")
    print(f"wrote {mix(args.video, music, args.level)}")


if __name__ == "__main__":
    main()
