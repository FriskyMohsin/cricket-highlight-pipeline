"""Typed configuration for the Cricket Highlight Pipeline.

Configuration precedence (highest first):

1. CLI overrides (``--set key=value`` or explicit flags)
2. Environment variables with the ``CHP_`` prefix (see ``.env.example``)
3. A YAML/JSON config file (``--config`` or ``configs/default.yaml``)
4. Built-in defaults in :func:`default_config`

All values are validated when the config is built; bad values raise
:class:`ConfigError` with a clear, actionable message.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a core dependency
    yaml = None  # type: ignore[assignment]

ENV_PREFIX = "CHP_"


class ConfigError(ValueError):
    """Raised when configuration is missing, malformed or invalid."""


# ------------------------------------------------------------------ sections


@dataclass
class AudioConfig:
    """Audio excitement-peak detection settings."""

    window_s: float = 0.5
    threshold_k: float = 1.5
    percentile: float | None = None
    merge_gap_s: float = 2.0
    min_peak_s: float = 0.5


@dataclass
class ScoreboardConfig:
    """Scoreboard ROI + OCR detection settings."""

    enabled: bool = False
    roi: list[float] = field(default_factory=lambda: [0.02, 0.02, 0.45, 0.15])
    sample_every_s: float = 1.0
    ocr_lang: str = "eng"
    tesseract_cmd: str = "tesseract"


@dataclass
class SelectionConfig:
    """Highlight curation / timeline planning settings."""

    target_min_s: float = 120.0
    target_max_s: float = 180.0
    max_clips: int = 12
    pre_pad_s: float = 3.0
    post_pad_s: float = 4.0
    merge_gap_s: float = 5.0
    weight_audio: float = 1.0
    weight_event: float = 1.5


@dataclass
class ReframeConfig:
    """Aspect-ratio reframing settings."""

    aspect: str = "16:9"
    focus_x: float = 0.5


@dataclass
class TransformConfig:
    """Toggleable per-clip audio/video transforms."""

    color_grade: bool = False
    zoompan: bool = False
    loudnorm: bool = True
    tempo: bool = False
    tempo_factor: float = 1.0


@dataclass
class CaptionConfig:
    """Caption generation settings."""

    mode: str = "off"  # off | whisper | srt
    srt: str | None = None
    whisper_model: str = "tiny"
    margin_v: int = 40


@dataclass
class RenderConfig:
    """Final compilation rendering settings."""

    presets: list[str] = field(default_factory=lambda: ["standard"])
    width: int = 1280
    height: int = 720
    fps: int = 30
    bitrate: str = "4000k"
    audio_bitrate: str = "192k"
    fade_s: float = 0.5
    xfade_s: float = 0.0


@dataclass
class LoggingConfig:
    """Logging settings."""

    level: str = "INFO"
    verbose: bool = False


@dataclass
class AppConfig:
    """Root configuration object for the whole pipeline."""

    output_dir: str = "./output"
    input_video: str | None = None
    config: str | None = None
    audio: AudioConfig = field(default_factory=AudioConfig)
    scoreboard: ScoreboardConfig = field(default_factory=ScoreboardConfig)
    selection: SelectionConfig = field(default_factory=SelectionConfig)
    reframe: ReframeConfig = field(default_factory=ReframeConfig)
    transforms: TransformConfig = field(default_factory=TransformConfig)
    captions: CaptionConfig = field(default_factory=CaptionConfig)
    render: RenderConfig = field(default_factory=RenderConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)

    def to_dict(self) -> dict[str, Any]:
        """Return the config as a plain dict (for logging / artifacts)."""
        return asdict(self)


# ------------------------------------------------------------- env parsing


def _to_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on", "y"}


def _parse_float_list(value: str) -> list[float]:
    return [float(part) for part in value.split(",") if part.strip()]


def _parse_str_list(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


# Maps env var suffix -> (section, key, caster). ``None`` section = root key.
_ENV_MAP: dict[str, tuple[str | None, str, Any]] = {
    "OUTPUT_DIR": (None, "output_dir", str),
    "INPUT_VIDEO": (None, "input_video", str),
    "CONFIG": (None, "config", str),
    "AUDIO_WINDOW_S": ("audio", "window_s", float),
    "AUDIO_THRESHOLD_K": ("audio", "threshold_k", float),
    "AUDIO_PERCENTILE": ("audio", "percentile", float),
    "AUDIO_MERGE_GAP_S": ("audio", "merge_gap_s", float),
    "AUDIO_MIN_PEAK_S": ("audio", "min_peak_s", float),
    "SCOREBOARD_ENABLED": ("scoreboard", "enabled", _to_bool),
    "SCOREBOARD_ROI": ("scoreboard", "roi", _parse_float_list),
    "SCOREBOARD_SAMPLE_EVERY_S": ("scoreboard", "sample_every_s", float),
    "SCOREBOARD_OCR_LANG": ("scoreboard", "ocr_lang", str),
    "TESSERACT_CMD": ("scoreboard", "tesseract_cmd", str),
    "TARGET_MIN_S": ("selection", "target_min_s", float),
    "TARGET_MAX_S": ("selection", "target_max_s", float),
    "MAX_CLIPS": ("selection", "max_clips", int),
    "PRE_PAD_S": ("selection", "pre_pad_s", float),
    "POST_PAD_S": ("selection", "post_pad_s", float),
    "MERGE_GAP_S": ("selection", "merge_gap_s", float),
    "WEIGHT_AUDIO": ("selection", "weight_audio", float),
    "WEIGHT_EVENT": ("selection", "weight_event", float),
    "ASPECT": ("reframe", "aspect", str),
    "FOCUS_X": ("reframe", "focus_x", float),
    "TRANSFORM_COLOR_GRADE": ("transforms", "color_grade", _to_bool),
    "TRANSFORM_ZOOMPAN": ("transforms", "zoompan", _to_bool),
    "TRANSFORM_LOUDNORM": ("transforms", "loudnorm", _to_bool),
    "TRANSFORM_TEMPO": ("transforms", "tempo", _to_bool),
    "TEMPO_FACTOR": ("transforms", "tempo_factor", float),
    "CAPTIONS_MODE": ("captions", "mode", str),
    "CAPTIONS_SRT": ("captions", "srt", str),
    "WHISPER_MODEL": ("captions", "whisper_model", str),
    "CAPTIONS_MARGIN_V": ("captions", "margin_v", int),
    "RENDER_PRESETS": ("render", "presets", _parse_str_list),
    "RENDER_WIDTH": ("render", "width", int),
    "RENDER_HEIGHT": ("render", "height", int),
    "RENDER_FPS": ("render", "fps", int),
    "RENDER_BITRATE": ("render", "bitrate", str),
    "RENDER_AUDIO_BITRATE": ("render", "audio_bitrate", str),
    "RENDER_FADE_S": ("render", "fade_s", float),
    "RENDER_XFADE_S": ("render", "xfade_s", float),
    "LOG_LEVEL": ("logging", "level", str),
    "VERBOSE": ("logging", "verbose", _to_bool),
}


def _set_nested(data: dict[str, Any], section: str | None, key: str, value: Any) -> None:
    if section is None:
        data[key] = value
    else:
        data.setdefault(section, {})[key] = value


def _env_overrides() -> dict[str, Any]:
    """Read CHP_ environment variables into a nested dict."""
    overrides: dict[str, Any] = {}
    for suffix, (section, key, caster) in _ENV_MAP.items():
        raw = os.environ.get(ENV_PREFIX + suffix)
        if raw is None or raw == "":
            continue
        try:
            value = caster(raw)
        except (ValueError, TypeError) as exc:
            raise ConfigError(
                f"Invalid value for environment variable {ENV_PREFIX}{suffix}={raw!r}: {exc}"
            ) from exc
        _set_nested(overrides, section, key, value)
    return overrides


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into ``base`` (override wins)."""
    merged = dict(base)
    for key, value in override.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _load_file(path: str | Path) -> dict[str, Any]:
    """Load a YAML or JSON config file into a dict."""
    file_path = Path(path)
    if not file_path.exists():
        raise ConfigError(f"Config file not found: {file_path}")
    text = file_path.read_text(encoding="utf-8")
    if file_path.suffix.lower() in {".yaml", ".yml"}:
        if yaml is None:
            raise ConfigError("PyYAML is required to load YAML config files.")
        data = yaml.safe_load(text) or {}
    elif file_path.suffix.lower() == ".json":
        data = json.loads(text)
    else:
        raise ConfigError(
            f"Unsupported config file type: {file_path.suffix} "
            "(use .yaml, .yml or .json)"
        )
    if not isinstance(data, dict):
        raise ConfigError(f"Config file must contain a mapping: {file_path}")
    return data


