"""Scoreboard detection via OpenCV ROI + Tesseract OCR.

The detector samples frames from the video, crops the configured
scoreboard region of interest (ROI), runs OCR on it, and parses scores
such as ``"123/4"`` plus overs. State changes between samples are
turned into events:

* **boundary** — score jumps by 4 or 6 runs between samples
* **wicket** — wicket count increases
* **milestone** — team total crosses a 50-run milestone
* **score_jump** — any other notable run increase

Both OpenCV and Tesseract are *optional*. If either is unavailable the
detector logs a warning and returns an empty event list — it never
crashes the pipeline. Install the extras with::

    pip install -e ".[cv]"

and make sure the ``tesseract`` binary is on PATH.
"""

from __future__ import annotations

import logging
import math
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

try:  # Optional heavy dependencies — guarded imports.
    import cv2  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]

try:
    import pytesseract  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    pytesseract = None  # type: ignore[assignment]

# "123/4" or "123-4" with an optional overs suffix like "(12.3 ov)".
# Runs allow up to 4 digits: Test/first-class totals can pass 999.
SCORE_RE = re.compile(r"(?P<runs>\d{1,4})\s*[/\-]\s*(?P<wickets>\d{1,2})")
# Overs only count when parenthesised "(12.3)" or marked "12.3 ov" —
# a bare number after the score (e.g. a batsman's "87") is NOT overs.
# Up to 3 digits: Test innings can run past 100 overs.
OVERS_RE = re.compile(
    r"(?:\(\s*(?P<overs>\d{1,3}(?:\.\d)?)\s*\)"
    r"|(?P<overs2>\d{1,3}(?:\.\d)?)\s*(?:ov|overs))"
)

EVENT_WEIGHTS = {
    "wicket": 1.0,
    "boundary": 0.9,
    "milestone": 0.8,
    "score_jump": 0.6,
}


@dataclass
class ScoreState:
    """A parsed scoreboard reading at one point in time."""

    time_s: float
    runs: int
    wickets: int
    overs: float | None = None
    raw_text: str = ""
    confidence: float = 0.5

    def to_dict(self) -> dict:
        """Return the state as a plain dict."""
        return {
            "time_s": round(self.time_s, 3),
            "runs": self.runs,
            "wickets": self.wickets,
            "overs": self.overs,
            "raw_text": self.raw_text,
            "confidence": round(self.confidence, 3),
        }


@dataclass
class ScoreboardEvent:
    """One detected scoreboard state change."""

    start: float
    end: float
    score: float  # 0..1, derived from the event type weight
    label: str
    source: str = "scoreboard"
    event_type: str = "score_jump"
    runs_before: int | None = None
    runs_after: int | None = None
    wickets_before: int | None = None
    wickets_after: int | None = None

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
            "runs_before": self.runs_before,
            "runs_after": self.runs_after,
            "wickets_before": self.wickets_before,
            "wickets_after": self.wickets_after,
        }


def dependencies_available() -> tuple[bool, str]:
    """Check whether the optional CV/OCR stack is usable.

    Returns:
        ``(available, reason)`` — ``reason`` explains what is missing.
    """
    missing: list[str] = []
    if cv2 is None:
        missing.append("opencv-python-headless (pip install -e '.[cv]')")
    if pytesseract is None:
        missing.append("pytesseract (pip install -e '.[cv]')")
    if shutil.which("tesseract") is None:
        missing.append("tesseract binary on PATH")
    if missing:
        return False, "missing: " + ", ".join(missing)
    return True, "ok"


def parse_score_text(text: str) -> tuple[int, int, float | None] | None:
    """Parse a scoreboard OCR string into ``(runs, wickets, overs)``.

    Returns ``None`` when no ``runs/wickets`` pattern is found.
    """
    if not text:
        return None
    match = SCORE_RE.search(text)
    if match is None:
        return None
    runs = int(match.group("runs"))
    wickets = int(match.group("wickets"))
    if wickets > 10:
        # An innings has at most 10 wickets. A "runs-wickets" pair with
        # more than 10 wickets is bowler figures, not the team total
        # (e.g. "NAWAZ 0-14" on a real broadcast strip parses as (0, 14)
        # and used to become a phantom "Wicket! 0/14" event).
        return None
    overs_match = OVERS_RE.search(text[match.end():])
    overs = None
    if overs_match is not None:
        raw = overs_match.group("overs") or overs_match.group("overs2")
        overs = float(raw) if raw is not None else None
    return runs, wickets, overs


