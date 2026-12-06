"""Media helpers: ffmpeg/ffprobe discovery, safe subprocess execution,
temporary-directory management and time formatting.
"""

from __future__ import annotations

import contextlib
import shutil
import subprocess
import tempfile
from pathlib import Path


class MediaError(RuntimeError):
    """Raised when a media tool or media file cannot be used."""


def require_binary(name: str) -> str:
    """Return the full path of a required binary or raise an actionable error.

    Args:
        name: Binary name, e.g. ``"ffmpeg"`` or ``"ffprobe"``.

    Raises:
        MediaError: If the binary is not on ``PATH``.
    """
    path = shutil.which(name)
    if path is None:
        raise MediaError(
            f"Required binary '{name}' was not found on PATH. "
            f"Install ffmpeg (which provides both ffmpeg and ffprobe), e.g. "
            f"on Ubuntu/Debian: 'sudo apt install ffmpeg'; on macOS: "
            f"'brew install ffmpeg'; on Windows: download a static build "
            f"from https://ffmpeg.org/download.html and add it to PATH."
        )
    return path


def check_ffmpeg() -> tuple[str, str]:
    """Verify ffmpeg and ffprobe are available.

    Returns:
        Tuple of (ffmpeg_path, ffprobe_path).

    Raises:
        MediaError: If either binary is missing.
    """
    return require_binary("ffmpeg"), require_binary("ffprobe")


def run_command(
    cmd: list[str],
    *,
    timeout: float | None = 300,
    check: bool = True,
    cwd: str | Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess safely with a timeout and captured output.

    Args:
        cmd: Command and arguments (no shell).
        timeout: Seconds before the process is killed (None = no timeout).
        check: When True, raise :class:`MediaError` on non-zero exit.
        cwd: Working directory for the command.

    Returns:
        The completed process (stdout/stderr captured as text).

    Raises:
        MediaError: If the command fails (and ``check`` is True) or times out.
    """
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(cwd) if cwd is not None else None,
        )
    except FileNotFoundError as exc:
        raise MediaError(
            f"Command not found: {cmd[0]!r}. Is it installed and on PATH?"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError(
            f"Command timed out after {timeout}s: {' '.join(cmd)}"
        ) from exc

    if check and result.returncode != 0:
        raise MediaError(
            f"Command failed (exit {result.returncode}): {' '.join(cmd)}\n"
            f"stderr: {result.stderr.strip()[-2000:]}"
        )
    return result


@contextlib.contextmanager
def temp_workdir(prefix: str = "chp-"):
    """Yield a temporary directory that is removed on exit.

    Args:
        prefix: Prefix for the temporary directory name.

    Yields:
        Path to the temporary directory.
    """
    with tempfile.TemporaryDirectory(prefix=prefix) as tmp:
        yield Path(tmp)


def format_time(seconds: float) -> str:
    """Format seconds as ``HH:MM:SS.mmm`` (ffmpeg-friendly)."""
    seconds = max(0.0, float(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{int(hours):02d}:{int(minutes):02d}:{secs:06.3f}"


def format_duration(seconds: float) -> str:
    """Format a duration as a short human string, e.g. ``2m 30s``."""
    seconds = max(0.0, float(seconds))
    minutes, secs = divmod(seconds, 60)
    if minutes >= 1:
        return f"{int(minutes)}m {secs:.0f}s"
    return f"{secs:.1f}s"


def ensure_dir(path: str | Path) -> Path:
    """Create a directory (including parents) if needed and return it."""
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target
