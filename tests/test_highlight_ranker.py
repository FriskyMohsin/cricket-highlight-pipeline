"""Tests for highlight ranking, merging, padding and duration control."""

from __future__ import annotations

import pytest

from cricket_highlight_pipeline.selection.highlight_ranker import (
    CandidateEvent,
    build_timeline,
    merge_candidates,
    score_event,
    select_clips,
)


def _event(start: float, end: float, score: float = 0.8, label: str = "peak",
           source: str = "audio_peak") -> CandidateEvent:
    return CandidateEvent(
        start=start, end=end, score=score, label=label,
        source=source, event_type=source,
    )


def test_padding_applied() -> None:
    """Pre/post padding extends each clip around its event."""
    clips = merge_candidates(
        [_event(10.0, 12.0)],
        merge_gap_s=5.0, pre_pad_s=3.0, post_pad_s=4.0,
    )
    assert len(clips) == 1
    assert clips[0].start == 7.0
    assert clips[0].end == 16.0


def test_padding_clamped_at_zero() -> None:
    """Padding never produces a negative clip start."""
    clips = merge_candidates(
        [_event(1.0, 2.0)],
        merge_gap_s=5.0, pre_pad_s=3.0, post_pad_s=4.0,
    )
    assert clips[0].start == 0.0


def test_nearby_events_merge() -> None:
    """Events whose padded windows are close merge into one clip."""
    clips = merge_candidates(
        [_event(10.0, 12.0), _event(15.0, 17.0)],
        merge_gap_s=5.0, pre_pad_s=3.0, post_pad_s=4.0,
    )
    # Padded: 7-16 and 12-21 -> overlap, so one clip 7-21.
    assert len(clips) == 1
    assert clips[0].start == 7.0
    assert clips[0].end == 21.0
    assert len(clips[0].events) == 2
    assert clips[0].score == 0.8


def test_distant_events_stay_separate() -> None:
    """Events far apart produce separate clips."""
    clips = merge_candidates(
        [_event(10.0, 12.0), _event(60.0, 62.0)],
        merge_gap_s=5.0, pre_pad_s=3.0, post_pad_s=4.0,
    )
    assert len(clips) == 2
    assert clips[0].start == 7.0
    assert clips[1].start == 57.0


def test_merged_clip_keeps_best_score_and_label() -> None:
    """The merged clip keeps the highest event score and its label."""
    clips = merge_candidates(
        [
            _event(10.0, 12.0, score=0.5, label="quiet"),
            _event(14.0, 16.0, score=0.95, label="SIX!",
             source="scoreboard"),
        ],
        merge_gap_s=5.0, pre_pad_s=3.0, post_pad_s=4.0,
    )
    assert len(clips) == 1
    assert clips[0].score == 0.95
    assert clips[0].label == "SIX!"


def test_video_duration_clamps_clips() -> None:
    """Clips never extend past the end of the video."""
    clips = merge_candidates(
        [_event(95.0, 98.0)],
        merge_gap_s=5.0, pre_pad_s=3.0, post_pad_s=10.0,
        video_duration_s=100.0,
    )
    assert clips[0].end == 100.0


def test_score_event_weights() -> None:
    """Scoreboard wickets outrank plain audio peaks; audio uses its score."""
    wicket = _event(10, 12, score=0.9, label="Wicket!", source="scoreboard")
    wicket.event_type = "wicket"
    assert score_event(wicket) == 1.0
    audio = _event(10, 12, score=0.4)
    assert score_event(audio) == pytest.approx(0.4)


def test_select_clips_respects_max_duration() -> None:
    """Selection never exceeds the target max (once the minimum is met)."""
    clips = merge_candidates(
        [_event(float(i * 20), float(i * 20 + 5), score=0.9 - i * 0.05)
         for i in range(10)],
        merge_gap_s=0.0, pre_pad_s=0.0, post_pad_s=0.0,
    )
    selected = select_clips(
        clips, target_min_s=10.0, target_max_s=20.0, max_clips=12
    )
    total = sum(c.duration for c in selected)
    assert total <= 20.0
    assert total >= 10.0


def test_select_clips_respects_max_clips() -> None:
    """Selection never exceeds the clip cap."""
    clips = merge_candidates(
        [_event(float(i * 20), float(i * 20 + 2), score=0.9)
         for i in range(20)],
        merge_gap_s=0.0, pre_pad_s=0.0, post_pad_s=0.0,
    )
    selected = select_clips(
        clips, target_min_s=5.0, target_max_s=300.0, max_clips=4
    )
    assert len(selected) == 4


def test_select_prefers_high_score_density() -> None:
    """Short, high-score clips beat long, low-score ones."""
    clips = merge_candidates(
        [
            _event(0.0, 30.0, score=0.3, label="long-boring"),
            _event(100.0, 102.0, score=0.95, label="short-hot"),
        ],
        merge_gap_s=0.0, pre_pad_s=0.0, post_pad_s=0.0,
    )
    selected = select_clips(
        clips, target_min_s=2.0, target_max_s=10.0, max_clips=12
    )
    assert len(selected) == 1
    assert selected[0].label == "short-hot"


def test_empty_input_builds_empty_timeline() -> None:
    """No events -> a valid, empty timeline."""
    timeline = build_timeline([], source="match.mp4")
    assert timeline["version"] == 1
    assert timeline["source"] == "match.mp4"
    assert timeline["clips"] == []
    assert timeline["total_duration_s"] == 0.0


def test_timeline_schema() -> None:
    """A built timeline has the documented shape."""
    timeline = build_timeline(
        [_event(10.0, 12.0, score=0.9, label="SIX!")],
        source="match.mp4",
        target_min_s=5.0,
        target_max_s=30.0,
    )
    assert timeline["target_duration_s"] == 17.5
    assert len(timeline["clips"]) == 1
    clip = timeline["clips"][0]
    assert clip["id"] == "clip_01"
    assert clip["start"] == 7.0
    assert clip["end"] == 16.0
    assert clip["duration"] == 9.0
    assert clip["label"] == "SIX!"
    assert clip["events"][0]["source"] == "audio_peak"
