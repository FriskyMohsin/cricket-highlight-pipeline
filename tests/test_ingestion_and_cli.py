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


# ------------------------------------------- edit / render / run flows


def _write_wav(path, *, duration_s: float = 60.0, burst: tuple | None = (25.0, 35.0)) -> None:
    """Write a mono 16 kHz WAV: quiet tone, with an optional loud burst."""
    import wave

    import numpy as np

    sr = 16000
    n = int(duration_s * sr)
    t = np.arange(n) / sr
    samples = 0.05 * np.sin(2 * np.pi * 440 * t)
    if burst is not None:
        lo, hi = int(burst[0] * sr), int(burst[1] * sr)
        samples[lo:hi] = 0.9 * np.sin(2 * np.pi * 880 * t[lo:hi])
    pcm = (samples * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sr)
        wav.writeframes(pcm.tobytes())


def _fake_ffmpeg_for_run(cmd, **kwargs):
    """Fake ffmpeg/ffprobe for end-to-end flows: ffprobe returns canned
    JSON, audio extraction writes a real WAV with a burst, everything
    else 'renders' fake bytes to its output file."""
    if "-print_format" in cmd:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(FFPROBE_JSON), stderr=""
        )
    out = cmd[-1]
    if str(out).endswith(".wav"):
        _write_wav(out)
    else:
        open(out, "wb").write(b"fake-video-bytes")
    return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")


def _patch_ffmpeg_stack(monkeypatch):
    """Point every module's ffmpeg/ffprobe calls at the fake."""
    fake_bin = ("/usr/bin/ffmpeg", "/usr/bin/ffprobe")
    for target in (
        "cricket_highlight_pipeline.cli.check_ffmpeg",
        "cricket_highlight_pipeline.ingestion.check_ffmpeg",
        "cricket_highlight_pipeline.editing.reframe_and_transform.check_ffmpeg",
        "cricket_highlight_pipeline.rendering.compiler.check_ffmpeg",
    ):
        monkeypatch.setattr(target, lambda: fake_bin)
    for target in (
        "cricket_highlight_pipeline.ingestion.run_command",
        "cricket_highlight_pipeline.editing.reframe_and_transform.run_command",
        "cricket_highlight_pipeline.rendering.compiler.run_command",
    ):
        monkeypatch.setattr(target, _fake_ffmpeg_for_run)


def test_edit_flow_mocked(tmp_path, monkeypatch) -> None:
    """`edit` extracts clips from a timeline.json (mocked ffmpeg)."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"
    timeline = {
        "version": 1,
        "source": "match.mp4",
        "target_duration_s": 17.0,
        "total_duration_s": 17.0,
        "clips": [
            {"id": "clip_01", "start": 22.0, "end": 39.0,
             "duration": 17.0, "score": 0.9, "label": "peak", "events": []}
        ],
    }
    (out).mkdir(parents=True)
    (out / "timeline.json").write_text(json.dumps(timeline), encoding="utf-8")
    _patch_ffmpeg_stack(monkeypatch)
    assert main(["edit", "--input", str(video), "--output-dir", str(out)]) == 0
    assert (out / "clips" / "clip_01.mp4").exists()


def test_edit_respects_reframe_aspect(tmp_path, monkeypatch) -> None:
    """--set reframe.aspect=9:16 makes `edit` extract vertical clips."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"
    out.mkdir(parents=True)
    (out / "timeline.json").write_text(
        json.dumps({"version": 1, "source": "match.mp4", "clips": [
            {"id": "clip_01", "start": 22.0, "end": 39.0,
             "duration": 17.0, "score": 0.9, "label": "peak", "events": []}
        ]}),
        encoding="utf-8",
    )
    seen: dict = {}

    def capturing_fake(cmd, **kwargs):
        seen["cmd"] = cmd
        return _fake_ffmpeg_for_run(cmd, **kwargs)

    _patch_ffmpeg_stack(monkeypatch)
    monkeypatch.setattr(
        "cricket_highlight_pipeline.editing.reframe_and_transform.run_command",
        capturing_fake,
    )
    code = main([
        "edit", "--input", str(video), "--output-dir", str(out),
        "--set", "reframe.aspect=9:16",
    ])
    assert code == 0
    cmd = seen["cmd"]
    vf = cmd[cmd.index("-vf") + 1]
    assert "crop=ih*9/16:ih" in vf
    assert "scale=720:1280" in vf


def test_render_flow_mocked(tmp_path, monkeypatch) -> None:
    """`render` compiles clips in <output-dir>/clips (mocked ffmpeg)."""
    out = tmp_path / "out"
    clips_dir = out / "clips"
    clips_dir.mkdir(parents=True)
    (clips_dir / "clip_01.mp4").write_bytes(b"fake")
    (clips_dir / "clip_02.mp4").write_bytes(b"fake")
    _patch_ffmpeg_stack(monkeypatch)
    assert main(["render", "--output-dir", str(out)]) == 0
    assert (out / "highlights_16x9.mp4").exists()


def test_run_flow_mocked(tmp_path, monkeypatch) -> None:
    """`run` goes ingest -> detect -> rank -> edit -> render (mocked)."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"
    _patch_ffmpeg_stack(monkeypatch)
    code = main(["run", "--input", str(video), "--output-dir", str(out)])
    assert code == 0
    timeline = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
    assert len(timeline["clips"]) == 1
    assert timeline["clips"][0]["start"] == 22.0
    assert timeline["clips"][0]["end"] == 39.0
    assert (out / "metadata.json").exists()
    assert (out / "events.json").exists()
    assert (out / "audio.wav").exists()
    assert (out / "clips" / "clip_01.mp4").exists()
    assert (out / "highlights_16x9.mp4").exists()
    assert (out / "pipeline.log").exists()


def test_run_no_highlights(tmp_path, monkeypatch) -> None:
    """`run` on silent audio finishes cleanly with an empty timeline."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"

    def silent_fake(cmd, **kwargs):
        if "-print_format" in cmd:
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout=json.dumps(FFPROBE_JSON), stderr=""
            )
        target = cmd[-1]
        if str(target).endswith(".wav"):
            _write_wav(target, burst=None)  # silent: no peaks
        else:
            open(target, "wb").write(b"fake")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    fake_bin = ("/usr/bin/ffmpeg", "/usr/bin/ffprobe")
    for target in (
        "cricket_highlight_pipeline.cli.check_ffmpeg",
        "cricket_highlight_pipeline.ingestion.check_ffmpeg",
    ):
        monkeypatch.setattr(target, lambda: fake_bin)
    monkeypatch.setattr(
        "cricket_highlight_pipeline.ingestion.run_command", silent_fake
    )
    assert main(["run", "--input", str(video), "--output-dir", str(out)]) == 0
    timeline = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
    assert timeline["clips"] == []
    assert timeline["total_duration_s"] == 0.0
    assert not (out / "highlights_16x9.mp4").exists()
