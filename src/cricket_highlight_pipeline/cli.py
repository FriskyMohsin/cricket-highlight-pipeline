"""Command-line interface for the Cricket Highlight Pipeline.

Subcommands (each works standalone, reading/writing intermediate
artifacts in the output directory):

* ``ingest`` — validate + probe a video, extract analysis audio
* ``detect`` — detect audio peaks (+ scoreboard OCR) -> ``events.json``
* ``edit`` — extract/reframe/transform clips from ``timeline.json``
* ``render`` — compile clips into final mp4(s)
* ``run`` — the full end-to-end pipeline

Artifacts in the output directory::

    output/
      metadata.json     # ingest
      audio.wav         # ingest
      events.json       # detect
      timeline.json     # rank (written by detect/run, read by edit/render)
      summary.json      # detect/run diagnostic summary (tuning)
      clips/            # edit
      highlights_16x9.mp4 / highlights_9x16.mp4   # render
      pipeline.log      # per-run log file
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .config import AppConfig, ConfigError, load_config, parse_set_overrides
from .detectors.audio_peaks import AudioDetectionStats, detect_peaks_with_stats
from .detectors.scoreboard_cv import (
    dependencies_available,
    detect_scoreboard_events,
)
from .diagnostics import build_run_summary, write_summary
from .editing.captions import burn_captions, prepare_captions
from .editing.reframe_and_transform import (
    TransformOptions,
    extract_clips_from_timeline,
)
from .ingestion import extract_audio, ingest, probe_video
from .rendering.compiler import render_presets
from .selection.highlight_ranker import (
    CandidateEvent,
    build_timeline,
    load_timeline,
    validate_timeline,
    write_timeline,
)
from .utils.logging_utils import setup_logging
from .utils.media_utils import MediaError, check_ffmpeg, ensure_dir, format_duration

logger = logging.getLogger(__name__)


@dataclass
class DetectionResult:
    """Everything one detection pass produces, for the run summary."""

    events: list[CandidateEvent]
    audio_stats: AudioDetectionStats | None = None
    scoreboard_events: int = 0
    scoreboard_available: bool = False
    scoreboard_reason: str = "disabled"


# ------------------------------------------------------------------ helpers


def _load_cfg(args: argparse.Namespace) -> AppConfig:
    """Load config from --config, env vars and --set overrides."""
    overrides = parse_set_overrides(getattr(args, "set", None))
    if getattr(args, "output_dir", None):
        overrides["output_dir"] = args.output_dir
    if getattr(args, "verbose", False):
        overrides.setdefault("logging", {})["verbose"] = True
    return load_config(
        config_path=getattr(args, "config", None),
        cli_overrides=overrides or None,
    )


def _resolve_input(args: argparse.Namespace, cfg: AppConfig) -> Path:
    """Resolve the input video from --input or the config."""
    raw = getattr(args, "input", None) or cfg.input_video
    if not raw:
        raise MediaError(
            "No input video given. Pass --input <video.mp4> or set "
            "input_video in the config / CHP_INPUT_VIDEO."
        )
    return Path(raw)


def _read_events(path: Path) -> list[CandidateEvent]:
    """Load events.json into CandidateEvent objects."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return [CandidateEvent.from_dict(item) for item in data.get("events", [])]


def _write_events(events: list[dict], source: str, path: Path) -> Path:
    """Write detected events to events.json."""
    payload = {"version": 1, "source": source, "events": events}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info("Wrote %d events -> %s", len(events), path)
    return path


