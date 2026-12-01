"""Tour Studio logic for the UI (PLAN_002 UI-2). Thin wrappers over the planner and renderer, so what the
studio shows (budget checks, AI picks, camera path, preview frames) is exactly what `plan`/`render` do.

Never runs an AI model inline: suggestions come from cached detail candidates; computing them is a
"suggest" job. Deep-zoom tiles (DZI) are cut from the same 6144 px master the renderer uses, so a
frame drawn on the tiles is a frame rendered from the same pixels.
"""

from __future__ import annotations

import io
import math
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np
from PIL import Image

from ..analyzers import rois as roi_an
from ..core.config import StyleConfig, load_style
from ..core.overrides import Overrides, TourFrame, TourSpec, load_overrides
from ..core.schema import Asset
from ..core.workspace import Workspace
from ..ingest.proxies import ensure_photo_master
from ..renderers.camera import camera_frames
from ..renderers.frames import PhotoFrameRenderer
from ..streams import detail_tour as dt

TILE, OVERLAP = 510, 1  # DZI tile size (+1 px overlap each side => 512 px images)


class _LRU:
    def __init__(self, size: int):
        self.size, self.data, self.lock = size, OrderedDict(), threading.Lock()

    def get(self, key, make):
        with self.lock:
            if key in self.data:
                self.data.move_to_end(key)
                return self.data[key]
        value = make()
        with self.lock:
            self.data[key] = value
            while len(self.data) > self.size:
                self.data.popitem(last=False)
        return value


_masters_rgb = _LRU(2)   # decoded masters (for tiles)
_masters_gray = _LRU(3)  # grey masters (for k_eff checks)
_renderers = _LRU(2)     # PhotoFrameRenderer per (master, size, mode)


def style_for(aspect: str | None) -> StyleConfig:
    from ..core.config import ASPECTS

    return load_style(overrides={"aspect": aspect} if aspect in ASPECTS else None)


def master_of(ws: Workspace, a: Asset) -> Path:
    return ensure_photo_master(ws.cache(), a, ws.input_dir / a.path)


def _gray(master: Path) -> np.ndarray:
    return _masters_gray.get(str(master), lambda: dt._master_gray(master))


def master_size(master: Path) -> tuple[int, int]:
    with Image.open(master) as im:
        return im.size


# --- info / spec ---------------------------------------------------------------------------
def spec_of(ws: Workspace, a: Asset) -> TourSpec:
    return load_overrides(ws.overrides_path).tour_for(a) or TourSpec()


def info(ws: Workspace, a: Asset, aspect: str | None) -> dict:
    style = style_for(aspect)
    master = master_of(ws, a)
    mw, mh = master_size(master)
    out_w, out_h = style.output_size()
    tp = style.tour
    ai = roi_an.cached_candidates(ws.cache(), a.id, out_w / out_h, use_florence=tp.use_florence,
                                  retention=tp.effective_retention)
    return {
        "asset": {"id": a.id, "path": a.path, "width": a.width, "height": a.height},
        "master": {"width": mw, "height": mh, "src_per_master": a.width / mw},
        "output": {"aspect": style.aspect, "width": out_w, "height": out_h, "fps": style.fps},
        "tour": tp.model_dump(mode="json"),
        "reveal_mode": dt._reveal_mode(a, out_w / out_h, tp),
        "spec": spec_of(ws, a).model_dump(mode="json"),
        "saved": load_overrides(ws.overrides_path).tour_for(a) is not None,
        "ai_ready": ai is not None,
    }


# --- checks ------------------------------------------------------------------------------------
def check(ws: Workspace, a: Asset, frames: list[TourFrame], aspect: str | None) -> dict:
    """Each frame as the planner will treat it (shape, k_eff, r_eff, zoom, budget, fix), plus overlaps."""
    style = style_for(aspect)
    tp = style.tour
    out_w, out_h = style.output_size()
    master = master_of(ws, a)
    mw, _ = master_size(master)
    gray = _gray(master)
    res = [dt.user_frame(a, f, mw, out_w, out_w / out_h, tp, gray) for f in frames]
    overlaps = []
    for i in range(len(res)):
        for j in range(i + 1, len(res)):
            iou = roi_an.iou(res[i]["box"], res[j]["box"])
            small = dt._overlap_small(res[i]["box"], res[j]["box"])
            if iou >= tp.max_iou or small >= tp.max_overlap_small:
                overlaps.append({"a": i, "b": j, "iou": round(iou, 3), "inside": round(small, 3)})
    return {"frames": [_public(c) for c in res], "overlaps": overlaps, "budget": tp.min_native_ratio}


def _public(c: dict) -> dict:
    keep = ("box", "source", "label", "dwell_s", "keep_soft", "k_eff", "r_eff", "zoom", "below_budget", "fix_box",
            "score", "interest", "aesthetic", "detail", "reason", "why", "rank", "subject_box", "note")
    out = {k: c[k] for k in keep if k in c}
    for k in ("box", "fix_box"):
        if out.get(k):
            out[k] = [round(float(v), 1) for v in out[k]]
    return out


