"""Content-addressed asset identity with a fast (size, mtime) path.

An asset id is xxh3_128 over (size || first 4 MiB || last 4 MiB). It is stable across renames
and moves, cheap for multi-GB videos, and collisions on real camera files are not a practical
concern. The registry maps resolved paths to ids so unchanged files are never re-read.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import xxhash

CHUNK = 4 * 1024 * 1024
REGISTRY_VERSION = 1


def content_id(path: Path, chunk: int = CHUNK) -> str:
    size = path.stat().st_size
    h = xxhash.xxh3_128()
    h.update(size.to_bytes(8, "little"))
    with path.open("rb") as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(chunk, size - chunk))
            h.update(f.read(chunk))
    return h.hexdigest()


@dataclass(frozen=True)
class Identified:
    path: Path
    id: str
    size: int
    cached: bool  # True if the fast path matched and no bytes were read


class FileRegistry:
    """Persistent map of path -> (size, mtime_ns, id), stored at `.cache/files.json`."""

    def __init__(self, path: Path):
        self.path = path
        self._entries: dict[str, dict] = {}
        self._dirty = False
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("version") == REGISTRY_VERSION:
                self._entries = data.get("files", {})

    @staticmethod
    def _key(path: Path) -> str:
        return os.path.normcase(str(path.resolve()))

    def lookup(self, path: Path) -> Identified | None:
        st = path.stat()
        entry = self._entries.get(self._key(path))
        if entry and entry["size"] == st.st_size and entry["mtime_ns"] == st.st_mtime_ns:
            return Identified(path, entry["id"], st.st_size, cached=True)
        return None

    def identify(self, path: Path) -> Identified:
        hit = self.lookup(path)
        if hit:
            return hit
        st = path.stat()
        cid = content_id(path)
        self._entries[self._key(path)] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "id": cid}
        self._dirty = True
        return Identified(path, cid, st.st_size, cached=False)

    def forget_missing(self) -> int:
        missing = [k for k in self._entries if not Path(k).exists()]
        for k in missing:
            del self._entries[k]
        self._dirty |= bool(missing)
        return len(missing)

    def save(self) -> None:
        if not self._dirty:
            return
        from .io import atomic_write_text

        atomic_write_text(self.path, json.dumps({"version": REGISTRY_VERSION, "files": self._entries}))
        self._dirty = False
