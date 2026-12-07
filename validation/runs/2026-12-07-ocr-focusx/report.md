# Real-footage validation — match.mp4

Source video: `match.mp4` (120.064s)
Base config: `/home/hatch/workspace/cricket-highlight-pipeline/examples/config.real_sample.yaml`

## Base detection (real_sample preset)

- Raw peaks: 3, merged: 3, kept: 3 (0 short dropped)
- Threshold: 0.6404 (mean+std)
- Selection: 4 events -> 3 merged clips -> 3 selected, 52.5s total (target 120-180s, below target)

## Scoreboard OCR

- Enabled: True, available: True
- Events: 1
- Note: ok

## Threshold sweep

| threshold_k | window_s | raw | merged | kept | events | clips | total_s | target |
|---|---|---|---|---|---|---|---|---|
| 1.0 | 0.5 | 3 | 3 | 3 | 3 | 3 | 51.0 | below |
| 1.2 | 0.5 | 3 | 3 | 3 | 3 | 3 | 51.0 | below |
| 1.5 | 0.5 | 3 | 3 | 3 | 3 | 3 | 51.0 | below |
| 1.8 | 0.5 | 3 | 3 | 3 | 3 | 3 | 51.0 | below |

## Rendered outputs

- `highlights_16x9.mp4`: 1280x720, 52.678s, h264/aac, loudness -15.96 LUFS (TP -5.09 dBTP, LRA 16.7)
- `highlights_9x16.mp4`: 720x1280, 52.678s, h264/aac, loudness -15.96 LUFS (TP -5.09 dBTP, LRA 16.7)

## Observations

- Stand-in note: see report header — only claim 'real footage' when the source video is an actual match recording.
- Frame grabs in frames/<output>/ at 25% and 75% for a visual 9:16 framing check (scoreboard bug / action in frame).

## Additional observations (this run, 2026-12-07 — first live OCR run)

- **Scoreboard OCR — 120/120 frames parsed (100%).** Tesseract
  5.3.4 (installed this run via the azure apt mirror — the default
  mirror stalled twice before) read every sampled frame cleanly on
  the synthetic bug. **1 scoreboard event: boundary "SIX! 262/4"
  at 58.5–61.5s** — exactly the scripted +6 jump at 60s. It merged
  into clip 2, extending it 66.0 → 67.5s (total reel 51.0 → 52.5s):
  no new clip, but the moment is now *labelled* with the score
  instead of plain "crowd excitement". OCR cost on this VM: ~31s
  for the whole detect incl. 120 OCR calls (~0.25s/frame) — a
  4-hour match at 1s sampling would take ~1h, so raise
  `sample_every_s` (5s is plenty) on long matches.
- **Audio vs scoreboard:** audio-only and audio+OCR agree on all 3
  cheers; OCR adds precision (labels + a score-change moment audio
  cannot see) rather than new clips here. On real footage the
  scoreboard's value is the moments with NO crowd spike (quiet
  milestones, a soft single that brings up 50) — untested until a
  real match runs through.
- **Percentile mode behaves very differently (checked separately):**
  `audio.percentile=90` put the threshold at 1.000 (normalised) —
  the top 10% of windows are all peak burst windows — so only the
  loudest slivers counted: 6 raw peaks → 2 merged → 2 kept,
  34.5s, vs mean+std's 3 → 3 → 3, 51.0s. Percentile only fits
  when loud moments are rare (<10% of the match); with frequent
  cheers it cuts too much. Cliff edge: if the printed threshold
  hits 1.000 and 0 peaks come back, lower the percentile.
- **9:16 focus_x comparison (frames saved in this directory):**
  `frame_fx0.5.jpg` shows only the tail `ov)` of the bug;
  `frame_fx0.2.jpg` shows `56/4 (32.1 ov)` fully legible (only the
  `PAK 2` prefix is cut). The trade-off is real: 0.2 keeps a
  left-anchored bug but loses the right side of the action. Pick
  per match, not per clip — the config is global (a per-clip
  focus override would be a future improvement, not built yet).
- **Loudness:** both outputs -15.96 LUFS (target -16), TP -5.09
  dBTP — loudnorm on target again.
- **Still NOT real footage:** no real match video exists in this
  environment (re-searched this run). Everything above is the
  stand-in; real-footage false positives (ads, studio talk,
  non-event crowd noise) and missed boundaries/wickets remain
  unmeasured until a real recording is supplied.
