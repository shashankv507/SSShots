"""Photos and videos sent from the phone (PLAN_003 R4): resumable chunked uploads into a project's folder.

A file is announced (`start`), sent in chunks of at most CHUNK_MAX bytes at the offset the laptop already has (so a
dropped connection, a reload or a restart continues where it stopped), then checked and kept (`_finish`):
- the name is cleaned (no folders, no `..`, no Windows reserved names, not hidden);
- only the accepted extensions, and the content must open (Pillow for photos, ffprobe for videos);
- the same content already in the folder is not stored twice; a name already taken gets a suffix, nothing is
  overwritten;
- a size limit per file, and enough free disk before anything is written (KEEP_FREE stays free).

Where files land: a project made from the phone is a folder under the upload root (default
%USERPROFILE%\\Pictures\\SSShots from phone); a laptop project gets a `From phone` folder inside its own folder, so the
user's files are never touched. Partial files live in a hidden `.ssshots-partial` folder next to them (the scanner
skips hidden folders) and are removed after PARTIAL_DAYS.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from ..core.schema import IMAGE_EXTS, VIDEO_EXTS

CHUNK_MAX = 16 * 1024 * 1024  # the page sends 8 MB
MAX_FILE = 20 * 1024**3
KEEP_FREE = 10 * 1024**3
PARTIAL_DIR = ".ssshots-partial"
PARTIAL_DAYS = 2
FROM_PHONE = "From phone"
ACCEPTED = IMAGE_EXTS | VIDEO_EXTS
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_ID = re.compile(r"^[0-9a-f]{32}$")


class Refused(Exception):
    """A file or request the laptop won't take; the message is for the user."""

    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def default_root() -> Path:
    env = os.environ.get("SSSHOTS_UPLOAD_ROOT")  # (tests)
    return Path(env) if env else Path.home() / "Pictures" / "SSShots from phone"


def clean_name(name: str, *, fallback: str = "upload") -> str:
    """A safe file or folder name: the last part only, no characters Windows refuses, not hidden, not reserved."""
    name = re.split(r"[\\/]", str(name or ""))[-1]
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip().rstrip(". ").lstrip(".").strip()
    stem, dot, ext = name.rpartition(".") if "." in name else (name, "", "")
    if stem.lower() in _RESERVED or (not dot and name.lower() in _RESERVED):
        name = "_" + name
    if len(name) > 150:
        name = name[:150 - len(ext) - 1] + "." + ext if dot and len(ext) < 10 else name[:150]
    return name or fallback


def refusal_for(name: str) -> str | None:
    ext = Path(name).suffix.lower()
    if ext in ACCEPTED:
        return None
    if ext == ".dng":
        return "RAW photos (.dng) aren't supported: send the JPEG or HEIC version"
    return f"{ext or 'This kind of file'} isn't a photo or video SSShots can use"


def _sha1(p: Path) -> str:
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def check_content(p: Path, ext: str) -> str | None:
    """None if the file really is a photo/video of its kind, else the reason."""
    try:
        if ext in IMAGE_EXTS:
            from PIL import Image

            from ..ingest.images import register_heif

            register_heif()
            with Image.open(p) as im:
                im.verify()
        else:
            from ..core.ffmpeg import ffprobe_json

            streams = ffprobe_json(p, timeout=120).get("streams", [])
            if not any(s.get("codec_type") == "video" for s in streams):
                return "no video in this file"
    except Exception:  # noqa: BLE001 - any failure to open means it isn't what its name says
        return "this file isn't a readable photo or video"
    return None


def capture_info(paths: list[Path]) -> dict[str, dict[str, bool]]:
    """{file name: {date, place}}: whether the camera's capture date and location arrived (R36)."""
    if not paths:
        return {}
    try:
        from ..ingest.metadata import _gps, _key, exiftool_batch

        recs = exiftool_batch(paths)
    except Exception:  # noqa: BLE001 - exiftool missing: nothing to report
        return {}
    out = {}
    for p in paths:
        rec = recs.get(_key(p), {})
        date = any(k.split(":")[-1] in ("DateTimeOriginal", "CreateDate", "CreationDate")
                   and str(v).strip() and not str(v).startswith("0000") for k, v in rec.items())
        try:
            place = _gps(rec) is not None
        except Exception:  # noqa: BLE001
            place = False
        out[p.name] = {"date": date, "place": place}
    return out


