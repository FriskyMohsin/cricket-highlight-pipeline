"""Tests for hand-edited timeline.json validation (fail loudly)."""

from __future__ import annotations

import json
import subprocess

import pytest

from cricket_highlight_pipeline.selection.highlight_ranker import (
    validate_timeline,
    validate_timeline_or_raise,
)


def _clip(clip_id: str, start: float, end: float) -> dict:
    return {
        "id": clip_id, "start": start, "end": end,
        "duration": end - start, "score": 0.9, "label": "peak", "events": [],
    }


def _timeline(clips: list) -> dict:
    return {
        "version": 1, "source": "match.mp4",
        "target_duration_s": 150.0, "total_duration_s": 30.0,
        "events_total": len(clips), "merged_clips": len(clips),
        "selected_clips": len(clips), "clips": clips,
    }


def test_validate_timeline_ok() -> None:
    """A ranker-built timeline passes with no issues."""
    issues = validate_timeline(
        _timeline([_clip("clip_01", 22.0, 39.0), _clip("clip_02", 100.0, 115.0)]),
        video_duration_s=3600.0,
    )
    assert issues == []


def test_validate_timeline_no_duration_still_checks() -> None:
    """Without a video duration, bounds checks are skipped, not errors."""
    issues = validate_timeline(_timeline([_clip("clip_01", 22.0, 39.0)]))
    assert issues == []


def test_validate_timeline_empty_clips() -> None:
    """Deleting every clip is a clear error, not a silent empty reel."""
    issues = validate_timeline(_timeline([]))
    assert len(issues) == 1
    assert "no clips" in issues[0]


def test_validate_timeline_not_a_list() -> None:
    """A missing 'clips' key is a clear error."""
    assert validate_timeline({"version": 1}) == ["Timeline has no 'clips' list"]


def test_validate_timeline_bad_fields() -> None:
    """Missing id / non-numeric times are reported per clip."""
    issues = validate_timeline(_timeline([
        {"start": 1.0, "end": 2.0},
        {"id": "clip_02", "start": "soon", "end": 20.0},
        {"id": "clip_03", "start": 30.0},
    ]))
    assert any("missing 'id'" in i for i in issues)
    assert any("needs numeric 'start'/'end'" in i for i in issues)
    assert len(issues) == 3


def test_validate_timeline_negative_and_reversed() -> None:
    """Negative starts and end<=start are flagged."""
    issues = validate_timeline(_timeline([
        _clip("clip_01", -5.0, 10.0),
        _clip("clip_02", 20.0, 20.0),
        _clip("clip_03", 30.0, 25.0),
    ]))
    assert any("negative" in i for i in issues)
    assert sum("must be after start" in i for i in issues) == 2


def test_validate_timeline_out_of_bounds() -> None:
    """A clip ending past the video length is flagged with the fix."""
    issues = validate_timeline(
        _timeline([_clip("clip_01", 50.0, 70.0)]),
        video_duration_s=60.0,
    )
    assert len(issues) == 1
    assert "beyond the video (60.0s)" in issues[0]
    assert "trim it" in issues[0]


def test_validate_timeline_duplicates_order_overlap() -> None:
    """Duplicate ids, out-of-order clips and overlaps are all listed."""
    issues = validate_timeline(_timeline([
        _clip("clip_01", 100.0, 115.0),
        _clip("clip_01", 110.0, 120.0),  # dup id + overlaps clip_01
        _clip("clip_02", 50.0, 60.0),    # out of order
    ]))
    assert any("Duplicate clip id" in i for i in issues)
    assert any("not in chronological order" in i for i in issues)
    assert any("overlap" in i for i in issues)


def test_validate_timeline_reports_all_problems_at_once() -> None:
    """One bad edit can produce several issues — all are reported."""
    issues = validate_timeline(
        _timeline([
            _clip("clip_01", -1.0, 10.0),
            _clip("clip_01", 55.0, 70.0),
        ]),
        video_duration_s=60.0,
    )
    assert len(issues) >= 3  # negative, duplicate, out-of-bounds


