"""Tests for audio peak detection using synthetic WAV files."""

from __future__ import annotations

import math
import wave

import numpy as np
import pytest

from cricket_highlight_pipeline.detectors.audio_peaks import (
    detect_peaks,
    merge_events,
    read_wav_mono,
    window_energies,
)


def write_wav(path, samples: np.ndarray, sample_rate: int = 16000) -> None:
    """Write float samples in [-1, 1] to a 16-bit mono WAV file."""
    pcm = np.clip(samples, -1.0, 1.0)
    pcm16 = (pcm * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm16.tobytes())


def make_audio(duration_s: float = 10.0, sample_rate: int = 16000,
               burst: tuple[float, float] | None = None) -> np.ndarray:
    """Quiet background tone with an optional loud burst (start, end)."""
    n = int(duration_s * sample_rate)
    t = np.arange(n) / sample_rate
    samples = 0.05 * np.sin(2 * np.pi * 220 * t)  # quiet background
    if burst is not None:
        start, end = burst
        mask = (t >= start) & (t < end)
        samples = samples.copy()
        samples[mask] = 0.9 * np.sin(2 * np.pi * 440 * t[mask])
    return samples.astype(np.float32)


def test_loud_burst_detected(tmp_path) -> None:
    """A loud burst in the middle of quiet audio is found as a peak."""
    wav_path = tmp_path / "burst.wav"
    write_wav(wav_path, make_audio(burst=(4.0, 6.0)))
    events = detect_peaks(wav_path, window_s=0.5, threshold_k=1.5)
    assert len(events) == 1
    event = events[0]
    # The burst spans 4-6s; the detected event must cover most of it.
    assert event.start <= 4.5
    assert event.end >= 5.5
    assert event.score > 0.9


def test_silence_has_no_peaks(tmp_path) -> None:
    """Pure silence produces no events."""
    wav_path = tmp_path / "silence.wav"
    write_wav(wav_path, np.zeros(16000 * 5, dtype=np.float32))
    assert detect_peaks(wav_path) == []


def test_quiet_tone_has_no_peaks(tmp_path) -> None:
    """Steady quiet audio with no burst produces no events."""
    wav_path = tmp_path / "quiet.wav"
    write_wav(wav_path, make_audio())
    assert detect_peaks(wav_path) == []


def test_percentile_threshold(tmp_path) -> None:
    """The percentile threshold mode also finds the burst."""
    wav_path = tmp_path / "burst.wav"
    write_wav(wav_path, make_audio(burst=(2.0, 3.0)))
    events = detect_peaks(wav_path, window_s=0.5, percentile=90.0)
    assert len(events) >= 1
    assert any(e.start <= 2.5 <= e.end for e in events)


def test_two_bursts_merge_when_close(tmp_path) -> None:
    """Two bursts within merge_gap become one event."""
    wav_path = tmp_path / "two.wav"
    samples = make_audio(duration_s=10.0)
    t = np.arange(len(samples)) / 16000
    for start, end in ((2.0, 2.5), (3.0, 3.5)):
        mask = (t >= start) & (t < end)
        samples[mask] = 0.9 * np.sin(2 * np.pi * 440 * t[mask])
    write_wav(wav_path, samples)
    events = detect_peaks(wav_path, window_s=0.5, merge_gap_s=2.0)
    assert len(events) == 1
    assert events[0].start <= 2.5
    assert events[0].end >= 3.0


def test_missing_wav_raises(tmp_path) -> None:
    """A missing WAV file is a clear error."""
    with pytest.raises(ValueError, match="not found"):
        detect_peaks(tmp_path / "nope.wav")


def test_read_wav_mono(tmp_path) -> None:
    """WAV reading returns normalised samples and the sample rate."""
    wav_path = tmp_path / "tone.wav"
    write_wav(wav_path, make_audio(duration_s=1.0))
    samples, sample_rate = read_wav_mono(wav_path)
    assert sample_rate == 16000
    assert len(samples) == 16000
    assert samples.dtype == np.float32
    assert float(np.max(np.abs(samples))) <= 1.0


def test_window_energies() -> None:
    """RMS energy windows tile the audio and reflect loudness."""
    sample_rate = 16000
    samples = np.zeros(sample_rate * 2, dtype=np.float32)
    samples[sample_rate:] = 1.0  # second half at full scale
    energies, window_s = window_energies(samples, sample_rate, window_s=0.5)
    assert window_s == 0.5
    assert len(energies) == 4
    assert energies[0] == pytest.approx(0.0)
    assert energies[2] == pytest.approx(1.0)
    assert energies[3] == pytest.approx(1.0)


def test_merge_events_gap() -> None:
    """merge_events joins close events and keeps the best score."""
    from cricket_highlight_pipeline.detectors.audio_peaks import AudioEvent

    events = [
        AudioEvent(start=1.0, end=2.0, score=0.6),
        AudioEvent(start=3.0, end=4.0, score=0.9),
        AudioEvent(start=10.0, end=11.0, score=0.7),
    ]
    merged = merge_events(events, merge_gap_s=2.0)
    assert len(merged) == 2
    assert merged[0].start == 1.0
    assert merged[0].end == 4.0
    assert merged[0].score == 0.9
    assert merged[1].start == 10.0
