"""Caption generation and burn-in.

Three modes, in order of preference:

* ``whisper`` — transcribe with faster-whisper (optional dependency)
  and write an SRT file. Needs ``pip install -e ".[whisper]"``.
* ``srt`` — use a user-provided ``.srt`` file as-is.
* ``off`` — no captions.

Captions are burned into clips with ffmpeg's ``subtitles`` filter. The
``margin_v`` setting keeps the text clear of the scoreboard/action area
at the bottom of the frame.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from ..utils.media_utils import MediaError, check_ffmpeg, run_command

logger = logging.getLogger(__name__)

try:  # Optional heavy dependency — guarded import.
    from faster_whisper import WhisperModel  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    WhisperModel = None  # type: ignore[assignment]


def _format_srt_time(seconds: float) -> str:
    """Format seconds as an SRT timestamp ``HH:MM:SS,mmm``."""
    seconds = max(0.0, float(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    millis = int(round((secs - int(secs)) * 1000))
    return f"{int(hours):02d}:{int(minutes):02d}:{int(secs):02d},{millis:03d}"


def write_srt(segments: list[dict], path: str | Path) -> Path:
    """Write Whisper-style segments to an SRT file.

    Args:
        segments: List of ``{"start": float, "end": float, "text": str}``.
        path: Destination ``.srt`` file.

    Returns:
        Path to the written SRT file.
    """
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for i, segment in enumerate(segments, start=1):
        lines.append(str(i))
        lines.append(
            f"{_format_srt_time(segment['start'])} --> "
            f"{_format_srt_time(segment['end'])}"
        )
        lines.append(str(segment["text"]).strip())
        lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Wrote %d caption segments -> %s", len(segments), out)
    return out


def transcribe_with_whisper(
    audio_or_video: str | Path,
    *,
    model_name: str = "tiny",
    language: str | None = None,
) -> list[dict]:
    """Transcribe media with faster-whisper.

    Args:
        audio_or_video: Audio (WAV) or video file to transcribe.
        model_name: faster-whisper model (``tiny``/``base``/``small``/...).
        language: Optional language code (auto-detected when None).

    Returns:
        List of ``{"start", "end", "text"}`` segments.

    Raises:
        MediaError: If faster-whisper is not installed.
    """
    if WhisperModel is None:
        raise MediaError(
            "faster-whisper is not installed. Install it with "
            "'pip install -e \".[whisper]\"' or use captions.mode='srt' "
            "with a provided .srt file."
        )
    logger.info("Transcribing with faster-whisper model %r ...", model_name)
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _info = model.transcribe(str(audio_or_video), language=language)
    result = [
        {
            "start": float(seg.start),
            "end": float(seg.end),
            "text": seg.text.strip(),
        }
        for seg in segments
        if seg.text.strip()
    ]
    logger.info("Transcription produced %d segments", len(result))
    return result


def prepare_captions(
    *,
    mode: str = "off",
    audio_or_video: str | Path | None = None,
    srt_path: str | Path | None = None,
    whisper_model: str = "tiny",
    out_path: str | Path | None = None,
) -> Path | None:
    """Prepare an SRT file for the requested caption mode.

    Args:
        mode: ``"off"``, ``"whisper"`` or ``"srt"``.
        audio_or_video: Media to transcribe (whisper mode).
        srt_path: Existing SRT file (srt mode).
        whisper_model: Model name for whisper mode.
        out_path: Where to write the generated SRT (whisper mode).

    Returns:
        Path to the SRT file, or ``None`` when captions are off.

    Raises:
        MediaError: On missing inputs or a missing faster-whisper install.
    """
    if mode == "off":
        return None
    if mode == "srt":
        if srt_path is None:
            raise MediaError("captions.mode='srt' requires captions.srt")
        srt = Path(srt_path)
        if not srt.exists():
            raise MediaError(f"Caption file not found: {srt}")
        if srt.stat().st_size == 0:
            raise MediaError(f"Caption file is empty: {srt}")
        logger.info("Using provided captions: %s", srt)
        if out_path is not None:
            # Copy into the output dir so <output-dir>/captions.srt
            # always holds the captions actually used for this run.
            destination = Path(out_path)
            if destination.resolve() != srt.resolve():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(srt, destination)
                logger.info("Copied captions -> %s", destination)
                return destination
        return srt
    if mode == "whisper":
        if audio_or_video is None:
            raise MediaError("captions.mode='whisper' needs an audio/video input")
        if WhisperModel is not None:
            # Only check the file when the dependency exists — otherwise
            # transcribe_with_whisper raises the install error first.
            media = Path(audio_or_video)
            if not media.exists():
                raise MediaError(
                    f"Media file not found for transcription: {media}"
                )
        segments = transcribe_with_whisper(
            audio_or_video, model_name=whisper_model
        )
        if not segments:
            # A silent stretch (or unintelligible audio) legitimately
            # yields no speech — skip captions instead of writing an
            # empty SRT that would fail at burn-in.
            logger.warning(
                "Whisper produced no caption segments for %s — "
                "continuing without captions",
                audio_or_video,
            )
            return None
        destination = Path(out_path) if out_path else Path("captions.srt")
        return write_srt(segments, destination)
    raise MediaError(f"Unknown captions mode: {mode!r} (off | whisper | srt)")


def burn_captions(
    clip_path: str | Path,
    srt_path: str | Path,
    out_path: str | Path,
    *,
    margin_v: int = 40,
) -> Path:
    """Burn an SRT file into a clip with ffmpeg's subtitles filter.

    The subtitles are rendered near the bottom of the frame with a
    vertical margin (``margin_v``) so they stay clear of the scoreboard
    and the main action.

    Args:
        clip_path: Input clip.
        srt_path: SRT file to burn in.
        out_path: Destination clip.
        margin_v: Bottom margin in pixels.

    Returns:
        Path to the captioned clip.
    """
    ffmpeg, _ = check_ffmpeg()
    clip = Path(clip_path)
    srt = Path(srt_path)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    # Escape characters that are special inside an ffmpeg filter argument.
    escaped = (
        str(srt)
        .replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
    )
    style = f"MarginV={int(margin_v)},Fontsize=18,PrimaryColour=&HFFFFFF&,OutlineColour=&H80000000&,BorderStyle=1,Outline=1,Shadow=0"
    cmd = [
        ffmpeg,
        "-y",
        "-v", "error",
        "-i", str(clip),
        "-vf", f"subtitles='{escaped}':force_style='{style}'",
        "-c:a", "copy",
        str(out),
    ]
    run_command(cmd, timeout=600)
    if not out.exists() or out.stat().st_size == 0:
        raise MediaError(f"Caption burn-in produced no output: {out}")
    logger.info("Burned captions into %s", out.name)
    return out
