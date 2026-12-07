"""Tests for validation helpers (loudnorm parsing, probing, sweep
tables, audit reports). ffmpeg/ffprobe are mocked — no real media
needed here; the live audit script run covers the real binaries."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cricket_highlight_pipeline import validation


LOUDNORM_STDERR = """\
[Parsed_loudnorm_0 @ 0x55] {
\t"input_i" : "-16.83",
\t"input_tp" : "-1.51",
\t"input_lra" : "7.06",
\t"input_thresh" : "-33.57",
\t"output_i" : "-16.00",
\t"output_tp" : "-1.50",
\t"output_lra" : "7.02",
\t"output_thresh" : "-33.57",
\t"normalization_type" : "linear",
\t"target_offset" : "0.00"
}
[Parsed_loudnorm_0 @ 0x55] Done.
"""


def test_parse_loudnorm_json_extracts_block() -> None:
    """The JSON block is found inside ffmpeg's stderr chatter."""
    stats = validation.parse_loudnorm_json(LOUDNORM_STDERR)
    assert stats["input_i"] == pytest.approx(-16.83)
    assert stats["input_tp"] == pytest.approx(-1.51)
    assert stats["input_lra"] == pytest.approx(7.06)
    assert stats["normalization_type"] == "linear"
    assert stats["target_offset"] == pytest.approx(0.0)


def test_parse_loudnorm_json_no_block_returns_empty() -> None:
    """Garbage / no-JSON stderr yields an empty dict, never a crash."""
    assert validation.parse_loudnorm_json("nothing here") == {}
    assert validation.parse_loudnorm_json("{ not json") == {}


def test_measure_loudness_parses_stderr(monkeypatch) -> None:
    """measure_loudness shells to ffmpeg and parses its JSON block."""
    def fake_run(cmd, **kwargs):
        assert cmd[0] == "ffmpeg"
        assert "loudnorm=print_format=json" in cmd
        return SimpleNamespace(returncode=0, stdout="", stderr=LOUDNORM_STDERR)

    monkeypatch.setattr(validation, "run_command", fake_run)
    stats = validation.measure_loudness("out/highlights_16x9.mp4")
    assert stats["input_i"] == pytest.approx(-16.83)


