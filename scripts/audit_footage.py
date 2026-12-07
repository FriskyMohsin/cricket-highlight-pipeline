#!/usr/bin/env python3
"""Controlled real-footage validation run for cricket-highlight-pipeline.

Runs the full workflow on one match video and writes an audit report::

    python scripts/audit_footage.py \\
        --video media/match.mp4 \\
        --out-dir validation/runs/2026-12-07-match \\
        --config examples/config.real_sample.yaml \\
        --sweep --scoreboard

Steps: ingest -> detect (base config) -> validate -> threshold sweep
(optional) -> edit + render for 16:9 and 9:16 -> ffprobe/loudnorm
audit of both outputs -> frame grabs for a visual check ->
``report.json`` + ``report.md`` in the output directory.

The base detect also writes ``summary.json`` / ``events.json`` /
``timeline.json`` for hand-inspection and manual timeline tuning; run
``cricket-highlights validate`` again after any hand edit, before
``edit``/``render``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from cricket_highlight_pipeline.validation import (  # noqa: E402
    audit_outputs,
    write_audit_report,
)

SWEEP_THRESHOLD_K = (1.0, 1.2, 1.5, 1.8)
SWEEP_WINDOW_S = 0.5


def _cli() -> Path:
    """Locate the installed ``cricket-highlights`` console script."""
    candidate = Path(sys.executable).parent / "cricket-highlights"
    return candidate if candidate.exists() else Path("cricket-highlights")


def _run(cmd: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run a command, streaming its output, and return the result."""
    print(f"$ {' '.join(str(c) for c in cmd)}", flush=True)
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, check=False)


def _must(cmd: list[str], *, cwd: Path | None = None) -> None:
    """Run a command and exit non-zero on failure."""
    result = _run(cmd, cwd=cwd)
    if result.returncode != 0:
        sys.exit(result.returncode)


def _detect_summary(out_dir: Path) -> dict:
    """Read a detect run's summary.json ({} when missing)."""
    path = out_dir / "summary.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _scoreboard_parse_rate(out_dir: Path) -> dict:
    """Parse the OCR sample/parse counts out of pipeline.log."""
    log = out_dir / "pipeline.log"
    if not log.exists():
        return {}
    text = log.read_text(encoding="utf-8", errors="ignore")
    match = re.search(
        r"Scoreboard detection: (\d+) frames sampled, (\d+) score states parsed",
        text,
    )
    if not match:
        return {}
    sampled, parsed = int(match.group(1)), int(match.group(2))
    return {
        "sampled": sampled,
        "parsed": parsed,
        "parse_rate": round(parsed / sampled, 3) if sampled else 0.0,
    }


def _grab_frames(video: Path, duration_s: float, dest: Path) -> list[Path]:
    """Extract frames at 25% and 75% of an output for a visual check."""
    dest.mkdir(parents=True, exist_ok=True)
    frames: list[Path] = []
    for frac in (0.25, 0.75):
        out = dest / f"frame_{int(frac * 100)}pct.jpg"
        result = _run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-ss",
                f"{duration_s * frac:.1f}",
                "-i",
                str(video),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(out),
            ]
        )
        if result.returncode == 0 and out.exists():
            frames.append(out)
    return frames


