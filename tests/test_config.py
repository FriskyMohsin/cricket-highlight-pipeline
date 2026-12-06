"""Tests for typed configuration loading, env overrides and validation."""

from __future__ import annotations

import pytest

from cricket_highlight_pipeline.config import (
    AppConfig,
    ConfigError,
    default_config,
    load_config,
    parse_set_overrides,
)


def test_defaults() -> None:
    """Built-in defaults are sane and valid."""
    cfg = default_config()
    assert cfg.selection.target_min_s == 120.0
    assert cfg.selection.target_max_s == 180.0
    assert cfg.selection.max_clips == 12
    assert cfg.audio.window_s == 0.5
    assert cfg.reframe.aspect == "16:9"
    assert cfg.captions.mode == "off"
    assert cfg.render.presets == ["standard"]
    assert cfg.scoreboard.enabled is False


def test_yaml_load(tmp_path) -> None:
    """A YAML file overrides defaults; omitted keys stay default."""
    config_file = tmp_path / "custom.yaml"
    config_file.write_text(
        "selection:\n"
        "  target_min_s: 60\n"
        "  target_max_s: 90\n"
        "  max_clips: 5\n"
        "reframe:\n"
        "  aspect: '9:16'\n",
        encoding="utf-8",
    )
    cfg = load_config(config_path=config_file, use_env=False)
    assert cfg.selection.target_min_s == 60.0
    assert cfg.selection.target_max_s == 90.0
    assert cfg.selection.max_clips == 5
    assert cfg.reframe.aspect == "9:16"
    # Untouched sections keep defaults.
    assert cfg.audio.window_s == 0.5
    assert cfg.render.presets == ["standard"]


def test_json_load(tmp_path) -> None:
    """JSON config files are supported too."""
    config_file = tmp_path / "custom.json"
    config_file.write_text(
        '{"audio": {"threshold_k": 2.0}, "output_dir": "./out"}',
        encoding="utf-8",
    )
    cfg = load_config(config_path=config_file, use_env=False)
    assert cfg.audio.threshold_k == 2.0
    assert cfg.output_dir == "./out"


def test_env_override(monkeypatch) -> None:
    """CHP_ environment variables override file/default values."""
    monkeypatch.setenv("CHP_TARGET_MAX_S", "150")
    monkeypatch.setenv("CHP_ASPECT", "9:16")
    monkeypatch.setenv("CHP_SCOREBOARD_ENABLED", "true")
    cfg = load_config(use_env=True)
    assert cfg.selection.target_max_s == 150.0
    assert cfg.reframe.aspect == "9:16"
    assert cfg.scoreboard.enabled is True


def test_cli_overrides_win(tmp_path) -> None:
    """CLI overrides beat both file and env values."""
    config_file = tmp_path / "c.yaml"
    config_file.write_text("selection:\n  target_max_s: 90\n", encoding="utf-8")
    cfg = load_config(
        config_path=config_file,
        cli_overrides={"selection": {"target_max_s": 150}},
        use_env=False,
    )
    assert cfg.selection.target_max_s == 150.0


def test_missing_config_file_raises(tmp_path) -> None:
    """A nonexistent --config path is a clear error, not a silent default."""
    with pytest.raises(ConfigError, match="not found"):
        load_config(config_path=tmp_path / "nope.yaml", use_env=False)


def test_invalid_target_range_raises() -> None:
    """target_min > target_max is rejected."""
    with pytest.raises(ConfigError, match="target_min_s"):
        load_config(cli_overrides={"selection": {
            "target_min_s": 200.0, "target_max_s": 100.0}}, use_env=False)


def test_invalid_aspect_raises() -> None:
    """Only 16:9 and 9:16 are accepted."""
    with pytest.raises(ConfigError, match="aspect"):
        load_config(
            cli_overrides={"reframe": {"aspect": "4:3"}}, use_env=False
        )


def test_invalid_caption_mode_raises() -> None:
    """Unknown caption modes are rejected."""
    with pytest.raises(ConfigError, match="captions.mode"):
        load_config(
            cli_overrides={"captions": {"mode": "banana"}}, use_env=False
        )


def test_srt_mode_requires_path() -> None:
    """captions.mode='srt' without a file is rejected."""
    with pytest.raises(ConfigError, match="captions.srt"):
        load_config(
            cli_overrides={"captions": {"mode": "srt"}}, use_env=False
        )


def test_parse_set_overrides() -> None:
    """--set section.key=value pairs parse JSON values when possible."""
    overrides = parse_set_overrides([
        "selection.target_max_s=150",
        "scoreboard.enabled=true",
        "reframe.aspect=9:16",
        "render.presets=[\"vertical\"]",
    ])
    assert overrides["selection"]["target_max_s"] == 150
    assert overrides["scoreboard"]["enabled"] is True
    assert overrides["reframe"]["aspect"] == "9:16"
    assert overrides["render"]["presets"] == ["vertical"]


def test_parse_set_overrides_invalid() -> None:
    """Malformed --set pairs raise ConfigError."""
    with pytest.raises(ConfigError):
        parse_set_overrides(["selection.target_max_s"])
    with pytest.raises(ConfigError):
        parse_set_overrides(["target_max_s=150"])


def test_unknown_keys_ignored(tmp_path) -> None:
    """Unknown config keys are ignored (forward-compatible)."""
    config_file = tmp_path / "c.yaml"
    config_file.write_text(
        "selection:\n  target_max_s: 150\n  future_option: 42\n"
        "brand_new_section:\n  x: 1\n",
        encoding="utf-8",
    )
    cfg = load_config(config_path=config_file, use_env=False)
    assert cfg.selection.target_max_s == 150.0
    assert isinstance(cfg, AppConfig)
