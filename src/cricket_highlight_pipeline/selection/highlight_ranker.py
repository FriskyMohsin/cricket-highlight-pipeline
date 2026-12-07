"""Highlight curation: score candidate events, merge overlapping
intervals, apply pre/post-event padding, and greedily select clips so
the final reel hits a configurable target duration.

Output artifact: ``timeline.json``::

    {
      "version": 1,
      "source": "match.mp4",
      "target_duration_s": 150,
      "total_duration_s": 148.5,
      "clips": [
        {"id": "clip_01", "start": 12.0, "end": 24.5, "duration": 12.5,
         "score": 0.92, "label": "SIX! 123/4",
         "events": [{"start": ..., "end": ..., "score": ..., ...}]}
      ]
    }
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

TIMELINE_VERSION = 1

# Event-type weights used when an event has no explicit score.
DEFAULT_EVENT_WEIGHTS = {
    "wicket": 1.0,
    "boundary": 0.9,
    "milestone": 0.8,
    "score_jump": 0.6,
    "audio_peak": 0.7,
}


@dataclass
class CandidateEvent:
    """A normalised detection event, whatever its source."""

    start: float
    end: float
    score: float
    label: str
    source: str = "audio_peak"
    event_type: str = "audio_peak"

    @property
    def duration(self) -> float:
        """Event length in seconds."""
        return self.end - self.start

    def to_dict(self) -> dict:
        """Return the event as a plain dict (JSON-safe)."""
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration": round(self.duration, 3),
            "score": round(self.score, 4),
            "label": self.label,
            "source": self.source,
            "event_type": self.event_type,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CandidateEvent":
        """Build an event from a dict (as produced by the detectors)."""
        return cls(
            start=float(data["start"]),
            end=float(data["end"]),
            score=float(data.get("score", 0.5)),
            label=str(data.get("label", data.get("event_type", "event"))),
            source=str(data.get("source", "audio_peak")),
            event_type=str(
                data.get("event_type", data.get("source", "audio_peak"))
            ),
        )


@dataclass
class Clip:
    """One selected highlight clip in the final timeline."""

    clip_id: str
    start: float
    end: float
    score: float
    label: str
    events: list[CandidateEvent] = field(default_factory=list)

    @property
    def duration(self) -> float:
        """Clip length in seconds."""
        return self.end - self.start

    def to_dict(self) -> dict:
        """Return the clip as a plain dict (JSON-safe)."""
        return {
            "id": self.clip_id,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration": round(self.duration, 3),
            "score": round(self.score, 4),
            "label": self.label,
            "events": [e.to_dict() for e in self.events],
        }


def score_event(
    event: CandidateEvent,
    *,
    weight_audio: float = 1.0,
    weight_event: float = 1.5,
) -> float:
    """Compute a weighted excitement score for one event.

    Audio peaks contribute their raw score times ``weight_audio``;
    scoreboard events contribute their type weight times
    ``weight_event``. The result is normalised to roughly 0..1.
    """
    if event.source == "scoreboard":
        base = DEFAULT_EVENT_WEIGHTS.get(event.event_type, 0.6)
        return min(1.0, base * weight_event / 1.5)
    return min(1.0, event.score * weight_audio)


def merge_candidates(
    events: list[CandidateEvent],
    *,
    merge_gap_s: float = 5.0,
    pre_pad_s: float = 3.0,
    post_pad_s: float = 4.0,
    video_duration_s: float | None = None,
) -> list[Clip]:
    """Merge nearby events into padded clips.

    Events are padded (lead-in before, tail-out after), then any padded
    windows closer than ``merge_gap_s`` are merged into one clip. Clips
    are clamped to ``[0, video_duration_s]`` when the duration is known.

    Args:
        events: Candidate events (any order).
        merge_gap_s: Merge windows closer than this many seconds.
        pre_pad_s: Seconds of lead-in before each event.
        post_pad_s: Seconds of tail-out after each event.
        video_duration_s: Total video length; clips are clamped to it.

    Returns:
        Clips sorted by start time, each scored by its best event.
    """
    if not events:
        return []
    padded: list[tuple[float, float, CandidateEvent]] = []
    for event in events:
        start = max(0.0, event.start - pre_pad_s)
        end = event.end + post_pad_s
        if video_duration_s is not None:
            end = min(end, video_duration_s)
        if end > start:
            padded.append((start, end, event))
    padded.sort(key=lambda item: item[0])

    clips: list[Clip] = []
    for start, end, event in padded:
        if clips and start - clips[-1].end <= merge_gap_s:
            previous = clips[-1]
            previous.end = max(previous.end, end)
            previous.events.append(event)
            previous.score = max(previous.score, event.score)
            if event.score >= previous.score:
                previous.label = event.label
        else:
            clips.append(
                Clip(
                    clip_id="",
                    start=start,
                    end=end,
                    score=event.score,
                    label=event.label,
                    events=[event],
                )
            )
    for i, clip in enumerate(clips, start=1):
        clip.clip_id = f"clip_{i:02d}"
    return clips


def select_clips(
    clips: list[Clip],
    *,
    target_min_s: float = 120.0,
    target_max_s: float = 180.0,
    max_clips: int = 12,
) -> list[Clip]:
    """Greedily select clips to hit the target total duration.

    Clips are ranked by *score density* (score per second) so short,
    high-excitement moments win over long, low-energy stretches. We
    keep adding the best remaining clip while the total stays within
    ``target_max_s`` and the clip count stays within ``max_clips``.
    If the total is still below ``target_min_s``, lower-density clips
    are added until the minimum is reached or clips run out.

    Args:
        clips: Merged candidate clips.
        target_min_s: Minimum total reel length.
        target_max_s: Maximum total reel length.
        max_clips: Hard cap on the number of clips.

    Returns:
        Selected clips, re-sorted by start time.
    """
    if not clips:
        return []
    ranked = sorted(
        clips,
        key=lambda c: (c.score / max(c.duration, 0.1)),
        reverse=True,
    )
    selected: list[Clip] = []
    total = 0.0
    for clip in ranked:
        if len(selected) >= max_clips:
            break
        if total + clip.duration > target_max_s and total >= target_min_s:
            continue
        if total + clip.duration > target_max_s and total == 0.0:
            # A single clip longer than the max: keep it anyway rather
            # than producing an empty reel.
            selected.append(clip)
            total += clip.duration
            break
        selected.append(clip)
        total += clip.duration
        if total >= target_max_s:
            break
    # Top-up pass: if we are under the minimum, add the best remaining
    # clips even if they push slightly past the target max.
    if total < target_min_s:
        for clip in ranked:
            if clip in selected or len(selected) >= max_clips:
                continue
            selected.append(clip)
            total += clip.duration
            if total >= target_min_s:
                break
    selected.sort(key=lambda c: c.start)
    logger.info(
        "Selected %d clips totalling %.1fs (target %.0f-%.0fs)",
        len(selected),
        total,
        target_min_s,
        target_max_s,
    )
    return selected


def build_timeline(
    events: list[CandidateEvent],
    *,
    source: str,
    target_min_s: float = 120.0,
    target_max_s: float = 180.0,
    max_clips: int = 12,
    pre_pad_s: float = 3.0,
    post_pad_s: float = 4.0,
    merge_gap_s: float = 5.0,
    weight_audio: float = 1.0,
    weight_event: float = 1.5,
    video_duration_s: float | None = None,
) -> dict:
    """Run the full curation pipeline and return a timeline dict.

    Args:
        events: Raw candidate events from the detectors.
        source: Source video file name (recorded in the timeline).
        target_min_s / target_max_s: Desired total reel length.
        max_clips: Hard cap on the number of clips.
        pre_pad_s / post_pad_s: Lead-in / tail-out around each event.
        merge_gap_s: Merge windows closer than this.
        weight_audio / weight_event: Ranking weights.
        video_duration_s: Total video length for clamping.

    Returns:
        Timeline dict matching the schema in the module docstring.
    """
    scored = [
        CandidateEvent(
            start=e.start,
            end=e.end,
            score=score_event(e, weight_audio=weight_audio, weight_event=weight_event),
            label=e.label,
            source=e.source,
            event_type=e.event_type,
        )
        for e in events
    ]
    merged = merge_candidates(
        scored,
        merge_gap_s=merge_gap_s,
        pre_pad_s=pre_pad_s,
        post_pad_s=post_pad_s,
        video_duration_s=video_duration_s,
    )
    selected = select_clips(
        merged,
        target_min_s=target_min_s,
        target_max_s=target_max_s,
        max_clips=max_clips,
    )
    target = (target_min_s + target_max_s) / 2.0
    total = sum(c.duration for c in selected)
    timeline = {
        "version": TIMELINE_VERSION,
        "source": source,
        "target_duration_s": target,
        "total_duration_s": round(total, 3),
        "events_total": len(events),
        "merged_clips": len(merged),
        "selected_clips": len(selected),
        "clips": [c.to_dict() for c in selected],
    }
    logger.info(
        "Timeline: %d events -> %d merged clips -> %d selected "
        "(%.1fs of %.0fs target)",
        len(events),
        len(merged),
        len(selected),
        total,
        target,
    )
    return timeline


def write_timeline(timeline: dict, path: str | Path) -> Path:
    """Write a timeline dict to ``timeline.json`` and return its path."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    logger.info("Wrote timeline (%d clips) -> %s", len(timeline["clips"]), out)
    return out


