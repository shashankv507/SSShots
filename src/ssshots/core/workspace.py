"""Where everything lives for one input folder.

    <project>/.cache/                  shared across inputs (content-addressed)
        files.json                     path -> id registry
        capabilities.json              doctor output
        assets/<id[:2]>/<id>/...       analyzer results, proxies, masters
    <project>/out/<slug>/              per input folder (human-facing)
        media_index/assets.json
        logs/<stage>.jsonl             decisions
        overrides.yaml                 hand edits (created on demand)
        runs/<time>-<command>.json     run records
        <stream>/edit_plan.json, {preview,final}.mp4 with _report.txt and _plan.json, history/ (every export)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import xxhash

from .cache import AnalyzerCache
from .decisions import DecisionLog
from .hashing import FileRegistry


def input_slug(input_dir: Path) -> str:
    resolved = str(input_dir.resolve()).lower()
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", input_dir.resolve().name).strip("-") or "input"
    return f"{name[:40]}-{xxhash.xxh3_64_hexdigest(resolved.encode("utf-8"))[:6]}"


def _turns(assets_path: Path) -> dict[str, int]:
    """{asset id: turn} for photos stood upright (from the media index), cached by the index's mtime."""
    try:
        return dict(_turns_at(str(assets_path), assets_path.stat().st_mtime_ns))
    except OSError:
        return {}


@lru_cache(maxsize=8)
def _turns_at(path: str, _mtime: int) -> tuple[tuple[str, int], ...]:
    import json

    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    return tuple((a["id"], int(a["turn"])) for a in data.get("assets", []) if a.get("turn"))


@dataclass
class Workspace:
    project_dir: Path
    input_dir: Path
    overrides_file: Path | None = None  # a frozen copy of overrides.yaml (a queued job plans from the edits it was queued with)

    def __post_init__(self) -> None:
        self.project_dir = self.project_dir.resolve()
        self.input_dir = self.input_dir.resolve()

    @property
    def cache_dir(self) -> Path:
        return self.project_dir / ".cache"

    @property
    def out_dir(self) -> Path:
        return self.project_dir / "out" / input_slug(self.input_dir)

    @property
    def index_dir(self) -> Path:
        return self.out_dir / "media_index"

    @property
    def assets_path(self) -> Path:
        return self.index_dir / "assets.json"

    @property
    def overrides_path(self) -> Path:
        return self.overrides_file or self.out_dir / "overrides.yaml"

    def stream_dir(self, stream: str) -> Path:
        return self.out_dir / stream

    def registry(self) -> FileRegistry:
        return FileRegistry(self.cache_dir / "files.json")

    def cache(self) -> AnalyzerCache:
        return AnalyzerCache(self.cache_dir, _turns(self.assets_path))

    def decision_log(self, stage: str, *, append: bool = False) -> DecisionLog:
        return DecisionLog(self.out_dir / "logs" / f"{stage}.jsonl", append=append)
