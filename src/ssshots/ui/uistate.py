"""Editor state kept on the laptop (PLAN_003 R3), so every device sees the same suggestions, versions and tour.

One small JSON file per item in `out/<folder>/ui_state/`. Only these keys exist:
    tour_set                          the detail tour's photos, in order
    direction                         the AI director's chosen direction for this project
    photo.<id>.tray                   a photo's suggestions tray
    photo.<id>.seen                   queued AI jobs whose ideas were already added to the tray
    photo.<id>.versions.<direction>   the AI's versions of a photo's tour, per direction
Display preferences (shape shown, tabs, viewfinder, sort) stay in each browser.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from ..core.io import atomic_write_text
from ..core.workspace import Workspace

KEY = re.compile(r"^(tour_set|direction|photo\.[0-9a-f]{6,64}\.(tray|seen|versions\.[A-Za-z0-9][A-Za-z0-9 _&'()-]{0,49}))$")
PREFIX = re.compile(r"^photo\.[0-9a-f]{6,64}\.$")
MAX_BYTES = 2_000_000
_lock = threading.Lock()


def _dir(ws: Workspace) -> Path:
    return ws.out_dir / "ui_state"


def _path(ws: Workspace, key: str) -> Path:
    if not KEY.fullmatch(key) or key.endswith((" ", ".")):
        raise ValueError(f"unknown item '{key}'")
    return _dir(ws) / f"{key}.json"


def read(ws: Workspace, keys: list[str] | None = None, prefix: str | None = None) -> dict[str, Any]:
    """{key: value} for the given keys and every key starting with `prefix` (photo.<id>.); missing keys are left out."""
    if prefix and not PREFIX.fullmatch(prefix):
        raise ValueError(f"unknown prefix '{prefix}'")
    paths = {k: _path(ws, k) for k in keys or []}
    if prefix and _dir(ws).is_dir():
        for p in _dir(ws).glob(f"{prefix}*.json"):
            k = p.name.removesuffix(".json")
            if KEY.fullmatch(k):
                paths[k] = p
    out = {}
    for k, p in paths.items():
        try:
            out[k] = json.loads(p.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            continue
    return out


def write(ws: Workspace, key: str, value: Any) -> None:
    p = _path(ws, key)
    text = json.dumps(value, ensure_ascii=False)
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("too large")
    with _lock:  # one at a time: Windows refuses a second replace of the same file meanwhile
        p.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(5):
            try:
                atomic_write_text(p, text)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
