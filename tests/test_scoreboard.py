"""Tests for scoreboard OCR parsing, state changes and fallbacks."""

from __future__ import annotations

import json
import subprocess

import pytest

from cricket_highlight_pipeline.detectors import scoreboard_cv as sb


def test_parse_score_text_basic() -> None:
    """Standard 'runs/wickets' strings parse cleanly."""
    assert sb.parse_score_text("123/4") == (123, 4, None)
    assert sb.parse_score_text("287/6 (32.4 ov)") == (287, 6, 32.4)
    assert sb.parse_score_text("IND 45-2") == (45, 2, None)


def test_parse_score_text_four_digit_totals() -> None:
    """Test/first-class totals over 999 parse (not truncated to 3 digits)."""
    assert sb.parse_score_text("1200/5") == (1200, 5, None)
    assert sb.parse_score_text("952/6 dec (149.2 ov)") == (952, 6, 149.2)


def test_parse_score_text_overs_forms() -> None:
    """Overs parse parenthesised or 'ov'-marked, never bare numbers."""
    assert sb.parse_score_text("256/4 (32.1)") == (256, 4, 32.1)
    assert sb.parse_score_text("256/4 32.1 ov") == (256, 4, 32.1)
    assert sb.parse_score_text("256/4 49.5") == (256, 4, None)


def test_parse_score_text_noisy() -> None:
    """Noisy / non-numeric OCR text returns None instead of crashing."""
    assert sb.parse_score_text("") is None
    assert sb.parse_score_text("hello world") is None
    assert sb.parse_score_text("WICKET!") is None
    assert sb.parse_score_text("12.3 ov") is None  # overs alone, no score


def test_parse_score_text_embedded() -> None:
    """A score buried in OCR noise is still found."""
    assert sb.parse_score_text("AUS 256/3\nBAT: SMITH 87") == (256, 3, None)


def test_parse_score_text_rejects_bowler_figures() -> None:
    """Bowler figures are not team scores: >10 wickets is impossible.

    Real-footage finding (IND v PAK, 2026-12-07): the bottom strip also
    carries "NAWAZ 0-14" / "SHAHEEN 0-31", which used to parse as
    (0, 14) / (0, 31) and become phantom "Wicket! 0/14" events.
    """
    assert sb.parse_score_text("NAWAZ 0-14") is None
    assert sb.parse_score_text("SHAHEEN 0-31") is None
    assert sb.parse_score_text("0-14") is None
    assert sb.parse_score_text("0-11") is None
    # Genuine scores still parse, including 10 wickets down.
    assert sb.parse_score_text("120-2") == (120, 2, None)
    assert sb.parse_score_text("7/10") == (7, 10, None)
    assert sb.parse_score_text("97/9") == (97, 9, None)


def _state(t: float, runs: int, wickets: int) -> sb.ScoreState:
    return sb.ScoreState(time_s=t, runs=runs, wickets=wickets)


def test_state_changes_wicket() -> None:
    """A wicket-count increase is a wicket event."""
    events = sb.detect_state_changes([_state(0, 100, 2), _state(10, 100, 3)])
    assert len(events) == 1
    assert events[0].event_type == "wicket"
    assert "Wicket!" in events[0].label
    assert events[0].wickets_before == 2 and events[0].wickets_after == 3


def test_state_changes_boundary() -> None:
    """+4 / +6 run jumps are boundary events."""
    events = sb.detect_state_changes([
        _state(0, 100, 2), _state(10, 104, 2), _state(20, 110, 2),
    ])
    assert [e.event_type for e in events] == ["boundary", "boundary"]
    assert "FOUR" in events[0].label
    assert "SIX" in events[1].label


def test_state_changes_milestone() -> None:
    """Crossing a 50-run mark is a milestone, not a plain jump."""
    events = sb.detect_state_changes([_state(0, 48, 1), _state(10, 51, 1)])
    assert len(events) == 1
    assert events[0].event_type == "milestone"
    assert "Milestone" in events[0].label


def test_state_changes_score_jump_and_singles() -> None:
    """+2/+3 runs are score jumps; +1 run is not an event."""
    events = sb.detect_state_changes([
        _state(0, 100, 2), _state(10, 101, 2), _state(20, 103, 2),
    ])
    assert len(events) == 1
    assert events[0].event_type == "score_jump"
    assert "+2 runs" in events[0].label


def test_state_changes_no_change() -> None:
    """Identical consecutive states produce no events."""
    assert sb.detect_state_changes([_state(0, 100, 2), _state(10, 100, 2)]) == []
    assert sb.detect_state_changes([]) == []
    assert sb.detect_state_changes([_state(0, 100, 2)]) == []


