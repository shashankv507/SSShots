"""Contact sheet (plan 2.12): one self-contained HTML page showing every asset, its verdict and why.

Photos show a thumbnail and scores. Videos show a 4-frame strip and a timeline bar coloured per
0.5 s cell (kept / trimmed / pocket / blurry / too_shaky), with shot cuts and kept windows marked.
Thumbnails are embedded as base64 so the file can be opened or shared on its own.
"""

from __future__ import annotations

import base64
import io
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image

from ..analyzers import photo_quality
from ..core.cache import AnalyzerCache
from ..core.io import read_json
from ..core.schema import Asset, MediaIndex, MediaKind
from ..core.timebase import parse_rate
from ..core.workspace import Workspace
from ..ingest import proxies

TEMPLATES = Path(__file__).parent / "templates"
STRIP_FRAMES = 4
STRIP_H = 96
PHOTO_THUMB = 260

REASON_LABELS = {
    "blurry": "blurry", "too_shaky": "too shaky", "pocket": "pocket / dark", "trimmed": "trimmed",
    "duplicate_of": "duplicate", "low_resolution": "low resolution", "too_short": "too short",
    "overexposed": "overexposed", "underexposed": "underexposed", "unreadable": "unreadable",
    "proxy_failed": "proxy failed", "override": "banned (override)", "no_video_stream": "no video",
}


def _b64_jpeg(img: Image.Image, quality: int = 72) -> str:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _photo_thumb(cache: AnalyzerCache, a: Asset) -> str | None:
    p = proxies.thumb_path(cache, a.id)
    if not p.exists():
        return None
    with Image.open(p) as im:
        im.thumbnail((PHOTO_THUMB, PHOTO_THUMB))
        return _b64_jpeg(im)


def _video_strip(cache: AnalyzerCache, a: Asset) -> str | None:
    """4 evenly spaced frames from the analysis proxy as an embedded JPEG strip."""
    out = ensure_video_strip(cache, a)
    if out is None:
        return None
    with Image.open(out) as im:
        return _b64_jpeg(im)


def ensure_video_strip(cache: AnalyzerCache, a: Asset):
    """Path of the cached 4-frame strip JPEG (created on first use), or None without a proxy."""
    out = cache.media_path(a.id, f"strip_v1_{STRIP_FRAMES}x{STRIP_H}.jpg")
    if not out.exists():
        proxy = proxies.video_proxy_path(cache, a.id)
        if not proxy.exists():
            return None
        cap = cv2.VideoCapture(str(proxy))
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
        tiles = []
        for k in range(STRIP_FRAMES):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int((k + 0.5) * n / STRIP_FRAMES))
            ok, frame = cap.read()
            if ok:
                h, w = frame.shape[:2]
                tiles.append(cv2.resize(frame, (max(1, round(w * STRIP_H / h)), STRIP_H), interpolation=cv2.INTER_AREA))
        cap.release()
        if not tiles:
            return None
        gap = np.full((STRIP_H, 3, 3), 255, np.uint8)
        strip = np.hstack([t for tile in tiles for t in (tile, gap)][:-1])
        cv2.imwrite(str(out), strip, [cv2.IMWRITE_JPEG_QUALITY, 75])
    return out


def _reason_key(reason: str) -> str:
    return reason.split(":")[0]


