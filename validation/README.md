# Real-footage validation

How to validate the pipeline on an actual match recording, and what
the first controlled run found.

## Run it (one command)

```bash
python scripts/audit_footage.py \
  --video media/match.mp4 \
  --out-dir validation/runs/2026-12-07-match \
  --config examples/config.real_sample.yaml \
  --sweep --scoreboard
```

What it does, in order:

1. `ingest` → `detect` (base config) → `validate`
2. Threshold sweep (`audio.threshold_k` 1.0 / 1.2 / 1.5 / 1.8,
   `window_s` 0.5) — one `detect` per value, stats tabulated from
   each `summary.json`
3. `edit` + `render` for `16:9` (`standard`) and `9:16` (`vertical`)
   from the same timeline, `transforms.zoompan` off
4. ffprobe + `loudnorm` audit of both outputs, frame grabs at 25%
   and 75% for a visual framing check
5. Writes `report.json` + `report.md` in the output directory

Inspect `base/summary.json`, `base/events.json` and
`base/timeline.json` first. If you hand-edit `timeline.json`, run
`cricket-highlights validate --input media/match.mp4 --output-dir
<out>/base` again before `edit`/`render` — bad edits fail loudly
there instead of as ffmpeg errors mid-extraction.

## Tuning knobs that matter on real footage

- `audio.threshold_k` — the sweep tells you how sensitive the reel
  is to it. On clean, loud crowd audio the whole 1.0–1.8 range can
  give identical results; on graded real crowd noise it decides
  what counts as a moment.
- `audio.percentile` (e.g. `90`) — an alternative to `threshold_k`
  when the noise floor drifts across a long match.
- `selection.pre_pad_s` / `post_pad_s` — real highlight pacing:
  too tight and the shot's context is cut; too loose and the reel
  fills with dead air. Check the clip boundaries in the frame grabs.
- `selection.target_min_s` / `target_max_s` — the top-up pass may
  slightly exceed `target_max_s` to reach `target_min_s`; if a
  sparse match cannot reach the target even with scoreboard events,
  lower `target_min_s` instead of forcing more peaks.
- `scoreboard.sample_every_s` — the score changes slowly; 5s
  sampling is plenty and 5x faster on slow CPUs.

## 9:16 framing — read this before rendering vertical

The vertical crop is centred on `reframe.focus_x` (default 0.5).
A scoreboard bug anchored at the left edge of a 16:9 broadcast
frame is **cropped out** of the 9:16 output at `focus_x=0.5` —
in the first controlled run only the tail `ov)` of the bug
survived the crop, while the 16:9 output showed the full bug.
If the bug must stay visible in vertical, move `focus_x` toward
it (e.g. `0.2` for a left bug) and accept losing the opposite
side of the action. Scoreboard *detection* is unaffected — OCR
runs on the source frame, not the crop.

## Optional extras — install & verify

```bash
pip install -e ".[cv]"        # opencv + pytesseract
sudo apt install tesseract-ocr # the binary pytesseract calls
pip install -e ".[whisper]"    # faster-whisper (pins av>=11,<14:
                               # av 14+ removed the metadata_errors
                               # kwarg faster-whisper 1.2.x passes)
```

Verify with: `python -c "import cv2, pytesseract"`,
`tesseract --version`, and a `detect` run with
`--set scoreboard.enabled=true`. Without the binary the pipeline
warns once and continues audio-only — never a crash.

Whisper notes from the first controlled test (cached `base` model,
4 CPUs): 20s of Roman Urdu voiceover transcribed in ~4.5s
(~4.4x realtime), language detected `ur` (prob 1.0), accurate
output — **in Urdu script, not Roman Urdu**. If captions must read
as Roman Urdu, that is a transliteration step the pipeline does
not do yet. Tone-only audio (no speech) produces zero segments
and captions are skipped cleanly with a warning, no empty SRT.

## Runs

- `runs/2026-12-07-broadcast-standin/` — first controlled run on
  a synthetic broadcast-style 120s video (drawn scoreboard bug,
  scripted crowd bursts). Baseline only: **not** real footage.
  Real-match results belong in a new dated directory, with the
  same report shape, so runs stay comparable.