def load_timeline(path: str | Path) -> dict:
    """Load a timeline dict from a ``timeline.json`` file."""
    timeline = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(timeline, dict) or "clips" not in timeline:
        raise ValueError(f"Invalid timeline file (no 'clips' key): {path}")
    return timeline


def validate_timeline(
    timeline: dict, *, video_duration_s: float | None = None
) -> list[str]:
    """Check a (possibly hand-edited) timeline for common mistakes.

    The ranker always writes valid timelines, but a hand edit can
    introduce problems that only surface later as confusing ffmpeg
    errors. This catches them up front, all at once:

    * no clips at all (e.g. everything deleted by hand)
    * missing / non-numeric ``id`` / ``start`` / ``end``
    * negative start, ``end <= start``, zero/negative duration
    * ``end`` beyond the video duration (when known)
    * duplicate clip ids
    * clips out of chronological order
    * overlapping clips

    Args:
        timeline: Timeline dict as produced by the ranker (or edited).
        video_duration_s: Source video length; out-of-bounds checks
            are skipped when unknown.

    Returns:
        List of human-readable problems (empty when the timeline is
        valid).
    """
    issues: list[str] = []
    clips = timeline.get("clips")
    if not isinstance(clips, list):
        return ["Timeline has no 'clips' list"]
    if not clips:
        return [
            "Timeline has no clips — every clip was removed or the "
            "timeline is empty. Re-run 'detect' or restore a clip."
        ]

    parsed: list[tuple[str, float, float]] = []
    for i, clip in enumerate(clips):
        label = f"clip #{i + 1}"
        if not isinstance(clip, dict):
            issues.append(f"{label}: not an object: {clip!r}")
            continue
        clip_id = clip.get("id")
        if not clip_id:
            issues.append(f"{label}: missing 'id'")
            label = f"clip #{i + 1}"
        else:
            label = f"clip {clip_id!r}"
        try:
            start = float(clip["start"])
            end = float(clip["end"])
        except (KeyError, TypeError, ValueError):
            issues.append(
                f"{label}: needs numeric 'start'/'end': {clip!r}"
            )
            continue
        if not (math.isfinite(start) and math.isfinite(end)):
            issues.append(f"{label}: start/end must be finite numbers")
            continue
        if start < 0:
            issues.append(f"{label}: start is negative ({start})")
        if end <= start:
            issues.append(
                f"{label}: end ({end}) must be after start ({start})"
            )
            continue
        if video_duration_s is not None and end > video_duration_s:
            issues.append(
                f"{label}: end ({end}s) is beyond the video "
                f"({video_duration_s:.1f}s) — trim it to fit"
            )
        parsed.append((str(clip_id), start, end))

    ids = [clip_id for clip_id, _s, _e in parsed]
    for dup in sorted({c for c in ids if ids.count(c) > 1}):
        issues.append(f"Duplicate clip id: {dup!r}")

    ordered = [start for _i, start, _e in parsed]
    if ordered != sorted(ordered):
        issues.append("Clips are not in chronological order")

    for (id_a, _s_a, end_a), (id_b, start_b, _e_b) in zip(
        sorted(parsed, key=lambda c: c[1]),
        sorted(parsed, key=lambda c: c[1])[1:],
    ):
        if start_b < end_a:
            issues.append(
                f"Clips overlap: {id_a!r} ends at {end_a}s but "
                f"{id_b!r} starts at {start_b}s"
            )
    return issues


def validate_timeline_or_raise(
    timeline: dict, *, video_duration_s: float | None = None
) -> None:
    """Validate a timeline, raising ``ValueError`` on the first problem.

    See :func:`validate_timeline` for the checks performed.
    """
    issues = validate_timeline(timeline, video_duration_s=video_duration_s)
    if issues:
        raise ValueError(
            "Invalid timeline:\n - " + "\n - ".join(issues)
        )