def test_validate_timeline_or_raise() -> None:
    """The raising variant raises ValueError with the issues inside."""
    with pytest.raises(ValueError, match="Invalid timeline"):
        validate_timeline_or_raise(_timeline([]))
    validate_timeline_or_raise(
        _timeline([_clip("clip_01", 1.0, 2.0)])
    )  # no raise on valid


# ------------------------------------------------------- CLI integration

FFPROBE_JSON = {
    "streams": [
        {"codec_type": "video", "codec_name": "h264", "width": 1280,
         "height": 720, "avg_frame_rate": "30/1", "duration": "60.0"},
        {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000"},
    ],
    "format": {"duration": "60.0", "format_name": "mp4"},
}


def _fake_run(cmd, **kwargs):
    if "-print_format" in cmd:
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(FFPROBE_JSON), stderr=""
        )
    open(cmd[-1], "wb").write(b"fake-video-bytes")
    return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")


def _patch_probe(monkeypatch) -> None:
    fake_bin = ("/usr/bin/ffmpeg", "/usr/bin/ffprobe")
    for target in (
        "cricket_highlight_pipeline.cli.check_ffmpeg",
        "cricket_highlight_pipeline.ingestion.check_ffmpeg",
        "cricket_highlight_pipeline.editing.reframe_and_transform.check_ffmpeg",
    ):
        monkeypatch.setattr(target, lambda: fake_bin)
    monkeypatch.setattr(
        "cricket_highlight_pipeline.ingestion.run_command", _fake_run
    )
    monkeypatch.setattr(
        "cricket_highlight_pipeline.editing.reframe_and_transform.run_command",
        _fake_run,
    )


def _write_timeline(out, clips) -> None:
    (out).mkdir(parents=True, exist_ok=True)
    (out / "timeline.json").write_text(
        json.dumps(_timeline(clips)), encoding="utf-8"
    )


def test_cli_validate_ok(tmp_path, monkeypatch) -> None:
    """`validate` exits 0 on a good timeline (with duration checks)."""
    from cricket_highlight_pipeline.cli import main

    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"
    _write_timeline(out, [_clip("clip_01", 22.0, 39.0)])
    _patch_probe(monkeypatch)
    code = main([
        "validate", "--input", str(video), "--output-dir", str(out),
    ])
    assert code == 0


def test_cli_validate_bad_timeline(tmp_path, monkeypatch, capsys) -> None:
    """`validate` exits 1 and lists every problem in a broken timeline."""
    from cricket_highlight_pipeline.cli import main

    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"
    _write_timeline(out, [
        _clip("clip_01", 50.0, 70.0),   # past the 60s video
        _clip("clip_01", 55.0, 65.0),   # duplicate + overlap
    ])
    _patch_probe(monkeypatch)
    code = main([
        "validate", "--input", str(video), "--output-dir", str(out),
    ])
    assert code == 1
    err = capsys.readouterr().err
    assert "beyond the video" in err
    assert "Duplicate clip id" in err
    assert "overlap" in err


def test_cli_edit_rejects_bad_timeline(tmp_path, monkeypatch) -> None:
    """`edit` refuses a broken hand-edited timeline before ffmpeg runs."""
    from cricket_highlight_pipeline.cli import main

    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"
    _write_timeline(out, [_clip("clip_01", 50.0, 70.0)])
    _patch_probe(monkeypatch)
    code = main(["edit", "--input", str(video), "--output-dir", str(out)])
    assert code == 1
    assert not (out / "clips" / "clip_01.mp4").exists()


def test_cli_edit_rejects_empty_timeline(tmp_path, monkeypatch) -> None:
    """`edit` on a timeline with all clips deleted fails loudly."""
    from cricket_highlight_pipeline.cli import main

    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "out"
    _write_timeline(out, [])
    _patch_probe(monkeypatch)
    code = main(["edit", "--input", str(video), "--output-dir", str(out)])
    assert code == 1
