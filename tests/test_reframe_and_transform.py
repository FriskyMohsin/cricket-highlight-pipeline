"""Tests for clip extraction, reframing and toggleable transforms."""

from __future__ import annotations

import pytest

from cricket_highlight_pipeline.editing import reframe_and_transform as rt
from cricket_highlight_pipeline.utils.media_utils import MediaError


def test_video_filter_16x9() -> None:
    """16:9 keeps the frame scaled to the target size."""
    vf = rt.build_video_filter(aspect="16:9", width=1280, height=720, fps=30)
    assert vf.startswith("scale=1280:720")
    assert "fps=30" in vf
    assert vf.endswith("format=yuv420p")
    assert "crop=" not in vf


def test_video_filter_9x16_centre_crop() -> None:
    """9:16 crops a vertical window and scales to portrait."""
    vf = rt.build_video_filter(
        aspect="9:16", width=720, height=1280, focus_x=0.5, fps=30
    )
    assert "crop=ih*9/16:ih:x='(iw-ih*9/16)*0.500':y=0" in vf
    assert "scale=720:1280" in vf


def test_video_filter_9x16_focus_x() -> None:
    """focus_x moves the vertical crop window left/right."""
    left = rt.build_video_filter(aspect="9:16", width=720, height=1280, focus_x=0.0)
    right = rt.build_video_filter(aspect="9:16", width=720, height=1280, focus_x=1.0)
    assert "(iw-ih*9/16)*0.000" in left
    assert "(iw-ih*9/16)*1.000" in right


def test_video_filter_zoompan_uses_target_size() -> None:
    """zoompan must render at the target size, never a hardcoded one."""
    vertical = rt.build_video_filter(
        aspect="9:16", width=720, height=1280, zoompan=True, fps=30
    )
    assert "s=720x1280" in vertical
    assert "s=1280x720" not in vertical
    standard = rt.build_video_filter(
        aspect="16:9", width=1280, height=720, zoompan=True, fps=30
    )
    assert "s=1280x720" in standard
    assert "fps=30" in standard


def test_video_filter_color_grade() -> None:
    """color_grade adds the eq lift; off by default."""
    assert "eq=contrast=1.08" in rt.build_video_filter(color_grade=True)
    assert "eq=" not in rt.build_video_filter(color_grade=False)


def test_audio_filter_defaults() -> None:
    """Default audio chain is loudnorm only."""
    assert rt.build_audio_filter() == "loudnorm=I=-16:TP=-1.5:LRA=11"


def test_audio_filter_all_off() -> None:
    """With loudnorm off and nothing else, there is no audio filter."""
    assert rt.build_audio_filter(loudnorm=False) is None


def test_audio_filter_tempo_and_eq() -> None:
    """atempo and equalizer compose with loudnorm in order."""
    af = rt.build_audio_filter(
        loudnorm=True, tempo=True, tempo_factor=1.25, equalizer=True
    )
    assert af == (
        "atempo=1.250,"
        "equalizer=f=3000:width_type=o:width=2:g=2,"
        "loudnorm=I=-16:TP=-1.5:LRA=11"
    )


def test_extract_clip_invalid_range() -> None:
    """end <= start is rejected before ffmpeg runs."""
    with pytest.raises(MediaError, match="Invalid clip range"):
        rt.extract_clip("match.mp4", 10.0, 10.0, "/tmp/clip.mp4")


def test_extract_clip_command(tmp_path, monkeypatch) -> None:
    """extract_clip builds the expected ffmpeg command (mocked)."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "clip_01.mp4"
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        out.write_bytes(b"fake-clip")
        return None

    monkeypatch.setattr(rt, "run_command", fake_run)
    result = rt.extract_clip(
        video, 22.0, 39.0, out, aspect="16:9",
        transforms=rt.TransformOptions(color_grade=True),
    )
    assert result == out
    cmd = seen["cmd"]
    assert "-ss" in cmd and "00:00:22.000" in cmd
    assert "-to" in cmd and "00:00:39.000" in cmd
    assert "-vf" in cmd
    vf = cmd[cmd.index("-vf") + 1]
    assert "scale=1280:720" in vf and "eq=contrast=1.08" in vf
    assert "libx264" in cmd and "aac" in cmd
    assert str(out) == cmd[-1]


def test_extract_clip_vertical_command(tmp_path, monkeypatch) -> None:
    """A 9:16 extraction crops and scales to portrait (mocked)."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    out = tmp_path / "clip_01.mp4"

    def fake_run(cmd, **kwargs):
        out.write_bytes(b"fake-clip")
        return None

    monkeypatch.setattr(rt, "run_command", fake_run)
    rt.extract_clip(video, 5.0, 12.0, out, aspect="9:16", width=720, height=1280)
    assert out.exists()


def test_extract_clips_from_timeline_edited_times(tmp_path, monkeypatch) -> None:
    """Manually edited start/end times are used as-is (mocked ffmpeg)."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    clips_dir = tmp_path / "clips"
    seen: list = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        open(cmd[-1], "wb").write(b"fake-clip")
        return None

    monkeypatch.setattr(rt, "run_command", fake_run)
    timeline = {
        "clips": [
            {"id": "clip_01", "start": 100.0, "end": 115.0},
            {"id": "clip_02", "start": 200.5, "end": 210.5},
        ]
    }
    extracted = rt.extract_clips_from_timeline(timeline, video, clips_dir)
    assert [p.name for p in extracted] == ["clip_01.mp4", "clip_02.mp4"]
    assert "00:01:40.000" in seen[0]  # edited 100.0s start
    assert "00:03:20.500" in seen[1]  # edited 200.5s start


def test_extract_clips_from_timeline_removed_clip(tmp_path, monkeypatch) -> None:
    """Removing a clip entry from the timeline removes it from output."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")

    def fake_run(cmd, **kwargs):
        open(cmd[-1], "wb").write(b"fake-clip")
        return None

    monkeypatch.setattr(rt, "run_command", fake_run)
    timeline = {"clips": [{"id": "clip_01", "start": 10.0, "end": 20.0}]}
    extracted = rt.extract_clips_from_timeline(timeline, video, tmp_path / "clips")
    assert len(extracted) == 1
    assert not (tmp_path / "clips" / "clip_02.mp4").exists()


def test_extract_clips_from_timeline_bad_entry(tmp_path) -> None:
    """A clip missing id/start/end is a clear error, not a KeyError."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    with pytest.raises(MediaError, match="missing an 'id'"):
        rt.extract_clips_from_timeline(
            {"clips": [{"start": 1.0, "end": 2.0}]}, video, tmp_path / "clips"
        )
    with pytest.raises(MediaError, match="needs numeric 'start'/'end'"):
        rt.extract_clips_from_timeline(
            {"clips": [{"id": "clip_01", "start": "soon"}]},
            video, tmp_path / "clips",
        )
    with pytest.raises(MediaError, match="invalid range"):
        rt.extract_clips_from_timeline(
            {"clips": [{"id": "clip_01", "start": 20.0, "end": 10.0}]},
            video, tmp_path / "clips",
        )


def test_extract_clips_from_timeline_empty(tmp_path) -> None:
    """An empty timeline extracts nothing and does not crash."""
    video = tmp_path / "match.mp4"
    video.write_bytes(b"fake")
    assert rt.extract_clips_from_timeline({"clips": []}, video, tmp_path / "c") == []