def _detect_events(
    video: Path, cfg: AppConfig, out_dir: Path
) -> DetectionResult:
    """Run audio (+ optional scoreboard) detection and return events."""
    wav_path = out_dir / "audio.wav"
    if not wav_path.exists():
        extract_audio(video, wav_path)
    audio_events, audio_stats = detect_peaks_with_stats(
        wav_path,
        window_s=cfg.audio.window_s,
        threshold_k=cfg.audio.threshold_k,
        percentile=cfg.audio.percentile,
        merge_gap_s=cfg.audio.merge_gap_s,
        min_peak_s=cfg.audio.min_peak_s,
    )
    events: list[CandidateEvent] = [
        CandidateEvent.from_dict(e.to_dict()) for e in audio_events
    ]

    sb_events = 0
    sb_available, sb_reason = False, "disabled"
    if cfg.scoreboard.enabled:
        sb_available, sb_reason = dependencies_available()
        detected = detect_scoreboard_events(
            video,
            roi=tuple(cfg.scoreboard.roi),
            sample_every_s=cfg.scoreboard.sample_every_s,
            ocr_lang=cfg.scoreboard.ocr_lang,
            tesseract_cmd=cfg.scoreboard.tesseract_cmd,
        )
        sb_events = len(detected)
        events.extend(CandidateEvent.from_dict(e.to_dict()) for e in detected)
    else:
        logger.info("Scoreboard detection disabled (scoreboard.enabled=false)")
    events.sort(key=lambda e: e.start)
    return DetectionResult(
        events=events,
        audio_stats=audio_stats,
        scoreboard_events=sb_events,
        scoreboard_available=sb_available,
        scoreboard_reason=sb_reason,
    )


def _write_run_summary(
    timeline: dict,
    *,
    source: str,
    cfg: AppConfig,
    out_dir: Path,
    video_duration_s: float | None,
    detection: DetectionResult,
) -> None:
    """Build, save and print the per-run diagnostic summary."""
    summary = build_run_summary(
        timeline,
        source=source,
        video_duration_s=video_duration_s,
        audio_stats=detection.audio_stats,
        scoreboard_enabled=cfg.scoreboard.enabled,
        scoreboard_available=detection.scoreboard_available,
        scoreboard_reason=detection.scoreboard_reason,
        scoreboard_events=detection.scoreboard_events,
        target_min_s=cfg.selection.target_min_s,
        target_max_s=cfg.selection.target_max_s,
    )
    write_summary(summary, out_dir / "summary.json")
    print()
    print(summary.format_text())


def _edit_from_timeline(
    timeline: dict, video: Path, cfg: AppConfig, out_dir: Path
) -> list[Path]:
    """Extract clips for a timeline (and burn captions if enabled)."""
    # Reframing follows the documented config key (reframe.aspect), not
    # the render presets: a vertical preset rendered from 16:9 clips is
    # centre-cropped by the compiler, while reframe.aspect=9:16 extracts
    # true vertical clips. Both are valid; the config decides.
    aspect = cfg.reframe.aspect
    transforms = TransformOptions(
        color_grade=cfg.transforms.color_grade,
        zoompan=cfg.transforms.zoompan,
        loudnorm=cfg.transforms.loudnorm,
        tempo=cfg.transforms.tempo,
        tempo_factor=cfg.transforms.tempo_factor,
    )
    clips_dir = out_dir / "clips"
    clips = extract_clips_from_timeline(
        timeline,
        video,
        clips_dir,
        aspect=aspect,
        width=cfg.render.width if aspect == "16:9" else cfg.render.height,
        height=cfg.render.height if aspect == "16:9" else cfg.render.width,
        focus_x=cfg.reframe.focus_x,
        fps=cfg.render.fps,
        transforms=transforms,
    )

    audio_for_captions = out_dir / "audio.wav"
    if not audio_for_captions.exists():
        audio_for_captions = video  # fall back to the video itself
    srt = prepare_captions(
        mode=cfg.captions.mode,
        audio_or_video=audio_for_captions,
        srt_path=cfg.captions.srt,
        whisper_model=cfg.captions.whisper_model,
        out_path=out_dir / "captions.srt",
    )
    if srt is not None:
        captioned: list[Path] = []
        for clip in clips:
            cap_path = clip.with_name(f"{clip.stem}_cap.mp4")
            burned = burn_captions(
                clip, srt, cap_path, margin_v=cfg.captions.margin_v
            )
            # Replace the uncaptioned clip in place: a later `render`
            # globs clips/*.mp4, so leaving both files would double
            # every captioned clip in the reel.
            os.replace(burned, clip)
            captioned.append(clip)
        return captioned
    return clips


# -------------------------------------------------------------- subcommands


