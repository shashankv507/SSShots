"""Carousel photos from a detail tour export (PLAN_004 I2): every stop of the camera, in the video's order, as a 4:5
1080x1350 JPEG cut from the 6144 px photo master, then the whole photo on a blurred background (the reveal).

The stops come from the export's own plan (camera keys held still = a stop), so the slides match the video even if
the frames were changed later. A video window (16:9, 9:16...) becomes a 4:5 window around the same centre (the same
area, but at least 85% of its width or height), kept inside the photo. A slide whose window has fewer than 0.8 master pixels per output pixel is marked
soft (it was enlarged). Written to `out/<slug>/instagram/carousel/<stream>_<id>/` (only files made here).
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter

SLIDE_W, SLIDE_H = 1080, 1350
MAX_SLIDES = 20  # Instagram's carousel limit
SOFT_BELOW = 0.8
KEEP = 0.85  # share of a frame's width (wide frames) or height (tall ones) every slide keeps
REVEAL_SHARE = 0.9  # a window this wide (share of the photo) is the reveal, not a detail


def stops(item: dict, a_w: int, a_h: int, out_w: int, out_h: int) -> list[tuple[float, float, float, float]]:
    """The item's held camera windows (cx, cy, w, h in source pixels), in order, without repeats or the reveal."""
    keys = item.get("camera") or []
    out: list[tuple[float, float, float, float]] = []
    for k0, k1 in zip(keys, keys[1:]):
        same = all(abs(k0[x] - k1[x]) < 0.5 for x in ("cx", "cy", "w"))
        if not same:
            continue
        w = float(k0["w"])
        h = w * out_h / out_w
        if w >= REVEAL_SHARE * a_w or h >= REVEAL_SHARE * a_h:
            continue
        s = (float(k0["cx"]), float(k0["cy"]), w, h)
        if not out or any(abs(p - q) > 0.5 for p, q in zip(out[-1], s)):
            out.append(s)
    return out


def window_45(cx: float, cy: float, w: float, h: float, a_w: int, a_h: int) -> tuple[float, float, float, float]:
    """The 4:5 box (x0, y0, x1, y1) around the w x h window's centre, inside the photo: the same area as the window, but
    keeping at least KEEP of its width (or height), so subjects across a wide frame aren't cut in half."""
    cw = max(math.sqrt(w * h * 4 / 5), KEEP * w, KEEP * h * 4 / 5)
    ch = cw * 5 / 4
    s = min(1.0, a_w / cw, a_h / ch)
    cw, ch = cw * s, ch * s
    x0 = min(max(cx - cw / 2, 0.0), a_w - cw)
    y0 = min(max(cy - ch / 2, 0.0), a_h - ch)
    return x0, y0, x0 + cw, y0 + ch


def _whole(img: Image.Image) -> Image.Image:
    """The whole photo inside 4:5, on a blurred, darkened copy of itself."""
    bg = img.copy()
    r = max(SLIDE_W / bg.width, SLIDE_H / bg.height)
    bg = bg.resize((math.ceil(bg.width * r), math.ceil(bg.height * r)), Image.LANCZOS)
    bg = bg.crop(((bg.width - SLIDE_W) // 2, (bg.height - SLIDE_H) // 2, (bg.width - SLIDE_W) // 2 + SLIDE_W,
                  (bg.height - SLIDE_H) // 2 + SLIDE_H)).filter(ImageFilter.GaussianBlur(40))
    bg = ImageEnhance.Brightness(bg).enhance(0.6)
    fg = img.copy()
    fg.thumbnail((SLIDE_W, SLIDE_H), Image.LANCZOS)
    bg.paste(fg, ((SLIDE_W - fg.width) // 2, (SLIDE_H - fg.height) // 2))
    return bg


def make(plan: dict, assets: dict, master_of, out_dir: Path) -> list[dict]:
    """Write the slides; returns [{file (name), kind: detail|whole, src, soft, px}] in order. `master_of(asset)` gives
    the photo master path; `assets` maps id -> Asset."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*.jpg"):  # an earlier carousel of this export (made here)
        f.unlink()
    meta = plan["meta"]
    slides: list[dict] = []
    for item in plan.get("video_track", []):
        a = assets.get(item.get("src"))
        if a is None or a.kind != "image" or len(slides) >= MAX_SLIDES:
            continue
        with Image.open(master_of(a)) as im:
            img = im.convert("RGB")
        k = img.width / a.width  # master pixels per source pixel
        todo = [("detail", s) for s in stops(item, a.width, a.height, meta["width"], meta["height"])] + [("whole", None)]
        for kind, s in todo:
            if len(slides) >= MAX_SLIDES:
                break
            if kind == "detail":
                x0, y0, x1, y1 = window_45(*s, a.width, a.height)
                px = (x1 - x0) * k / SLIDE_W
                pic = img.crop((round(x0 * k), round(y0 * k), round(x1 * k), round(y1 * k))).resize((SLIDE_W, SLIDE_H), Image.LANCZOS)
            else:
                px, pic = img.width / SLIDE_W, _whole(img)
            name = f"{len(slides) + 1:02d}.jpg"
            pic.save(out_dir / name, quality=92, subsampling=0)
            slides.append({"file": name, "kind": kind, "src": a.id, "soft": px < SOFT_BELOW, "px": round(px, 2)})
    return slides
