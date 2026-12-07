"""Run diagnostics: a concise per-run summary for tuning on real footage.

After ``detect`` (or ``run``) the pipeline writes ``summary.json`` next
to ``events.json`` / ``timeline.json`` and prints the same block to the
console::

    ---- Highlight run summary ----
    Source: match.mp4 (3600.0s)
    Audio: 7200 windows, threshold 0.747 (mean+std)
           18 raw peaks -> 12 merged -> 11 kept (1 short dropped)
    Scoreboard: disabled (audio-only)
    Selection: 11 events -> 8 merged clips -> 6 selected, 132.0s total
               (target 120-180s) OK
    Notes:
     - ...

The notes call out the edge cases that matter when tuning:
too few events to reach ``target_min_s``, heavy merging, or a
scoreboard stack that fell back to audio-only.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from .detectors.audio_peaks import AudioDetectionStats

logger = logging.getLogger(__name__)

SUMMARY_VERSION = 1


@dataclass
class RunSummary:
    """Structured summary of one detect/run pass."""

    source: str = ""
    video_duration_s: float | None = None
    audio: AudioDetectionStats | None = None
    scoreboard_enabled: bool = False
    scoreboard_available: bool = False
    scoreboard_reason: str = ""
    scoreboard_events: int = 0
    events_total: int = 0
    merged_clips: int = 0
    selected_clips: int = 0
    total_duration_s: float = 0.0
    target_min_s: float = 120.0
    target_max_s: float = 180.0
    notes: list[str] = field(default_factory=list)

    @property
    def target_met(self) -> bool:
        """True when the reel length lands inside the target window."""
        return self.target_min_s <= self.total_duration_s <= self.target_max_s

    @property
    def merge_ratio(self) -> float:
        """Events per merged clip (0 when nothing merged)."""
        if self.merged_clips == 0:
            return 0.0
        return self.events_total / self.merged_clips

    @property
    def heavy_merging(self) -> bool:
        """True when events collapse heavily (3+ events per clip)."""
        return self.merged_clips > 0 and self.merge_ratio >= 3.0

    def to_dict(self) -> dict:
        """Return the summary as a plain dict (JSON-safe)."""
        return {
            "version": SUMMARY_VERSION,
            "source": self.source,
            "video_duration_s": self.video_duration_s,
            "audio": self.audio.to_dict() if self.audio else None,
            "scoreboard": {
                "enabled": self.scoreboard_enabled,
                "available": self.scoreboard_available,
                "reason": self.scoreboard_reason,
                "events": self.scoreboard_events,
            },
            "selection": {
                "events_total": self.events_total,
                "merged_clips": self.merged_clips,
                "selected_clips": self.selected_clips,
                "total_duration_s": round(self.total_duration_s, 3),
                "target_min_s": self.target_min_s,
                "target_max_s": self.target_max_s,
                "target_met": self.target_met,
                "merge_ratio": round(self.merge_ratio, 2),
                "heavy_merging": self.heavy_merging,
            },
            "notes": list(self.notes),
        }

    def format_text(self) -> str:
        """Render the summary as a concise human-readable block."""
        lines = ["---- Highlight run summary ----"]
        duration = (
            f"{self.video_duration_s:.1f}s"
            if self.video_duration_s is not None
            else "unknown"
        )
        lines.append(f"Source: {self.source} ({duration})")
        if self.audio is not None:
            lines.append(
                f"Audio: {self.audio.n_windows} windows, "
                f"threshold {self.audio.threshold:.3f} "
                f"({self.audio.threshold_mode})"
            )
            lines.append(
                f"       {self.audio.raw_peaks} raw peaks -> "
                f"{self.audio.merged_events} merged -> "
                f"{self.audio.kept_events} kept "
                f"({self.audio.filtered_short} short dropped)"
            )
        else:
            lines.append("Audio: not run")
        if self.scoreboard_enabled:
            status = (
                "available"
                if self.scoreboard_available
                else f"unavailable ({self.scoreboard_reason})"
            )
            lines.append(
                f"Scoreboard: enabled, {status}, "
                f"{self.scoreboard_events} events"
            )
        else:
            lines.append("Scoreboard: disabled (audio-only)")
        verdict = "OK" if self.target_met else "BELOW TARGET"
        lines.append(
            f"Selection: {self.events_total} events -> "
            f"{self.merged_clips} merged clips -> "
            f"{self.selected_clips} selected, "
            f"{self.total_duration_s:.1f}s total "
            f"(target {self.target_min_s:.0f}-{self.target_max_s:.0f}s) {verdict}"
        )
        if self.notes:
            lines.append("Notes:")
            lines.extend(f" - {note}" for note in self.notes)
        return "\n".join(lines)


def build_run_summary(
    timeline: dict,
    *,
    source: str,
    video_duration_s: float | None = None,
    audio_stats: AudioDetectionStats | None = None,
    scoreboard_enabled: bool = False,
    scoreboard_available: bool = False,
    scoreboard_reason: str = "",
    scoreboard_events: int = 0,
    target_min_s: float = 120.0,
    target_max_s: float = 180.0,
) -> RunSummary:
    """Assemble a :class:`RunSummary` from a timeline and detection info.

    Args:
        timeline: Timeline dict as produced by ``build_timeline``.
        source: Source video file name.
        video_duration_s: Total video length (None for audio-only input).
        audio_stats: Stats from :func:`detect_peaks_with_stats`.
        scoreboard_enabled / scoreboard_available / scoreboard_reason:
            Scoreboard configuration and fallback state.
        scoreboard_events: Number of scoreboard events found.
        target_min_s / target_max_s: Configured target reel window.

    Returns:
        A populated :class:`RunSummary` with tuning notes attached.
    """
    total = float(timeline.get("total_duration_s", 0.0))
    summary = RunSummary(
        source=source,
        video_duration_s=video_duration_s,
        audio=audio_stats,
        scoreboard_enabled=scoreboard_enabled,
        scoreboard_available=scoreboard_available,
        scoreboard_reason=scoreboard_reason,
        scoreboard_events=scoreboard_events,
        events_total=int(timeline.get("events_total", 0)),
        merged_clips=int(timeline.get("merged_clips", 0)),
        selected_clips=len(timeline.get("clips", [])),
        total_duration_s=total,
        target_min_s=target_min_s,
        target_max_s=target_max_s,
    )

    notes: list[str] = []
    if summary.events_total == 0:
        notes.append(
            "No events detected at all — lower audio.threshold_k "
            "(or set audio.percentile ~90), enable scoreboard detection, "
            "or check the audio track is not silent."
        )
    elif total < summary.target_min_s:
        short_by = summary.target_min_s - total
        notes.append(
            f"Too few events to reach target_min_s: reel is {short_by:.0f}s "
            f"short — lower audio.threshold_k, widen selection.pre_pad_s / "
            f"post_pad_s, enable scoreboard detection, or lower "
            f"selection.target_min_s."
        )
    if summary.heavy_merging:
        notes.append(
            f"Heavy merging: {summary.events_total} events collapsed into "
            f"{summary.merged_clips} clips "
            f"(ratio {summary.merge_ratio:.1f}) — raise "
            f"audio.merge_gap_s / selection.merge_gap_s, or raise "
            f"audio.threshold_k to keep only the strongest peaks."
        )
    if summary.audio is not None and summary.audio.filtered_short > 0:
        notes.append(
            f"{summary.audio.filtered_short} peak(s) dropped as too short "
            f"(< audio.min_peak_s) — lower min_peak_s to keep them."
        )
    if scoreboard_enabled and not scoreboard_available:
        notes.append(
            f"Scoreboard requested but unavailable "
            f"({scoreboard_reason}) — running audio-only. Install the "
            f"extras with: pip install -e \".[cv]\" + tesseract binary."
        )
    if summary.events_total > 0 and summary.selected_clips == 0:
        notes.append(
            "Events found but no clips selected — check "
            "selection.max_clips and the target duration window."
        )
    summary.notes = notes
    return summary


def write_summary(summary: RunSummary, path: str | Path) -> Path:
    """Write a summary to ``summary.json`` and return its path."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary.to_dict(), indent=2), encoding="utf-8")
    logger.info("Wrote run summary -> %s", out)
    return out