def cmd_ingest(args: argparse.Namespace, cfg: AppConfig) -> int:
    """ingest: validate, probe and extract audio for one video."""
    check_ffmpeg()
    video = _resolve_input(args, cfg)
    out_dir = ensure_dir(cfg.output_dir)
    metadata, metadata_path, wav_path = ingest(video, out_dir)
    print(
        f"Ingested {video.name}: {metadata.width}x{metadata.height} "
        f"@ {metadata.fps:.2f} fps, {format_duration(metadata.duration_s)}"
    )
    print(f"  metadata: {metadata_path}")
    print(f"  audio:    {wav_path}")
    return 0


def cmd_detect(args: argparse.Namespace, cfg: AppConfig) -> int:
    """detect: find events and write events.json (+ timeline.json)."""
    check_ffmpeg()
    out_dir = ensure_dir(cfg.output_dir)
    audio_arg = getattr(args, "audio", None)
    if audio_arg:
        wav_path = Path(audio_arg)
        if not wav_path.exists():
            raise MediaError(f"Audio file not found: {wav_path}")
        audio_events, audio_stats = detect_peaks_with_stats(
            wav_path,
            window_s=cfg.audio.window_s,
            threshold_k=cfg.audio.threshold_k,
            percentile=cfg.audio.percentile,
            merge_gap_s=cfg.audio.merge_gap_s,
            min_peak_s=cfg.audio.min_peak_s,
        )
        events = [CandidateEvent.from_dict(e.to_dict()) for e in audio_events]
        detection = DetectionResult(
            events=events,
            audio_stats=audio_stats,
            scoreboard_reason="audio-only input",
        )
        source = wav_path.name
        video = None
    else:
        video = _resolve_input(args, cfg)
        detection = _detect_events(video, cfg, out_dir)
        events = detection.events
        source = video.name

    _write_events([e.to_dict() for e in events], source, out_dir / "events.json")

    video_duration = None
    if video is not None:
        video_duration = probe_video(video).duration_s
    timeline = build_timeline(
        events,
        source=source,
        target_min_s=cfg.selection.target_min_s,
        target_max_s=cfg.selection.target_max_s,
        max_clips=cfg.selection.max_clips,
        pre_pad_s=cfg.selection.pre_pad_s,
        post_pad_s=cfg.selection.post_pad_s,
        merge_gap_s=cfg.selection.merge_gap_s,
        weight_audio=cfg.selection.weight_audio,
        weight_event=cfg.selection.weight_event,
        video_duration_s=video_duration,
    )
    write_timeline(timeline, out_dir / "timeline.json")
    _write_run_summary(
        timeline,
        source=source,
        cfg=cfg,
        out_dir=out_dir,
        video_duration_s=video_duration,
        detection=detection,
    )
    print(
        f"Detected {len(events)} events -> "
        f"{len(timeline['clips'])} clips, "
        f"{format_duration(timeline['total_duration_s'])} total"
    )
    return 0


def cmd_edit(args: argparse.Namespace, cfg: AppConfig) -> int:
    """edit: extract/reframe/transform clips from a timeline."""
    check_ffmpeg()
    out_dir = ensure_dir(cfg.output_dir)
    video = _resolve_input(args, cfg)
    timeline_path = Path(getattr(args, "timeline", None) or out_dir / "timeline.json")
    if not timeline_path.exists():
        raise MediaError(
            f"Timeline not found: {timeline_path}. Run 'detect' first "
            "or pass --timeline <timeline.json>."
        )
    try:
        timeline = load_timeline(timeline_path)
    except ValueError as exc:
        raise MediaError(f"Invalid timeline file {timeline_path}: {exc}") from exc
    # Hand-edited timelines fail loudly HERE (with every problem
    # listed at once) instead of surfacing as confusing ffmpeg
    # errors halfway through extraction.
    video_duration = probe_video(video).duration_s
    issues = validate_timeline(timeline, video_duration_s=video_duration)
    if issues:
        raise MediaError(
            "Invalid timeline.json — fix it before running 'edit':\n - "
            + "\n - ".join(issues)
        )
    clips = _edit_from_timeline(timeline, video, cfg, out_dir)
    print(f"Extracted {len(clips)} clips -> {out_dir / 'clips'}")
    return 0


