# Real-footage findings — IND v PAK, ICC Men's T20 World Cup 2026 highlights

Date: 2026-12-07. Source: `validation/fixtures/pak-vs-ind-2026-highlights.mp4`
(20:24, 1280x578 AV1 + Opus, 124 MB, downloaded from YouTube for local
validation only — not redistributed; re-upload with "GMS TV" / "WILLOW by
cricbuzz" watermarks). Audit run: `runs/2026-12-07-pak-ind-2026/`
(`--sweep --scoreboard`). Fixture is gitignored; only reports + frames are
committed.

## Audio detection: the sweep is NOT flat on real audio

Stand-in claim refuted: on scripted audio k 1.0-1.8 gave identical results
because the peaks were clean and loud. Real broadcast audio is graded
crowd noise + commentary + music, and k matters a lot:

| threshold_k | raw peaks | kept events | reel |
|---|---|---|---|
| 1.0 | 108 | 61 | 164.0 s (11 clips) |
| 1.2 | 59 | 43 | 139.0 s (12 clips) — target met |
| 1.5 | 24 | 19 | 161.5 s (11 clips) — target met via top-up |
| 1.8 | 6 | 6 | 58.5 s (5 clips) — below target |

Base run (k=1.2): threshold 0.8496, 2448 windows, 59 raw -> 43 merged ->
43 kept -> 22 merged clips -> 12 selected, 139.0 s (target 120-180 s MET).
Both outputs 139.0 s, 1280x720 / 720x1280, loudness -16.29 LUFS.
**k=1.2 is the sweet spot on this footage; k=1.8 is too strict.**
Do not carry the stand-in's "k is insensitive" claim to real matches.

## False positives: intro sting (confirmed by eye)

The first three audio events (5.5-6.0 s, 10.0-10.5 s, 16.5-17.0 s) are
the intro title card ("INDIA v PAKISTAN / GROUP A") music sting, not
cricket moments. The reel's opening clips therefore include the title
card. Fix candidates (not built yet): skip the first ~20 s, or require
a minimum event duration above 0.5 s for the opening segment.

Spot-checked real moments (frames in /tmp, not committed):
- 257 s: live play, PAK v IND 120-2, 13.3 overs — real.
- 536-542.5 s: 6.5 s sustained cheer, WICKET graphic, Rinku 11 (4) —
  genuine wicket moment, audio nailed it.
- 1138.5-1143.5 s: IND v PAK 97-9, 15.4 overs, "PAKISTAN REVIEW LOST",
  runs needed 79, balls left 26 — genuine late-match tension.

## Scoreboard OCR: default ROI parses 0%; bottom strip is where the score lives

This broadcast has NO top-left score bug — the score is a full-width
bottom strip ("PAK v IND 120-2 | 13.3 OVERS | RUN RATE 8.89").
The parser already accepts the dash format (`120-2`) and `13.3 overs`
(no code change needed for the format itself). The ROI is the problem.

Probe on 4 sampled frames (t=30/257/536/1138), then full detect runs
at sample_every_s=5.0 (245 frames each):

| ROI | frames parsed | parse rate | scoreboard events |
|---|---|---|---|
| default top-left (0.02, 0.02, 0.45, 0.15) | 0/4 probe | 0% | 0 (audio-only run) |
| bottom strip center (0.30, 0.82, 0.72, 1.0) | 53/245 | 21.6% | 35 |
| bottom strip full (0.0, 0.82, 1.0, 1.0) | 111/245 | 45.3% | 57 |

## Phantom wickets: the full strip's extra parses are mostly noise

The full strip's 57 events include 36 "wickets" — absurd for a 20-min
highlights video. Mechanism: the strip also carries bowler figures
("NAWAZ 0-14", "SHAHEEN 0-31") and batsman scores, which match
SCORE_RE as runs/wickets: `0-14` parses as (0, 14) -> "Wicket! 0/14",
`420/1`, `7/10` etc. The center ROI is cleaner but still misreads
("Wicket! 7/3", "Wicket! 7/5" — dropped leading digits).
Also: during a wicket the center shows the WICKET banner instead of
the score, so no state parses at that moment (correct behaviour —
the wicket is caught by the score change after the banner clears).
And this is a highlights edit: scores jump non-monotonically between
cuts and innings, so state-change labels assume a continuity that
highlights do not have.

**Next fix (not built): disambiguate the team total from bowler/batsman
figures** — candidates: narrow the ROI to the pink score box only,
require the "v" team prefix / overs context, or sanity-filter states
(wickets <= 10, runs sane for the format). Until then, treat
scoreboard events on real broadcasts as noisy signal, not ground truth.
The audio-only reel (139 s, target met) is the reliable baseline.

## 9:16 framing on real footage

Unlike the stand-in (top-left bug cut off at focus_x=0.5), this
broadcast's strip is bottom-center, so the center crop KEEPS it:
frame_25pct shows "PAK v IND 126-2, 14.1 OVERS" fully legible in 9:16,
and frame_75pct keeps a crowd close-up plus the "TOURNAMENT SIXES"
graphic. focus_x trade-off depends on where the broadcast puts its
graphics — pick per broadcast, not per pipeline default.

## Phantom-wicket fix (2026-12-07, after the audit)

The 36 phantom wickets were fixed in `scoreboard_cv.py` with
cricket-plausibility guards, then re-measured on the SAME fixture,
same ROIs, same 245 frames at `sample_every_s=5.0`:

1. **Parse level** — a "score" with wickets > 10 is rejected: an
   innings has at most 10 wickets, so `0-14` / `0-31` are bowler
   figures, not the team total.
2. **Monotonic resync** — runs and wickets never decrease in a
   continuous innings. A drop (e.g. 120-2 misread as 7/3, or 0/8 ->
   84/1) resyncs silently instead of emitting an event.
3. **Plausibility cap, gap-scaled** — one ball takes ~20 s and scores
   at most 7 runs, with at most one wicket. Across a gap of `g`
   seconds at most `ceil(g/20)` balls fit, so runs/wickets jumps above
   that are misreads or cuts, not moments.
4. **Wicket shape** — a wicket takes exactly one wicket per ball and
   at most ~2 runs on that ball (typically 0).

Measured before -> after:

| ROI | states parsed | events | wickets |
|---|---|---|---|
| bottom strip full | 111 -> 58 | 57 -> 7 (4 boundary, 3 score_jump) | 36 -> **0** |
| bottom strip center | 53 -> 51 | 35 -> 16 (8 boundary, 6 wicket, 2 score_jump) | -> **6** |

The center strip's 6 remaining wickets all have plausible shapes
(+1 wicket, 0-1 runs); the 548.5 s one lines up with the
eye-verified real wicket at 536 s (WICKET graphic, Rinku 11 (4)).
The full strip's 7 remaining events are all plausible boundaries /
score jumps. Two wickets 40+ s apart in unparsed footage can still
pass the gap-scaled cap — scoreboard events stay a noisy signal and
the audio-only reel remains the reliable baseline. Tests: 157 pass
(151 + 6 new guard tests).

Note: tesseract was missing AGAIN at verification time (VM replaced
again after the audit) — reinstalled 5.3.4 via apt before the
re-measurement. Same pattern as the audit morning: if OCR reports
"missing: tesseract binary on PATH", check `which tesseract` first.

## Tesseract note

The audit run itself fell back to audio-only: the VM was replaced
between turns and tesseract was missing at 09:43. The binary was back
on PATH (reinstalled by the cell's boot replay) by 09:54, so the OCR
comparison runs above used the same binary (5.3.4). If a future run
reports "missing: tesseract binary on PATH", check `which tesseract`
first — a VM replacement is the usual cause.