def test_state_changes_ignores_runs_regression() -> None:
    """A runs drop is a misread or a highlights cut, not a wicket.

    Real-footage finding (IND v PAK, 2026-12-07): the centre ROI
    misread 120-2 as 7/3, which used to emit a phantom "Wicket! 7/3".
    Runs never decrease in a continuous innings, so no event is
    emitted and the detector resyncs on the new state.
    """
    assert sb.detect_state_changes([_state(0, 120, 2), _state(10, 7, 3)]) == []
    assert sb.detect_state_changes([_state(0, 120, 2), _state(10, 114, 2)]) == []
    # A genuine wicket (runs flat, wickets up) still fires.
    events = sb.detect_state_changes([_state(0, 120, 2), _state(10, 120, 3)])
    assert len(events) == 1 and events[0].event_type == "wicket"


def test_state_changes_resyncs_after_regression() -> None:
    """After a runs drop the detector tracks from the new baseline."""
    events = sb.detect_state_changes([
        _state(0, 120, 2), _state(10, 7, 3), _state(20, 7, 4),
    ])
    assert len(events) == 1
    assert events[0].event_type == "wicket"
    assert events[0].wickets_before == 3 and events[0].wickets_after == 4


def test_state_changes_wickets_never_decrease() -> None:
    """A wickets drop is a misread or a cut, not an event.

    Real-footage finding (IND v PAK, 2026-12-07): full-strip states
    such as 0/8 -> 84/1 (wickets 8 -> 1) produced phantom milestones.
    """
    assert sb.detect_state_changes([_state(0, 0, 8), _state(10, 84, 1)]) == []
    assert sb.detect_state_changes([_state(0, 100, 3), _state(10, 106, 2)]) == []


def test_state_changes_wicket_needs_one_wicket_and_few_runs() -> None:
    """A wicket ball takes exactly one wicket and ~0 runs.

    Real-footage finding: 7/1 -> 7/10 (+9 wickets in 5 s) and
    0/0 -> 420/1 (+420 runs) both became phantom "Wicket!" events.
    """
    # +9 wickets across a 10 s gap: impossible (one ball per ~20 s).
    assert sb.detect_state_changes([_state(0, 7, 1), _state(10, 7, 10)]) == []
    # One wicket but +5 runs on the same ball: not a wicket ball.
    assert sb.detect_state_changes([_state(0, 100, 2), _state(10, 105, 3)]) == []
    # One wicket, no runs: a real wicket.
    events = sb.detect_state_changes([_state(0, 100, 2), _state(10, 100, 3)])
    assert len(events) == 1 and events[0].event_type == "wicket"


def test_state_changes_runs_cap_scales_with_gap() -> None:
    """At most ~7 runs per ball (~20 s) between samples.

    Real-footage finding: 159/4 -> 9459/4 (+9300 runs) became a
    phantom "Milestone: 9459 runs" event.
    """
    # +20 runs in 10 s cannot happen in live play.
    assert sb.detect_state_changes([_state(0, 100, 2), _state(10, 120, 2)]) == []
    # +6 in 10 s is one ball: a real boundary.
    events = sb.detect_state_changes([_state(0, 100, 2), _state(10, 106, 2)])
    assert len(events) == 1 and events[0].event_type == "boundary"
    # Across a long unparsed gap more balls fit, so the cap scales.
    events = sb.detect_state_changes([_state(0, 100, 2), _state(200, 114, 2)])
    assert len(events) == 1 and events[0].event_type == "score_jump"


def test_dependencies_unavailable_when_missing(monkeypatch) -> None:
    """Missing cv2/pytesseract/tesseract is reported, not hidden."""
    monkeypatch.setattr(sb, "cv2", None)
    monkeypatch.setattr(sb, "pytesseract", None)
    monkeypatch.setattr(sb.shutil, "which", lambda name: None)
    available, reason = sb.dependencies_available()
    assert available is False
    assert "opencv-python-headless" in reason
    assert "pytesseract" in reason
    assert "tesseract binary" in reason


def test_detect_scoreboard_returns_empty_when_deps_missing(
    tmp_path, monkeypatch
) -> None:
    """With the CV stack missing, detection returns [] cleanly."""
    monkeypatch.setattr(sb, "cv2", None)
    monkeypatch.setattr(sb, "pytesseract", None)
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    assert sb.detect_scoreboard_events(video) == []


