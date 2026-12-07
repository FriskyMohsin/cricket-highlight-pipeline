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
  sampling is plenty and 5x faster on slow CPUs. Measured OCR
  cost: ~0.25s/frame, so a 4-hour match costs ~1h of OCR at 1s
  sampling but ~12 min at 5s.

## 9:16 framing — read this before rendering vertical

The vertical crop is centred on `reframe.focus_x` (default 0.5).
A scoreboard bug anchored at the left edge of a 16:9 broadcast
frame is **cropped out** of the 9:16 output at `focus_x=0.5` —
in the first controlled run only the tail `ov)` of the bug
survived the crop, while the 16:9 output showed the full bug.
The comparison run (`runs/2026-12-07-ocr-focusx/`, frames
`frame_fx0.5.jpg` / `frame_fx0.2.jpg`) shows the trade-off
directly: at `focus_x=0.2` the bug reads `56/4 (32.1 ov)` fully
legible, but the right side of the action is lost. Pick per match,
not per clip — the config is global. Scoreboard *detection* is
unaffected — OCR runs on the source frame, not the crop.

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

> **Install note (2026-12-07, this VM):** the default apt mirror
> stalled `apt-get update` twice (5+ min, zero output); the azure
> mirror worked in 25 s (`apt-get update` then picks it up
> automatically once the lists exist). Tesseract 5.3.4 installed
> cleanly after that.
>
> **Tesseract does NOT survive a VM replacement** — it is
> installed via apt into `/usr/bin`, which is wiped when the
> runtime replaces the VM (observed 2026-12-07: the binary and
> the apt lists were both gone the next session). After a
> replacement, re-run `apt-get update` + `apt-get install -y
> tesseract-ocr` (the cell's own boot replay may restore it
> first — it holds the apt lock while it runs, so wait for it
> to finish rather than forcing the lock). The pipeline itself
> is unaffected: without the binary it warns once and runs
> audio-only.

Whisper notes from the first controlled test (cached `base` model,
4 CPUs): 20s of Roman Urdu voiceover transcribed in ~4.5s
(~4.4x realtime), language detected `ur` (prob 1.0), accurate
output — **in Urdu script, not Roman Urdu**. If captions must read
as Roman Urdu, that is a transliteration step the pipeline does
not do yet. Tone-only audio (no speech) produces zero segments
and captions are skipped cleanly with a warning, no empty SRT.

OCR notes from the first live run (2026-12-07, stand-in bug):
120/120 frames parsed (100%), one boundary event (`SIX! 262/4`)
from the scripted +6 jump, ~0.25 s/frame on this VM — raise
`sample_every_s` on long matches. Percentile mode is a different
beast from mean+std: `audio.percentile=90` put the threshold at
1.000 (normalised), keeping only the loudest slivers (6 raw → 2
kept, 34.5 s vs 3 → 3, 51.0 s). It only fits when loud moments
are rare (<10% of the match); with frequent cheers it cuts too
much, and at threshold 1.000 with 0 peaks you have hit its cliff
— lower the percentile.

## The stand-in video

No real match video existed in this environment until 2026-12-07, so
early runs use a synthetic broadcast-style 120 s video built by
`scripts/make_standin_match.py` (`--out /tmp/chp-bench/match.mp4`;
`/tmp` is wiped between sessions, so regenerate it before a run).
It carries a drawn scoreboard bug (256/4 → 262/4 at 60 s) and
scripted crowd cheers, so expected results are known in advance.
Real footage arrived 2026-12-07 (IND v PAK T20 World Cup 2026
highlights, 20:24) — see `runs/2026-12-07-pak-ind-2026/` and its
`real-footage-findings.md`. Stand-in results are baselines only;
never present them as real-footage findings.

## Runs

- `runs/2026-12-07-broadcast-standin/` — first controlled run on
  the stand-in (audio-only; tesseract not installed yet).
  Baseline only: **not** real footage.
- `runs/2026-12-07-ocr-focusx/` — same stand-in with
  `--scoreboard` (first live OCR: 120/120 parsed, 1 boundary
  event) plus the `focus_x` 0.5 vs 0.2 frame comparison.
- `runs/2026-12-07-standin-ocr/` — re-verification after a VM
  replacement wiped tesseract: reinstalled 5.3.4, OCR again
  120/120 with the same `SIX! 262/4` event. This run also found
  and fixed a real bug: relative `--out-dir` broke `render`
  (concat list held relative clip paths — now written absolute).
- `runs/2026-12-07-pak-ind-2026/` — **first real-footage run**
  (IND v PAK, T20 World Cup 2026 highlights, 20:24). Audio-only
  audit (`--sweep --scoreboard`, tesseract missing at run time):
  sweep NOT flat (k 1.0/1.2/1.5/1.8 -> 164/139/161.5/58.5 s),
  base k=1.2 -> 12 clips, 139.0 s, target met. Full findings in
  `real-footage-findings.md`: intro-sting false positives, default
  ROI parses 0% (score is a bottom strip, not a top-left bug),
  bottom strip full parses 45% but bowler figures ("0-14") create
  phantom wickets, center strip parses 22% cleaner. Real-match
  results belong in a new dated directory, with the same report
  shape, so runs stay comparable.
