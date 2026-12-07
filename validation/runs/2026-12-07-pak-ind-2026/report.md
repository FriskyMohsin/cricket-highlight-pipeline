# Real-footage validation — pak-vs-ind-2026-highlights.mp4

Source video: `pak-vs-ind-2026-highlights.mp4` (1223.874s)
Base config: `/home/hatch/workspace/cricket-highlight-pipeline/examples/config.real_sample.yaml`

## Base detection (real_sample preset)

- Raw peaks: 59, merged: 43, kept: 43 (0 short dropped)
- Threshold: 0.8496 (mean+std)
- Selection: 43 events -> 22 merged clips -> 12 selected, 139.0s total (target 120-180s, OK)

## Scoreboard OCR

- Enabled: True, available: False
- Events: 0
- Note: missing: tesseract binary on PATH

## Threshold sweep

| threshold_k | window_s | raw | merged | kept | events | clips | total_s | target |
|---|---|---|---|---|---|---|---|---|
| 1.0 | 0.5 | 108 | 61 | 61 | 61 | 11 | 164.0 | OK |
| 1.2 | 0.5 | 59 | 43 | 43 | 43 | 12 | 139.0 | OK |
| 1.5 | 0.5 | 24 | 19 | 19 | 19 | 11 | 161.5 | OK |
| 1.8 | 0.5 | 6 | 6 | 6 | 6 | 5 | 58.5 | below |

## Rendered outputs

- `highlights_16x9.mp4`: 1280x720, 139.045s, h264/aac, loudness -16.29 LUFS (TP -4.47 dBTP, LRA 3.7)
- `highlights_9x16.mp4`: 720x1280, 139.045s, h264/aac, loudness -16.29 LUFS (TP -4.47 dBTP, LRA 3.7)

## Observations

- Stand-in note: see report header — only claim 'real footage' when the source video is an actual match recording.
- Frame grabs in frames/<output>/ at 25% and 75% for a visual 9:16 framing check (scoreboard bug / action in frame).