# -------------------------------------------------------------- validation


def _validate(cfg: AppConfig) -> None:
    """Validate a built config; raise ConfigError on the first problem."""
    sel = cfg.selection
    if sel.target_min_s <= 0 or sel.target_max_s <= 0:
        raise ConfigError("selection.target_min_s and target_max_s must be > 0")
    if sel.target_min_s > sel.target_max_s:
        raise ConfigError(
            "selection.target_min_s must not exceed selection.target_max_s"
        )
    if sel.max_clips < 1:
        raise ConfigError("selection.max_clips must be >= 1")
    if sel.pre_pad_s < 0 or sel.post_pad_s < 0 or sel.merge_gap_s < 0:
        raise ConfigError("selection pads and merge_gap_s must be >= 0")

    if cfg.audio.window_s <= 0:
        raise ConfigError("audio.window_s must be > 0")
    if cfg.audio.percentile is not None and not 0 < cfg.audio.percentile <= 100:
        raise ConfigError("audio.percentile must be in (0, 100]")
    if cfg.audio.merge_gap_s < 0 or cfg.audio.min_peak_s < 0:
        raise ConfigError("audio.merge_gap_s and min_peak_s must be >= 0")

    if cfg.reframe.aspect not in {"16:9", "9:16"}:
        raise ConfigError("reframe.aspect must be '16:9' or '9:16'")
    if not 0.0 <= cfg.reframe.focus_x <= 1.0:
        raise ConfigError("reframe.focus_x must be between 0.0 and 1.0")

    if not 0.5 <= cfg.transforms.tempo_factor <= 2.0:
        raise ConfigError("transforms.tempo_factor must be between 0.5 and 2.0")

    if cfg.captions.mode not in {"off", "whisper", "srt"}:
        raise ConfigError("captions.mode must be 'off', 'whisper' or 'srt'")
    if cfg.captions.mode == "srt" and not cfg.captions.srt:
        raise ConfigError("captions.srt is required when captions.mode='srt'")
    if cfg.captions.margin_v < 0:
        raise ConfigError("captions.margin_v must be >= 0")

    if cfg.scoreboard.enabled:
        roi = cfg.scoreboard.roi
        if len(roi) != 4 or not all(0.0 <= v <= 1.0 for v in roi):
            raise ConfigError(
                "scoreboard.roi must be [left, top, right, bottom] "
                "with values in 0.0-1.0"
            )
        if roi[2] <= roi[0] or roi[3] <= roi[1]:
            raise ConfigError("scoreboard.roi right must exceed left, bottom must exceed top")
        if cfg.scoreboard.sample_every_s <= 0:
            raise ConfigError("scoreboard.sample_every_s must be > 0")

    allowed_presets = {"standard", "vertical"}
    for preset in cfg.render.presets:
        if preset not in allowed_presets:
            raise ConfigError(
                f"Unknown render preset {preset!r}; allowed: {sorted(allowed_presets)}"
            )
    if cfg.render.width <= 0 or cfg.render.height <= 0 or cfg.render.fps <= 0:
        raise ConfigError("render width, height and fps must be > 0")
    if cfg.render.fade_s < 0 or cfg.render.xfade_s < 0:
        raise ConfigError("render fade_s and xfade_s must be >= 0")