def _card(ws: Workspace, cache: AnalyzerCache, a: Asset, names: dict[str, str]) -> dict:
    reasons = []
    for r in a.reasons:
        key = _reason_key(r)
        label = REASON_LABELS.get(key, key)
        if key == "duplicate_of":
            label = f"duplicate of {names.get(r.split(':', 1)[1], r.split(':', 1)[1][:8])}"
        reasons.append({"key": key, "label": label})
    card = {
        "id": a.id, "short": a.id[:8], "path": a.path, "kind": a.kind.value, "verdict": a.verdict,
        "reasons": reasons, "reason_keys": " ".join(sorted({r["key"] for r in reasons})),
        "time": a.time_utc.strftime("%Y-%m-%d %H:%M:%S UTC") if a.time_utc else "",
        "time_source": a.time_source or "", "time_sort": a.time_utc.isoformat() if a.time_utc else "",
        "device": a.device_id or "", "dims": f"{a.width}×{a.height}" if a.width else "",
        "facts": [],
    }
    if a.kind is MediaKind.image:
        card["thumb"] = _photo_thumb(cache, a)
        m = cache.get(a.id, photo_quality.ANALYZER, photo_quality.VERSION)
        if m:
            card["facts"] = [f"sharp {m['sharp_p90']:.0f}", f"clip {max(m['clip_high'], m['clip_low']) * 100:.0f}%"]
        card["score"] = m["sharp_p90"] if m else 0
        return card

    card["thumb"] = _video_strip(cache, a)
    facts = [f"{a.duration_s:.1f}s" if a.duration_s else "", f"{float(parse_rate(a.fps)):.2f} fps" if a.fps else ""]
    facts += [x for x, on in (("VFR", a.is_vfr), (a.hdr.upper() if a.hdr else "", a.hdr not in (None, "sdr")),
                              (f"rot {a.rotation}°", bool(a.rotation)), ("audio", a.has_audio)) if on]
    wpath = ws.index_dir / "windows" / f"{a.id}.json"
    card["timeline"] = None
    card["score"] = 0
    if wpath.exists():
        r = read_json(wpath)
        dur = max(r["duration_s"], 1e-6)
        origin = a.proxy_map.source_origin_s if a.proxy_map else 0.0
        pos = lambda t: round(100 * (t - origin) / dur, 3)  # noqa: E731
        cells = [{"x": pos(c["t0"]), "w": max(0.1, pos(c["t1"]) - pos(c["t0"])), "reason": c["reason"] or "ok",
                  "tip": f"{c['t0']:.1f}–{c['t1']:.1f}s  {c['reason'] or 'ok'}  jitter {c['jitter']:.4f}"
                         f"  sharp {c['sharp']:.0f}"} for c in r["cells"]]
        kept = [w for w in r["windows"] if w["verdict"] == "keep"]
        card["timeline"] = {
            "cells": cells,
            "cuts": [pos(s[0]) for s in r["shots"][1:]],
            "trims": [{"x": 0, "w": round(100 * r["trim"][0] / dur, 3)},
                      {"x": round(100 * (1 - r["trim"][1] / dur), 3), "w": round(100 * r["trim"][1] / dur, 3)}],
            "windows": [{"x": pos(w["t0"]), "w": pos(w["t1"]) - pos(w["t0"])} for w in kept],
        }
        s = r.get("summary", {})
        facts += [f"trim {r['trim'][0]:.1f}/{r['trim'][1]:.1f}s", f"{len(r['shots'])} shot(s)",
                  f"{s.get('kept', 0)}/{s.get('windows', 0)} windows", f"jitter {s.get('jitter_rms', 0):.4f}"]
        card["score"] = s.get("kept", 0)
    card["facts"] = [f for f in facts if f]
    return card


def write_contact_sheet(ws: Workspace, out: Path | None = None) -> Path:
    index = MediaIndex.model_validate(read_json(ws.assets_path))
    cache = ws.cache()
    names = {a.id: Path(a.path).name for a in index.assets}
    cards = [_card(ws, cache, a, names) for a in sorted(index.assets, key=lambda a: a.path.lower())]
    reasons = Counter(r["key"] for c in cards for r in c["reasons"])
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))
    html = env.get_template("contact_sheet.html.j2").render(
        input_dir=index.input_dir,
        generated=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        cards=cards,
        total=len(cards),
        kept=sum(c["verdict"] == "keep" for c in cards),
        photos=sum(c["kind"] == "image" for c in cards),
        videos=sum(c["kind"] == "video" for c in cards),
        reasons=[{"key": k, "label": REASON_LABELS.get(k, k), "count": n} for k, n in reasons.most_common()],
    )
    out = out or ws.out_dir / "report" / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out
