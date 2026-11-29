"""Discover media in an input folder, identify each file by content, and write the asset list.

Phase 1 scope: discovery, identity, duplicate-file detection and incremental index updates.
Phase 2 adds metadata (exiftool/ffprobe), proxies and quality analysis on top of this.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..core.hashing import Identified
from ..core.io import read_json, write_json
from ..core.schema import INDEX_SCHEMA_VERSION, Asset, MediaIndex, MediaKind
from ..core.workspace import Workspace


@dataclass
class ScanResult:
    index: MediaIndex
    discovered: int = 0
    hashed: int = 0  # files whose bytes were read this run
    new: list[str] = field(default_factory=list)  # asset ids not in the previous index
    removed: list[str] = field(default_factory=list)
    duplicates: int = 0
    seconds: float = 0.0


class _NoLog:
    def record(self, *args, **kwargs) -> None:
        pass


def discover(input_dir: Path) -> list[Path]:
    """Media files under `input_dir`, recursively, skipping hidden/system entries; sorted for determinism."""
    found = []
    for p in input_dir.rglob("*"):
        rel = p.relative_to(input_dir)
        if any(part.startswith((".", "~$")) for part in rel.parts):
            continue
        if p.is_file() and MediaKind.from_path(p) is not None:
            found.append(p)
    return sorted(found, key=lambda p: str(p.relative_to(input_dir)).lower())


def _load_previous(ws: Workspace) -> dict[str, Asset]:
    if not ws.assets_path.exists():
        return {}
    try:
        idx = MediaIndex.model_validate(read_json(ws.assets_path))
    except Exception:  # noqa: BLE001 - incompatible or corrupt index: rebuild
        return {}
    return idx.by_id() if idx.schema_version == INDEX_SCHEMA_VERSION else {}


def scan(ws: Workspace, *, workers: int = 8, write: bool = True) -> ScanResult:
    """`write=False` identifies files and builds the index in memory only (no index, log or registry writes)."""
    start = time.perf_counter()
    if not ws.input_dir.is_dir():
        raise FileNotFoundError(f"input folder not found: {ws.input_dir}")
    registry = ws.registry()
    files = discover(ws.input_dir)

    # Fast path first (stat only); hash the rest in parallel.
    identified: dict[Path, Identified] = {}
    to_hash = []
    for p in files:
        hit = registry.lookup(p)
        if hit:
            identified[p] = hit
        else:
            to_hash.append(p)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for ident in pool.map(registry.identify, to_hash):
            identified[ident.path] = ident
    if write:
        registry.save()

    previous = _load_previous(ws)
    assets: dict[str, Asset] = {}
    duplicates = 0
    from contextlib import nullcontext

    with (ws.decision_log("scan") if write else nullcontext(_NoLog())) as log:
        for p in files:
            ident = identified[p]
            rel = str(p.relative_to(ws.input_dir))
            if ident.id in assets:
                assets[ident.id].duplicate_paths.append(rel)
                duplicates += 1
                log.record("scan", ident.id, "skip", "duplicate_file", note=rel, kept=assets[ident.id].path)
                continue
            prev = previous.get(ident.id)
            if prev is not None:
                # keep analysis fields from the earlier run; refresh path-level facts
                asset = prev.model_copy(update={"path": rel, "duplicate_paths": []})
            else:
                kind = MediaKind.from_path(p)
                assert kind is not None
                asset = Asset(id=ident.id, path=rel, kind=kind, size=ident.size, ext=p.suffix.lower())
            assets[ident.id] = asset
            log.record("scan", ident.id, "keep", "new" if prev is None else "known", note=rel)

    index = MediaIndex(input_dir=str(ws.input_dir), created=datetime.now(timezone.utc),
                       assets=list(assets.values()))
    if write:
        write_json(ws.assets_path, index.model_dump(mode="json"))
    return ScanResult(
        index=index,
        discovered=len(files),
        hashed=len(to_hash),
        new=[i for i in assets if i not in previous],
        removed=[i for i in previous if i not in assets],
        duplicates=duplicates,
        seconds=time.perf_counter() - start,
    )
