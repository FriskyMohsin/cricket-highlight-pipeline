"""Audio excitement-peak detection.

Reads a mono WAV file with the standard-library ``wave`` module, computes
RMS energy in configurable windows with numpy, normalises the energy
series, and picks peaks with a data-driven threshold. Peaks that are
close together are merged into single events. Only numpy is required.
"""

from __future__ import annotations

import logging
import math
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

EVENT_TYPE_AUDIO_PEAK = "audio_peak"


@dataclass
class AudioEvent:
    """One detected high-energy audio event."""

    start: float
    end: float
    score: float  # 0..1 normalised excitement score
    label: str = "crowd excitement"
    source: str = EVENT_TYPE_AUDIO_PEAK
    peak_energy: float = 0.0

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
            "peak_energy": round(self.peak_energy, 4),
        }


def read_wav_mono(path: str | Path) -> tuple[np.ndarray, int]:
    """Read a WAV file and return ``(samples, sample_rate)``.

    Multi-channel files are averaged down to mono; 8/16/24/32-bit PCM
    samples are normalised to float32 in ``[-1, 1]``.

    Raises:
        ValueError: If the file is not a readable WAV.
    """
    wav_path = Path(path)
    if not wav_path.exists():
        raise ValueError(f"WAV file not found: {wav_path}")
    with wave.open(str(wav_path), "rb") as wav:
        n_channels = wav.getnchannels()
        sample_width = wav.getsampwidth()
        sample_rate = wav.getframerate()
        n_frames = wav.getnframes()
        raw = wav.readframes(n_frames)

    if sample_width == 1:
        data = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
        data = (data - 128.0) / 128.0
    elif sample_width == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sample_width == 3:
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = arr[:, 0] | (arr[:, 1] << 8) | (arr[:, 2] << 16)
        values = np.where(values >= (1 << 23), values - (1 << 24), values)
        data = values.astype(np.float32) / float(1 << 23)
    elif sample_width == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:  # pragma: no cover - unusual sample widths
        raise ValueError(f"Unsupported WAV sample width: {sample_width} bytes")

    if n_channels > 1:
        data = data.reshape(-1, n_channels).mean(axis=1)
    return data.astype(np.float32), sample_rate


def window_energies(
    samples: np.ndarray,
    sample_rate: int,
    window_s: float,
) -> tuple[np.ndarray, float]:
    """Compute RMS energy per window.

    Returns:
        ``(energies, window_seconds)`` where ``energies[i]`` is the RMS of
        window ``i`` and windows tile the audio without overlap.
    """
    if window_s <= 0:
        raise ValueError("window_s must be > 0")
    window_samples = max(1, int(round(window_s * sample_rate)))
    n_windows = max(1, math.ceil(len(samples) / window_samples))
    padded = np.zeros(n_windows * window_samples, dtype=np.float32)
    padded[: len(samples)] = samples
    frames = padded.reshape(n_windows, window_samples)
    energies = np.sqrt(np.mean(frames ** 2, axis=1))
    return energies, window_s


def _normalise(energies: np.ndarray) -> np.ndarray:
    """Min-max normalise energies to 0..1 (all-zero input stays zero)."""
    peak = float(np.max(energies)) if energies.size else 0.0
    if peak <= 0:
        return np.zeros_like(energies)
    return energies / peak


@dataclass
class AudioDetectionStats:
    """Per-run statistics for one audio peak-detection pass.

    These feed the run summary (``summary.json``) so detection can be
    tuned on real footage without re-reading the audio.
    """

    window_s: float = 0.5
    threshold: float = 0.0
    threshold_mode: str = "mean+std"  # "mean+std" | "percentile"
    n_windows: int = 0
    raw_peaks: int = 0       # contiguous above-threshold runs, pre-merge
    merged_events: int = 0   # after merging nearby peaks
    kept_events: int = 0     # after the min_peak_s filter
    filtered_short: int = 0  # merged - kept

    def to_dict(self) -> dict:
        """Return the stats as a plain dict (JSON-safe)."""
        return {
            "window_s": self.window_s,
            "threshold": round(self.threshold, 4),
            "threshold_mode": self.threshold_mode,
            "n_windows": self.n_windows,
            "raw_peaks": self.raw_peaks,
            "merged_events": self.merged_events,
            "kept_events": self.kept_events,
            "filtered_short": self.filtered_short,
        }


