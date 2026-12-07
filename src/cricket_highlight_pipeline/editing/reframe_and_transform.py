"""Clip extraction, reframing and modular audio/video transforms.

Each clip is extracted from the source video with ffmpeg. All transforms
are modular and toggleable through the config:

* **reframe** — keep 16:9, or centre/focus-crop to 9:16 vertical
* **color_grade** — subtle contrast/saturation lift via the ``eq`` filter
* **zoompan** — a slow, subtle zoom on the clip (``zoompan`` filter)
* **loudnorm** — EBU R128 loudness normalisation (single-pass)
* **tempo** — playback speed change via ``atempo``
* **equalizer** — gentle high-frequency lift for commentary clarity
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from ..utils.media_utils import MediaError, check_ffmpeg, ensure_dir, format_time, run_command

logger = logging.getLogger(__name__)


@dataclass
class TransformOptions:
    """Toggleable per-clip transforms (mirrors the config section)."""

    color_grade: bool = False
    zoompan: bool = False
    loudnorm: bool = True
    tempo: bool = False
    tempo_factor: float = 1.0
    equalizer: bool = False


def build_video_filter(
    *,
    aspect: str = "16:9",
    width: int = 1280,
    height: int = 720,
    focus_x: float = 0.5,
    color_grade: bool = False,
    zoompan: bool = False,
    fps: int = 30,
) -> str:
    """Build the ffmpeg video filter chain for one clip.

    Args:
        aspect: ``"16:9"`` (scale to ``width``x``height``) or ``"9:16"``
            (crop a vertical window, then scale to ``height``x``width``).
        width: Target width for 16:9 output (or height for 9:16).
        height: Target height for 16:9 output (or width for 9:16).
        focus_x: Horizontal focus of the vertical crop, 0.0-1.0.
        color_grade: Apply a subtle ``eq`` lift.
        zoompan: Apply a slow subtle zoom.
        fps: Target frame rate.

    Returns:
        A comma-separated ffmpeg ``-vf`` filter string.
    """
    filters: list[str] = []
    if aspect == "9:16":
        # Crop a vertical slice of the frame, then scale to portrait.
        # crop=w=ih*9/16, x follows the focus point, clamped to the frame.
        out_w = int(height * 9 / 16)
        out_h = height
        filters.append(
            f"crop=ih*9/16:ih:x='(iw-ih*9/16)*{focus_x:.3f}':y=0"
        )
        filters.append(f"scale={out_w}:{out_h}")
    else:
        out_w, out_h = width, height
        filters.append(f"scale={out_w}:{out_h}")
    if zoompan:
        # zoompan needs a single input frame; apply a gentle 1.0 -> 1.08
        # zoom across the clip. Applied after scaling, at the target
        # output size (never a hardcoded resolution).
        filters.append(
            "zoompan=z='min(zoom+0.0008,1.08)':d=1:x='iw/2-(iw/zoom/2)':"
            f"y='ih/2-(ih/zoom/2)':s={out_w}x{out_h}:fps={fps}"
        )
    if color_grade:
        filters.append("eq=contrast=1.08:saturation=1.12:brightness=0.01")
    filters.append(f"fps={fps}")
    filters.append("format=yuv420p")
    return ",".join(filters)


def build_audio_filter(
    *,
    loudnorm: bool = True,
    tempo: bool = False,
    tempo_factor: float = 1.0,
    equalizer: bool = False,
) -> str | None:
    """Build the ffmpeg audio filter chain (or None for no filtering)."""
    filters: list[str] = []
    if tempo and tempo_factor != 1.0:
        filters.append(f"atempo={tempo_factor:.3f}")
    if equalizer:
        filters.append("equalizer=f=3000:width_type=o:width=2:g=2")
    if loudnorm:
        filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    return ",".join(filters) if filters else None


def extract_clip(
    video_path: str | Path,
    start: float,
    end: float,
    out_path: str | Path,
    *,
    aspect: str = "16:9",
    width: int = 1280,
    height: int = 720,
    focus_x: float = 0.5,
    fps: int = 30,
    transforms: TransformOptions | None = None,
) -> Path:
    """Extract and transform one clip from the source video.

    Args:
        video_path: Source video.
        start: Clip start time in seconds.
        end: Clip end time in seconds.
        out_path: Destination ``.mp4`` file.
        aspect / width / height / focus_x / fps: Reframing settings.
        transforms: Toggleable transform options.

    Returns:
        Path to the extracted clip.

    Raises:
        MediaError: If ffmpeg is missing, the times are invalid, or the
            extraction fails.
    """
    if end <= start:
        raise MediaError(f"Invalid clip range: start={start}, end={end}")
    ffmpeg, _ = check_ffmpeg()
    opts = transforms or TransformOptions()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    vf = build_video_filter(
        aspect=aspect,
        width=width,
        height=height,
        focus_x=focus_x,
        color_grade=opts.color_grade,
        zoompan=opts.zoompan,
        fps=fps,
    )
    af = build_audio_filter(
        loudnorm=opts.loudnorm,
        tempo=opts.tempo,
        tempo_factor=opts.tempo_factor,
        equalizer=opts.equalizer,
    )
    cmd = [
        ffmpeg,
        "-y",
        "-v", "error",
        "-ss", format_time(start),
        "-to", format_time(end),
        "-i", str(video_path),
        "-vf", vf,
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
    ]
    if af:
        cmd += ["-af", af]
    cmd += [
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        str(out),
    ]
    run_command(cmd, timeout=900)
    if not out.exists() or out.stat().st_size == 0:
        raise MediaError(f"Clip extraction produced no output: {out}")
    logger.info(
        "Extracted clip %.1fs-%.1fs (%s) -> %s",
        start,
        end,
        aspect,
        out.name,
    )
    return out


def extract_clips_from_timeline(
    timeline: dict,
    video_path: str | Path,
    clips_dir: str | Path,
    *,
    aspect: str = "16:9",
    width: int = 1280,
    height: int = 720,
    focus_x: float = 0.5,
    fps: int = 30,
    transforms: TransformOptions | None = None,
) -> list[Path]:
    """Extract every clip in a timeline into ``clips_dir``.

    Args:
        timeline: Timeline dict as produced by the ranker. Clips may be
            manually edited (changed ``start``/``end``) or removed by
            deleting their entries; the edited values are used as-is.
        video_path: Source video.
        clips_dir: Output directory for ``<clip_id>.mp4`` files.
        aspect / width / height / focus_x / fps: Reframing settings.
        transforms: Toggleable transform options.

    Returns:
        List of extracted clip paths, in timeline order.

    Raises:
        MediaError: If a clip entry is missing ``id``/``start``/``end``
            or has an invalid time range.
    """
    target = ensure_dir(clips_dir)
    extracted: list[Path] = []
    for clip in timeline.get("clips", []):
        clip_id = clip.get("id")
        if not clip_id:
            raise MediaError(
                f"Timeline clip is missing an 'id': {clip!r}"
            )
        try:
            start = float(clip["start"])
            end = float(clip["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise MediaError(
                f"Timeline clip {clip_id!r} needs numeric 'start'/'end': "
                f"{clip!r}"
            ) from exc
        if end <= start:
            raise MediaError(
                f"Timeline clip {clip_id!r} has an invalid range: "
                f"start={start}, end={end}"
            )
        out = target / f"{clip_id}.mp4"
        extracted.append(
            extract_clip(
                video_path,
                start,
                end,
                out,
                aspect=aspect,
                width=width,
                height=height,
                focus_x=focus_x,
                fps=fps,
                transforms=transforms,
            )
        )
    logger.info("Extracted %d clips -> %s", len(extracted), target)
    return extracted
