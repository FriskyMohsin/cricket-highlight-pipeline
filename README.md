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
(`off` / `whisper` / `srt`).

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
read the summary, tweak, repeat.

```bash
# 1. Ingest + detect with the real-footage tuning preset
cricket-highlights ingest --input media/match.mp4 --output-dir output/sample
cricket-highlights detect --input media/match.mp4 \
    --config examples/config.real_sample.yaml --output-dir output/sample

# 2. Read the run summary (also saved as output/sample/summary.json)
cat output/sample/summary.json
python -m json.tool output/sample/timeline.json | head -60

# 3. Optionally tweak timeline.json by hand (start/end, delete clips),
#    then render only the later stages
cricket-highlights edit --input media/match.mp4 --output-dir output/sample
cricket-highlights render --output-dir output/sample
```

`summary.json` reports the numbers that decide tuning: total video
duration, RMS windows and the effective audio threshold, raw peaks →
merged → kept events, scoreboard availability/events, and selection
counts (`events_total` → `merged_clips` → `selected_clips`, total
reel duration vs the target window). Its `notes` call out the edge
cases: no events at all, a reel too short for `target_min_s`, heavy
merging, or a scoreboard stack that fell back to audio-only.

| What you see | What to change |
|---|---|
| Too few events / reel too short | Lower `audio.threshold_k` (1.2 → 1.0), or set `audio.percentile: 90`; widen `selection.pre_pad_s` / `post_pad_s`; enable scoreboard detection |
| Too many weak events | Raise `audio.threshold_k` (1.2 → 1.8) |
| One cheer split into pieces | Raise `audio.merge_gap_s` |
| Everything merged into 1–2 clips | Lower `audio.merge_gap_s` / `selection.merge_gap_s`, or raise `audio.threshold_k` |
| Reel still short after tuning | Lower `selection.target_min_s` |

**Optional extras (checked 2026-12-07 in this environment):**
`opencv-python`, `pytesseract`, `faster-whisper` and the `tesseract`
binary are **not installed** — so `scoreboard.enabled: true` logs a
warning and falls back to audio-only without crashing, and
`captions.mode: whisper` raises a clear error telling you to install
the extras. Install them with `pip install -e ".[cv,whisper]"` plus a
system `tesseract`, then re-run `detect` with
`--set scoreboard.enabled=true`. Noisy OCR frames that do not parse
as `runs/wickets` are skipped silently — only parsed states feed the
state-change detector.

**Vertical (9:16) framing:** `reframe.focus_x` (0.0 left → 1.0 right,
0.5 centre) places the crop window; the pitch is usually central, so
0.5 is right most of the time. `selection.pre_pad_s` / `post_pad_s`
also frame the action — the lead-in keeps the bowler's run-up and the
tail-out keeps the crowd reaction inside the vertical cut.
`transforms.zoompan` stays **off by default**: it is extremely slow
in software (a 17 s clip took 9+ minutes on a small VM) — enable it
only on fast hardware after testing it.

### Tweaking the timeline by hand

`detect`/`run` write `timeline.json` — edit the clip `start`/`end`
values (or delete clips) and re-run only the later stages:

```bash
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
merging, CLI argument validation, audio peak detection on synthetic
WAVs, ffmpeg command construction (mocked subprocess), run-summary
diagnostics, and scoreboard OCR parsing/fallback behaviour.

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