def detect_peaks(
    wav_path: str | Path,
    *,
    window_s: float = 0.5,
    threshold_k: float = 1.5,
    percentile: float | None = None,
    merge_gap_s: float = 2.0,
    min_peak_s: float = 0.5,
) -> list[AudioEvent]:
    """Detect high-energy moments in a mono WAV file.

    Args:
        wav_path: Path to the WAV file (mono 16 kHz recommended).
        window_s: RMS window length in seconds.
        threshold_k: Peak threshold as ``mean + threshold_k * std`` of the
            window energies. Ignored when ``percentile`` is set.
        percentile: Alternative threshold — the given percentile (0-100) of
            the window energies. Overrides the mean+std rule.
        merge_gap_s: Peaks separated by less than this are merged.
        min_peak_s: Drop merged events shorter than this.

    Returns:
        List of :class:`AudioEvent`, sorted by start time.
    """
    events, _stats = detect_peaks_with_stats(
        wav_path,
        window_s=window_s,
        threshold_k=threshold_k,
        percentile=percentile,
        merge_gap_s=merge_gap_s,
        min_peak_s=min_peak_s,
    )
    return events


def detect_peaks_with_stats(
    wav_path: str | Path,
    *,
    window_s: float = 0.5,
    threshold_k: float = 1.5,
    percentile: float | None = None,
    merge_gap_s: float = 2.0,
    min_peak_s: float = 0.5,
) -> tuple[list[AudioEvent], AudioDetectionStats]:
    """Detect high-energy moments and return detection statistics.

    Same behaviour as :func:`detect_peaks`, plus an
    :class:`AudioDetectionStats` record (raw/merged/kept counts and the
    effective threshold) for the run summary and tuning.
    """
    stats = AudioDetectionStats(window_s=window_s)
    samples, sample_rate = read_wav_mono(wav_path)
    if samples.size == 0:
        logger.warning("Empty audio file: %s", wav_path)
        return [], stats

    energies, _ = window_energies(samples, sample_rate, window_s)
    normalised = _normalise(energies)
    stats.n_windows = len(energies)

    if percentile is not None:
        threshold = float(np.percentile(normalised, percentile))
        stats.threshold_mode = "percentile"
    else:
        threshold = float(np.mean(normalised) + threshold_k * np.std(normalised))
        stats.threshold_mode = "mean+std"
    stats.threshold = threshold
    if threshold >= 1.0:
        # No window stands out from the rest (flat/steady audio) —
        # there is nothing to call a peak.
        logger.info("Audio has no standout windows (threshold=%.3f) — no peaks",
                    threshold)
        return [], stats
    threshold = max(threshold, 0.05)
    logger.info(
        "Audio peak threshold: %.3f (mean=%.3f, std=%.3f, windows=%d)",
        threshold,
        float(np.mean(normalised)),
        float(np.std(normalised)),
        len(energies),
    )

    # Contiguous runs of windows above threshold become candidate peaks.
    above = normalised >= threshold
    events: list[AudioEvent] = []
    start_idx: int | None = None
    for i, is_above in enumerate(above):
        if is_above and start_idx is None:
            start_idx = i
        elif not is_above and start_idx is not None:
            events.append(_make_event(start_idx, i - 1, normalised, window_s))
            start_idx = None
    if start_idx is not None:
        events.append(_make_event(start_idx, len(above) - 1, normalised, window_s))
    stats.raw_peaks = len(events)

    merged = merge_events(events, merge_gap_s=merge_gap_s)
    stats.merged_events = len(merged)
    kept = [e for e in merged if e.duration >= min_peak_s]
    stats.kept_events = len(kept)
    stats.filtered_short = len(merged) - len(kept)
    logger.info(
        "Audio detection: %d raw peaks -> %d merged -> %d kept "
        "(threshold=%.3f, min_peak_s=%.2f)",
        len(events),
        len(merged),
        len(kept),
        threshold,
        min_peak_s,
    )
    return kept, stats


def _make_event(
    start_idx: int,
    end_idx: int,
    normalised: np.ndarray,
    window_s: float,
) -> AudioEvent:
    """Build an AudioEvent from a run of above-threshold windows."""
    peak = float(np.max(normalised[start_idx : end_idx + 1]))
    return AudioEvent(
        start=start_idx * window_s,
        end=(end_idx + 1) * window_s,
        score=peak,
        peak_energy=peak,
    )


def merge_events(
    events: list[AudioEvent],
    merge_gap_s: float = 2.0,
) -> list[AudioEvent]:
    """Merge events whose gap is smaller than ``merge_gap_s``.

    The merged event spans the full range and keeps the highest score.
    """
    if not events:
        return []
    ordered = sorted(events, key=lambda e: e.start)
    merged: list[AudioEvent] = [ordered[0]]
    for event in ordered[1:]:
        current = merged[-1]
        if event.start - current.end <= merge_gap_s:
            merged[-1] = AudioEvent(
                start=current.start,
                end=max(current.end, event.end),
                score=max(current.score, event.score),
                label=current.label,
                source=current.source,
                peak_energy=max(current.peak_energy, event.peak_energy),
            )
        else:
            merged.append(event)
    return merged
