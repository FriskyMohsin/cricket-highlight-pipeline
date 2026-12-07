"""Final compilation renderer.

Concatenates the extracted clips with ffmpeg's concat demuxer, re-encodes
with libx264/AAC at consistent settings, applies loudness normalisation
(``loudnorm``) and fade in/out, and writes the final mp4(s).

Two presets:

* ``standard`` — 16:9, e.g. 1280x720 (YouTube compilation)
* ``vertical`` — 9:16, e.g. 720x1280 (Shorts / Reels / TikTok)
"""

from __future__ import annotations

import logging
from pathlib import Path

from ..utils.media_utils import MediaError, check_ffmpeg, ensure_dir, run_command

logger = logging.getLogger(__name__)

PRESETS = {
    "standard": {"width": 1280, "height": 720, "suffix": "16x9"},
    "vertical": {"width": 720, "height": 1280, "suffix": "9x16"},
}


def _bitrate_to_kbps(bitrate: str) -> int | None:
    """Parse an ffmpeg bitrate like ``"4000k"`` or ``"4M"`` to kbps.

    Returns None when the value cannot be parsed (callers then skip
    the derived ``-maxrate``/``-bufsize`` flags instead of crashing).
    """
    text = str(bitrate).strip().lower()
    try:
        if text.endswith("k"):
            return int(float(text[:-1]))
        if text.endswith("m"):
            return int(float(text[:-1]) * 1000)
        return int(float(text)) // 1000
    except ValueError:
        return None


def build_concat_list(clip_paths: list[Path], list_path: Path) -> Path:
    """Write a concat-demuxer list file for ffmpeg.

    Args:
        clip_paths: Clip files in playback order.
        list_path: Destination ``.txt`` list file.

    Returns:
        Path to the list file.
    """
    list_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for clip in clip_paths:
        # Always write ABSOLUTE paths: ffmpeg's concat demuxer resolves
        # relative entries against the list file's own directory, so a
        # relative clip path breaks as soon as --output-dir is relative
        # (the directory gets prepended twice and the file is not found).
        absolute = str(Path(clip).resolve())
        # Quote the path for the concat demuxer (single quotes escaped).
        escaped = absolute.replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return list_path


def build_compile_command(
    concat_list: Path,
    out_path: Path,
    *,
    width: int = 1280,
    height: int = 720,
    fps: int = 30,
    bitrate: str = "4000k",
    audio_bitrate: str = "192k",
    fade_s: float = 0.5,
    total_duration_s: float | None = None,
) -> list[str]:
    """Build the ffmpeg command that compiles the final video.

    Args:
        concat_list: Concat-demuxer list file.
        out_path: Destination ``.mp4``.
        width / height: Output resolution.
        fps: Output frame rate.
        bitrate: Video bitrate (e.g. ``"4000k"``).
        audio_bitrate: Audio bitrate (e.g. ``"192k"``).
        fade_s: Fade in/out length in seconds (0 disables).
        total_duration_s: Total reel length; needed for the fade-out.
            When unknown, only the fade-in is applied.

    Returns:
        The ffmpeg command as a list of arguments (no shell).
    """
    ffmpeg, _ = check_ffmpeg()
    # Scale to fill the target frame then centre-crop: a 16:9 clip
    # rendered to a 9:16 preset becomes a clean centre crop (no stretch),
    # and same-aspect clips pass through unchanged.
    filters: list[str] = [
        f"scale={width}:{height}:force_original_aspect_ratio=increase",
        f"crop={width}:{height}",
        f"fps={fps}",
        "format=yuv420p",
    ]
    if fade_s > 0:
        filters.append(f"fade=t=in:st=0:d={fade_s:.2f}")
        if total_duration_s is not None and total_duration_s > fade_s:
            filters.append(
                f"fade=t=out:st={total_duration_s - fade_s:.2f}:d={fade_s:.2f}"
            )
    vf = ",".join(filters)
    cmd: list[str] = [
        ffmpeg,
        "-y",
        "-v", "error",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat_list),
        "-vf", vf,
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "20",
        "-b:v", bitrate,
        "-pix_fmt", "yuv420p",
        "-r", str(fps),
        "-c:a", "aac",
        "-b:a", audio_bitrate,
        "-movflags", "+faststart",
        str(out_path),
    ]
    kbps = _bitrate_to_kbps(bitrate)
    if kbps is not None:
        # Insert -maxrate/-bufsize just after -b:v for readability.
        at = cmd.index("-b:v") + 2
        cmd[at:at] = ["-maxrate", bitrate, "-bufsize", f"{kbps * 2}k"]
    return cmd


