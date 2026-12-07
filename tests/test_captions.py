"""Tests for caption preparation (off / srt / whisper) and burn-in."""

from __future__ import annotations

import pytest

from cricket_highlight_pipeline.editing import captions
from cricket_highlight_pipeline.utils.media_utils import MediaError


def test_prepare_captions_off() -> None:
    """mode='off' skips caption work cleanly and returns None."""
    assert captions.prepare_captions(mode="off") is None


def test_prepare_captions_unknown_mode() -> None:
    """An unknown mode is a clear error."""
    with pytest.raises(MediaError, match="Unknown captions mode"):
        captions.prepare_captions(mode="karaoke")


def test_prepare_captions_srt_missing() -> None:
    """srt mode with no file path is a clear error."""
    with pytest.raises(MediaError, match="requires captions.srt"):
        captions.prepare_captions(mode="srt", srt_path=None)
    with pytest.raises(MediaError, match="Caption file not found"):
        captions.prepare_captions(mode="srt", srt_path="/tmp/nope.srt")


def test_prepare_captions_srt_uses_file(tmp_path) -> None:
    """srt mode returns the provided file and copies it to the output dir."""
    srt = tmp_path / "mine.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
    out = tmp_path / "out" / "captions.srt"
    result = captions.prepare_captions(mode="srt", srt_path=srt, out_path=out)
    assert result == out
    assert out.read_text(encoding="utf-8") == srt.read_text(encoding="utf-8")


def test_prepare_captions_srt_same_path_no_copy(tmp_path) -> None:
    """When the SRT already is the output path, no copy is attempted."""
    srt = tmp_path / "captions.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
    assert captions.prepare_captions(mode="srt", srt_path=srt, out_path=srt) == srt


def test_prepare_captions_whisper_missing_dependency(monkeypatch) -> None:
    """whisper mode without faster-whisper is a clear, actionable error."""
    monkeypatch.setattr(captions, "WhisperModel", None)
    with pytest.raises(MediaError, match="faster-whisper is not installed"):
        captions.prepare_captions(mode="whisper", audio_or_video="audio.wav")


def test_prepare_captions_whisper_needs_input() -> None:
    """whisper mode without media input is a clear error."""
    with pytest.raises(MediaError, match="needs an audio/video input"):
        captions.prepare_captions(mode="whisper", audio_or_video=None)


def test_write_srt_format(tmp_path) -> None:
    """write_srt produces standard SRT numbering and timestamps."""
    out = captions.write_srt(
        [
            {"start": 1.5, "end": 3.25, "text": "What a shot!"},
            {"start": 61.0, "end": 63.0, "text": "  Six runs.  "},
        ],
        tmp_path / "captions.srt",
    )
    text = out.read_text(encoding="utf-8")
    assert "1\n00:00:01,500 --> 00:00:03,250\nWhat a shot!" in text
    assert "2\n00:01:01,000 --> 00:01:03,000\nSix runs." in text


def test_prepare_captions_srt_empty_file(tmp_path) -> None:
    """An empty SRT file is a clear error, not a silent burn failure."""
    srt = tmp_path / "empty.srt"
    srt.write_text("", encoding="utf-8")
    with pytest.raises(MediaError, match="Caption file is empty"):
        captions.prepare_captions(mode="srt", srt_path=srt)


def test_prepare_captions_whisper_missing_media(monkeypatch, tmp_path) -> None:
    """Whisper with a missing media file fails before model loading."""
    monkeypatch.setattr(captions, "WhisperModel", object())
    with pytest.raises(MediaError, match="Media file not found"):
        captions.prepare_captions(
            mode="whisper", audio_or_video=tmp_path / "nope.wav"
        )


def test_prepare_captions_whisper_no_segments(monkeypatch, tmp_path) -> None:
    """Whisper with no speech returns None (skip captions, no empty SRT)."""
    monkeypatch.setattr(
        captions, "transcribe_with_whisper", lambda *a, **k: []
    )
    media = tmp_path / "silent.wav"
    media.write_bytes(b"fake")
    result = captions.prepare_captions(
        mode="whisper", audio_or_video=media, out_path=tmp_path / "captions.srt"
    )
    assert result is None
    assert not (tmp_path / "captions.srt").exists()


def test_burn_captions_command(tmp_path, monkeypatch) -> None:
    """burn_captions uses the subtitles filter with the margin (mocked)."""
    clip = tmp_path / "clip_01.mp4"
    clip.write_bytes(b"fake")
    srt = tmp_path / "captions.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
    out = tmp_path / "clip_01_cap.mp4"
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        out.write_bytes(b"fake-captioned")
        return None

    monkeypatch.setattr(captions, "run_command", fake_run)
    result = captions.burn_captions(clip, srt, out, margin_v=40)
    assert result == out
    cmd = seen["cmd"]
    vf = cmd[cmd.index("-vf") + 1]
    assert vf.startswith("subtitles=")
    assert "MarginV=40" in vf
    assert "Fontsize=18" in vf
    assert "-c:a" in cmd and "copy" in cmd
    assert str(out) == cmd[-1]
