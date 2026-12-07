"""Tests for 9:16 + loudnorm + captions working together safely."""

from __future__ import annotations

import json
import subprocess

import pytest


FFPROBE_JSON = {
    "streams": [
        {"codec_type": "video", "codec_name": "h264", "width": 1280,
         "height": 720, "avg_frame_rate": "30/1", "duration": "60.0"},
        {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000"},
    ],
    "format": {"duration": "60.0", "format_name": "mp4"},
}


def _timeline() -> dict:
    return {
        "version": 1, "source": "match.mp4",
        "target_duration_s": 17.0, "total_duration_s": 17.0,
        "events_total": 1, "merged_clips": 1, "selected_clips": 1,
        "clips": [
            {"id": "clip_01", "start": 22.0, "end": 39.0,
             "duration": 17.0, "score": 0.9, "label": "peak", "events": []}
        ],
    }


def _patch_stack(monkeypatch, seen: list):
    """Fake ffmpeg/ffprobe for the edit+render flow, recording commands."""
    def fake_run(cmd, **kwargs):
        seen.append(list(cmd))
        if "-print_format" in cmd:
            return subprocess.CompletedProcess(
                args=cmd, returncode=0,
                stdout=json.dumps(FFPROBE_JSON), stderr=""
            )
        open(cmd[-1], "wb").write(b"fake-video-bytes")
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout="", stderr=""
        )

    fake_bin = ("/usr/bin/ffmpeg", "/usr/bin/ffprobe")
    for target in (
        "cricket_highlight_pipeline.cli.check_ffmpeg",
        "cricket_highlight_pipeline.ingestion.check_ffmpeg",
        "cricket_highlight_pipeline.editing.reframe_and_transform.check_ffmpeg",
        "cricket_highlight_pipeline.editing.captions.check_ffmpeg",
        "cricket_highlight_pipeline.rendering.compiler.check_ffmpeg",
    ):
        monkeypatch.setattr(target, lambda: fake_bin)
    for target in (
        "cricket_highlight_pipeline.ingestion.run_command",
        "cricket_highlight_pipeline.editing.reframe_and_transform.run_command",
        "cricket_highlight_pipeline.editing.captions.run_command",
        "cricket_highlight_pipeline.rendering.compiler.run_command",
    ):
        monkeypatch.setattr(target, fake_run)


def test_vertical_loudnorm_captions_combined(tmp_path, monkeypatch) -> None:
    """9:16 extraction + loudnorm + SRT burn-in compose without conflict."""
    from cricket_highlight_pipeline.cli import main

    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    srt = tmp_path / "subs.srt"
    srt.write_text(
        "1\n00:00:22,000 --> 00:00:25,000\nWhat a shot!\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    out.mkdir(parents=True)
    (out / "timeline.json").write_text(json.dumps(_timeline()), encoding="utf-8")
    seen: list = []
    _patch_stack(monkeypatch, seen)

    code = main([
        "edit", "--input", str(video), "--output-dir", str(out),
        "--set", "reframe.aspect=9:16",
        "--set", "captions.mode=srt",
        "--set", f"captions.srt={srt}",
    ])
    assert code == 0
    assert (out / "clips" / "clip_01.mp4").exists()
    # The burn replaces the uncaptioned clip in place — no _cap
    # leftover, so a later `render` (which globs clips/*.mp4) cannot
    # double-count the clip.
    assert not (out / "clips" / "clip_01_cap.mp4").exists()
    assert (out / "captions.srt").exists()  # srt copied to the output dir

    # The extraction command: vertical crop + scale, loudnorm audio,
    # and NO zoompan (off by default).
    extract = next(c for c in seen if "clip_01.mp4" in c[-1] and "subtitles" not in " ".join(c))
    vf = extract[extract.index("-vf") + 1]
    assert "crop=ih*9/16:ih" in vf
    assert "scale=720:1280" in vf
    assert "zoompan" not in vf
    af = extract[extract.index("-af") + 1]
    assert "loudnorm=I=-16:TP=-1.5:LRA=11" in af

    # The burn-in is a separate ffmpeg pass with the subtitles filter.
    burn = next(c for c in seen if "subtitles=" in " ".join(c))
    burn_vf = burn[burn.index("-vf") + 1]
    assert burn_vf.startswith("subtitles=")
    assert "MarginV=40" in burn_vf
    assert "-c:a" in burn and "copy" in burn


def test_vertical_render_both_presets(tmp_path, monkeypatch) -> None:
    """Vertical clips render to both 16:9 and 9:16 outputs (mocked)."""
    from cricket_highlight_pipeline.cli import main

    out = tmp_path / "out"
    clips_dir = out / "clips"
    clips_dir.mkdir(parents=True)
    (clips_dir / "clip_01.mp4").write_bytes(b"fake-vertical-clip")
    (out / "timeline.json").write_text(
        json.dumps(_timeline()), encoding="utf-8"
    )
    seen: list = []
    _patch_stack(monkeypatch, seen)

    code = main([
        "render", "--output-dir", str(out),
        "--set", "render.presets=[\"standard\", \"vertical\"]",
    ])
    assert code == 0
    assert (out / "highlights_16x9.mp4").exists()
    assert (out / "highlights_9x16.mp4").exists()
    # The vertical preset scales/crops to 720x1280.
    vertical_cmd = next(
        c for c in seen if str(c[-1]).endswith("highlights_9x16.mp4")
    )
    vf = vertical_cmd[vertical_cmd.index("-vf") + 1]
    assert "scale=720:1280" in vf
