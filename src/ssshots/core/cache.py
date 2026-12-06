"""Analyzer-versioned result cache.

Layout: `.cache/assets/<id[:2]>/<id>/<analyzer>@<version>-<params8>.<ext>`

The key includes the analyzer version and a hash of its parameters, so changing a threshold or
upgrading a model only invalidates that analyzer's results, and only for the affected assets.
"""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
import xxhash
from pydantic import BaseModel

from .io import atomic_write_bytes, write_json

T = TypeVar("T")


def params_hash(params: BaseModel | Mapping[str, Any] | None) -> str:
    if params is None:
        payload: Any = {}
    elif isinstance(params, BaseModel):
        payload = params.model_dump(mode="json")
    else:
        payload = dict(params)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return xxhash.xxh3_64_hexdigest(canonical.encode("utf-8"))[:8]


class AnalyzerCache:
    def __init__(self, root: Path, turns: dict[str, int] | None = None):
        self.root = root
        self.hits = 0
        self.misses = 0
        # photos stood upright by a turn (Asset.turn): everything cached about their pixels lives apart, keyed by the
        # turn, so a turned photo never reuses copies or measurements made sideways (and undoing it finds the old ones)
        self.turns: dict[str, int] = dict(turns or {})

    def asset_dir(self, asset_id: str) -> Path:
        turn = self.turns.get(asset_id, 0)
        return self.root / "assets" / asset_id[:2] / (f"{asset_id}~t{turn}" if turn else asset_id)

    def unturned(self) -> AnalyzerCache:
        """The same cache without turns: for facts about the file as stored (such as which way is up)."""
        return AnalyzerCache(self.root)

    def path_for(self, asset_id: str, analyzer: str, version: int, params=None, ext: str = "json") -> Path:
        return self.asset_dir(asset_id) / f"{analyzer}@{version}-{params_hash(params)}.{ext}"

    # JSON results -------------------------------------------------------
    def get(self, asset_id: str, analyzer: str, version: int, params=None) -> Any | None:
        p = self.path_for(asset_id, analyzer, version, params)
        if not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    def put(self, asset_id: str, analyzer: str, version: int, params, value: Any) -> Path:
        p = self.path_for(asset_id, analyzer, version, params)
        write_json(p, value)
        return p

    def get_or_compute(self, asset_id: str, analyzer: str, version: int, params,
                       compute: Callable[[], T]) -> tuple[T, bool]:
        """Return (result, was_cached)."""
        found = self.get(asset_id, analyzer, version, params)
        if found is not None:
            self.hits += 1
            return found, True
        self.misses += 1
        value = compute()
        self.put(asset_id, analyzer, version, params, value)
        return value, False

    # Array results ------------------------------------------------------
    def get_array(self, asset_id: str, analyzer: str, version: int, params=None) -> np.ndarray | None:
        p = self.path_for(asset_id, analyzer, version, params, ext="npy")
        return np.load(p, allow_pickle=False) if p.exists() else None

    def put_array(self, asset_id: str, analyzer: str, version: int, params, arr: np.ndarray) -> Path:
        p = self.path_for(asset_id, analyzer, version, params, ext="npy")
        buf = io.BytesIO()
        np.save(buf, arr, allow_pickle=False)
        atomic_write_bytes(p, buf.getvalue())
        return p

    # Derived media files (proxies, masters) -------------------------------
    def media_path(self, asset_id: str, name: str) -> Path:
        """Location for a derived file such as `proxy_960.mp4`; the caller writes it."""
        p = self.asset_dir(asset_id) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
