"""Detail-region candidates for photo tours (plan 3.1 - 3.4). Cached per photo and output aspect.

Candidates come from three sources, all as boxes already shaped to the output aspect:
  - multi-scale windows ranked by local detail energy and spectral-residual saliency (CPU)
  - saliency peaks (CPU)
  - Florence-2 object boxes, expanded with a 15% margin (GPU, optional)
Each candidate is then scored with CLIP "interest" (prompt similarity), a LAION aesthetic score,
and an *effective resolution factor* k measured on the full-resolution master: the largest
down/up-scale that keeps >= `effective_retention` of the crop's detail energy. A crop whose
pixels carry little real detail (phone over-processing, softness) gets k > 1, which shrinks how
far the tour may zoom into it.

Selection (budget, overlap, count) is done by the planner, because it depends on output size.
"""

from __future__ import annotations

import logging
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from ..core.cache import AnalyzerCache
from ..core.models import gpu_model
from ..core.schema import Asset
from . import vision_models as vm

log = logging.getLogger(__name__)

ANALYZER = "roi_candidates"
VERSION = 4  # 2: larger scales; 3: k_eff for every candidate; 4: de-duplicated candidates
WORK = 1536  # long side of the working image for candidate search
SCALES = (0.18, 0.25, 0.33, 0.45, 0.55, 0.65)  # candidate width / largest fitting view; budget picks
PER_SCALE = 12
K_STEPS = (1.0, 1.25, 1.5, 2.0, 2.5, 3.0)


def _params(aspect: float, use_florence: bool, retention: float) -> dict:
    return {"aspect": round(aspect, 5), "florence": use_florence, "retention": retention,
            "prompts": vm.PROMPTS_VERSION, "scales": SCALES}


# --- maps ---------------------------------------------------------------------------
def detail_map(gray: np.ndarray) -> np.ndarray:
    lap = np.abs(cv2.Laplacian(gray.astype(np.float32), cv2.CV_32F, ksize=3))
    m = cv2.GaussianBlur(lap, (0, 0), 6)
    return m / (np.percentile(m, 99) + 1e-6)


def saliency_map(gray: np.ndarray) -> np.ndarray:
    """Spectral-residual saliency (Hou & Zhang 2007) at 128 px, resized to the input size."""
    h, w = gray.shape
    s = 128 / max(h, w)
    small = cv2.resize(gray, (max(8, round(w * s)), max(8, round(h * s))), interpolation=cv2.INTER_AREA).astype(np.float32)
    f = np.fft.fft2(small)
    log_amp = np.log(np.abs(f) + 1e-6)
    residual = log_amp - cv2.blur(log_amp, (3, 3))
    sal = np.abs(np.fft.ifft2(np.exp(residual + 1j * np.angle(f)))) ** 2
    sal = cv2.GaussianBlur(sal.astype(np.float32), (0, 0), 2.5)
    sal = cv2.resize(sal, (w, h), interpolation=cv2.INTER_LINEAR)
    return sal / (np.percentile(sal, 99) + 1e-6)