def test_detect_scoreboard_unopenable_video(monkeypatch, tmp_path) -> None:
    """A video OpenCV cannot open returns [] instead of crashing."""

    class _BadCapture:
        def isOpened(self):
            return False

        def release(self):
            pass

    class _FakeCV2:
        CAP_PROP_FPS = 5
        CAP_PROP_FRAME_WIDTH = 3
        CAP_PROP_FRAME_HEIGHT = 4

        def VideoCapture(self, _path):
            return _BadCapture()

    monkeypatch.setattr(sb, "cv2", _FakeCV2())
    monkeypatch.setattr(sb, "dependencies_available", lambda: (True, "ok"))
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    assert sb.detect_scoreboard_events(video) == []


def test_detect_scoreboard_warns_when_nothing_parses(
    tmp_path, monkeypatch, caplog
) -> None:
    """Frames sampled but no score parsed -> a warning naming the ROI."""
    import logging

    class _Frame:
        def __getitem__(self, key):
            return self

    class _Cap:
        def __init__(self):
            self.n = 0

        def isOpened(self):
            return True

        def get(self, prop):
            return {5: 30.0, 3: 1280, 4: 720}.get(prop, 0)

        def grab(self):
            self.n += 1
            return self.n <= 3  # 3 frames, then EOF

        def retrieve(self):
            return True, _Frame()

        def release(self):
            pass

    class _FakeCV2:
        CAP_PROP_FPS = 5
        CAP_PROP_FRAME_WIDTH = 3
        CAP_PROP_FRAME_HEIGHT = 4

        def VideoCapture(self, _path):
            return _Cap()

        def cvtColor(self, crop, code):
            return crop

        def threshold(self, gray, a, b, c):
            return 0, gray

        def resize(self, img, *args, **kwargs):
            return img

    monkeypatch.setattr(sb, "cv2", _FakeCV2())
    monkeypatch.setattr(sb, "dependencies_available", lambda: (True, "ok"))
    # OCR returns crowd noise, never a score.
    monkeypatch.setattr(sb, "_ocr_frame", lambda *a, **k: "crowd cheering")
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    with caplog.at_level(logging.WARNING, logger="cricket_highlight_pipeline.detectors.scoreboard_cv"):
        events = sb.detect_scoreboard_events(
            video, sample_every_s=1.0, max_samples=10
        )
    assert events == []
    assert "no score parsed" in caplog.text
    assert "scoreboard.roi" in caplog.text


def test_cli_detect_scoreboard_fallback(tmp_path, monkeypatch) -> None:
    """`detect --set scoreboard.enabled=true` falls back to audio-only."""
    import wave

    import numpy as np

    from cricket_highlight_pipeline.cli import main

    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"

    def fake_run(cmd, **kwargs):
        if "-print_format" in cmd:
            payload = {
                "streams": [
                    {"codec_type": "video", "codec_name": "h264", "width": 1280,
                     "height": 720, "avg_frame_rate": "30/1", "duration": "60.0"},
                    {"codec_type": "audio", "codec_name": "aac",
                     "sample_rate": "48000"},
                ],
                "format": {"duration": "60.0", "format_name": "mp4"},
            }
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout=json.dumps(payload), stderr=""
            )
        target = cmd[-1]
        if str(target).endswith(".wav"):
            sr = 16000
            n = 60 * sr
            t = np.arange(n) / sr
            samples = 0.05 * np.sin(2 * np.pi * 440 * t)
            samples[25 * sr:35 * sr] = 0.9 * np.sin(2 * np.pi * 880 * t[25 * sr:35 * sr])
            pcm = (samples * 32767).astype(np.int16)
            with wave.open(str(target), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(pcm.tobytes())
        else:
            open(target, "wb").write(b"fake")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    # The fallback must not depend on the real environment: tesseract
    # may or may not be installed on the machine running the suite,
    # so force the stack to report itself unavailable here.
    monkeypatch.setattr(
        "cricket_highlight_pipeline.cli.dependencies_available",
        lambda: (False, "missing: tesseract binary on PATH"),
    )
    fake_bin = ("/usr/bin/ffmpeg", "/usr/bin/ffprobe")
    for target in (
        "cricket_highlight_pipeline.cli.check_ffmpeg",
        "cricket_highlight_pipeline.ingestion.check_ffmpeg",
    ):
        monkeypatch.setattr(target, lambda: fake_bin)
    monkeypatch.setattr(
        "cricket_highlight_pipeline.ingestion.run_command", fake_run
    )
    code = main([
        "detect", "--input", str(video), "--output-dir", str(out),
        "--set", "scoreboard.enabled=true",
    ])
    assert code == 0  # no crash: audio-only fallback
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["scoreboard"]["enabled"] is True
    assert summary["scoreboard"]["available"] is False
    assert "missing" in summary["scoreboard"]["reason"]
    assert summary["scoreboard"]["events"] == 0
    assert summary["selection"]["events_total"] == 1  # audio peak only
    assert any("Scoreboard requested but unavailable" in n
               for n in summary["notes"])