# --- suggestions & path ---------------------------------------------------------------------------
def _tour(ws: Workspace, a: Asset, spec: TourSpec, aspect: str | None):
    style = style_for(aspect)
    tp = style.tour
    out_w, out_h = style.output_size()
    master = master_of(ws, a)
    cands = roi_an.cached_candidates(ws.cache(), a.id, out_w / out_h, use_florence=tp.use_florence,
                                     retention=tp.effective_retention)
    ready = cands is not None  # the photo's AI candidates have been computed (an empty list is still "ready")
    gray = _gray(master) if (spec.frames and spec.mode != "auto") or spec.director else None
    cands = list(cands or [])
    if spec.director:  # the AI director's proposals join the suggestions
        from ..analyzers import director as director_an

        props = director_an.cached_proposals(ws.cache(), a.id, spec.director)
        if props:
            mw, _ = master_size(master)
            cands += dt.director_candidates(a, props, mw, out_w / out_h, tp, gray)
    t = dt.photo_tour(a, spec, cands, master, out_w, out_w / out_h, tp, gray)
    return style, t, ready


def suggest(ws: Workspace, a: Asset, spec: TourSpec, aspect: str | None) -> dict:
    """The AI's suggested frames for review (as many as the spec asks for), whether they play in the video
    (assist/auto) or are only shown (manual), and further alternatives with reasons."""
    _, t, ready = _tour(ws, a, spec, aspect)
    if spec.mode == "manual":  # the AI adds nothing to the video, but its ideas stay up for review
        _, t, _ = _tour(ws, a, spec.model_copy(update={"mode": "assist"}), aspect)
    picks = [_public(c) for c in t.details if c["source"] != "user"]
    asked = spec.ai_frames if spec.ai_frames is not None else max(0, style_for(aspect).tour.n_details - len(spec.frames))
    alts = [_public(c) for c in t.rejected if c.get("reason") not in ("low_resolution", "too_wide", "dismissed")][:12]
    # how many well-spaced, sharp-enough frames the photo can offer at most (the slider's honest ceiling)
    _, most, _ = _tour(ws, a, spec.model_copy(update={"mode": "assist" if spec.mode == "manual" else spec.mode, "ai_frames": 10_000}), aspect)
    caps = roi_an.cached_captions(ws.cache(), a.id)
    for c in picks + alts:  # a short caption names every suggestion (computed by a "caption" job, then cached)
        c["caption"] = caps.get(roi_an.box_key(c["box"]))
    return {"ai_ready": ready, "picks": picks, "plays": spec.mode != "manual", "asked": asked,
            "available": sum(1 for c in most.details if c["source"] != "user"), "alternatives": alts,
            "uncaptioned": [c["box"] for c in picks if c["caption"] is None and c["source"] != "director"]}


def more(ws: Workspace, a: Asset, aspect: str | None, have: list, removed: list, n: int) -> dict:
    """The next `n` best frames of the quick scan that the user doesn't have yet and hasn't removed, close, medium and
    wide taking turns. The scan's order is fixed, so asking again continues the list and never reshuffles it."""
    from ..analyzers.director import BANDS, band_of

    style = style_for(aspect)
    tp, (out_w, out_h), master = style.tour, style.output_size(), master_of(ws, a)
    ratio = out_w / out_h
    cands = roi_an.cached_candidates(ws.cache(), a.id, ratio, use_florence=tp.use_florence, retention=tp.effective_retention)
    groups: dict[str, list[dict]] = {band: [] for band in BANDS}
    for band in BANDS:  # chosen size by size, so close frames don't keep wide ones out
        own = [c for c in cands or [] if band_of(c["box"][2] - c["box"][0], a, ratio) == band]
        for close in (False, True):
            spec = TourSpec(mode="auto", ai_frames=10_000, ai_close=close)
            for c in dt.photo_tour(a, spec, own, master, out_w, ratio, tp, None).details:
                size = band_of(c["box"][2] - c["box"][0], a, ratio)  # widened until sharp: not always the size it started as
                if not any(roi_an.iou(c["box"], f["box"]) >= 0.45 for f in groups[size]):
                    groups[size].append({**_public(c), "band": size})
    order: list[dict] = []
    for k in range(max((len(g) for g in groups.values()), default=0)):
        for band in BANDS:
            if k < len(groups[band]) and not any(roi_an.iou(groups[band][k]["box"], f["box"]) >= 0.45 for f in order):
                order.append(groups[band][k])
    found = [c for c in order if not any(roi_an.iou(c["box"], h) >= 0.45 for h in have)
             and not any(roi_an.iou(c["box"], r) >= 0.5 for r in removed)]
    caps = roi_an.cached_captions(ws.cache(), a.id)
    for c in found:
        c["caption"] = caps.get(roi_an.box_key(c["box"]))
    return {"ai_ready": cands is not None, "frames": found[:n], "left": max(0, len(found) - n)}