# -------------------------------------------------------------- construction


def default_config() -> AppConfig:
    """Return a config populated with built-in defaults."""
    return AppConfig()


def _build_from_dict(data: dict[str, Any]) -> AppConfig:
    """Build an AppConfig from a nested dict, ignoring unknown keys."""
    known_sections = {
        "audio": AudioConfig,
        "scoreboard": ScoreboardConfig,
        "selection": SelectionConfig,
        "reframe": ReframeConfig,
        "transforms": TransformConfig,
        "captions": CaptionConfig,
        "render": RenderConfig,
        "logging": LoggingConfig,
    }
    root_kwargs: dict[str, Any] = {}
    section_kwargs: dict[str, dict[str, Any]] = {}
    for key, value in data.items():
        if key in known_sections and isinstance(value, dict):
            section_kwargs[key] = value
        elif key in {"output_dir", "input_video", "config"}:
            root_kwargs[key] = value
        # Unknown top-level keys are ignored silently (forward-compatible).
    cfg = AppConfig(**root_kwargs)
    for section, cls in known_sections.items():
        if section in section_kwargs:
            known_fields = {f.name for f in fields(cls)}
            filtered = {
                k: v for k, v in section_kwargs[section].items()
                if k in known_fields
            }
            # Unknown keys inside a section are ignored (forward-compatible).
            setattr(cfg, section, cls(**filtered))
    return cfg


def load_config(
    config_path: str | Path | None = None,
    cli_overrides: dict[str, Any] | None = None,
    use_env: bool = True,
) -> AppConfig:
    """Load configuration with the documented precedence.

    Args:
        config_path: Explicit YAML/JSON config file. When None, looks for
            ``CHP_CONFIG`` in the environment, then ``configs/default.yaml``
            next to the current working directory (if it exists).
        cli_overrides: Nested dict of overrides (highest precedence).
        use_env: When False, ignore ``CHP_`` environment variables.

    Returns:
        A validated :class:`AppConfig`.

    Raises:
        ConfigError: On missing files or invalid values.
    """
    merged: dict[str, Any] = {}

    resolved_path = config_path or os.environ.get(ENV_PREFIX + "CONFIG")
    if resolved_path is None:
        candidate = Path("configs/default.yaml")
        if candidate.exists():
            resolved_path = candidate
    if resolved_path is not None:
        merged = _deep_merge(merged, _load_file(resolved_path))

    if use_env:
        merged = _deep_merge(merged, _env_overrides())
    if cli_overrides:
        merged = _deep_merge(merged, cli_overrides)

    cfg = _build_from_dict(merged)
    _validate(cfg)
    return cfg


def parse_set_overrides(pairs: list[str] | None) -> dict[str, Any]:
    """Parse ``--set section.key=value`` CLI pairs into a nested dict.

    Values are parsed as JSON when possible (so ``true``, ``1.5`` and
    ``[1, 2]`` work), otherwise kept as strings.
    """
    overrides: dict[str, Any] = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise ConfigError(
                f"Invalid --set value {pair!r}; expected section.key=value"
            )
        dotted, raw = pair.split("=", 1)
        parts = dotted.split(".")
        if len(parts) != 2:
            raise ConfigError(
                f"Invalid --set key {dotted!r}; expected section.key"
            )
        section, key = parts
        try:
            value: Any = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        _set_nested(overrides, section, key, value)
    return overrides
