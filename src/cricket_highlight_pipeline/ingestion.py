"""Video ingestion: validation, ffprobe metadata inspection, frame
sampling and mono WAV audio extraction (ffmpeg).
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

from .utils.media_utils import MediaError, check_ffmpeg, ensure_dir, run_command

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts"}


@dataclass
class VideoMetadata:
    """Structured metadata probed from a video file."""

    path: str
    duration_s: float
    width: int
    height: int
    fps: float
    codec: str
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    file_size_bytes: int = 0
    format_name: str = ""

    def to_dict(self) -> dict:
        """Return the metadata as a plain dict."""
        return asdict(self)


def validate_input(path: str | Path) -> Path:
    """Validate that an input video exists and looks like a video file.

    Args:
        path: Path to the input video.

    Returns:
        The resolved :class:`Path`.

    Raises:
        MediaError: If the file does not exist or has an unknown extension.
    """
    resolved = Path(path).expanduser().resolve()
    if not resolved.exists():
        raise MediaError(f"Input video not found: {resolved}")
    if not resolved.is_file():
        raise MediaError(f"Input path is not a file: {resolved}")
    if resolved.suffix.lower() not in VIDEO_EXTENSIONS:
        logger.warning(
            "Input %s has an unusual extension %r; continuing anyway "
            "(ffprobe will decide if it is readable).",
            resolved.name,
            resolved.suffix,
        )
    return resolved


def _parse_fps(raw: str | None) -> float:
    """Parse an ffprobe rational framerate like ``"30000/1001"``."""
    if not raw:
        return 0.0
    if "/" in raw:
        num, den = raw.split("/", 1)
        try:
            den_f = float(den)
            return float(num) / den_f if den_f else 0.0
        except ValueError:
            return 0.0
    try:
        return float(raw)
    except ValueError:
        return 0.0


def probe_video(path: str | Path) -> VideoMetadata:
    """Probe a video with ffprobe and return structured metadata.

    Args:
        path: Path to the video file.

    Raises:
        MediaError: If ffprobe is missing or the file cannot be probed.
    """
    _, ffprobe = check_ffmpeg()
    video_path = validate_input(path)
    cmd = [
        ffprobe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    result = run_command(cmd, timeout=120)
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise MediaError(f"ffprobe returned invalid JSON for {video_path}") from exc

    streams = data.get("streams", [])
    video_stream = next(
        (s for s in streams if s.get("codec_type") == "video"), None
    )
    audio_stream = next(
        (s for s in streams if s.get("codec_type") == "audio"), None
    )
    if video_stream is None:
        raise MediaError(f"No video stream found in {video_path}")

    fmt = data.get("format", {})
    duration = float(
        fmt.get("duration")
        or video_stream.get("duration")
        or 0.0
    )
    return VideoMetadata(
        path=str(video_path),
        duration_s=duration,
        width=int(video_stream.get("width", 0)),
        height=int(video_stream.get("height", 0)),
        fps=_parse_fps(
            video_stream.get("avg_frame_rate")
            or video_stream.get("r_frame_rate")
        ),
        codec=str(video_stream.get("codec_name", "unknown")),
        audio_codec=(
            str(audio_stream.get("codec_name"))
            if audio_stream is not None
            else None
        ),
        audio_sample_rate=(
            int(audio_stream["sample_rate"])
            if audio_stream is not None and audio_stream.get("sample_rate")
            else None
        ),
        file_size_bytes=video_path.stat().st_size,
        format_name=str(fmt.get("format_name", "")),
    )


def extract_audio(
    video_path: str | Path,
    wav_path: str | Path,
    *,
    sample_rate: int = 16000,
) -> Path:
    """Extract a mono WAV audio track from a video with ffmpeg.

    Args:
        video_path: Source video.
        wav_path: Destination ``.wav`` file (parents are created).
        sample_rate: Target sample rate in Hz (16 kHz is the analysis default).

    Returns:
        Path to the extracted WAV file.

    Raises:
        MediaError: If ffmpeg is missing or the extraction fails.
    """
    ffmpeg, _ = check_ffmpeg()
    video = validate_input(video_path)
    out = Path(wav_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-v", "error",
        "-i", str(video),
        "-vn",
        "-ac", "1",
        "-ar", str(sample_rate),
        "-f", "wav",
        str(out),
    ]
    run_command(cmd, timeout=600)
    if not out.exists() or out.stat().st_size == 0:
        raise MediaError(f"Audio extraction produced no output: {out}")
    logger.info("Extracted mono %d Hz audio -> %s", sample_rate, out)
    return out


def sample_frames(
    video_path: str | Path,
    out_dir: str | Path,
    *,
    every_s: float = 1.0,
    max_frames: int = 600,
) -> list[Path]:
    """Extract one frame every ``every_s`` seconds as JPEGs.

    Args:
        video_path: Source video.
        out_dir: Directory for the ``frame_XXXXXX.jpg`` files.
        every_s: Sampling interval in seconds.
        max_frames: Safety cap on the number of frames.

    Returns:
        Sorted list of extracted frame paths (may be empty on failure).
    """
    ffmpeg, _ = check_ffmpeg()
    video = validate_input(video_path)
    target = ensure_dir(out_dir)
    pattern = str(target / "frame_%06d.jpg")
    cmd = [
        ffmpeg,
        "-y",
        "-v", "error",
        "-i", str(video),
        "-vf", f"fps=1/{every_s}",
        "-frames:v", str(max_frames),
        pattern,
    ]
    run_command(cmd, timeout=600)
    frames = sorted(target.glob("frame_*.jpg"))
    logger.info("Sampled %d frames -> %s", len(frames), target)
    return frames


def ingest(
    video_path: str | Path,
    output_dir: str | Path,
    *,
    sample_rate: int = 16000,
) -> tuple[VideoMetadata, Path, Path]:
    """Run the full ingest step for one video.

    Validates the input, probes metadata, extracts the analysis audio and
    writes ``metadata.json`` into ``output_dir``.

    Returns:
        ``(metadata, metadata_json_path, audio_wav_path)``.
    """
    out_dir = ensure_dir(output_dir)
    metadata = probe_video(video_path)
    logger.info(
        "Ingested %s: %dx%d @ %.2f fps, %.1fs, codec=%s",
        Path(video_path).name,
        metadata.width,
        metadata.height,
        metadata.fps,
        metadata.duration_s,
        metadata.codec,
    )
    wav_path = out_dir / "audio.wav"
    extract_audio(video_path, wav_path, sample_rate=sample_rate)

    metadata_path = out_dir / "metadata.json"
    metadata_path.write_text(
        json.dumps(metadata.to_dict(), indent=2), encoding="utf-8"
    )
    logger.info("Wrote run metadata -> %s", metadata_path)
    return metadata, metadata_path, wav_path