def main(argv: list[str] | None = None) -> int:
    """Run the validation pass and write the audit report."""
    parser = argparse.ArgumentParser(
        description="Controlled real-footage validation run."
    )
    parser.add_argument("--video", required=True, help="Match video file")
    parser.add_argument("--out-dir", required=True, help="Output directory")
    parser.add_argument(
        "--config",
        default=str(REPO_ROOT / "examples" / "config.real_sample.yaml"),
        help="Base config (default: examples/config.real_sample.yaml)",
    )
    parser.add_argument(
        "--sweep",
        action="store_true",
        help="Also run a threshold_k sweep (1.0/1.2/1.5/1.8)",
    )
    parser.add_argument(
        "--scoreboard",
        action="store_true",
        help="Enable scoreboard OCR on the base detect run",
    )
    args = parser.parse_args(argv)

    video = Path(args.video)
    if not video.exists():
        print(f"Video not found: {video}", file=sys.stderr)
        return 1
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cli = _cli()

    base = out_dir / "base"
    base.mkdir(parents=True, exist_ok=True)

    # 1. ingest -> detect -> validate (base config)
    _must([cli, "ingest", "--input", str(video), "--output-dir", str(base)])
    detect_cmd = [
        cli,
        "detect",
        "--input",
        str(video),
        "--config",
        args.config,
        "--output-dir",
        str(base),
    ]
    if args.scoreboard:
        detect_cmd += ["--set", "scoreboard.enabled=true"]
    _must(detect_cmd)
    _must([cli, "validate", "--input", str(video), "--output-dir", str(base)])

    base_summary = _detect_summary(base)
    video_duration = (base_summary.get("video_duration_s")
                      or 0.0)

    # 2. threshold sweep (audio only — scoreboard stays off for speed)
    sweep_rows: list[dict] = []
    if args.sweep:
        for k in SWEEP_THRESHOLD_K:
            sweep_dir = out_dir / "sweep" / f"k{k}"
            sweep_dir.mkdir(parents=True, exist_ok=True)
            result = _run(
                [
                    cli,
                    "detect",
                    "--input",
                    str(video),
                    "--config",
                    args.config,
                    "--output-dir",
                    str(sweep_dir),
                    "--set",
                    f"audio.threshold_k={k}",
                    "--set",
                    f"audio.window_s={SWEEP_WINDOW_S}",
                    "--set",
                    "scoreboard.enabled=false",
                ]
            )
            if result.returncode != 0:
                print(f"sweep k={k} failed, skipping", file=sys.stderr)
                continue
            summary = _detect_summary(sweep_dir)
            audio = summary.get("audio") or {}
            selection = summary.get("selection") or {}
            sweep_rows.append(
                {
                    "threshold_k": k,
                    "window_s": SWEEP_WINDOW_S,
                    "raw_peaks": audio.get("raw_peaks"),
                    "merged_events": audio.get("merged_events"),
                    "kept_events": audio.get("kept_events"),
                    "events_total": selection.get("events_total"),
                    "selected_clips": selection.get("selected_clips"),
                    "total_duration_s": selection.get("total_duration_s"),
                    "target_met": selection.get("target_met"),
                }
            )

    # 3. edit + render for both aspects (same timeline, two passes)
    rendered: list[Path] = []
    for aspect, preset, tag in (
        ("16:9", "standard", "16x9"),
        ("9:16", "vertical", "9x16"),
    ):
        edit_dir = out_dir / f"edit-{tag}"
        edit_dir.mkdir(parents=True, exist_ok=True)
        _must(
            [
                cli,
                "edit",
                "--input",
                str(video),
                "--output-dir",
                str(edit_dir),
                "--timeline",
                str(base / "timeline.json"),
                "--set",
                f"reframe.aspect={aspect}",
            ]
        )
        _must(
            [
                cli,
                "render",
                "--output-dir",
                str(edit_dir),
                "--set",
                f"render.presets=[\"{preset}\"]",
            ]
        )
        rendered.extend(sorted(edit_dir.glob("highlights_*.mp4")))

    # 4. audit outputs + frame grabs
    output_rows = audit_outputs(rendered)
    for row in output_rows:
        if row.get("duration_s"):
            _grab_frames(
                Path(row["path"]),
                float(row["duration_s"]),
                out_dir / "frames" / Path(row["path"]).stem,
            )

    scoreboard_info: dict = {}
    if args.scoreboard:
        sb = (base_summary.get("scoreboard") or {})
        scoreboard_info = {
            "enabled": sb.get("enabled"),
            "available": sb.get("available"),
            "events": sb.get("events"),
            "note": sb.get("reason", ""),
            **_scoreboard_parse_rate(base),
        }

    report_data = {
        "source": video.name,
        "video_duration_s": video_duration,
        "config": args.config,
        "base_summary": base_summary,
        "scoreboard": scoreboard_info,
        "sweep": sweep_rows,
        "outputs": output_rows,
        "notes": [
            "Stand-in note: see report header — only claim 'real footage' "
            "when the source video is an actual match recording.",
            "Frame grabs in frames/<output>/ at 25% and 75% for a visual "
            "9:16 framing check (scoreboard bug / action in frame).",
        ],
    }
    (out_dir / "report.json").write_text(
        json.dumps(report_data, indent=2), encoding="utf-8"
    )
    write_audit_report(out_dir / "report.md", report_data)
    print(f"\nAudit report -> {out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