def _integral_mean(ii: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> float:
    s = ii[y1, x1] - ii[y0, x1] - ii[y1, x0] + ii[y0, x0]
    return float(s) / max(1, (x1 - x0) * (y1 - y0))


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def shape_box(cx: float, cy: float, bw: float, aspect: float, img_w: float, img_h: float) -> tuple[float, ...] | None:
    """Box of width bw and the output aspect centred near (cx, cy), shifted to lie inside the image."""
    bh = bw / aspect
    if bw > img_w or bh > img_h:
        return None
    x0 = min(max(0.0, cx - bw / 2), img_w - bw)
    y0 = min(max(0.0, cy - bh / 2), img_h - bh)
    return (x0, y0, x0 + bw, y0 + bh)


# --- candidates ----------------------------------------------------------------------
def window_candidates(detail: np.ndarray, sal: np.ndarray, aspect: float) -> list[dict]:
    h, w = detail.shape
    ii_d = cv2.integral(detail.astype(np.float64))
    ii_s = cv2.integral(sal.astype(np.float64))
    fit_w = min(w, h * aspect)
    out = []
    for frac in SCALES:
        bw = frac * fit_w
        bh = bw / aspect
        step = max(4, int(bw / 3))
        scored = []
        for y0 in range(0, int(h - bh) + 1, step):
            for x0 in range(0, int(w - bw) + 1, step):
                x1, y1 = int(x0 + bw), int(y0 + bh)
                d, s = _integral_mean(ii_d, x0, y0, x1, y1), _integral_mean(ii_s, x0, y0, x1, y1)
                scored.append((0.6 * d + 0.4 * s, (float(x0), float(y0), float(x0 + bw), float(y0 + bh))))
        scored.sort(key=lambda t: -t[0])
        kept: list[tuple[float, ...]] = []
        for _, box in scored:
            if all(iou(box, k) < 0.5 for k in kept):
                kept.append(box)
            if len(kept) >= PER_SCALE:
                break
        out += [{"box": b, "source": f"window@{frac}"} for b in kept]
    # saliency peaks, at the two middle scales
    peaks = cv2.dilate(sal, np.ones((31, 31), np.uint8))
    ys, xs = np.nonzero((sal >= peaks) & (sal > 0.5))
    order = np.argsort(-sal[ys, xs])[:8]
    for i in order:
        for frac in SCALES[1:3]:
            b = shape_box(float(xs[i]), float(ys[i]), frac * fit_w, aspect, w, h)
            if b:
                out.append({"box": b, "source": "saliency"})
    return out


def florence_candidates(model: vm.Florence, work: Image.Image, aspect: float) -> list[dict]:
    w, h = work.size
    fit_w = min(w, h * aspect)
    found: list[tuple[tuple[float, ...], str]] = list(model.detect(work))
    for ty in range(2):  # 2x2 tiles catch small objects
        for tx in range(2):
            box = (tx * w // 2, ty * h // 2, (tx + 1) * w // 2, (ty + 1) * h // 2)
            for b, lbl in model.detect(work.crop(box)):
                found.append(((b[0] + box[0], b[1] + box[1], b[2] + box[0], b[3] + box[1]), lbl))
    out = []
    for (x0, y0, x1, y1), label in found:
        bw = max(x1 - x0, (y1 - y0) * aspect) * 1.3  # 15% margin each side
        bw = max(bw, SCALES[0] * fit_w)
        if bw > 0.72 * fit_w:  # basically the whole picture: not a detail
            continue
        b = shape_box((x0 + x1) / 2, (y0 + y1) / 2, bw, aspect, w, h)
        if b:
            out.append({"box": b, "source": "florence", "label": label})
    return out


# --- effective resolution ----------------------------------------------------------------
def effective_factor(crop_gray: np.ndarray, retention: float) -> float:
    """Largest k in K_STEPS such that downscaling by k and back keeps `retention` of the detail energy."""
    g = crop_gray.astype(np.float32)
    e0 = float(np.mean(cv2.Laplacian(g, cv2.CV_32F) ** 2)) + 1e-9
    h, w = g.shape
    best = 1.0
    for k in K_STEPS[1:]:
        small = cv2.resize(g, (max(8, int(w / k)), max(8, int(h / k))), interpolation=cv2.INTER_AREA)
        back = cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC)
        if float(np.mean(cv2.Laplacian(back, cv2.CV_32F) ** 2)) / e0 >= retention:
            best = k
        else:
            break
    return best


# --- orchestration ----------------------------------------------------------------------
def cached_candidates(cache: AnalyzerCache, asset_id: str, aspect: float, *, use_florence: bool,
                      retention: float) -> list[dict] | None:
    """Candidates if already computed for this aspect and settings, else None (never runs a model)."""
    return cache.get(asset_id, ANALYZER, VERSION, _params(aspect, use_florence, retention))

def compute_candidates(photos: list[tuple[Asset, Path]], cache: AnalyzerCache, aspect: float, *,
                       use_florence: bool, retention: float, progress=lambda m: None) -> dict[str, list[dict]]:
    """Return {asset id: candidates}; computes only cache misses. Each photo is (asset, master path).

    Candidate boxes are in source display pixels. Models are loaded once per batch, one at a time.
    """
    params = _params(aspect, use_florence, retention)
    result: dict[str, list[dict]] = {}
    todo: list[tuple[Asset, Path]] = []
    for a, master in photos:
        hit = cache.get(a.id, ANALYZER, VERSION, params)
        if hit is not None:
            result[a.id] = hit
        else:
            todo.append((a, master))
    if not todo:
        return result

    progress(f"detail candidates: {len(todo)} photo(s)")
    works: dict[str, tuple[Image.Image, float]] = {}
    cands: dict[str, list[dict]] = {}
    maps: dict[str, tuple[np.ndarray, np.ndarray]] = {}  # integral images of detail / saliency
    for a, master in todo:
        with Image.open(master) as im:
            im = im.convert("RGB")
            scale = WORK / max(im.size)
            work = im.resize((round(im.width * scale), round(im.height * scale)), Image.Resampling.LANCZOS)
        works[a.id] = (work, (a.width or work.width) / work.width)  # work px -> source px
        gray = cv2.cvtColor(np.asarray(work), cv2.COLOR_RGB2GRAY)
        d, s = detail_map(gray), saliency_map(gray)
        cs = window_candidates(d, s, aspect)
        ii_d, ii_s = cv2.integral(d.astype(np.float64)), cv2.integral(s.astype(np.float64))
        for c in cs:
            x0, y0, x1, y1 = (int(v) for v in c["box"])
            c["detail"] = round(_integral_mean(ii_d, x0, y0, x1, y1), 4)
            c["saliency"] = round(_integral_mean(ii_s, x0, y0, x1, y1), 4)
        cands[a.id] = cs
        maps[a.id] = (ii_d, ii_s)

    if use_florence:
        try:
            with gpu_model("florence2-base", vm.load_florence) as (model, _):
                for a, _m in todo:
                    work = works[a.id][0]
                    extra = florence_candidates(model, work, aspect)
                    ii_d, ii_s = maps[a.id]
                    for c in extra:
                        x0, y0, x1, y1 = (int(v) for v in c["box"])
                        c["detail"] = round(_integral_mean(ii_d, x0, y0, x1, y1), 4)
                        c["saliency"] = round(_integral_mean(ii_s, x0, y0, x1, y1), 4)
                    cands[a.id] += extra
        except Exception as e:  # noqa: BLE001 - detection is an enhancement, not a requirement
            log.warning("Florence-2 unavailable (%s); using window/saliency candidates only", e)

    for a, _m in todo:  # several saliency peaks near an edge can shift to the very same box
        unique: list[dict] = []
        for c in cands[a.id]:
            if all(iou(c["box"], u["box"]) < 0.85 for u in unique):
                unique.append(c)
            elif c.get("label"):  # keep a detector label on the surviving near-twin
                next(u for u in unique if iou(c["box"], u["box"]) >= 0.85).setdefault("label", c["label"])
        cands[a.id] = unique

    with gpu_model("clip-vit-b32", lambda d: vm.load_clip(d, cache.root)) as (clip, _):
        for a, _m in todo:
            work = works[a.id][0]
            crops = [work.crop(tuple(int(v) for v in c["box"])) for c in cands[a.id]]
            for c, sc in zip(cands[a.id], clip.score(crops)):
                c.update(sc)

    for a, master in todo:
        cs = cands.pop(a.id)
        _, to_src = works[a.id]
        prelim = sorted(cs, key=lambda c: -(c["detail"] + c["saliency"] + c["interest"] / 10))
        with Image.open(master) as im:
            mgray = np.asarray(im.convert("L"))
        m_per_src = mgray.shape[1] / (a.width or mgray.shape[1])
        for c in prelim:
            # every candidate: the budget (output-size dependent) decides later which sizes are usable
            c["box"] = [round(v * to_src, 1) for v in c["box"]]
            x0, y0, x1, y1 = (int(v * m_per_src) for v in c["box"])
            c["k_eff"] = effective_factor(mgray[y0:y1, x0:x1], retention)
        cache.put(a.id, ANALYZER, VERSION, params, prelim)
        result[a.id] = prelim
    return result


# --- captions for suggested frames (names that say what's there) ---------------------------------------
CAPTIONS = "frame_captions"
CAPTIONS_VERSION = 1


def box_key(box) -> str:
    return ",".join(str(int(round(float(v)))) for v in box)


def cached_captions(cache: AnalyzerCache, asset_id: str) -> dict[str, str]:
    return cache.get(asset_id, CAPTIONS, CAPTIONS_VERSION) or {}


def caption_boxes(a: Asset, master: Path, boxes: list, cache: AnalyzerCache, progress=lambda m: None) -> dict[str, str]:
    """Florence-2 captions for frames of a photo (boxes in source px), cached per photo and box."""
    from PIL import Image

    have = cached_captions(cache, a.id)
    todo = [b for b in boxes if box_key(b) not in have]
    if todo:
        with Image.open(master) as im:
            im.load()
            k = im.width / float(a.width)  # source px -> master px
            with gpu_model("florence2-base", vm.load_florence) as (model, _):
                for i, b in enumerate(todo):
                    crop = im.crop(tuple(int(round(float(v) * k)) for v in b))
                    crop.thumbnail((768, 768))
                    have[box_key(b)] = model.caption(crop)
                    progress(f"{a.path}: frame {i + 1}/{len(todo)}: {have[box_key(b)]}")
        cache.put(a.id, CAPTIONS, CAPTIONS_VERSION, None, have)
    return {box_key(b): have[box_key(b)] for b in boxes}
