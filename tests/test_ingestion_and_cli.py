"""Tests for ingestion (mocked ffprobe/ffmpeg) and CLI argument parsing."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import patch

import pytest

from cricket_highlight_pipeline.cli import build_parser, main
from cricket_highlight_pipeline.ingestion import (
    extract_audio,
    ingest,
    probe_video,
    validate_input,
)
from cricket_highlight_pipeline.utils.media_utils import MediaError

FFPROBE_JSON = {
    "streams": [
        {
            "codec_type": "video",
            "codec_name": "h264",
            "width": 1280,
            "height": 720,
            "avg_frame_rate": "30/1",
            "duration": "60.0",
        },
        {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000"},
    ],
    "format": {"duration": "60.0", "format_name": "mov,mp4,m4a,3gp,3g2,mj2"},
}


def _fake_run_command(cmd, **kwargs):
    """Stand-in for subprocess calls: ffprobe returns canned JSON,
    ffmpeg 'creates' the output file it was asked to write."""
    if "-print_format" in cmd:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(FFPROBE_JSON), stderr=""
        )
    out = cmd[-1]
    open(out, "wb").write(b"RIFF....WAVEfake")
    return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")


# ------------------------------------------------------------ ingestion


def test_validate_input_missing(tmp_path) -> None:
    """A nonexistent input raises MediaError, not a raw OSError."""
    with pytest.raises(MediaError):
        validate_input(tmp_path / "nope.mp4")


def test_validate_input_ok(tmp_path) -> None:
    """An existing video file passes validation."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake-video-bytes")
    assert validate_input(video).name == "match.mp4"


def test_probe_video_mocked(tmp_path) -> None:
    """probe_video parses ffprobe JSON into structured metadata."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake-video-bytes")
    with (
        patch(
            "cricket_highlight_pipeline.ingestion.check_ffmpeg",
            return_value=("/usr/bin/ffmpeg", "/usr/bin/ffprobe"),
        ),
        patch(
            "cricket_highlight_pipeline.ingestion.run_command",
            side_effect=_fake_run_command,
        ),
    ):
        meta = probe_video(video)
    assert meta.duration_s == 60.0
    assert meta.width == 1280 and meta.height == 720
    assert meta.fps == 30.0
    assert meta.codec == "h264"
    assert meta.audio_codec == "aac"
    assert meta.audio_sample_rate == 48000


def test_probe_video_no_video_stream(tmp_path) -> None:
    """ffprobe output without a video stream is a clear MediaError."""
    video = tmp_path / "audio-only.mp4"
    video.write_bytes(b"fake")
    audio_only = {"streams": [{"codec_type": "audio", "codec_name": "aac"}],
                  "format": {"duration": "10.0"}}
    with (
        patch(
            "cricket_highlight_pipeline.ingestion.check_ffmpeg",
            return_value=("/usr/bin/ffmpeg", "/usr/bin/ffprobe"),
        ),
        patch(
            "cricket_highlight_pipeline.ingestion.run_command",
            return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout=json.dumps(audio_only), stderr=""
            ),
        ),
    ):
        with pytest.raises(MediaError, match="No video stream"):
            probe_video(video)


def test_extract_audio_mocked(tmp_path) -> None:
    """extract_audio calls ffmpeg with mono 16 kHz WAV flags."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake-video-bytes")
    wav = tmp_path / "audio.wav"
    seen: dict = {}
    with (
        patch(
            "cricket_highlight_pipeline.ingestion.check_ffmpeg",
            return_value=("/usr/bin/ffmpeg", "/usr/bin/ffprobe"),
        ),
        patch(
            "cricket_highlight_pipeline.ingestion.run_command",
            side_effect=lambda cmd, **kw: (
                seen.setdefault("cmd", cmd),
                _fake_run_command(cmd, **kw),
            )[1],
        ),
    ):
        out = extract_audio(video, wav)
    assert out == wav and wav.exists() and wav.stat().st_size > 0
    cmd = seen["cmd"]
    assert cmd[cmd.index("-ac") + 1] == "1"
    assert cmd[cmd.index("-ar") + 1] == "16000"
    assert cmd[cmd.index("-f") + 1] == "wav"


