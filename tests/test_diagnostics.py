"""Tests for run diagnostics (summary.json) and detection stats."""

from __future__ import annotations

import json
import subprocess
import wave

import numpy as np
import pytest

from cricket_highlight_pipeline.detectors.audio_peaks import (
    AudioDetectionStats,
    detect_peaks_with_stats,
)
from cricket_highlight_pipeline.diagnostics import (
    RunSummary,
    build_run_summary,
    write_summary,
)


def _timeline(*, total: float = 132.0, events: int = 11, merged: int = 8, clips: int = 6) -> dict:
    return {
        "version": 1,
        "source": "match.mp4",
        "target_duration_s": 150.0,
        "total_duration_s": total,
        "events_total": events,
        "merged_clips": merged,
        "selected_clips": clips,
        "clips": [{"id": f"clip_{i:02d}"} for i in range(clips)],
    }


def _audio_stats(**kwargs) -> AudioDetectionStats:
    base = {
        "window_s": 0.5,
        "threshold": 0.747,
        "threshold_mode": "mean+std",
        "n_windows": 120,
        "raw_peaks": 12,
        "merged_events": 11,
        "kept_events": 11,
        "filtered_short": 0,
    }
    base.update(kwargs)
    return AudioDetectionStats(**base)


def test_build_summary_basic() -> None:
    """A healthy run reports counts, target met, and no warnings."""
    summary = build_run_summary(
        _timeline(), source="match.mp4", video_duration_s=3600.0,
        audio_stats=_audio_stats(), target_min_s=120.0, target_max_s=180.0,
    )
    assert summary.target_met is True
    assert summary.heavy_merging is False
    assert summary.merge_ratio == pytest.approx(11 / 8)
    assert summary.notes == []
    data = summary.to_dict()
    assert data["version"] == 1
    assert data["audio"]["raw_peaks"] == 12
    assert data["selection"]["selected_clips"] == 6
    assert data["selection"]["total_duration_s"] == 132.0


def test_summary_too_few_events_note() -> None:
    """A reel short of target_min_s gets a tuning note."""
    summary = build_run_summary(
        _timeline(total=17.0, events=1, merged=1, clips=1),
        source="match.mp4", video_duration_s=60.0,
        audio_stats=_audio_stats(raw_peaks=1, merged_events=1, kept_events=1),
        target_min_s=120.0, target_max_s=180.0,
    )
    assert summary.target_met is False
    assert any("Too few events" in n and "103s" in n for n in summary.notes)
    assert any("threshold_k" in n for n in summary.notes)


def test_summary_no_events_note() -> None:
    """Zero events produces the no-events note, not a crash."""
    summary = build_run_summary(
        _timeline(total=0.0, events=0, merged=0, clips=0),
        source="match.mp4", video_duration_s=60.0,
        audio_stats=_audio_stats(raw_peaks=0, merged_events=0, kept_events=0),
    )
    assert summary.selected_clips == 0
    assert any("No events detected" in n for n in summary.notes)


def test_summary_heavy_merging_note() -> None:
    """30 events collapsing into 4 clips is flagged as heavy merging."""
    summary = build_run_summary(
        _timeline(total=150.0, events=30, merged=4, clips=4),
        source="match.mp4", video_duration_s=3600.0,
        audio_stats=_audio_stats(raw_peaks=30, merged_events=4, kept_events=4),
    )
    assert summary.heavy_merging is True
    assert summary.merge_ratio == pytest.approx(7.5)
    assert any("Heavy merging" in n for n in summary.notes)


def test_summary_scoreboard_unavailable_note() -> None:
    """A requested-but-missing scoreboard stack is noted, not hidden."""
    summary = build_run_summary(
        _timeline(), source="match.mp4", video_duration_s=3600.0,
        audio_stats=_audio_stats(),
        scoreboard_enabled=True, scoreboard_available=False,
        scoreboard_reason="missing: opencv-python-headless, tesseract binary",
    )
    assert any("Scoreboard requested but unavailable" in n for n in summary.notes)
    assert "audio-only" in " ".join(summary.notes)


def test_summary_short_drops_note() -> None:
    """Filtered-out short peaks are reported with the knob to keep them."""
    summary = build_run_summary(
        _timeline(), source="match.mp4",
        audio_stats=_audio_stats(filtered_short=3, merged_events=14, kept_events=11),
    )
    assert any("3 peak(s) dropped as too short" in n for n in summary.notes)


