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


def _run_cancellable(cmd: list[str], *, timeout: float | None, check: bool,
                     cwd: Path | None) -> subprocess.CompletedProcess[str]:
    """Like subprocess.run, but the process is stopped as soon as the job is cancelled."""
    import time

    from .cancel import check as check_cancel

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                            errors="replace", cwd=cwd)
    t0 = time.monotonic()
    while True:
        try:
            out, err = proc.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            try:
                check_cancel()
                if timeout is not None and time.monotonic() - t0 > timeout:
                    raise subprocess.TimeoutExpired(cmd, timeout)
            except BaseException:
                proc.kill()
                proc.communicate()
                raise
    res = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    if check:
        res.check_returncode()
    return res


def run(args: list[str | Path], *, timeout: float | None = 120, check: bool = False,
        cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run a tool, capturing UTF-8 text output. args[0] is a tool name or a path."""
    exe = args[0]
    if isinstance(exe, str) and not Path(exe).is_file():
        exe = require_tool(exe)
    from .cancel import current

    if current() is not None:  # inside a job: stoppable
        return _run_cancellable([str(exe), *map(str, args[1:])], timeout=timeout, check=check, cwd=cwd)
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