def test_ingest_writes_metadata_json(tmp_path) -> None:
    """ingest() probes, extracts audio and writes metadata.json."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake-video-bytes")
    out_dir = tmp_path / "out"
    with (
        patch(
            "cricket_highlight_pipeline.ingestion.check_ffmpeg",
            return_value=("/usr/bin/ffmpeg", "/usr/bin/ffprobe"),
        ),
        patch(
            "cricket_highlight_pipeline.ingestion.run_command",
            side_effect=_fake_run_command,
        ),
    ):
        meta, meta_path, wav_path = ingest(video, out_dir)
    assert meta.duration_s == 60.0
    assert wav_path.exists()
    saved = json.loads(meta_path.read_text(encoding="utf-8"))
    assert saved["width"] == 1280
    assert saved["codec"] == "h264"
    assert saved["duration_s"] == 60.0


# ------------------------------------------------------------------ CLI


def test_help_exits_zero(capsys) -> None:
    """--help prints usage and exits 0."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--help"])
    assert exc.value.code == 0


def test_subcommand_help() -> None:
    """Every subcommand has working --help."""
    parser = build_parser()
    for sub in ("ingest", "detect", "edit", "render", "run"):
        with pytest.raises(SystemExit) as exc:
            parser.parse_args([sub, "--help"])
        assert exc.value.code == 0


def test_version(capsys) -> None:
    """--version prints the version and exits 0."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--version"])
    assert exc.value.code == 0
    assert "0.1.0" in capsys.readouterr().out


def test_run_requires_input() -> None:
    """`run` without --input is an argparse error (exit 2)."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["run"])
    assert exc.value.code == 2


def test_ingest_requires_input() -> None:
    """`ingest` without --input is an argparse error."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["ingest"])
    assert exc.value.code == 2


def test_no_subcommand_is_error() -> None:
    """Calling with no subcommand is an argparse error."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args([])
    assert exc.value.code == 2


def test_unknown_subcommand_is_error() -> None:
    """An unknown subcommand is an argparse error."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["frobnicate"])
    assert exc.value.code == 2


def test_missing_input_file_returns_1(tmp_path) -> None:
    """`run` on a nonexistent video returns exit code 1, not a crash."""
    code = main([
        "run",
        "--input", str(tmp_path / "no-such-video.mp4"),
        "--output-dir", str(tmp_path / "out"),
    ])
    assert code == 1


def test_missing_timeline_returns_1(tmp_path) -> None:
    """`edit` without a timeline.json returns exit code 1."""
    code = main([
        "edit",
        "--input", str(tmp_path / "match.mp4"),
        "--output-dir", str(tmp_path / "out"),
    ])
    assert code == 1


def test_render_without_clips_returns_1(tmp_path) -> None:
    """`render` with an empty clips dir returns exit code 1."""
    out = tmp_path / "out"
    (out / "clips").mkdir(parents=True)
    code = main(["render", "--output-dir", str(out)])
    assert code == 1


def test_detect_missing_audio_returns_1(tmp_path) -> None:
    """`detect --audio` on a nonexistent WAV returns exit code 1."""
    code = main([
        "detect",
        "--audio", str(tmp_path / "nope.wav"),
        "--output-dir", str(tmp_path / "out"),
    ])
    assert code == 1


def test_set_flag_parses(tmp_path) -> None:
    """--set overrides are accepted by the parser and reach the config."""
    args = build_parser().parse_args([
        "run",
        "--input", "match.mp4",
        "--set", "selection.target_max_s=150",
        "--set", "render.presets=[\"vertical\"]",
    ])
    assert args.set == [
        "selection.target_max_s=150",
        'render.presets=["vertical"]',
    ]
    assert args.input == "match.mp4"