def cmd_validate(args: argparse.Namespace, cfg: AppConfig) -> int:
    """validate: check a timeline.json for hand-edit mistakes."""
    out_dir = ensure_dir(cfg.output_dir)
    timeline_path = Path(
        getattr(args, "timeline", None) or out_dir / "timeline.json"
    )
    if not timeline_path.exists():
        raise MediaError(
            f"Timeline not found: {timeline_path}. Run 'detect' first "
            "or pass --timeline <timeline.json>."
        )
    try:
        timeline = load_timeline(timeline_path)
    except ValueError as exc:
        raise MediaError(f"Invalid timeline file {timeline_path}: {exc}") from exc
    video_duration = None
    input_arg = getattr(args, "input", None)
    if input_arg:
        video = Path(input_arg)
        if not video.exists():
            raise MediaError(f"Input video not found: {video}")
        video_duration = probe_video(video).duration_s
    issues = validate_timeline(timeline, video_duration_s=video_duration)
    if issues:
        raise MediaError(
            f"Timeline {timeline_path} has {len(issues)} problem(s):\n - "
            + "\n - ".join(issues)
        )
    total = float(timeline.get("total_duration_s", 0.0))
    print(
        f"Timeline valid: {len(timeline['clips'])} clips, "
        f"{format_duration(total)} total"
    )
    return 0


def cmd_render(args: argparse.Namespace, cfg: AppConfig) -> int:
    """render: compile clips into final mp4(s)."""
    check_ffmpeg()
    out_dir = ensure_dir(cfg.output_dir)
    clips_dir = Path(getattr(args, "clips_dir", None) or out_dir / "clips")
    clips = sorted(clips_dir.glob("*.mp4"))
    if not clips:
        raise MediaError(
            f"No clips found in {clips_dir}. Run 'edit' first or pass "
            "--clips-dir <dir>."
        )
    timeline_path = Path(getattr(args, "timeline", None) or out_dir / "timeline.json")
    total = None
    if timeline_path.exists():
        total = float(load_timeline(timeline_path)["total_duration_s"])
    rendered = render_presets(
        clips,
        out_dir,
        presets=cfg.render.presets,
        fps=cfg.render.fps,
        bitrate=cfg.render.bitrate,
        audio_bitrate=cfg.render.audio_bitrate,
        fade_s=cfg.render.fade_s,
        total_duration_s=total,
    )
    for preset, path in rendered.items():
        print(f"Rendered [{preset}] -> {path}")
    return 0


def cmd_run(args: argparse.Namespace, cfg: AppConfig) -> int:
    """run: the full end-to-end pipeline."""
    check_ffmpeg()
    video = _resolve_input(args, cfg)
    out_dir = ensure_dir(cfg.output_dir)
    logger.info("=== Cricket Highlight Pipeline v%s ===", __version__)
    logger.info("Input: %s", video)

    # 1. Ingest
    metadata, _, _ = ingest(video, out_dir)

    # 2. Detect
    detection = _detect_events(video, cfg, out_dir)
    events = detection.events
    _write_events([e.to_dict() for e in events], video.name, out_dir / "events.json")

    # 3. Rank + timeline
    timeline = build_timeline(
        events,
        source=video.name,
        target_min_s=cfg.selection.target_min_s,
        target_max_s=cfg.selection.target_max_s,
        max_clips=cfg.selection.max_clips,
        pre_pad_s=cfg.selection.pre_pad_s,
        post_pad_s=cfg.selection.post_pad_s,
        merge_gap_s=cfg.selection.merge_gap_s,
        weight_audio=cfg.selection.weight_audio,
        weight_event=cfg.selection.weight_event,
        video_duration_s=metadata.duration_s,
    )
    write_timeline(timeline, out_dir / "timeline.json")
    _write_run_summary(
        timeline,
        source=video.name,
        cfg=cfg,
        out_dir=out_dir,
        video_duration_s=metadata.duration_s,
        detection=detection,
    )
    if not timeline["clips"]:
        logger.warning(
            "No clips selected — no events found. Try lowering "
            "audio.threshold_k or enabling scoreboard detection."
        )
        print("No highlights found. See pipeline.log for details.")
        return 0

    # 4. Edit (extract + transforms + captions)
    clips = _edit_from_timeline(timeline, video, cfg, out_dir)

    # 5. Render
    rendered = render_presets(
        clips,
        out_dir,
        presets=cfg.render.presets,
        fps=cfg.render.fps,
        bitrate=cfg.render.bitrate,
        audio_bitrate=cfg.render.audio_bitrate,
        fade_s=cfg.render.fade_s,
        total_duration_s=float(timeline["total_duration_s"]),
    )
    print()
    print("Highlight reel ready:")
    for preset, path in rendered.items():
        print(f"  [{preset}] {path} "
              f"({format_duration(timeline['total_duration_s'])}, "
              f"{len(timeline['clips'])} clips)")
    print(f"  timeline: {out_dir / 'timeline.json'}")
    return 0


