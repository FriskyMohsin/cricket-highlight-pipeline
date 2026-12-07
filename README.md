# Cricket Highlight Compilation & Clipping Pipeline

An automated, open-source pipeline that ingests cricket match footage,
detects the key moments (crowd-excitement audio peaks + scoreboard OCR),
curates them into a **2–3 minute highlight reel**, and renders both
standard **16:9** compilations and vertical **9:16** short-form cuts —
with optional reframing, colour grading, captions and loudness
normalisation.

```
 match.mp4 ──► ingest ──► detect ──► rank ──► edit ──► render ──► highlights_16x9.mp4
   (ffprobe)   (audio.wav)  (events)  (timeline) (clips)   (ffmpeg)  highlights_9x16.mp4
```

## Architecture

```
cricket-highlights run --input match.mp4
        │
        ▼
┌──────────────┐   ffprobe / ffmpeg    ┌──────────────────┐
│ ingestion.py │ ────────────────────► │ metadata.json    │
│  probe + WAV │                       │ audio.wav (16kHz)│
└──────┬───────┘                       └──────────────────┘
       │
       ├─► detectors/audio_peaks.py ──► crowd-excitement events
       │   (numpy RMS windows, mean+k·σ / percentile threshold)
       │
       └─► detectors/scoreboard_cv.py ──► boundary / wicket / milestone
           (optional OpenCV ROI + Tesseract OCR; safe fallback to audio-only)
       │
       ▼
┌──────────────────────────────┐
│ selection/highlight_ranker.py│  score → merge → pad → greedy
│  timeline.json               │  select to 120–180 s target
└──────┬───────────────────────┘
       │
       ▼
┌───────────────────────────────────────┐
│ editing/reframe_and_transform.py      │  cut clips, 16:9→9:16 reframe,
│ editing/captions.py                   │  eq / zoompan / loudnorm / tempo,
│                                       │  Whisper or SRT captions
└──────┬────────────────────────────────┘
       │
       ▼
┌──────────────────────────────┐
│ rendering/compiler.py        │  concat + libx264/AAC, loudnorm,
│  highlights_16x9.mp4         │  fades, consistent bitrate
│  highlights_9x16.mp4         │
└──────────────────────────────┘
```

## Prerequisites