class Uploads:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._busy: set[str] = set()

    # --- where ---------------------------------------------------------------------------------
    @staticmethod
    def target(input_dir: Path, root: Path) -> Path:
        """Where a project's phone files go: the project folder itself if made from the phone, else `From phone`."""
        try:
            made_here = input_dir.resolve().parent == root.resolve()
        except OSError:
            made_here = False
        return input_dir if made_here else input_dir / FROM_PHONE

    @staticmethod
    def new_project_dir(root: Path, name: str) -> Path:
        base = clean_name(name, fallback=time.strftime("Phone %Y-%m-%d"))
        root.mkdir(parents=True, exist_ok=True)
        for n in range(1, 1000):
            d = root / (base if n == 1 else f"{base} ({n})")
            if not d.exists():
                d.mkdir()
                return d
        raise Refused("Too many projects with that name")

    # --- one file -----------------------------------------------------------------------------
    @staticmethod
    def upload_id(target: Path, name: str, size: int, modified: int) -> str:
        key = f"{os.path.normcase(str(target.resolve()))}|{name}|{size}|{modified}"
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]

    @staticmethod
    def partial_paths(target: Path, uid: str) -> tuple[Path, Path]:
        d = target / PARTIAL_DIR
        return d / f"{uid}.part", d / f"{uid}.json"

    @staticmethod
    def sweep(target: Path) -> None:
        d = target / PARTIAL_DIR
        if not d.is_dir():
            return
        old = time.time() - PARTIAL_DAYS * 86400
        for p in d.iterdir():
            try:
                if p.stat().st_mtime < old:
                    p.unlink()
            except OSError:
                pass

    def start(self, target: Path, name: str, size: int, modified: int = 0) -> dict[str, Any]:
        """Announce a file. Returns {id, received} (received > 0: continue where it stopped)."""
        shown = clean_name(name)
        why = refusal_for(shown)
        if why:
            raise Refused(why, 415)
        if not 0 < size <= MAX_FILE:
            raise Refused(f"Files up to {MAX_FILE // 1024**3} GB can be sent" if size > 0 else "This file is empty")
        target.mkdir(parents=True, exist_ok=True)
        self.sweep(target)
        uid = self.upload_id(target, shown, size, modified)
        part, meta = self.partial_paths(target, uid)
        received = part.stat().st_size if part.exists() else 0
        free = shutil.disk_usage(target).free
        if free - (size - received) < KEEP_FREE:
            raise Refused(f"Not enough space on the laptop: {free / 1024**3:.1f} GB free, this file needs "
                          f"{(size - received) / 1024**3:.1f} GB and {KEEP_FREE // 1024**3} GB must stay free", 507)
        part.parent.mkdir(exist_ok=True)
        if not meta.exists():
            meta.write_text(json.dumps({"name": shown, "size": size, "modified": modified}), encoding="utf-8")
        part.touch()
        return {"id": uid, "received": received, "name": shown}

    def meta(self, target: Path, uid: str) -> dict[str, Any]:
        if not _ID.match(uid):
            raise Refused("No such upload", 404)
        part, meta = self.partial_paths(target, uid)
        if not meta.exists() or not part.exists():
            raise Refused("No such upload: start it again", 404)
        return json.loads(meta.read_text(encoding="utf-8")) | {"received": part.stat().st_size}

    def claim(self, uid: str) -> bool:
        with self._lock:
            if uid in self._busy:
                return False
            self._busy.add(uid)
            return True

    def release(self, uid: str) -> None:
        with self._lock:
            self._busy.discard(uid)

    def finish(self, target: Path, uid: str) -> dict[str, Any]:
        """The whole file is here: check it, then keep it (or not). Removes the partial either way."""
        m = self.meta(target, uid)
        part, meta = self.partial_paths(target, uid)
        name, ext = m["name"], Path(m["name"]).suffix.lower()
        try:
            why = check_content(part, ext)
            if why:
                return {"status": "refused", "name": name, "reason": why}
            size, sha = part.stat().st_size, _sha1(part)
            for other in target.iterdir():
                if other.is_file() and other.stat().st_size == size and _sha1(other) == sha:
                    return {"status": "duplicate", "name": other.name}
            dest, n = target / name, 2
            while dest.exists():
                dest = target / f"{Path(name).stem} ({n}){Path(name).suffix}"
                n += 1
            os.replace(part, dest)
            if m.get("modified"):  # the phone's own date for the file: the fallback when the photo has no capture date
                t = m["modified"] / 1000
                os.utime(dest, (t, t))
            return {"status": "stored", "name": dest.name, "sha1": sha}
        finally:
            part.unlink(missing_ok=True)
            meta.unlink(missing_ok=True)
            try:
                part.parent.rmdir()  # (only if empty)
            except OSError:
                pass
