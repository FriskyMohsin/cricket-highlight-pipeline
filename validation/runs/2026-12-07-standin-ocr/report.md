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

## Additional observations (this run, 2026-12-07 — re-verification after VM replacement)

- **Tesseract had to be reinstalled:** the runtime replaced the VM
  between sessions, wiping the apt-installed binary and the apt
  lists. The cell's boot replay held the apt lock for ~13 min
  (lists grew 98M → 231M while it ran) — waited it out, never
  forced the lock. After it cleared: `apt-get update &&
  apt-get install -y tesseract-ocr` → 5.3.4 again.
- **OCR re-verified: 120/120 frames parsed (100%)**, boundary
  event `SIX! 262/4` at 58.5–61.5s again — identical to the
  previous run. Audio+OCR reel 52.5s vs 51.0s audio-only.
- **REAL BUG FOUND + FIXED by this run:** the first audit attempt
  failed at render — ffmpeg could not open the clips
  ("Impossible to open '.../edit-16x9/validation/runs/.../clips/
  clip_01.mp4'"). Root cause: `build_concat_list` wrote clip
  paths as given; with a RELATIVE `--out-dir` the concat file
  held relative paths, and ffmpeg's concat demuxer resolves
  those against the list file's own directory — doubling the
  prefix. All earlier runs used absolute `/tmp` out-dirs, so
  the bug never fired. Fix: `build_concat_list` now writes
  absolute paths (`Path.resolve()`), with a regression test
  (`test_build_concat_list_resolves_relative_paths`). Re-ran
  the audit: both renders succeeded.
- **Outputs:** 16:9 1280×720, 9:16 720×1280, both 52.678s,
  h264/aac, loudness -15.96 LUFS (TP -5.09 dBTP, LRA 16.7).
- **Still NOT real footage:** no real match video exists in this
  environment (re-searched this run). Real false positives,
  missed wickets and OCR reliability on real graphics remain
  unmeasured.
