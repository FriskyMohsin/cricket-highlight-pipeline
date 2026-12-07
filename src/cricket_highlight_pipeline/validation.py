"""Real-footage validation helpers.

Used by ``scripts/audit_footage.py`` to run a controlled validation pass
on a real (or broadcast-style stand-in) match video and record objective
observations: detection sweep stats, output dimensions/durations, and
measured loudness (``loudnorm``).

The helpers here are deliberately small and pure where possible so they
can be unit-tested without ffmpeg fixtures; the functions that shell out
(``probe_output``, ``measure_loudness``) go through
:func:`cricket_highlight_pipeline.utils.media_utils.run_command` and are
mocked in tests.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from .utils.media_utils import MediaError, run_command

logger = logging.getLogger(__name__)


def parse_scoreboard_log(text: str) -> dict:
    """Parse the OCR sample/parse counts out of a ``pipeline.log``.

    The scoreboard detector logs ``"Scoreboard detection: N frames
    sampled, M score states parsed"`` once per detect run. Returns
    ``{"sampled": N, "parsed": M, "parse_rate": M/N}`` or ``{}``
    when the line is absent (scoreboard disabled, or an older log).

    Args:
        text: Log file contents.
    """
    match = re.search(
        r"Scoreboard detection: (\d+) frames sampled, "
        r"(\d+) score states parsed",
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


# ------------------------------------------------------------------ loudnorm


def parse_loudnorm_json(text: str) -> dict:
    """Extract the loudnorm JSON block from ffmpeg stderr.

    ``ffmpeg -af loudnorm=print_format=json`` prints a JSON object to
    stderr after the ``[Parsed_loudnorm_...]`` prefix. Returns the
    parsed object with numeric strings converted to floats, or an
    empty dict when no JSON block is present.

    Args:
        text: ffmpeg stderr (or any text containing the JSON block).

    Returns:
        Parsed loudnorm measurements (``input_i``, ``input_tp``,
        ``input_lra``, ``input_thresh``, ``target_offset``, ...).
    """
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        raw = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    parsed: dict = {}
    for key, value in raw.items():
        try:
            parsed[key] = float(value)
        except (TypeError, ValueError):
            parsed[key] = value
    return parsed


def measure_loudness(path: str | Path) -> dict:
    """Measure integrated loudness of a file with ffmpeg loudnorm.

    Runs a single-pass loudnorm analysis (no re-encode) and returns
    the measured values (``input_i`` in LUFS, ``input_tp`` in dBTP,
    ``input_lra`` in LU, ...). Returns an empty dict when the
    measurement cannot be parsed instead of failing the audit.

    Args:
        path: Audio or video file to measure.
    """
    path = Path(path)
    result = run_command(
        [
            "ffmpeg",
            "-v",
            "info",
            "-i",
            str(path),
            "-vn",
            "-af",
            "loudnorm=print_format=json",
            "-f",
            "null",
            "-",
        ],
        timeout=600,
        check=False,
    )
    stats = parse_loudnorm_json(result.stderr)
    if not stats:
        logger.warning("Could not parse loudnorm output for %s", path)
    return stats


# ------------------------------------------------------------------ probing


def probe_output(path: str | Path) -> dict:
    """Probe one rendered output with ffprobe.

    Args:
        path: Video file to probe.

    Returns:
        Dict with ``width``, ``height``, ``duration_s``,
        ``video_codec``, ``audio_codec`` and ``has_audio``.

    Raises:
        MediaError: If ffprobe fails or its output is unparseable.
    """
    path = Path(path)
    result = run_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,duration",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        timeout=120,
    )
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise MediaError(f"ffprobe output for {path} is not valid JSON") from exc
    video = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video"),
        {},
    )
    audio = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "audio"),
        None,
    )
    duration = data.get("format", {}).get("duration") or video.get("duration")
    return {
        "width": int(video.get("width", 0)),
        "height": int(video.get("height", 0)),
        "duration_s": round(float(duration), 3) if duration else 0.0,
        "video_codec": video.get("codec_name", ""),
        "audio_codec": audio.get("codec_name", "") if audio else "",
        "has_audio": audio is not None,
    }


def audit_outputs(paths: list[str | Path]) -> list[dict]:
    """Probe + measure loudness for each rendered output.

    Args:
        paths: Rendered mp4 files.

    Returns:
        One dict per file: probe fields plus ``loudness`` (possibly
        empty when unmeasurable) and the file ``path``.
    """
    rows: list[dict] = []
    for path in paths:
        path = Path(path)
        row: dict = {"path": str(path)}
        try:
            row.update(probe_output(path))
        except MediaError as exc:
            row["error"] = str(exc)
            rows.append(row)
            continue
        row["loudness"] = measure_loudness(path)
        rows.append(row)
    return rows


# ------------------------------------------------------------------ sweep


def build_sweep_table(rows: list[dict]) -> str:
    """Render detection-sweep rows as a Markdown table.

    Each row comes from one ``summary.json`` (see
    ``scripts/audit_footage.py``): ``threshold_k``, ``window_s``,
    ``raw_peaks``, ``merged_events``, ``kept_events``, ``events_total``,
    ``selected_clips``, ``total_duration_s`` and ``target_met``.
    """
    header = (
        "| threshold_k | window_s | raw | merged | kept | events | clips | "
        "total_s | target |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
    )
    lines = [header.rstrip("\n")]
    for row in rows:
        lines.append(
            f"| {row.get('threshold_k')} | {row.get('window_s')} | "
            f"{row.get('raw_peaks')} | {row.get('merged_events')} | "
            f"{row.get('kept_events')} | {row.get('events_total')} | "
            f"{row.get('selected_clips')} | "
            f"{row.get('total_duration_s')} | "
            f"{'OK' if row.get('target_met') else 'below'} |"
        )
    return "\n".join(lines)


# ------------------------------------------------------------------ report


def write_audit_report(path: str | Path, data: dict) -> Path:
    """Write a Markdown validation report from the audit data.

    Args:
        path: Destination ``report.md`` path.
        data: Dict with ``source``, ``video_duration_s``, ``config``,
            ``base_summary`` (summary.json dict), ``sweep`` (rows for
            :func:`build_sweep_table`), ``outputs`` (rows from
            :func:`audit_outputs`), ``scoreboard`` (dict, optional) and
            ``notes`` (list of observation strings).

    Returns:
        The written path.
    """
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    base = data.get("base_summary") or {}
    selection = base.get("selection", {})
    audio = base.get("audio") or {}
    lines = [
        f"# Real-footage validation — {data.get('source', 'unknown')}",
        "",
        f"Source video: `{data.get('source', '')}` "
        f"({data.get('video_duration_s', '?')}s)",
        f"Base config: `{data.get('config', '')}`",
        "",
        "## Base detection (real_sample preset)",
        "",
        f"- Raw peaks: {audio.get('raw_peaks')}, merged: "
        f"{audio.get('merged_events')}, kept: {audio.get('kept_events')} "
        f"({audio.get('filtered_short', 0)} short dropped)",
        f"- Threshold: {audio.get('threshold')} "
        f"({audio.get('threshold_mode')})",
        f"- Selection: {selection.get('events_total')} events -> "
        f"{selection.get('merged_clips')} merged clips -> "
        f"{selection.get('selected_clips')} selected, "
        f"{selection.get('total_duration_s')}s total "
        f"(target {selection.get('target_min_s')}-"
        f"{selection.get('target_max_s')}s, "
        f"{'OK' if selection.get('target_met') else 'below target'})",
    ]
    scoreboard = data.get("scoreboard") or {}
    if scoreboard:
        lines += [
            "",
            "## Scoreboard OCR",
            "",
            f"- Enabled: {scoreboard.get('enabled')}, available: "
            f"{scoreboard.get('available')}",
            f"- Events: {scoreboard.get('events')}",
            f"- Note: {scoreboard.get('note', '')}",
        ]
    sweep = data.get("sweep") or []
    if sweep:
        lines += ["", "## Threshold sweep", "", build_sweep_table(sweep)]
    outputs = data.get("outputs") or []
    if outputs:
        lines += ["", "## Rendered outputs", ""]
        for row in outputs:
            loud = row.get("loudness") or {}
            loud_str = (
                f"loudness {loud.get('input_i')} LUFS "
                f"(TP {loud.get('input_tp')} dBTP, LRA {loud.get('input_lra')})"
                if loud
                else "loudness not measured"
            )
            lines.append(
                f"- `{Path(row['path']).name}`: "
                f"{row.get('width')}x{row.get('height')}, "
                f"{row.get('duration_s')}s, "
                f"{row.get('video_codec')}/{row.get('audio_codec')}, "
                f"{loud_str}"
            )
    notes = data.get("notes") or []
    if notes:
        lines += ["", "## Observations", ""]
        lines += [f"- {note}" for note in notes]
    lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Wrote audit report -> %s", out)
    return out