| Requirement | Notes |
|---|---|
| Python **3.10+** | 3.12 tested |
| **ffmpeg** (with ffprobe) | Required at runtime. Ubuntu/Debian: `sudo apt install ffmpeg`; macOS: `brew install ffmpeg`; Windows: static build from [ffmpeg.org](https://ffmpeg.org/download.html) |
| Tesseract OCR | Optional, only for scoreboard detection (`scoreboard.enabled=true`) |
| OpenCV + pytesseract | Optional, `pip install -e ".[cv]"` |
| faster-whisper | Optional, only for Whisper captions, `pip install -e ".[whisper]"` |

## Installation

```bash
git clone https://github.com/FriskyMohsin/cricket-highlight-pipeline.git
cd cricket-highlight-pipeline

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# Core install (numpy + PyYAML)
pip install -e .

# …or from requirements.txt
pip install -r requirements.txt

# Optional extras
pip install -e ".[cv]"          # scoreboard OCR (OpenCV + pytesseract)
pip install -e ".[whisper]"     # Whisper captions (faster-whisper)
pip install -e ".[dev]"         # pytest for the test suite
```

Verify the install:

```bash
cricket-highlights --help
ffmpeg -version | head -1
```

## Quick start

```bash
# Full pipeline, end to end (2–3 min reel, 16:9):
cricket-highlights run --input media/match.mp4 --output-dir output/

# Vertical Shorts/Reels cut (60–90 s) using the example config:
cricket-highlights run --input media/match.mp4 \
    --config examples/config.example.yaml \
    --output-dir output-shorts/
```

## CLI usage

Global flags (work with every subcommand):

```
--config PATH        YAML/JSON config file (default: configs/default.yaml)
--output-dir DIR     where run artifacts are written
--verbose            DEBUG logging
--set section.key=value   override one config value (repeatable)
```

### `ingest` — validate, probe and extract audio

```bash
cricket-highlights ingest --input media/match.mp4 --output-dir output/
# writes output/metadata.json and output/audio.wav (mono 16 kHz)
```

### `detect` — find key moments

```bash
# From a video (extracts audio first if needed):
cricket-highlights detect --input media/match.mp4 --output-dir output/

# Audio-only, from an existing WAV:
cricket-highlights detect --audio output/audio.wav --output-dir output/
# writes output/events.json and output/timeline.json
```

Scoreboard OCR is off by default. Enable it in the config
(`scoreboard.enabled: true`) after installing the `cv` extra.

### `edit` — extract, reframe and transform clips

```bash
cricket-highlights edit --input media/match.mp4 \
    --timeline output/timeline.json --output-dir output/
# writes output/clips/clip_01.mp4, clip_02.mp4, ...
```

Reframing and transforms come from the config: `reframe.aspect`
(`16:9` or `9:16`), `transforms.color_grade`, `transforms.zoompan`,
`transforms.loudnorm`, `transforms.tempo`, and `captions.mode`
(`off` / `whisper` / `srt`). `edit` validates the timeline first
and refuses broken hand edits (see `validate` below).

### `validate` — check a hand-edited timeline

```bash
cricket-highlights validate --input media/match.mp4 --output-dir output/
# "Timeline valid: 6 clips, 2m12s total" — or lists every problem
# (overlaps, out-of-bounds, empty, out-of-order, duplicate ids)
```

### `render` — compile the final video(s)

```bash
cricket-highlights render --clips-dir output/clips --output-dir output/
# writes output/highlights_16x9.mp4 (and highlights_9x16.mp4 when the
# vertical preset is enabled)
```

### `run` — the whole pipeline in one command

```bash
cricket-highlights run --input media/match.mp4 --output-dir output/ \
    --set selection.target_max_s=150 \
    --set render.presets='["standard","vertical"]'
```

## Configuration

Precedence (highest first): **CLI `--set` / flags → `CHP_` env vars →
config file → built-in defaults**.

| Source | Example |
|---|---|
| Config file | `cricket-highlights run --config my.yaml --input match.mp4` |
| Env var | `CHP_TARGET_MAX_S=150 CHP_ASPECT=9:16 cricket-highlights run ...` |
| `.env` file | copy `.env.example` to `.env` and adjust (never commit `.env`) |
| CLI flag | `--set selection.target_max_s=150` |

Key settings (see `configs/default.yaml` for all of them):

| Setting | Default | Meaning |
|---|---|---|
| `audio.window_s` | `0.5` | RMS window for excitement detection |
| `audio.threshold_k` | `1.5` | Peak threshold = mean + k·σ (or use `audio.percentile`) |
| `audio.merge_gap_s` | `2.0` | Merge audio peaks closer than this |
| `scoreboard.enabled` | `false` | Enable OCR scoreboard detection |
| `scoreboard.roi` | `[0.02, 0.02, 0.45, 0.15]` | Relative scoreboard region (left, top, right, bottom) |
| `selection.target_min_s` / `target_max_s` | `120` / `180` | Target reel length |
| `selection.max_clips` | `12` | Clip cap |
| `selection.pre_pad_s` / `post_pad_s` | `3.0` / `4.0` | Lead-in / tail-out around each moment |
| `selection.weight_audio` / `weight_event` | `1.0` / `1.5` | Ranking weights |
| `reframe.aspect` | `16:9` | `16:9` keep, or `9:16` vertical crop |
| `reframe.focus_x` | `0.5` | Horizontal focus of the vertical crop |
| `transforms.color_grade` / `zoompan` / `loudnorm` / `tempo` | `false` / `false` / `true` / `false` | Toggleable transforms |
| `captions.mode` | `off` | `off` / `whisper` / `srt` |
| `render.presets` | `["standard"]` | `standard` and/or `vertical` |
| `render.bitrate` / `audio_bitrate` | `4000k` / `192k` | Output bitrates |

## Real-footage validation & tuning

Synthetic tests prove the code paths; real stadium audio is what
proves the tuning. Run the stages separately on a real recording,
read the summary, tweak, repeat. For the whole pass in one command
(incl. threshold sweep, both aspect renders and a loudness audit),
use the harness — `python scripts/audit_footage.py --video
media/match.mp4 --out-dir validation/runs/<date>-match --sweep
--scoreboard` — and see `validation/README.md` for the runbook.
The first controlled run (broadcast-style stand-in, 2026-12-07)
lives in `validation/runs/2026-12-07-broadcast-standin/`.

### Step-by-step run & audit procedure

```bash
# 1. Ingest — validates the file, probes metadata, extracts audio
cricket-highlights ingest --input media/match.mp4 --output-dir output/sample

# 2. Detect with the real-footage tuning preset
cricket-highlights detect --input media/match.mp4 \
    --config examples/config.real_sample.yaml --output-dir output/sample

# 3. Audit the outputs (in this order)
cat output/sample/summary.json          # counts + tuning notes
python -m json.tool output/sample/events.json | head -80
python -m json.tool output/sample/timeline.json | head -60

# 4. Validate the timeline (catches hand-edit mistakes, see below)
cricket-highlights validate --input media/match.mp4 --output-dir output/sample

# 5. Optionally tweak timeline.json by hand (start/end, delete clips),
#    then validate again before editing
cricket-highlights edit --input media/match.mp4 --output-dir output/sample
cricket-highlights render --output-dir output/sample
```

**What to check in each file:**

* `summary.json` — the numbers that decide tuning: total video
  duration, RMS windows and the effective audio threshold, raw peaks
  → merged → kept events, scoreboard availability/events, and
  selection counts (`events_total` → `merged_clips` →
  `selected_clips`, total reel duration vs the target window). Its
  `notes` call out the edge cases: no events at all, a reel too
  short for `target_min_s`, heavy merging, or a scoreboard stack
  that fell back to audio-only.
* `events.json` — every detected event with `start`, `end`,
  `duration` and `score`. Sanity-check a few timestamps against the
  video (did the cheer at 12:34 actually make the list?).
* `timeline.json` — the curated clips. Check the clip boundaries
  cover the ball + the reaction (pre/post padding), and that no two
  clips overlap. Hand edits are allowed: change `start`/`end`,
  delete whole clip entries — then run `validate` before `edit`.

**Manual-edit rules (`validate` enforces all of them):**

| Mistake | What `validate` says |
|---|---|
| All clips deleted | "Timeline has no clips" |
| Negative `start`, or `end <= start` | Names the clip and the bad values |
| `end` past the video length | "beyond the video (3600.0s) — trim it to fit" |
| Two clips overlapping | Names both clips and the overlap |
| Clips out of chronological order | "Clips are not in chronological order" |
| Duplicate clip `id` | "Duplicate clip id" |

`edit` runs the same check before touching ffmpeg, so a bad edit
fails loudly with every problem listed at once instead of dying
halfway through extraction. `validate` on its own needs no video —
pass `--input` only when you also want the out-of-bounds check.

| What you see | What to change |
|---|---|
| Too few events / reel too short | Lower `audio.threshold_k` (1.2 → 1.0), or set `audio.percentile: 90`; widen `selection.pre_pad_s` / `post_pad_s`; enable scoreboard detection |
| Too many weak events | Raise `audio.threshold_k` (1.2 → 1.8) |
| One cheer split into pieces | Raise `audio.merge_gap_s` |
| Everything merged into 1–2 clips | Lower `audio.merge_gap_s` / `selection.merge_gap_s`, or raise `audio.threshold_k` |
| Reel still short after tuning | Lower `selection.target_min_s` |

### Optional extras — install & verify

Nothing heavy is installed by default. Install only what you need,
then verify with the commands below (no video required for the
checks):

```bash
# Scoreboard OCR: OpenCV + pytesseract + the tesseract binary
pip install -e ".[cv]"
sudo apt install tesseract-ocr        # Ubuntu/Debian
# brew install tesseract              # macOS
python -c "from cricket_highlight_pipeline.detectors.scoreboard_cv import dependencies_available, parse_score_text; print(dependencies_available()); print(parse_score_text('256/4 (32.1 ov)'))"
tesseract --version

# Whisper captions: faster-whisper (CPU, int8 — 'tiny' is fastest)
pip install -e ".[whisper]"
python -c "from faster_whisper import WhisperModel; print('faster-whisper ok')"
```

**Readiness notes (checked in code, not just docs):**

* **Scoreboard OCR** — empty OCR text and non-standard score formats
  are skipped, never crash: only `runs/wickets` strings parse
  (4-digit totals like `1200/5` work; a bare number after the score,
  e.g. a batsman's `87`, is not mistaken for overs). If frames are
  sampled but nothing parses, the detector logs a warning naming the
  ROI so you know to adjust it. For long matches, raise
  `scoreboard.sample_every_s` (5s is plenty — the score changes
  slowly) instead of sampling every second on a slow CPU.
* **Whisper captions** — a missing media file fails with a clear
  error before any model loads; a transcription with no speech
  (silent audio) skips captions with a warning instead of writing
  an empty SRT that would fail at burn-in; an empty user-provided
  SRT is rejected up front. On slow CPUs keep `whisper_model: tiny`
  — larger models are much slower for the same short commentary.
  Measured on 4 CPUs (cached `base` model): 20 s of Roman Urdu
  voiceover transcribed in ~4.5 s (~4.4x realtime), language `ur`
  detected at prob 1.0 — but the output is **Urdu script, not
  Roman Urdu**, so Roman-Urdu captions need a transliteration step
  the pipeline does not do yet. NOTE: `.[whisper]` pins
  `av>=11,<14` — without it pip resolves av 19+ and every
  transcription crashes (`TypeError: ... 'metadata_errors'`).
* **Fallbacks (checked live 2026-12-07 in this environment):**
  `opencv-python-headless` 5.1.0, `pytesseract` and
  `faster-whisper` 1.2.1 are installed, and **`tesseract` 5.3.4 is
  now installed too** (azure apt mirror — the default mirror
  stalled twice). First live OCR run on the stand-in bug: **120/120
  frames parsed (100%)**, one boundary event (`SIX! 262/4`) from
  the scripted +6 score jump, ~0.25 s/frame. Before the binary
  existed, `scoreboard.enabled: true` warned once (`missing:
  tesseract binary on PATH`) and fell back to audio-only without
  crashing (exit 0, same 3 audio events) — that fallback path is
  still the behaviour when the binary is absent. The ROI crop
  itself was verified visually on real frames — clean
  white-on-black scoreboard text, exactly what Tesseract wants.

**Vertical (9:16) framing:** `reframe.focus_x` (0.0 left → 1.0 right,
0.5 centre) places the crop window; the pitch is usually central, so
0.5 is right most of the time. **But a scoreboard bug anchored at the
left edge of the 16:9 frame is cropped out of the vertical output at
`focus_x=0.5`** — in the first controlled run only the tail `ov)` of
the bug survived the crop, while the 16:9 output showed the full bug.
If the bug must stay visible in vertical, move `focus_x` toward it
(e.g. `0.2` for a left bug) and accept losing the opposite side of
the action. Scoreboard *detection* is unaffected — OCR runs on the
source frame, not the crop. `selection.pre_pad_s` / `post_pad_s`
also frame the action — the lead-in keeps the bowler's run-up and the
tail-out keeps the crowd reaction inside the vertical cut.
`transforms.zoompan` stays **off by default**: it is extremely slow
in software (a 17 s clip took 9+ minutes on a small VM) — enable it
only on fast hardware after testing it.

**9:16 + loudnorm + captions safety:** these three compose as
separate ffmpeg passes, so they cannot conflict — extraction applies
the crop/scale video filter plus the loudnorm audio filter, and
caption burn-in runs afterwards as its own pass with the `subtitles`
filter (margin kept clear of the scoreboard/action area). Verified
by test: 9:16 extraction with loudnorm and an SRT burn-in produces
a 720×1280 captioned clip, and both render presets compile cleanly.

### Tweaking the timeline by hand

`detect`/`run` write `timeline.json` — edit the clip `start`/`end`
values (or delete clips) and re-run only the later stages:

```bash
cricket-highlights validate --input media/match.mp4 --output-dir output/
cricket-highlights edit --input media/match.mp4 --output-dir output/
cricket-highlights render --output-dir output/
```

## Outputs

```
output/
├── metadata.json            # ffprobe metadata for the source video
├── audio.wav                # mono 16 kHz audio used for detection
├── events.json              # every detected event with scores
├── timeline.json            # curated clips (edit this to tweak the reel)
├── summary.json             # per-run diagnostic summary (tuning)
├── captions.srt             # when captions.mode is whisper/srt
├── clips/
│   ├── clip_01.mp4
│   └── clip_02.mp4
├── highlights_16x9.mp4      # standard compilation (1280x720)
├── highlights_9x16.mp4      # vertical cut (720x1280), when enabled
└── pipeline.log             # per-run log
```

## How detection works

* **Audio peaks** — the WAV is sliced into RMS windows; windows above
  `mean + k·σ` (or a percentile) of the energy series are peaks.
  Nearby peaks merge, short ones are dropped. Cheers, commentary
  spikes and bat/ball impacts all show up as energy bursts.
* **Scoreboard OCR** — frames are sampled, the configured ROI is
  cropped and OCR'd; scores like `123/4` are parsed and changes
  between samples become events: +4/+6 runs → boundary, wicket count
  up → wicket, crossing a 50-run mark → milestone. If OpenCV or
  Tesseract is missing, this detector logs a warning and the pipeline
  continues with audio-only detection.
* **Ranking** — each event is scored (audio excitement + event-type
  weight), padded, merged with neighbours, then clips are selected
  greedily by score-per-second until the target duration is met.

## Tests

```bash
pip install -e ".[dev]"
pytest -q
```

The suite covers config parsing/validation, timeline ranking and
merging, hand-edited timeline validation, CLI argument validation,
audio peak detection on synthetic WAVs, ffmpeg command construction
(mocked subprocess), run-summary diagnostics, scoreboard OCR
parsing/fallback behaviour, caption edge cases, and the 9:16 +
loudnorm + captions combination.

## Disclaimer — copyright & rights compliance

This tool is a **general-purpose video processing pipeline**. It does
**not** include any match footage, and it does not download or
circumvent the rights of any broadcaster.

* Only process footage **you own, filmed yourself, or have a licence
  / written permission to use**.
* Do **not** use this pipeline on broadcast or streamed cricket
  footage (TV, OTT, YouTube, etc.) without the rights holder's
  permission — doing so may infringe copyright and the terms of the
  source platform.
* Short-form uploads to YouTube Shorts / Instagram Reels / TikTok are
  subject to each platform's copyright and content policies; you are
  responsible for ensuring your uploads comply.
* The authors accept no liability for misuse of this software.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Syed Mohsin Ali.
