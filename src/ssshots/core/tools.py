"""Locate external binaries and run them with consistent settings."""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

# winget installs land here; a shell started before the install may not have them on PATH.
_EXTRA_DIRS = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ExifTool",
]


class ToolNotFound(RuntimeError):
    pass


@lru_cache(maxsize=None)
def find_tool(name: str) -> Path | None:
    found = shutil.which(name)
    if found:
        return Path(found)
    for d in _EXTRA_DIRS:
        for candidate in (d / f"{name}.exe", d / name):
            if candidate.is_file():
                return candidate
    return None


def require_tool(name: str) -> Path:
    path = find_tool(name)
    if path is None:
        raise ToolNotFound(f"'{name}' not found on PATH. Run `ssshots doctor` for setup help.")
    return path


def run(args: list[str | Path], *, timeout: float | None = 120, check: bool = False,
        cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run a tool, capturing UTF-8 text output. args[0] is a tool name or a path."""
    exe = args[0]
    if isinstance(exe, str) and not Path(exe).is_file():
        exe = require_tool(exe)
    return subprocess.run(
        [str(exe), *map(str, args[1:])],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=check,
        cwd=cwd,
    )