def test_format_text_contains_key_lines() -> None:
    """The printed block carries the numbers a tuner needs."""
    text = build_run_summary(
        _timeline(), source="match.mp4", video_duration_s=3600.0,
        audio_stats=_audio_stats(),
    ).format_text()
    assert "Source: match.mp4 (3600.0s)" in text
    assert "12 raw peaks -> 11 merged -> 11 kept" in text
    assert "Scoreboard: disabled (audio-only)" in text
    assert "11 events -> 8 merged clips -> 6 selected, 132.0s total" in text
    assert "(target 120-180s) OK" in text


def test_format_text_below_target() -> None:
    """A short reel prints BELOW TARGET, not OK."""
    text = build_run_summary(
        _timeline(total=17.0, events=1, merged=1, clips=1),
        source="match.mp4", video_duration_s=60.0,
        audio_stats=_audio_stats(raw_peaks=1, merged_events=1, kept_events=1),
    ).format_text()
    assert "BELOW TARGET" in text
    assert "Notes:" in text


def test_write_summary_roundtrip(tmp_path) -> None:
    """write_summary produces loadable JSON with the same content."""
    summary = build_run_summary(_timeline(), source="match.mp4")
    path = write_summary(summary, tmp_path / "summary.json")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["source"] == "match.mp4"
    assert loaded["selection"]["selected_clips"] == 6
    assert isinstance(summary, RunSummary)


def _write_wav(path, *, burst: bool = True) -> None:
    sr = 16000
    n = 60 * sr
    t = np.arange(n) / sr
    samples = 0.05 * np.sin(2 * np.pi * 440 * t)
    if burst:
        samples[25 * sr:35 * sr] = 0.9 * np.sin(2 * np.pi * 880 * t[25 * sr:35 * sr])
    pcm = (samples * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sr)
        wav.writeframes(pcm.tobytes())


def test_detect_peaks_with_stats_burst(tmp_path) -> None:
    """Stats count the raw peak and the kept event for a burst."""
    wav = tmp_path / "burst.wav"
    _write_wav(wav)
    events, stats = detect_peaks_with_stats(wav)
    assert len(events) == 1
    assert stats.raw_peaks == 1
    assert stats.merged_events == 1
    assert stats.kept_events == 1
    assert stats.filtered_short == 0
    assert stats.threshold_mode == "mean+std"
    assert 0.0 < stats.threshold < 1.0
    assert stats.n_windows == 120


def test_detect_peaks_with_stats_silent(tmp_path) -> None:
    """Silent audio yields zeroed stats, not an exception."""
    wav = tmp_path / "silent.wav"
    _write_wav(wav, burst=False)
    # pure quiet tone is flat: no standout windows
    import wave as _wave

    with _wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * (60 * 16000))
    events, stats = detect_peaks_with_stats(wav)
    assert events == []
    assert stats.raw_peaks == 0
    assert stats.kept_events == 0


def test_detect_peaks_with_stats_percentile(tmp_path) -> None:
    """Percentile mode records its mode in the stats."""
    wav = tmp_path / "burst.wav"
    _write_wav(wav)
    _events, stats = detect_peaks_with_stats(wav, percentile=50.0)
    assert stats.threshold_mode == "percentile"
    assert stats.kept_events >= 1


# ------------------------------------------------- CLI summary integration

FFPROBE_JSON = {
    "streams": [
        {"codec_type": "video", "codec_name": "h264", "width": 1280,
         "height": 720, "avg_frame_rate": "30/1", "duration": "60.0"},
        {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000"},
    ],
    "format": {"duration": "60.0", "format_name": "mov,mp4,m4a,3gp,3g2,mj2"},
}


def _fake_run(cmd, **kwargs):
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


def test_cli_detect_writes_summary(tmp_path, monkeypatch) -> None:
    """`detect` writes summary.json with audio + selection stats."""
    from cricket_highlight_pipeline.cli import main

    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"
    fake_bin = ("/usr/bin/ffmpeg", "/usr/bin/ffprobe")
    for target in (
        "cricket_highlight_pipeline.cli.check_ffmpeg",
        "cricket_highlight_pipeline.ingestion.check_ffmpeg",
    ):
        monkeypatch.setattr(target, lambda: fake_bin)
    monkeypatch.setattr(
        "cricket_highlight_pipeline.ingestion.run_command", _fake_run
    )
    assert main(["detect", "--input", str(video), "--output-dir", str(out)]) == 0
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["source"] == "match.mp4"
    assert summary["video_duration_s"] == 60.0
    assert summary["audio"]["raw_peaks"] == 1
    assert summary["audio"]["kept_events"] == 1
    assert summary["selection"]["events_total"] == 1
    assert summary["selection"]["selected_clips"] == 1
    assert summary["selection"]["target_met"] is False  # 17s reel vs 120s min
    assert any("Too few events" in n for n in summary["notes"])
    assert summary["scoreboard"]["enabled"] is False
