"""Find and download music for posts (PLAN_004 I4, at the user's request): only from sources with a published catalogue
or API and a licence that allows music in a video posted on Instagram, and only on the user's search.

- **incompetech** (Kevin MacLeod): its public catalogue (`pieces.json`: tempo, feel, instruments, length), all
  CC BY 4.0 with a fixed credit line. Cached for a week.
- **Jamendo**, through Openverse's open API: full songs licensed CC BY or CC0 only.
Left out: NC (non-commercial: unclear on a Creator account), ND (setting music to video adapts it), SA, and sources
without a download API (Pixabay Music, YouTube Audio Library).

A download is checked (an audio file, 20 s to 15 min, at most 60 MB), saved under a new name in `music/` (never
overwriting), and its licence row is appended to `music/README.md`. What gets recorded comes from the source itself
(looked up again by id on the laptop), never from the page. Searches send only the words typed, with a generic
User-Agent.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from ..core.ffmpeg import ffprobe_json

USER_AGENT = "SSShots/0.1 (local photo app)"
INCOMPETECH_LIST = "https://incompetech.com/music/royalty-free/pieces.json"
INCOMPETECH_MP3 = "https://incompetech.com/music/royalty-free/mp3-royaltyfree/"
INCOMPETECH_CREDIT = ('"{title}" Kevin MacLeod (incompetech.com), Licensed under Creative Commons: By Attribution 4.0 '
                      "License, http://creativecommons.org/licenses/by/4.0/")
OPENVERSE = "https://api.openverse.org/v1/audio/"
JAMENDO_HOSTS = ("jamendo.com",)
CATALOG_MAX_AGE_S = 7 * 24 * 3600
MAX_MB = 60
MIN_S, MAX_S = 20.0, 900.0
TIMEOUT_S = 30
PACE_FEELS = {"calm": ["Calming", "Relaxed"], "steady": ["Bright", "Relaxed", "Grooving", "Uplifting"],
              "lively": ["Bouncy", "Driving", "Uplifting", "Grooving"]}
PACE_BPM = {"calm": (60, 95), "steady": (85, 120), "lively": (110, 150)}
GLOOMY = {"Dark", "Eerie", "Unnerving", "Suspenseful", "Aggressive", "Somber"}  # left out unless asked for

_lock = threading.Lock()
_last = [0.0]


class SourceError(RuntimeError):
    """The music source couldn't be reached or refused (message for the user)."""


def _open(url: str, *, max_bytes: int | None = None) -> bytes:
    with _lock:  # one request per second
        wait = 1.0 - (time.monotonic() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            data = r.read((max_bytes + 1) if max_bytes else -1)
    except Exception as e:  # noqa: BLE001
        raise SourceError("The music site didn't answer. Try again in a minute.") from e
    if max_bytes and len(data) > max_bytes:
        raise SourceError(f"That file is bigger than {MAX_MB} MB")
    return data


# --- incompetech ---------------------------------------------------------------------------------------------
def incompetech_catalog(cache_dir: Path) -> list[dict]:
    f = cache_dir / "incompetech_pieces.json"
    if f.exists() and time.time() - f.stat().st_mtime < CATALOG_MAX_AGE_S:
        return json.loads(f.read_text(encoding="utf-8"))
    data = json.loads(_open(INCOMPETECH_LIST))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data), encoding="utf-8")
    return data


def _seconds(length: str) -> float:
    try:
        parts = [float(p) for p in str(length).split(":")]
    except ValueError:
        return 0.0
    return sum(p * 60 ** i for i, p in enumerate(reversed(parts)))


def _incompetech_item(x: dict) -> dict:
    feels = [f.strip() for f in (x.get("feel") or "").split(",") if f.strip()]
    return {"source": "incompetech", "id": x["filename"], "title": x["title"], "creator": "Kevin MacLeod",
            "bpm": int(x["bpm"]) if str(x.get("bpm", "")).isdigit() else None, "seconds": _seconds(x.get("length", "")),
            "tags": feels, "about": (x.get("description") or "")[:160], "instruments": x.get("instruments") or "",
            "licence": "CC BY 4.0", "credit": INCOMPETECH_CREDIT.format(title=x["title"]),
            "page": "https://incompetech.com/music/royalty-free/music.html",
            "listen": INCOMPETECH_MP3 + urllib.parse.quote(x["filename"])}


def search_incompetech(catalog: list[dict], query: str, pace: str, limit: int = 12) -> list[dict]:
    words = [w.lower() for w in re.findall(r"\w+", query)]
    lo, hi = PACE_BPM.get(pace, (0, 999))
    want = set(PACE_FEELS.get(pace, []))
    out = []
    for x in catalog:
        it = _incompetech_item(x)
        if not it["seconds"] or not MIN_S <= it["seconds"] <= MAX_S:
            continue
        text = " ".join([it["title"], it["about"], it["instruments"], " ".join(it["tags"])]).lower()
        if words and not all(w in text for w in words):
            continue
        if not words and set(it["tags"]) & GLOOMY:  # dark moods only when searched for
            continue
        s = len(set(it["tags"]) & want) * 2
        if it["bpm"] and any(lo <= b <= hi for b in (it["bpm"], it["bpm"] / 2, it["bpm"] * 2)):
            s += 3
        out.append((s, it["seconds"], it))
    out.sort(key=lambda r: (-r[0], abs(r[1] - 180)))  # best fit, then nearest a usual 3 minutes
    return [it for _, _, it in out[:limit]]