def compile_reel(
    clip_paths: list[Path],
    out_path: str | Path,
    *,
    width: int = 1280,
    height: int = 720,
    fps: int = 30,
    bitrate: str = "4000k",
    audio_bitrate: str = "192k",
    fade_s: float = 0.5,
    total_duration_s: float | None = None,
) -> Path:
    """Concatenate clips and render one final compilation video.

    Args:
        clip_paths: Clip files in playback order.
        out_path: Destination ``.mp4``.
        width / height / fps / bitrate / audio_bitrate: Output settings.
        fade_s: Fade in/out length.
        total_duration_s: Total reel length (for the fade-out).

    Returns:
        Path to the rendered video.

    Raises:
        MediaError: If no clips are given or ffmpeg fails.
    """
    if not clip_paths:
        raise MediaError("Cannot compile a reel from zero clips.")
    missing = [p for p in clip_paths if not Path(p).exists()]
    if missing:
        raise MediaError(f"Missing clip files: {missing}")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    concat_list = build_concat_list(
        [Path(p) for p in clip_paths],
        out.parent / f"{out.stem}_concat.txt",
    )
    cmd = build_compile_command(
        concat_list,
        out,
        width=width,
        height=height,
        fps=fps,
        bitrate=bitrate,
        audio_bitrate=audio_bitrate,
        fade_s=fade_s,
        total_duration_s=total_duration_s,
    )
    run_command(cmd, timeout=1800)
    if not out.exists() or out.stat().st_size == 0:
        raise MediaError(f"Render produced no output: {out}")
    logger.info("Rendered final compilation -> %s", out)
    return out


def render_presets(
    clip_paths: list[Path],
    output_dir: str | Path,
    *,
    presets: list[str] | None = None,
    fps: int = 30,
    bitrate: str = "4000k",
    audio_bitrate: str = "192k",
    fade_s: float = 0.5,
    total_duration_s: float | None = None,
    stem: str = "highlights",
) -> dict[str, Path]:
    """Render one final video per requested preset.

    Args:
        clip_paths: Clip files in playback order.
        output_dir: Directory for the final ``.mp4`` files.
        presets: Preset names (``"standard"`` and/or ``"vertical"``).
        fps / bitrate / audio_bitrate / fade_s: Output settings.
        total_duration_s: Total reel length (for the fade-out).
        stem: Base file name (the preset suffix is appended).

    Returns:
        Mapping of preset name -> rendered video path.

    Raises:
        MediaError: On an unknown preset name.
    """
    requested = presets or ["standard"]
    out_dir = ensure_dir(output_dir)
    rendered: dict[str, Path] = {}
    for preset in requested:
        if preset not in PRESETS:
            raise MediaError(
                f"Unknown render preset {preset!r}; "
                f"allowed: {sorted(PRESETS)}"
            )
        dims = PRESETS[preset]
        out_path = out_dir / f"{stem}_{dims['suffix']}.mp4"
        rendered[preset] = compile_reel(
            clip_paths,
            out_path,
            width=dims["width"],
            height=dims["height"],
            fps=fps,
            bitrate=bitrate,
            audio_bitrate=audio_bitrate,
            fade_s=fade_s,
            total_duration_s=total_duration_s,
        )
    return rendered