def path(ws: Workspace, a: Asset, spec: TourSpec, aspect: str | None) -> dict:
    """The camera path the planner would produce for this photo alone, without writing anything."""
    style, t, ready = _tour(ws, a, spec, aspect)
    if not t.details:
        return {"ai_ready": ready, "error": "no frames yet: draw a frame, accept a suggestion, or get AI suggestions"}
    tp = style.tour
    out_w, out_h = style.output_size()
    item, ordered = dt.tour_item(t, "tour-0", 0, 0, out_w / out_h, tp, style.fps)
    cam = camera_frames(item.camera, item.dur_f, a.width, a.height, out_w / out_h, t.mode, tp.rho)
    return {
        "ai_ready": ready, "fps": style.fps, "frames": np.round(cam, 1).tolist(), "duration_s": item.dur_f / style.fps,
        "reveal_mode": t.mode, "pad_colour": dt.pad_colour(t.spec), "reason": item.reason, "order": [_public(c) for c in ordered],
        "mattes": [m.model_dump(mode="json") for m in item.mattes],
        "keys": [k.model_dump() for k in item.camera],
    }


def frame_jpeg(ws: Workspace, a: Asset, cx: float, cy: float, w: float, aspect: str | None, mode: str,
               thumb: bool = False, box: list[float] | None = None, surround: str = "photo",
               colour: str = "#000000", pad: str | None = None) -> bytes:
    """One video frame at view (cx, cy, w). With `box` and a blur/colour `surround`, everything outside the
    frame is covered as in the video (see Matte)."""
    from ..renderers.frames import matte_at
    from ..core.schema import Matte
    style = style_for(aspect)
    ow, oh = style.output_size("540p")
    master = master_of(ws, a)
    mode = "blurfill" if mode == "blurfill" else "fill"
    fill = pad if mode == "blurfill" else None  # past the photo's edges: this colour, else blur
    r = _renderers.get((str(master), ow, oh, mode, fill),
                       lambda: PhotoFrameRenderer(master, a.width, a.height, ow, oh, mode, fill))
    frame = r.render(cx, cy, w)
    if box and surround in ("blur", "colour"):
        from ..renderers.frames import matte_frame

        m = matte_at(0, (cx, cy, w), [Matte(f0=0, f1=2, fade_f=1, box=tuple(box), style=surround, colour=colour)], ow, oh)
        frame = matte_frame(frame, m[0], 1.0, m[2], m[3])
    img = Image.fromarray(frame[:, :, ::-1])
    if thumb:  # frame strip: small and quick to send
        img.thumbnail((240, 240))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80 if thumb else 85)
    return buf.getvalue()


# --- deep-zoom tiles ---------------------------------------------------------------------------------------
def dzi_xml(width: int, height: int) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?><Image xmlns="http://schemas.microsoft.com/deepzoom/2008" '
            f'Format="jpg" Overlap="{OVERLAP}" TileSize="{TILE}"><Size Width="{width}" Height="{height}"/></Image>')


def tile_jpeg(ws: Workspace, a: Asset, level: int, col: int, row: int) -> bytes:
    cache_file = ws.cache().media_path(a.id, f"tiles_v1/{level}/{col}_{row}.jpg")
    if cache_file.exists():
        return cache_file.read_bytes()
    master = master_of(ws, a)
    img = _masters_rgb.get(str(master), lambda: Image.open(master).convert("RGB"))
    w, h = img.size
    max_level = math.ceil(math.log2(max(w, h)))
    if not 0 <= level <= max_level:
        raise ValueError("bad level")
    scale = 2.0 ** (level - max_level)
    lw, lh = max(1, math.ceil(w * scale)), max(1, math.ceil(h * scale))
    x0 = col * TILE - (OVERLAP if col else 0)
    y0 = row * TILE - (OVERLAP if row else 0)
    x1, y1 = min(lw, (col + 1) * TILE + OVERLAP), min(lh, (row + 1) * TILE + OVERLAP)
    if x0 >= lw or y0 >= lh:
        raise ValueError("tile outside image")
    # crop the matching master region, then scale it down to this level's resolution
    box = (x0 / scale, y0 / scale, min(w, x1 / scale), min(h, y1 / scale))
    region = img.resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS, box=box)
    buf = io.BytesIO()
    region.save(buf, format="JPEG", quality=88)
    data = buf.getvalue()
    tmp = cache_file.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(cache_file)
    return data


def frames_from(payload: list[dict]) -> list[TourFrame]:
    return [TourFrame.model_validate(f) for f in payload]


def validate_spec(payload: dict) -> TourSpec:
    spec = TourSpec.model_validate(payload)
    Overrides(tour={"0" * 12: spec})  # same validation the pipeline applies
    return spec