# --- Jamendo, through Openverse ------------------------------------------------------------------------------
def _openverse_item(r: dict) -> dict | None:
    lic = r.get("license")
    url = r.get("url") or ""
    if lic not in ("by", "cc0") or not any(h in urllib.parse.urlsplit(url).netloc for h in JAMENDO_HOSTS):
        return None
    licence = f"CC BY {r.get('license_version') or '4.0'}" if lic == "by" else "CC0 1.0"
    return {"source": "jamendo", "id": r["id"], "title": r.get("title") or "Untitled", "creator": r.get("creator") or "",
            "bpm": None, "seconds": round((r.get("duration") or 0) / 1000), "tags": r.get("genres") or [],
            "about": "", "instruments": "", "licence": licence,
            "credit": (r.get("attribution") or "") if lic == "by" else "", "page": r.get("foreign_landing_url") or "",
            "listen": url}


def search_jamendo(query: str, pace: str, limit: int = 12) -> list[dict]:
    q = query.strip() or {"calm": "calm", "steady": "travel", "lively": "upbeat"}.get(pace, "travel")  # (Openverse matches every word)
    params = urllib.parse.urlencode({"q": q, "license": "by,cc0", "source": "jamendo", "length": "medium,long",
                                     "page_size": limit})
    data = json.loads(_open(f"{OPENVERSE}?{params}"))
    items = [_openverse_item(r) for r in data.get("results", [])]
    return [i for i in items if i and MIN_S <= i["seconds"] <= MAX_S]


def jamendo_by_id(audio_id: str) -> dict:
    if not re.fullmatch(r"[0-9a-f-]{36}", audio_id):
        raise ValueError("not an Openverse id")
    it = _openverse_item(json.loads(_open(f"{OPENVERSE}{audio_id}/")))
    if it is None:
        raise ValueError("That track isn't CC BY or CC0 on Jamendo")
    return it


def search(source: str, query: str, pace: str, cache_dir: Path) -> list[dict]:
    if source == "incompetech":
        return search_incompetech(incompetech_catalog(cache_dir), query, pace)
    if source == "jamendo":
        return search_jamendo(query, pace)
    raise ValueError("source: incompetech or jamendo")


def lookup(source: str, item_id: str, cache_dir: Path) -> dict:
    """The track as its source describes it (never what the page sent)."""
    if source == "incompetech":
        x = next((x for x in incompetech_catalog(cache_dir) if x.get("filename") == item_id), None)
        if x is None:
            raise ValueError("That track isn't in incompetech's catalogue")
        return _incompetech_item(x)
    if source == "jamendo":
        return jamendo_by_id(item_id)
    raise ValueError("source: incompetech or jamendo")


# --- download and record ---------------------------------------------------------------------------------------
def _file_name(it: dict, music_dir: Path) -> Path:
    stem = re.sub(r"[^\w-]+", "_", f"{it['title']}_{it['creator']}".lower()).strip("_")[:70] or "track"
    p = music_dir / f"{stem}.mp3"
    n = 2
    while p.exists():
        p = music_dir / f"{stem}_{n}.mp3"
        n += 1
    return p


def _cell(text: str) -> str:
    return str(text).replace("|", "/").replace("\n", " ").strip()


def record(readme: Path, file_name: str, it: dict) -> None:
    """Append the track's licence row to music/README.md's table (the rest of the file stays as it is)."""
    who = f'"{it["title"]}" by {it["creator"]}' if it["creator"] else f'"{it["title"]}"'
    row = (f"| `{file_name}` | {_cell(who)} | {_cell(it['page'])} | "
           f"{_cell(it['licence'])} | {_cell(it['credit']) or '—'} |")
    lines = readme.read_text(encoding="utf-8").splitlines() if readme.exists() else [
        "# music/", "", "| File | Title / artist | Source | Licence | Required credit |", "|---|---|---|---|---|"]
    last = max((i for i, l in enumerate(lines) if l.startswith("|")), default=len(lines) - 1)
    lines.insert(last + 1, row)
    readme.write_text("\n".join(lines) + "\n", encoding="utf-8")


def download(it: dict, music_dir: Path) -> dict:
    """Fetch, check and keep one track; returns {file, title, licence, credit, seconds}."""
    music_dir.mkdir(parents=True, exist_ok=True)
    data = _open(it["listen"], max_bytes=MAX_MB * 1_000_000)
    dest = _file_name(it, music_dir)
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(data)
    try:
        try:
            j = ffprobe_json(tmp)
        except Exception as e:  # noqa: BLE001 - FFprobe can't read it at all
            raise SourceError("The download wasn't an audio file") from e
        if not any(s.get("codec_type") == "audio" for s in j.get("streams", [])):
            raise SourceError("The download wasn't an audio file")
        secs = float(j.get("format", {}).get("duration", 0) or 0)
        if not MIN_S <= secs <= MAX_S:
            raise SourceError(f"The download is {secs:.0f} s long: tracks of 20 s to 15 min only")
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    record(music_dir / "README.md", dest.name, it)
    return {"file": dest.name, "title": it["title"], "creator": it["creator"], "licence": it["licence"],
            "credit": it["credit"], "seconds": round(secs)}
