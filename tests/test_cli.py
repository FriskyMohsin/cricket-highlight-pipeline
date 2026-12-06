"""Tests for CLI argument parsing and error handling."""

from __future__ import annotations

import pytest

from cricket_highlight_pipeline.cli import build_parser, main


def test_help_exits_zero(capsys) -> None:
    """--help prints usage and exits 0."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--help"])
    assert exc.value.code == 0


def test_subcommand_help() -> None:
    """Every subcommand has working --help."""
    parser = build_parser()
    for sub in ("ingest", "detect", "edit", "render", "run"):
        with pytest.raises(SystemExit) as exc:
            parser.parse_args([sub, "--help"])
        assert exc.value.code == 0


def test_version(capsys) -> None:
    """--version prints the version and exits 0."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--version"])
    assert exc.value.code == 0
    assert "0.1.0" in capsys.readouterr().out


def test_run_requires_input() -> None:
    """`run` without --input is an argparse error (exit 2)."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["run"])
    assert exc.value.code == 2


def test_ingest_requires_input() -> None:
    """`ingest` without --input is an argparse error."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["ingest"])
    assert exc.value.code == 2


def test_no_subcommand_is_error() -> None:
    """Calling with no subcommand is an argparse error."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args([])
    assert exc.value.code == 2


def test_unknown_subcommand_is_error() -> None:
    """An unknown subcommand is an argparse error."""
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["frobnicate"])
    assert exc.value.code == 2


def test_missing_input_file_returns_1(tmp_path) -> None:
    """`run` on a nonexistent video returns exit code 1, not a crash."""
    code = main([
        "run",
        "--input", str(tmp_path / "no-such-video.mp4"),
        "--output-dir", str(tmp_path / "out"),
    ])
    assert code == 1


def test_missing_timeline_returns_1(tmp_path) -> None:
    """`edit` without a timeline.json returns exit code 1."""
    code = main([
        "edit",
        "--input", str(tmp_path / "match.mp4"),
        "--output-dir", str(tmp_path / "out"),
    ])
    assert code == 1


def test_render_without_clips_returns_1(tmp_path) -> None:
    """`render` with an empty clips dir returns exit code 1."""
    out = tmp_path / "out"
    (out / "clips").mkdir(parents=True)
    code = main(["render", "--output-dir", str(out)])
    assert code == 1


def test_detect_missing_audio_returns_1(tmp_path) -> None:
    """`detect --audio` on a nonexistent WAV returns exit code 1."""
    code = main([
        "detect",
        "--audio", str(tmp_path / "nope.wav"),
        "--output-dir", str(tmp_path / "out"),
    ])
    assert code == 1


def test_set_flag_parses(tmp_path) -> None:
    """--set overrides are accepted by the parser and reach the config."""
    args = build_parser().parse_args([
        "run",
        "--input", "match.mp4",
        "--set", "selection.target_max_s=150",
        "--set", "render.presets=[\"vertical\"]",
    ])
    assert args.set == [
        "selection.target_max_s=150",
        'render.presets=["vertical"]',
    ]
    assert args.input == "match.mp4"