def test_probe_output_parses_ffprobe_json(monkeypatch) -> None:
    """probe_output reads width/height/duration/codecs from ffprobe."""
    payload = {
        "streams": [
            {"codec_type": "video", "codec_name": "h264",
             "width": 1280, "height": 720, "duration": "17.0"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "17.000000"},
    }

    def fake_run(cmd, **kwargs):
        assert cmd[0] == "ffprobe"
        return SimpleNamespace(
            returncode=0, stdout=json.dumps(payload), stderr=""
        )

    monkeypatch.setattr(validation, "run_command", fake_run)
    row = validation.probe_output("out/highlights_16x9.mp4")
    assert row == {
        "width": 1280,
        "height": 720,
        "duration_s": 17.0,
        "video_codec": "h264",
        "audio_codec": "aac",
        "has_audio": True,
    }


def test_probe_output_no_audio_stream(monkeypatch) -> None:
    """A video-only file reports has_audio=False and an empty codec."""
    payload = {
        "streams": [
            {"codec_type": "video", "codec_name": "h264",
             "width": 720, "height": 1280},
        ],
        "format": {"duration": "20.0"},
    }

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(
            returncode=0, stdout=json.dumps(payload), stderr=""
        )

    monkeypatch.setattr(validation, "run_command", fake_run)
    row = validation.probe_output("out/clip.mp4")
    assert row["has_audio"] is False
    assert row["audio_codec"] == ""


def test_audit_outputs_keeps_going_on_probe_failure(monkeypatch) -> None:
    """One bad file records its error; the rest still get audited."""
    from cricket_highlight_pipeline.utils.media_utils import MediaError

    calls = {"n": 0}

    def fake_run(cmd, **kwargs):
        calls["n"] += 1
        if "ffprobe" in cmd[0] and calls["n"] == 1:
            raise MediaError("ffprobe failed")
        if cmd[0] == "ffprobe":
            payload = {
                "streams": [
                    {"codec_type": "video", "codec_name": "h264",
                     "width": 720, "height": 1280},
                    {"codec_type": "audio", "codec_name": "aac"},
                ],
                "format": {"duration": "20.0"},
            }
            return SimpleNamespace(
                returncode=0, stdout=json.dumps(payload), stderr=""
            )
        return SimpleNamespace(returncode=0, stdout="", stderr=LOUDNORM_STDERR)

    monkeypatch.setattr(validation, "run_command", fake_run)
    rows = validation.audit_outputs(["bad.mp4", "good.mp4"])
    assert rows[0]["error"]
    assert rows[1]["width"] == 720
    assert rows[1]["loudness"]["input_i"] == pytest.approx(-16.83)


def test_parse_scoreboard_log() -> None:
    """The OCR sample/parse line is read out of a pipeline log."""
    text = (
        "2026-12-07 07:08:22 | INFO | ... | Scoreboard detection: "
        "120 frames sampled, 118 score states parsed\n"
        "2026-12-07 07:08:22 | INFO | ... | something else\n"
    )
    assert validation.parse_scoreboard_log(text) == {
        "sampled": 120,
        "parsed": 118,
        "parse_rate": 0.983,
    }


def test_parse_scoreboard_log_absent_or_empty() -> None:
    """No scoreboard line (or zero parses) never crashes the audit."""
    assert validation.parse_scoreboard_log("no scoreboard here") == {}
    assert validation.parse_scoreboard_log(
        "Scoreboard detection: 120 frames sampled, 0 score states parsed"
    ) == {"sampled": 120, "parsed": 0, "parse_rate": 0.0}
    assert validation.parse_scoreboard_log(
        "Scoreboard detection: 0 frames sampled, 0 score states parsed"
    ) == {"sampled": 0, "parsed": 0, "parse_rate": 0.0}


def test_build_sweep_table_marks_target() -> None:
    """Sweep rows render as a Markdown table with OK/below verdicts."""
    table = validation.build_sweep_table(
        [
            {"threshold_k": 1.0, "window_s": 0.5, "raw_peaks": 12,
             "merged_events": 5, "kept_events": 5, "events_total": 5,
             "selected_clips": 3, "total_duration_s": 61.0,
             "target_met": False},
            {"threshold_k": 1.8, "window_s": 0.5, "raw_peaks": 3,
             "merged_events": 2, "kept_events": 2, "events_total": 2,
             "selected_clips": 1, "total_duration_s": 22.0,
             "target_met": False},
        ]
    )
    assert "| threshold_k | window_s | raw | merged | kept |" in table
    assert "| 1.0 | 0.5 | 12 | 5 | 5 | 5 | 3 | 61.0 | below |" in table


def test_write_audit_report_covers_all_sections(tmp_path: Path) -> None:
    """The report carries base stats, sweep, outputs and notes."""
    data = {
        "source": "match.mp4",
        "video_duration_s": 120.0,
        "config": "examples/config.real_sample.yaml",
        "base_summary": {
            "audio": {"raw_peaks": 3, "merged_events": 3,
                      "kept_events": 3, "filtered_short": 1,
                      "threshold": 0.632, "threshold_mode": "mean+std"},
            "selection": {"events_total": 3, "merged_clips": 3,
                          "selected_clips": 3, "total_duration_s": 40.0,
                          "target_min_s": 120, "target_max_s": 180,
                          "target_met": False},
        },
        "scoreboard": {"enabled": True, "available": True, "events": 1,
                       "note": "", "sampled": 120, "parsed": 118,
                       "parse_rate": 0.983},
        "sweep": [
            {"threshold_k": 1.2, "window_s": 0.5, "raw_peaks": 3,
             "merged_events": 3, "kept_events": 3, "events_total": 3,
             "selected_clips": 3, "total_duration_s": 40.0,
             "target_met": False}
        ],
        "outputs": [
            {"path": "out/highlights_16x9.mp4", "width": 1280,
             "height": 720, "duration_s": 40.0, "video_codec": "h264",
             "audio_codec": "aac",
             "loudness": {"input_i": -16.5, "input_tp": -1.5,
                          "input_lra": 7.0}}
        ],
        "notes": ["Quiet stretch produced no false peaks."],
    }
    path = validation.write_audit_report(tmp_path / "report.md", data)
    text = path.read_text(encoding="utf-8")
    assert "# Real-footage validation — match.mp4" in text
    assert "Raw peaks: 3, merged: 3, kept: 3 (1 short dropped)" in text
    assert "Scoreboard OCR" in text
    assert "Threshold sweep" in text
    assert "highlights_16x9.mp4" in text
    assert "-16.5 LUFS" in text
    assert "Quiet stretch produced no false peaks." in text
