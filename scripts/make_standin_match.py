#!/usr/bin/env python3
"""Generate the synthetic broadcast-style stand-in match video used by
the validation runs (``validation/runs/*-broadcast-standin``).

The video is NOT a real match: 120 s of testsrc with a drawn
scoreboard bug and scripted crowd audio, so the pipeline's behaviour
is fully known in advance:

* Audio (16 kHz mono): quiet crowd bed, loud cheers at 20-26 s
  (SIX), 55-60 s (WICKET), 85-95 s (FOUR); a 0.3 s blip at 40 s
  (below ``audio.min_peak_s``); a quiet "ad-break" stretch at
  100-110 s that must NOT produce a peak.
* Video: scoreboard bug ``PAK 256/4 (32.1 ov)`` for 0-60 s, then
  ``PAK 262/4 (33.4 ov)`` for 60-120 s — a +6 jump the scoreboard
  detector should report as a boundary event around 60 s.

Usage::

    python scripts/make_standin_match.py --out /tmp/chp-bench/match.mp4

Requires ffmpeg + ffprobe on PATH and numpy in the current Python.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def _run(cmd: list[str]) -> None:
    """Run a command, failing loudly on error."""
    print(f"$ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True)


def make_audio(wav_path: Path) -> None:
    """Write the scripted 120 s crowd audio (16 kHz mono WAV)."""
    import numpy as np
    import wave

    sr = 16000
    n = 120 * sr
    t = np.arange(n) / sr
    signal = 0.04 * np.sin(2 * np.pi * 440 * t) + 0.02 * np.sin(2 * np.pi * 660 * t)

    def burst(a: float, b: float, amp: float, freq: float = 880) -> None:
        lo, hi = int(a * sr), int(b * sr)
        signal[lo:hi] = amp * np.sin(2 * np.pi * freq * t[lo:hi])

    burst(20, 26, 0.9)    # SIX cheer
    burst(40, 40.3, 0.5)  # short blip (below min_peak_s)
    burst(55, 60, 0.85)   # WICKET cheer
    burst(85, 95, 0.9)    # FOUR cheer
    signal[int(100 * sr):int(110 * sr)] *= 0.2  # quiet ad-break stretch

    pcm = (np.clip(signal, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def make_segment(seg: Path, wav_path: Path, score: str, audio_seek: int) -> None:
    """Render one 60 s segment with the scoreboard bug drawn on."""
    drawtext = (
        f"drawtext=fontfile={FONT}:text='{score}':fontsize=44:"
        "fontcolor=white:box=1:boxcolor=black@0.6:x=26:y=26"
    )
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "testsrc=duration=60:size=1280x720:rate=30",
    ]
    if audio_seek:
        cmd += ["-ss", str(audio_seek)]
    cmd += [
        "-i", str(wav_path),
        "-vf", drawtext,
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(seg),
    ]
    _run(cmd)


def main(argv: list[str] | None = None) -> int:
    """Build the stand-in video and print its duration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="Output mp4 path")
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent
    wav = work / "match.wav"
    seg_a, seg_b = work / "segA.mp4", work / "segB.mp4"

    make_audio(wav)
    make_segment(seg_a, wav, "PAK 256/4  (32.1 ov)", 0)
    make_segment(seg_b, wav, "PAK 262/4  (33.4 ov)", 60)

    concat = work / "concat.txt"
    concat.write_text(
        f"file '{seg_a}'\nfile '{seg_b}'\n", encoding="utf-8"
    )
    _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
          "-i", str(concat), "-c", "copy", str(out)])
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True,
    )
    print(f"Stand-in match video -> {out} ({result.stdout.strip()}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
