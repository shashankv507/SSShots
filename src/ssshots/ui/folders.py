"""Choosing a trip's folder: shortcuts, a folder listing with photo and clip counts, and Windows' own folder window."""

from __future__ import annotations

import os
import string
import subprocess
import sys
import threading
import time
from pathlib import Path

from ..core.schema import IMAGE_EXTS, VIDEO_EXTS

COUNT_LIMIT = 5000  # a folder with more files than this is reported as "5000+"


def places() -> list[dict]:
    """Where photos usually are: only the ones that exist, without repeats."""
    home = Path.home()
    drive = [Path(v) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial") if (v := os.environ.get(k))]
    wanted = [("Pictures", home / "Pictures"), *(("OneDrive Pictures", d / "Pictures") for d in drive), ("Videos", home / "Videos"), *(("OneDrive Videos", d / "Videos") for d in drive),
              ("Desktop", home / "Desktop"), *(("OneDrive Desktop", d / "Desktop") for d in drive),
              ("Downloads", home / "Downloads"), ("Documents", home / "Documents")]
    wanted += [(f"{c}:", Path(f"{c}:\\")) for c in string.ascii_uppercase]
    out: list[dict] = []
    for name, p in wanted:
        try:
            if p.is_dir() and str(p) not in {o["path"] for o in out}:
                out.append({"name": name, "path": str(p)})
        except OSError:  # a drive with nothing in it
            continue
    return out


def count_media(folder: Path, deadline: float) -> dict:
    """Photos and clips in the folder and its subfolders (a scan takes them all); `more`: stopped early."""
    photos = clips = 0
    stack = [str(folder)]
    while stack:
        if time.monotonic() > deadline or photos + clips >= COUNT_LIMIT:
            return {"photos": photos, "clips": clips, "more": True}
        try:
            with os.scandir(stack.pop()) as it:
                for k, e in enumerate(it):
                    if k % 200 == 199 and time.monotonic() > deadline:  # one folder can hold a hundred thousand files
                        return {"photos": photos, "clips": clips, "more": True}
                    if e.name.startswith((".", "$")):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        ext = os.path.splitext(e.name)[1].lower()
                        photos += ext in IMAGE_EXTS
                        clips += ext in VIDEO_EXTS
        except OSError:  # no access, or gone
            continue
    return {"photos": photos, "clips": clips, "more": False}


def clean(path: str) -> Path:
    """A typed or pasted path: without quotes, and a file means the folder it's in."""
    p = Path(os.path.expandvars(path.strip().strip('"').strip("'").strip())).expanduser()
    return p.parent if p.is_file() else p


def listing(path: str, budget_s: float = 1.2) -> dict:
    if not path.strip():
        return {"path": "", "parent": None, "dirs": places(), "places": places(), "crumbs": []}
    p = clean(path)
    if not p.is_absolute() or not p.is_dir():
        raise FileNotFoundError("no such folder")
    p = Path(os.path.normpath(p))
    with os.scandir(p) as it:
        dirs = sorted((e for e in it if not e.name.startswith((".", "$")) and e.is_dir()), key=lambda e: e.name.lower())
    now = time.monotonic()
    here = count_media(p, now + budget_s / 2)
    rows = []
    for e in dirs[:500]:
        left = now + budget_s - time.monotonic()
        # each subfolder gets a fair share of what's left, so one huge folder can't use it all up
        rows.append({"name": e.name, "path": e.path,
                     **(count_media(Path(e.path), time.monotonic() + max(0.02, left / 8)) if left > 0 else {"photos": None, "clips": None, "more": True})})
    direct = sum(1 for f in p.iterdir() if f.suffix.lower() in IMAGE_EXTS | VIDEO_EXTS)
    crumbs = [{"name": (c.name or str(c).rstrip("\\")), "path": str(c)} for c in [*reversed(p.parents), p]]
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else "", "media_files": direct, **here, "dirs": rows,
            "places": places(), "crumbs": crumbs}


# Windows' own folder window, in a process of its own: Tk must not run on a server thread, and it can be closed from here
_PICK = """
import sys, tkinter as tk
from tkinter import filedialog
root = tk.Tk(); root.title("SSShots"); root.attributes("-alpha", 0.0); root.attributes("-topmost", True)
root.geometry("1x1+%d+%d" % (root.winfo_screenwidth() // 2 - 400, root.winfo_screenheight() // 2 - 300))
root.update(); root.lift(); root.focus_force()
path = filedialog.askdirectory(parent=root, title="Choose the folder with your photos and clips", mustexist=True, initialdir=sys.argv[1] or None)
sys.stdout.buffer.write((path or "").encode("utf-8"))
"""
_open: subprocess.Popen | None = None
_lock = threading.Lock()


def close_window() -> None:
    with _lock:
        if _open is not None and _open.poll() is None:
            _open.kill()


def ask_windows(start: str = "", timeout_s: float = 600) -> str | None:
    """The folder picked in Windows' folder window (on this computer's screen), or None if it was cancelled.
    Asking again closes a window that's still open."""
    global _open
    close_window()
    start = start if start and Path(start).is_dir() else ""
    proc = subprocess.Popen([sys.executable, "-c", _PICK, start], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    with _lock:
        _open = proc
    try:
        out, err = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        return None
    if proc.returncode and err:
        raise RuntimeError("Windows' folder window couldn't be opened: choose from the list instead")
    path = out.decode("utf-8").strip()
    return str(Path(path)) if path else None