# ------------------------------------------------------------------ parser


def build_parser() -> argparse.ArgumentParser:
    """Build the argparse parser for the CLI."""
    parser = argparse.ArgumentParser(
        prog="cricket-highlights",
        description=(
            "Automated Cricket Highlight Compilation & Clipping Pipeline — "
            "ingest match footage, detect key moments, and render a 2-3 "
            "minute highlight reel."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    _add_global_args(parser)

    # Global flags are also accepted *after* the subcommand
    # (e.g. `cricket-highlights run --input x.mp4 --output-dir out/`),
    # so they are attached to every subparser via a shared parent.
    common = argparse.ArgumentParser(add_help=False)
    _add_global_args(common)

    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser(
        "ingest", parents=[common],
        help="Validate + probe a video, extract audio")
    p_ingest.add_argument("--input", required=True, help="Input video file")
    p_ingest.set_defaults(func=cmd_ingest)

    p_detect = sub.add_parser(
        "detect", parents=[common],
        help="Detect events -> events.json + timeline.json")
    p_detect.add_argument("--input", default=None, help="Input video file")
    p_detect.add_argument(
        "--audio", default=None,
        help="Use an existing WAV file instead of a video (audio-only)",
    )
    p_detect.set_defaults(func=cmd_detect)

    p_edit = sub.add_parser(
        "edit", parents=[common],
        help="Extract/reframe clips from timeline.json")
    p_edit.add_argument("--input", default=None, help="Input video file")
    p_edit.add_argument(
        "--timeline", default=None,
        help="Timeline JSON (default: <output-dir>/timeline.json)",
    )
    p_edit.set_defaults(func=cmd_edit)

    p_validate = sub.add_parser(
        "validate", parents=[common],
        help="Check a timeline.json for hand-edit mistakes")
    p_validate.add_argument(
        "--input", default=None,
        help="Input video file (probed for out-of-bounds checks)")
    p_validate.add_argument(
        "--timeline", default=None,
        help="Timeline JSON (default: <output-dir>/timeline.json)",
    )
    p_validate.set_defaults(func=cmd_validate)

    p_render = sub.add_parser(
        "render", parents=[common],
        help="Compile clips into final mp4(s)")
    p_render.add_argument(
        "--clips-dir", default=None,
        help="Directory of clip mp4s (default: <output-dir>/clips)",
    )
    p_render.add_argument(
        "--timeline", default=None,
        help="Timeline JSON for total duration (fade-out)",
    )
    p_render.set_defaults(func=cmd_render)

    p_run = sub.add_parser(
        "run", parents=[common], help="Full end-to-end pipeline")
    p_run.add_argument("--input", required=True, help="Input video file")
    p_run.set_defaults(func=cmd_run)

    return parser


def _add_global_args(parser: argparse.ArgumentParser) -> None:
    """Add the global flags (--config, --output-dir, --verbose, --set)."""
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to a YAML/JSON config file (default: configs/default.yaml)",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=None,
        help="Output directory for run artifacts (overrides config)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable DEBUG logging",
    )
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="section.key=value",
        help="Override a config value, e.g. --set selection.target_max_s=150 "
        "(repeatable)",
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point (also the console-script target).

    Returns:
        Process exit code (0 on success, 1 on config/media errors,
        2 on argument errors — argparse handles those itself).
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        cfg = _load_cfg(args)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    # Logging is configured after the config is known so the log file
    # lands in the output directory.
    out_dir = Path(cfg.output_dir)
    setup_logging(
        level=cfg.logging.level,
        verbose=cfg.logging.verbose,
        log_file=out_dir / "pipeline.log",
    )

    try:
        return int(args.func(args, cfg))
    except (MediaError, ConfigError) as exc:
        logger.error("%s", exc)
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
