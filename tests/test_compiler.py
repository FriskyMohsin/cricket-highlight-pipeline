"""Tests for the compilation renderer (ffmpeg command construction)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cricket_highlight_pipeline.rendering import compiler
from cricket_highlight_pipeline.utils.media_utils import MediaError


def test_build_concat_list(tmp_path) -> None:
    """The concat list file lists clips in order, one per line."""
    clips = [Path("/tmp/a.mp4"), Path("/tmp/b.mp4")]
    list_path = compiler.build_concat_list(clips, tmp_path / "list.txt")
    text = list_path.read_text(encoding="utf-8")
    assert text == "file '/tmp/a.mp4'\nfile '/tmp/b.mp4'\n"


def test_build_concat_list_resolves_relative_paths(tmp_path) -> None:
    """Relative clip paths are written absolute.

    ffmpeg's concat demuxer resolves relative entries against the
    list file's own directory, so a relative --output-dir used to
    double the directory prefix and fail the render with
    "Impossible to open ..." (found by the 2026-12-07 stand-in OCR
    audit, whose out-dir was a relative repo path).
    """
    clips = [Path("validation/runs/x/clips/clip_01.mp4")]
    list_path = compiler.build_concat_list(clips, tmp_path / "list.txt")
    text = list_path.read_text(encoding="utf-8")
    assert text.startswith("file '/")
    assert "validation/runs/x/clips/clip_01.mp4'" in text
    assert text.count("validation/runs/x/clips/clip_01.mp4") == 1


def test_build_compile_command_standard(tmp_path) -> None:
    """The standard preset builds a libx264/aac loudnorm command."""
    cmd = compiler.build_compile_command(
        tmp_path / "list.txt",
        tmp_path / "out.mp4",
        width=1280,
        height=720,
        fps=30,
        bitrate="4000k",
        audio_bitrate="192k",
        fade_s=0.5,
        total_duration_s=120.0,
    )
    joined = " ".join(cmd)
    assert "libx264" in cmd
    assert "aac" in cmd
    assert "loudnorm=I=-16:TP=-1.5:LRA=11" in joined
    assert "scale=1280:720" in joined
    assert "fade=t=in:st=0:d=0.50" in joined
    assert "fade=t=out:st=119.50:d=0.50" in joined
    assert "-f" in cmd and "concat" in cmd
    assert str(tmp_path / "out.mp4") == cmd[-1]


def test_build_compile_command_no_fade() -> None:
    """fade_s=0 omits fade filters entirely."""
    cmd = compiler.build_compile_command(
        Path("/tmp/list.txt"),
        Path("/tmp/out.mp4"),
        fade_s=0.0,
        total_duration_s=60.0,
    )
    joined = " ".join(cmd)
    assert "fade=" not in joined


def test_compile_reel_no_clips() -> None:
    """Compiling zero clips is a clear error."""
    with pytest.raises(MediaError, match="zero clips"):
        compiler.compile_reel([], Path("/tmp/out.mp4"))


def test_compile_reel_missing_clip(tmp_path) -> None:
    """A missing clip file is a clear error before ffmpeg runs."""
    with pytest.raises(MediaError, match="Missing clip"):
        compiler.compile_reel([tmp_path / "ghost.mp4"], tmp_path / "out.mp4")


def test_compile_reel_uses_fake_ffmpeg(tmp_path, monkeypatch) -> None:
    """compile_reel invokes ffmpeg with the built command (mocked)."""
    clip = tmp_path / "clip_01.mp4"
    clip.write_bytes(b"fake-video-bytes")
    out = tmp_path / "final.mp4"
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        out.write_bytes(b"fake-rendered-video")  # simulate ffmpeg output
        return None

    monkeypatch.setattr(compiler, "run_command", fake_run)
    result = compiler.compile_reel([clip], out, total_duration_s=10.0)
    assert result == out
    assert out.exists()
    cmd = seen["cmd"]
    assert "concat" in cmd
    assert "libx264" in cmd
    assert str(out) == cmd[-1]


def test_render_presets_unknown_preset(tmp_path) -> None:
    """An unknown preset name is rejected."""
    clip = tmp_path / "clip_01.mp4"
    clip.write_bytes(b"x")
    with pytest.raises(MediaError, match="Unknown render preset"):
        compiler.render_presets([clip], tmp_path, presets=["widescreen"])


def test_render_presets_both(tmp_path, monkeypatch) -> None:
    """Both presets render to their own files."""
    clip = tmp_path / "clip_01.mp4"
    clip.write_bytes(b"x")

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"fake")
        return None

    monkeypatch.setattr(compiler, "run_command", fake_run)
    rendered = compiler.render_presets(
        [clip], tmp_path, presets=["standard", "vertical"]
    )
    assert set(rendered) == {"standard", "vertical"}
    assert rendered["standard"].name == "highlights_16x9.mp4"
    assert rendered["vertical"].name == "highlights_9x16.mp4"


def test_render_presets_empty_clips() -> None:
    """Rendering with no clips is a clear error, not an empty output."""
    with pytest.raises(MediaError, match="zero clips"):
        compiler.render_presets([], Path("/tmp/out"), presets=["standard"])


def test_bitrate_m_suffix() -> None:
    """A bitrate like '4M' parses to a 8000k bufsize."""
    cmd = compiler.build_compile_command(
        Path("/tmp/list.txt"), Path("/tmp/out.mp4"), bitrate="4M"
    )
    assert "-maxrate" in cmd and "4M" in cmd
    assert cmd[cmd.index("-bufsize") + 1] == "8000k"


def test_bitrate_unparseable_skips_rate_flags() -> None:
    """An unparseable bitrate keeps -b:v but drops derived flags."""
    cmd = compiler.build_compile_command(
        Path("/tmp/list.txt"), Path("/tmp/out.mp4"), bitrate="fast"
    )
    assert "-b:v" in cmd and "fast" in cmd
    assert "-maxrate" not in cmd
    assert "-bufsize" not in cmd
