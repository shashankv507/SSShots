"""Photo quality (plan 2.5).

`photo_metrics` (cached, threshold-independent) runs on the 1024 px analysis proxy:
  sharp_p90   90th-percentile Laplacian variance over an 8x8 tile grid, so a photo with a sharp
              subject and a soft background still counts as sharp
  sharp_med   median tile sharpness
  clip_low / clip_high   fraction of near-black / near-white luma pixels
  phash       perceptual hash (hex) for burst/duplicate grouping

`evaluate_photos` (cheap, re-run every time) applies thresholds and groups bursts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import imagehash
import numpy as np
from PIL import Image

from ..core.config import QualityParams
from ..core.schema import Asset

ANALYZER = "photo_metrics"
VERSION = 1
GRID = 8


def photo_metrics(proxy: Path) -> dict:
    with Image.open(proxy) as im:
        rgb = im.convert("RGB")
        phash = str(imagehash.phash(rgb, hash_size=8))
        gray = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2GRAY)
    lap = cv2.Laplacian(gray, cv2.CV_32F)
    h, w = gray.shape
    tiles = [float(lap[y * h // GRID:(y + 1) * h // GRID, x * w // GRID:(x + 1) * w // GRID].var())
             for y in range(GRID) for x in range(GRID)]
    return {
        "sharp_p90": round(float(np.percentile(tiles, 90)), 2),
        "sharp_med": round(float(np.median(tiles)), 2),
        "clip_low": round(float((gray <= 5).mean()), 4),
        "clip_high": round(float((gray >= 250).mean()), 4),
        "phash": phash,
    }


@dataclass
class PhotoVerdict:
    verdict: str = "keep"
    reasons: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    burst_group: str | None = None


def _phash_distance(a: str, b: str) -> int:
    return imagehash.hex_to_hash(a) - imagehash.hex_to_hash(b)


def evaluate_photos(photos: list[Asset], metrics: dict[str, dict], q: QualityParams) -> dict[str, PhotoVerdict]:
    out: dict[str, PhotoVerdict] = {}
    for a in photos:
        m = metrics[a.id]
        v = PhotoVerdict(scores={"sharp": m["sharp_p90"], "clip_high": m["clip_high"], "clip_low": m["clip_low"]})
        if (a.width or 0) * (a.height or 0) < q.min_photo_px:
            v.reasons.append("low_resolution")
        if m["sharp_p90"] < q.photo_sharpness_min:
            v.reasons.append("blurry")
        if m["clip_high"] > q.photo_clip_max:
            v.reasons.append("overexposed")
        if m["clip_low"] > q.photo_clip_max:
            v.reasons.append("underexposed")
        out[a.id] = v

    # Burst / duplicate grouping: similar hash AND close in time. When either time is only a
    # file-mtime guess, require a much closer hash instead.
    ids = [a.id for a in photos]
    by_id = {a.id: a for a in photos}
    parent = {i: i for i in ids}

    def find(i: str) -> str:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            d = _phash_distance(metrics[a]["phash"], metrics[b]["phash"])
            if d > q.dup_phash_max_distance:
                continue
            ta, tb = by_id[a], by_id[b]
            reliable = (ta.time_confidence or 0) >= 0.4 and (tb.time_confidence or 0) >= 0.4
            if reliable and ta.time_utc and tb.time_utc:
                close = abs((ta.time_utc - tb.time_utc).total_seconds()) <= q.dup_max_seconds
            else:
                close = d <= q.dup_phash_strict_distance
            if close:
                parent[find(a)] = find(b)

    groups: dict[str, list[str]] = {}
    for i in ids:
        groups.setdefault(find(i), []).append(i)
    for members in groups.values():
        if len(members) < 2:
            continue
        # keep the best usable member: no other rejection first, then sharpest, then stable id order
        best = max(members, key=lambda i: (not out[i].reasons, metrics[i]["sharp_p90"], i))
        for i in members:
            out[i].burst_group = best
            if i != best:
                out[i].reasons.append(f"duplicate_of:{best}")

    for v in out.values():
        v.verdict = "reject" if v.reasons else "keep"
    return out
