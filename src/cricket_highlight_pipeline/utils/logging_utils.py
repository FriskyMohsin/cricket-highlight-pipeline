"""Structured logging helpers for the pipeline.

Every run writes a human-readable log to the console and, when an output
directory is given, a per-run log file inside it.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

DEFAULT_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(
    level: str = "INFO",
    verbose: bool = False,
    log_file: str | Path | None = None,
) -> logging.Logger:
    """Configure the root logger and return the pipeline logger.

    Args:
        level: Log level name (DEBUG, INFO, WARNING, ...).
        verbose: When True, force DEBUG level regardless of ``level``.
        log_file: Optional path to also write logs to a file.

    Returns:
        A logger named ``cricket_highlight_pipeline``.
    """
    resolved_level = "DEBUG" if verbose else level.upper()
    numeric = getattr(logging, resolved_level, logging.INFO)

    logger = logging.getLogger("cricket_highlight_pipeline")
    logger.setLevel(numeric)
    logger.propagate = False

    # Remove any handlers attached by a previous setup (e.g. in tests).
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(DEFAULT_FORMAT, datefmt=DATE_FORMAT)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    logger.addHandler(console)

    if log_file is not None:
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


def get_logger(name: str = "cricket_highlight_pipeline") -> logging.Logger:
    """Return a child logger under the pipeline namespace."""
    return logging.getLogger(name)
