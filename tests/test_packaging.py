"""Packaging regression tests: dependency pins that exist because a
live install broke without them."""

from __future__ import annotations

import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_whisper_extra_pins_av_below_14() -> None:
    """faster-whisper 1.2.x calls av.open(..., metadata_errors=...),
    which PyAV removed in 14.0. A fresh ``pip install -e '.[whisper]'``
    once resolved av 19 and every transcription crashed with
    ``TypeError: open() got an unexpected keyword argument
    'metadata_errors'`` — the pin must stay."""
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
    whisper = data["project"]["optional-dependencies"]["whisper"]
    assert any(
        dep.startswith("av>=") and "<14" in dep for dep in whisper
    ), f"whisper extra lost its av pin: {whisper}"
