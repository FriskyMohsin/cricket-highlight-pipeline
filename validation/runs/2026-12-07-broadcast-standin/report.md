# Real-footage validation — match.mp4

Source video: `match.mp4` (120.064s)
Base config: `/home/hatch/workspace/cricket-highlight-pipeline/examples/config.real_sample.yaml`

## Base detection (real_sample preset)

- Raw peaks: 3, merged: 3, kept: 3 (0 short dropped)
- Threshold: 0.641 (mean+std)
- Selection: 3 events -> 3 merged clips -> 3 selected, 51.0s total (target 120-180s, below target)

## Threshold sweep

| threshold_k | window_s | raw | merged | kept | events | clips | total_s | target |
|---|---|---|---|---|---|---|---|---|
| 1.0 | 0.5 | 3 | 3 | 3 | 3 | 3 | 51.0 | below |
| 1.2 | 0.5 | 3 | 3 | 3 | 3 | 3 | 51.0 | below |
| 1.5 | 0.5 | 3 | 3 | 3 | 3 | 3 | 51.0 | below |
| 1.8 | 0.5 | 3 | 3 | 3 | 3 | 3 | 50.5 | below |

## Rendered outputs

- `highlights_16x9.mp4`: 1280x720, 51.173s, h264/aac, loudness -15.97 LUFS (TP -5.09 dBTP, LRA 17.6)
- `highlights_9x16.mp4`: 720x1280, 51.173s, h264/aac, loudness -15.97 LUFS (TP -5.09 dBTP, LRA 17.6)

## Observations

- Stand-in note: see report header — only claim 'real footage' when the source video is an actual match recording.
- Frame grabs in frames/<output>/ at 25% and 75% for a visual 9:16 framing check (scoreboard bug / action in frame).

## Additional observations (this run, 2026-12-07)

- **Detection — all 3 scripted cheers found, no false positives.**
  Bursts at 20–26s (SIX), 55–60s (WICKET), 85–95s (FOUR) → clips
  16–32s, 51–66s, 81–101s (pre_pad 4s / post_pad 6s applied).
  The quiet 100–110s "ad-break" stretch produced no peak.
  The 0.3s blip at 40s produced no peak either — but it sat below
  the threshold anyway, so the `min_peak_s` filter itself was NOT
  exercised by this stand-in.
- **Sweep — threshold_k is insensitive here:** k = 1.0 / 1.2 / 1.5 /
  1.8 all give the same 3 peaks (thresholds 0.57–0.85 all sit
  between the quiet bed ~0.05 and the bursts ~0.9). On real graded
  crowd noise expect k to matter; on clean loud audio it does not.
- **Below target is a property of the stand-in, not a failure:**
  51.0s vs the 120–180s target — only 3 moments exist in 120s of
  test footage. A real match has far more moments; the top-up pass
  + scoreboard events fill the reel there.
- **9:16 framing (visually checked):** at `focus_x=0.5` the
  left-anchored scoreboard bug is cropped out of the vertical
  output — only the tail `ov)` is visible in both frame grabs —
  while the 16:9 output shows the full `PAK 256/4 (32.1 ov)` bug.
  Move `focus_x` toward the bug (e.g. 0.2) if it must stay visible.
- **Loudness:** both outputs measure -15.97 LUFS (target -16),
  TP -5.09 dBTP, LRA 17.6 — loudnorm is doing its job.
- **Scoreboard OCR:** tesseract binary NOT installable on this VM
  (apt lists empty; `apt-get update` stalled >5 min on two
  attempts, though the archive answers HEAD via proxy).
  Live-verified instead: (a) fallback — `scoreboard.enabled=true`
  warns once and continues audio-only, exit 0; (b) ROI crop on
  real frames is clean white-on-black text, exactly what Tesseract
  wants; (c) `parse_score_text` reads the drawn strings live
  (`256/4 (32.1 ov)` → 256/4, 32.1 ov). The +6 jump at 60s
  (256→262) would yield a boundary event once the binary exists.
- **Whisper:** cached `base` model, 20s Roman Urdu voiceover →
  4.5s transcribe (~4.4x realtime), language `ur` prob 1.0,
  accurate output in **Urdu script, not Roman Urdu**.
  Tone-only audio → zero segments, captions skipped cleanly with
  a warning, no empty SRT. FIXED this run: fresh
  `pip install -e ".[whisper]"` resolved av 19.0.2, which crashes
  every transcription (`metadata_errors` removed in PyAV 14);
  `pyproject.toml` now pins `av>=11,<14` (regression test in
  `tests/test_packaging.py`).