def detect_state_changes(
    states: list[ScoreState],
    *,
    event_window_s: float = 3.0,
) -> list[ScoreboardEvent]:
    """Turn a time-ordered list of score states into change events.

    Args:
        states: Score readings sorted by ``time_s``.
        event_window_s: Length of the event window placed around the
            detected change.

    Returns:
        List of :class:`ScoreboardEvent`, sorted by start time.
    """
    events: list[ScoreboardEvent] = []
    previous: ScoreState | None = None
    for state in states:
        if previous is None:
            previous = state
            continue
        runs_delta = state.runs - previous.runs
        wickets_delta = state.wickets - previous.wickets

        if runs_delta < 0 or wickets_delta < 0:
            # In a continuous innings runs and wickets never decrease.
            # A drop means an OCR misread (e.g. a dropped leading
            # digit: 120-2 read as 7/3) or a highlights cut to another
            # passage of play. Either way no real event can be inferred
            # across it, so resync on the new state without emitting.
            previous = state
            continue

        # Plausibility cap, scaled by the gap between samples. In live
        # play one ball takes ~20 s and scores at most 7 runs (6 + a
        # no-ball/wide), with at most one wicket. A bigger jump across
        # a short gap is a misread or a cut, not a moment.
        gap_s = state.time_s - previous.time_s
        balls = max(1, math.ceil(gap_s / 20.0))
        if runs_delta > 7 * balls:
            previous = state
            continue
        if wickets_delta > balls:
            previous = state
            continue
        if wickets_delta > 0 and runs_delta > 2 * balls:
            # A wicket falls on one ball: at most a couple of runs can
            # be scored on that ball (typically 0). A wicket plus a big
            # run jump is a misread state, not a wicket ball.
            previous = state
            continue

        event_type: str | None = None
        label = ""
        if wickets_delta > 0:
            event_type = "wicket"
            label = f"Wicket! {state.runs}/{state.wickets}"
        elif runs_delta in (4, 6):
            event_type = "boundary"
            label = f"{'SIX' if runs_delta == 6 else 'FOUR'}! {state.runs}/{state.wickets}"
        elif runs_delta > 0 and (state.runs // 50) > (previous.runs // 50):
            event_type = "milestone"
            label = f"Milestone: {state.runs} runs"
        elif runs_delta >= 2:
            event_type = "score_jump"
            label = f"+{runs_delta} runs — {state.runs}/{state.wickets}"

        if event_type is not None:
            half = event_window_s / 2.0
            events.append(
                ScoreboardEvent(
                    start=max(0.0, state.time_s - half),
                    end=state.time_s + half,
                    score=EVENT_WEIGHTS[event_type],
                    label=label,
                    event_type=event_type,
                    runs_before=previous.runs,
                    runs_after=state.runs,
                    wickets_before=previous.wickets,
                    wickets_after=state.wickets,
                )
            )
        previous = state
    return events


def _ocr_frame(frame, roi: tuple[int, int, int, int], lang: str) -> str:
    """Crop the ROI from a frame, pre-process it and run Tesseract."""
    x1, y1, x2, y2 = roi
    crop = frame[y1:y2, x1:x2]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    upscale = cv2.resize(binary, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
    return str(
        pytesseract.image_to_string(upscale, lang=lang, config="--psm 6")
    )


def detect_scoreboard_events(
    video_path: str | Path,
    *,
    roi: tuple[float, float, float, float] = (0.02, 0.02, 0.45, 0.15),
    sample_every_s: float = 1.0,
    ocr_lang: str = "eng",
    tesseract_cmd: str = "tesseract",
    max_samples: int = 14400,
) -> list[ScoreboardEvent]:
    """Detect scoreboard events in a video via ROI + OCR.

    Args:
        video_path: Source video.
        roi: Relative ROI ``(left, top, right, bottom)`` as fractions of
            frame width/height.
        sample_every_s: How often to sample a frame for OCR.
        ocr_lang: Tesseract language.
        tesseract_cmd: Path/name of the tesseract binary.
        max_samples: Safety cap on sampled frames (default covers ~4h
            at 1s sampling; for longer matches raise ``sample_every_s``
            instead — the score changes slowly, 5s sampling is plenty
            and 5x faster on slow CPUs).

    Returns:
        List of scoreboard events. Returns ``[]`` (with a warning) when
        the CV/OCR stack is unavailable.
    """
    available, reason = dependencies_available()
    if not available:
        logger.warning(
            "Scoreboard detection disabled — %s. "
            "Falling back to audio-only detection.",
            reason,
        )
        return []

    if tesseract_cmd != "tesseract":
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    video = Path(video_path)
    if not video.exists():
        logger.warning("Scoreboard detection: video not found: %s", video)
        return []

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        logger.warning("Scoreboard detection: could not open video: %s", video)
        return []

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    frame_step = max(1, int(round(sample_every_s * fps)))
    x1 = int(roi[0] * width)
    y1 = int(roi[1] * height)
    x2 = max(x1 + 1, int(roi[2] * width))
    y2 = max(y1 + 1, int(roi[3] * height))

    states: list[ScoreState] = []
    frame_idx = 0
    samples = 0
    try:
        while samples < max_samples:
            ok = cap.grab()
            if not ok:
                break
            if frame_idx % frame_step == 0:
                ok, frame = cap.retrieve()
                if not ok or frame is None:
                    break
                time_s = frame_idx / fps
                try:
                    text = _ocr_frame(frame, (x1, y1, x2, y2), ocr_lang)
                except Exception as exc:  # OCR failure on one frame is not fatal
                    logger.debug("OCR failed at %.1fs: %s", time_s, exc)
                    frame_idx += 1
                    samples += 1
                    continue
                parsed = parse_score_text(text)
                if parsed is not None:
                    runs, wickets, overs = parsed
                    states.append(
                        ScoreState(
                            time_s=time_s,
                            runs=runs,
                            wickets=wickets,
                            overs=overs,
                            raw_text=text.strip().replace("\n", " "),
                        )
                    )
                samples += 1
            frame_idx += 1
    finally:
        cap.release()

    logger.info(
        "Scoreboard detection: %d frames sampled, %d score states parsed",
        samples,
        len(states),
    )
    if samples > 0 and not states:
        logger.warning(
            "Scoreboard detection: %d frames sampled but no score parsed "
            "— check scoreboard.roi %s actually shows the score bug, "
            "and that tesseract reads the broadcast font (try a larger "
            "ROI or ocr_lang). Falling back to audio-only events.",
            samples,
            roi,
        )
    return detect_state_changes(states)
