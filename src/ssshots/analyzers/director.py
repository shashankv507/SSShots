"""AI director for the Detail Tour: a small vision-language model (Qwen3-VL, 4-bit on the GPU) that
  - proposes the photo's most interesting details, each with a name and a reason (cached per photo + model),
  - finds things you name ("the black animal on the road"),
  - makes a treatment from the user's brief: explores the photo in full-resolution tiles for overlooked details, checks
    each one up close without a hint (names given from the shrunken photo were wrong for half of them: a motorbike was
    "a black animal"), tests how much each gives away about the whole picture, and orders them so the reveal comes last.

Trial on the RTX 3050 Ti (4 GB), 2026-11-30: the 4B model needs ~3.2 GB and ~15 s to propose 5 details, the
2B ~1.8 GB in about the same time but repeats itself more and picks generic regions. Larger = slower, better.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ..core.cache import AnalyzerCache
from ..core.models import gpu_model
from ..core.schema import Asset

ANALYZER = "director"
VERSION = 1
LONG_SIDE = 1024  # image long side sent to the model: image tokens drive memory and time

MODELS: dict[str, dict] = {
    "qwen3-vl-2b": {"id": "Qwen/Qwen3-VL-2B-Instruct", "name": "Qwen3-VL 2B", "vram_gb": 1.8, "download_gb": 4.3,
                    "note": "faster to load, lighter; simpler picks and more repetition"},
    "qwen3-vl-4b": {"id": "Qwen/Qwen3-VL-4B-Instruct", "name": "Qwen3-VL 4B", "vram_gb": 3.2, "download_gb": 8.9,
                    "note": "better, more specific picks and names; slower to load, needs most of the 4 GB GPU"},
}
DEFAULT_MODEL = "qwen3-vl-4b"


def model_list() -> list[dict]:
    """The choices for the UI, with whether each model is already downloaded."""
    out = []
    for key, m in MODELS.items():
        out.append({"key": key, **m, "downloaded": _downloaded(m["id"]), "default": key == DEFAULT_MODEL})
    return out


def _downloaded(repo: str) -> bool:
    try:
        from huggingface_hub import try_to_load_from_cache

        return isinstance(try_to_load_from_cache(repo, "config.json"), str)
    except Exception:  # noqa: BLE001
        return False


@dataclass
class Director:
    model: object
    processor: object

    def ask(self, img: Image.Image, prompt: str, max_new: int = 400) -> str:
        import torch

        msgs = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": prompt}]}]
        inputs = self.processor.apply_chat_template(msgs, tokenize=True, add_generation_prompt=True, return_dict=True,
                                                    return_tensors="pt").to(self.model.device)
        with torch.inference_mode():  # the repetition penalty stops small models listing the same thing again
            ids = self.model.generate(**inputs, max_new_tokens=max_new, do_sample=False, repetition_penalty=1.15)
        return self.processor.batch_decode(ids[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0]


def _loader(key: str):
    def load(device: str) -> Director:
        import torch
        from transformers import AutoModelForImageTextToText, AutoProcessor, BitsAndBytesConfig

        repo = MODELS[key]["id"]
        if device != "cuda":  # 4-bit needs the GPU; on CPU, fall back to full precision (slow)
            model = AutoModelForImageTextToText.from_pretrained(repo, dtype=torch.float32).eval()
        else:
            q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.float16,
                                   bnb_4bit_use_double_quant=True)
            model = AutoModelForImageTextToText.from_pretrained(repo, quantization_config=q, device_map="cuda:0",
                                                                dtype=torch.float16).eval()
        return Director(model, AutoProcessor.from_pretrained(repo))
    return load


def parse_json(text: str):
    """The model's JSON answer (it may wrap it in a code fence or add words around it)."""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    raw = m.group(1) if m else text
    starts = [i for i in (raw.find("["), raw.find("{")) if i >= 0]
    if not starts:
        return None
    body = raw[min(starts):]
    try:
        return json.JSONDecoder().raw_decode(body)[0]  # the first complete value; words after it are ignored
    except json.JSONDecodeError:
        try:  # a list that ran out of length: cut after its last complete object
            return json.loads(body[:body.rfind("}") + 1] + "]")
        except json.JSONDecodeError:
            return None


def _image(master: Path) -> Image.Image:
    img = Image.open(master).convert("RGB")  # masters are already upright (EXIF applied)
    img.thumbnail((LONG_SIDE, LONG_SIDE))
    return img


def _to_src(b, a: Asset) -> list[float]:
    """Qwen3-VL boxes are on a 0-1000 grid over the whole image."""
    x0, y0, x1, y1 = (float(v) for v in b)
    sx, sy = a.width / 1000, a.height / 1000
    box = [min(x0, x1) * sx, min(y0, y1) * sy, max(x0, x1) * sx, max(y0, y1) * sy]
    return [round(max(0.0, min(v, lim)), 1) for v, lim in zip(box, (a.width, a.height, a.width, a.height))]


def _boxes(items, a: Asset) -> list[dict]:
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or len(it.get("bbox_2d") or []) != 4:
            continue
        box = _to_src(it["bbox_2d"], a)
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            continue
        name = str(it.get("label") or it.get("name") or "").strip()[:60]
        if any(_iou(box, o["box"]) > 0.8 for o in out):  # the same thing twice
            continue
        out.append({"box": box, "name": name, "why": str(it.get("why") or "").strip()[:200]})
    return out


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


# --- the three things the director does ----------------------------------------------------------------
def propose(d: Director, a: Asset, master: Path, n: int, brief: str = "", aspect: float = 16 / 9, score=None,
            scanned: list[dict] | None = None) -> list[dict]:
    each = max(1, n // 3)
    larger = [{k: f[k] for k in ("box", "name", "why", "compose", "band")} for f in name_scenes(
        d, a, master, wider(a, master, aspect, score, {"medium": each, "wide": each}, scanned), aspect)]
    n = max(1, n - len(larger))
    if searches_whole(brief):
        return larger + compose(d, a, master, brief, n, aspect)
    b = parse_brief(brief)
    look = b.get("LOOK FOR", "people, animals, buildings, signs, boats, food, anything unusual or beautiful")
    text = d.ask(_image(master), (
        f"You are directing a slow pan-and-zoom video over this travel photo. Name the {n} most interesting, different "
        f"details worth zooming into: {look}. Skip {b.get('SKIP', 'plain sky, plain fields or plain water')}. "
        "Answer only JSON: a list of {\"bbox_2d\": [x1, y1, x2, y2], "
        "\"label\": \"2-5 words\", \"why\": \"one short sentence\"}."), max_new=70 * n + 60)
    return larger + _boxes(parse_json(text), a)[:n]


def _seen(text: str) -> dict:
    """The close look's answer: JSON, or (it sometimes just says it) a few plain words."""
    ans = parse_json(text)
    if isinstance(ans, dict):
        return ans
    plain = " ".join(text.split()).strip(" .\"'")
    return {"thing": plain} if plain and len(plain) <= 60 and "{" not in plain else {}


def find(d: Director, a: Asset, master: Path, query: str, progress=lambda m: None) -> list[dict]:
    """Find something by name: on the whole photo first, then part by part at full resolution (small things are lost in
    the shrunken photo). Every match is looked at up close; asked for "the black animal" it pointed at a motorbike."""
    img = Image.open(master).convert("RGB")
    k = img.width / a.width
    ask = (f"Locate {query} in the image. Answer only JSON: [{{\"bbox_2d\": [x1, y1, x2, y2], \"label\": \"short name\"}}], "
           "best match first, or [] if it is not in the image.")

    def check(f: dict) -> dict:
        crop, _ = _crop(img, a, f["box"])
        f["seen"] = str(_seen(d.ask(crop, "What is the main thing in the centre of this picture? Answer only JSON: "
                                          "{\"thing\": \"2-5 words\"}.", 40)).get("thing", "")).strip()[:60]
        same = parse_json(d.ask(crop, f"Is {query} in this picture? Answer only JSON: {{\"there\": true or false}}.", 20))
        yes = isinstance(same, dict) and bool(same.get("there"))
        named = bool(_nouns(f["seen"]) & _nouns(query))
        f["agrees"] = yes and named  # its yes/no alone is too agreeable: what it names unprompted must match too
        f["score"] = yes + named
        return f

    doubtful = []
    for f in _boxes(parse_json(d.ask(_image(master), ask, max_new=200)), a)[:2]:
        if check(f)["agrees"]:
            return [f]
        doubtful.append(f)
    tiles = _grid(*img.size)
    for n, t in enumerate(tiles):
        progress(f"not obvious at first glance: looking closely, part {n + 1} of {len(tiles)}")
        tile = img.crop(t)
        tile.thumbnail((LONG_SIDE, LONG_SIDE))
        box = _from_crop(parse_json(d.ask(tile, ask, max_new=60)), [v / k for v in t])
        if box:
            f = check({"box": box, "name": query, "why": ""})
            if f["agrees"]:
                return [f]
            doubtful.append(f)
    return sorted(doubtful, key=lambda f: -f["score"])[:1]


# --- the treatment: overlooked details first, the whole picture last ------------------------------------
EXPLORED = "director_explored"
EXPLORED_VERSION = 4
GUESS_HIDES = {"wrong": 1.0, "partly": 0.5, "right": 0.0}  # how well a detail hides the whole picture


def _grid(w: int, h: int, overlap: float = 0.08) -> list[tuple[int, int, int, int]]:
    """Overlapping tiles over the full-resolution photo (4x3 landscape, 3x4 portrait)."""
    cols, rows = (4, 3) if w >= h else (3, 4)
    tw, th = w / cols, h / rows
    return [(max(0, int((c - overlap) * tw)), max(0, int((r - overlap) * th)),
             min(w, int((c + 1 + overlap) * tw)), min(h, int((r + 1 + overlap) * th)))
            for r in range(rows) for c in range(cols)]


def _crop(img: Image.Image, a: Asset, box, pad: float = 1.3, min_src: float = 340.0) -> tuple[Image.Image, tuple]:
    """A full-resolution piece around `box` (source px) with a little surroundings, sized for the model; and its area."""
    k = img.width / a.width
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    hw, hh = max((box[2] - box[0]) * pad, min_src) / 2, max((box[3] - box[1]) * pad, min_src) / 2
    area = (max(0, cx - hw), max(0, cy - hh), min(a.width, cx + hw), min(a.height, cy + hh))
    c = img.crop(tuple(int(v * k) for v in area))
    f = 672 / max(c.size)
    return c.resize((max(1, int(c.width * f)), max(1, int(c.height * f))), Image.LANCZOS), area


def _from_crop(ans, area) -> list[float] | None:
    """A box the model gave inside a crop (0-1000 grid), in source px; None if there is none or it's a speck."""
    try:
        x0, y0, x1, y1 = (min(1000.0, max(0.0, float(v))) / 1000 for v in ans[0]["bbox_2d"])
    except (TypeError, ValueError, KeyError, IndexError):
        return None
    w, h = area[2] - area[0], area[3] - area[1]
    box = [area[0] + x0 * w, area[1] + y0 * h, area[0] + x1 * w, area[1] + y1 * h]
    return [round(v, 1) for v in box] if box[2] - box[0] >= 16 and box[3] - box[1] >= 16 else None


def frame_for(box, a: Asset, aspect: float, min_w: float = 480.0, tight: bool = False,
              band: str | None = None) -> list[int]:
    """A video-shaped frame isolating a detail: close enough to hide its surroundings, never narrower than `min_w`
    source px (a quarter of 1080p's pixels, so soft: at 900 px the surroundings gave the whole picture away)."""
    from .rois import shape_box

    bw, bh = box[2] - box[0], box[3] - box[1]
    # tight: the box is already a composition; only give it the video's shape
    w = min(max(bw, bh * aspect) if tight else max(bw * 2.0, bh * 2.0 * aspect, min_w), float(a.width), a.height * aspect)
    if tight and band:  # hold the frame to the size it was asked for
        lo, hi = BANDS[band]
        w = min(max(w, lo * _fit(a, aspect)), hi * _fit(a, aspect))
    view = shape_box((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, w, aspect, float(a.width), float(a.height))
    return [round(v) for v in view] if view else [round(v) for v in box]


def _same_place(a, b) -> bool:
    """Two boxes on the same thing: they overlap a lot, or one's centre sits inside the other."""
    def inside(p, q):
        cx, cy = (p[0] + p[2]) / 2, (p[1] + p[3]) / 2
        return q[0] <= cx <= q[2] and q[1] <= cy <= q[3]
    return _iou(a, b) > 0.3 or inside(a, b) or inside(b, a)


BRIEF_PARTS = ("GOAL", "LOOK FOR", "SKIP", "REWARD", "CHOOSE", "MY WORDS", "SEARCH", "ORDER")
LOOK_FOR = "an object, a living thing, a trace of people, an abstract pattern, something out of place"
SKIP = "plain vegetation, ground, sky, water, bare poles and wires, and blurry or dark smudges"
REWARD = "people, a story, something surprising or beautiful"


def parse_brief(text: str) -> dict[str, str]:
    """A brief's parts, so each step of the director gets only what it can act on (a small model ignores, or is thrown
    by, a page of reasons). Lines before any heading, or a brief with none, go to both the search and the choice
    ("ANY"). MY WORDS is the user's own statement, never sent to the model."""
    parts: dict[str, list[str]] = {}
    at = "ANY"
    for line in text.splitlines():
        m = re.match(rf"\s*({'|'.join(BRIEF_PARTS)})\s*:\s*(.*)$", line, re.I)
        if m:
            at, line = m.group(1).upper(), m.group(2)
        if line.strip():
            parts.setdefault(at, []).append(line.strip())
    return {k: " ".join(v).rstrip(" .") for k, v in parts.items()}


def search_key(text: str) -> dict[str, str]:
    """The parts that shape the search: changing the others doesn't need a new one."""
    key = {k: v for k, v in parse_brief(text).items() if k in ("ANY", "LOOK FOR", "SKIP", "REWARD")}
    if searches_whole(text):
        key["SEARCH"] = "whole 5"
        key["GOAL"] = parse_brief(text).get("GOAL", "")  # part of how a composed search is asked
    if best_first(text) and not searches_whole(text):
        key["ORDER"] = "best"  # these finds skip the guess test
    return key


def searches_whole(text: str) -> bool:
    """SEARCH: whole = compose frames from the whole photo; otherwise (parts) hunt small details at full resolution."""
    return parse_brief(text).get("SEARCH", "").lower().startswith("whole")


def best_first(text: str) -> bool:
    """ORDER: best = the model ranks the finished frames; otherwise (hide) the hardest to guess come first."""
    return parse_brief(text).get("ORDER", "").lower().startswith("best")


# Frame sizes, as shares of the largest video-shaped view that fits the photo. Every search asks for each of them and
# every version mixes them, close to wide, so the frames lead step by step into the reveal.
BANDS: dict[str, tuple[float, float]] = {"close": (0.08, 0.25), "medium": (0.25, 0.5), "wide": (0.5, 0.85)}
_WINDOWS = {"medium": (0.33, 0.45), "wide": (0.6, 0.78)}  # sizes tried for the larger frames


def _fit(a: Asset, aspect: float) -> float:
    return min(float(a.width), a.height * aspect)


def band_of(width: float, a: Asset, aspect: float) -> str:
    share = width / _fit(a, aspect)
    return "close" if share <= 0.26 else "medium" if share < 0.5 else "wide"


def finished(it: dict, a: Asset, aspect: float) -> list[float]:
    """The frame as it will be in the video: the user's own, or the found box at its size and the video's shape."""
    return list(it["box"]) if it.get("mine") else frame_for(it["box"], a, aspect, tight=bool(it.get("compose")), band=it.get("band"))


def compose(d: Director, a: Asset, master: Path, brief: str, limit: int = 10, aspect: float = 16 / 9,
            progress=lambda m: None, reasons: bool = True) -> list[dict]:
    """Subjects that work as pictures on their own: from the whole photo, then (one look gives only 4 or 5) from
    overlapping halves of it, with some breathing room. Mostly close: the model draws boxes around things, whatever
    size it is asked for, so the larger frames come from `wider`."""
    b = parse_brief(brief)
    idea = "".join(f"{b[k]}.\n" for k in ("ANY", "GOAL") if b.get(k))
    full = Image.open(master).convert("RGB")
    w, h = full.size
    parts = [(0, 0, w, h)] + ([(0, 0, int(0.6 * w), h), (int(0.4 * w), 0, w, h)] if w >= h
                              else [(0, 0, w, int(0.6 * h)), (0, int(0.4 * h), w, h)])
    k = a.width / w  # master px -> source px
    out: list[dict] = []
    for n, (x0, y0, x1, y1) in enumerate(parts):
        if len(out) >= limit:
            break
        view = full.crop((x0, y0, x1, y1))
        view.thumbnail((LONG_SIDE, LONG_SIDE))
        ans = parse_json(d.ask(view, (
            f"You are an experienced photographer looking for the best pictures hidden inside this photo.\n{idea}"
            f"Find 5 to {max(5, limit)} frames that would each work as a photograph on its own. Look for: {b.get('LOOK FOR', REWARD)}. "
            f"Avoid: {b.get('SKIP', SKIP)}. Keep the whole subject inside, with space around it. Each frame is between one tenth "
            "and one half of the photo's width. Frames must differ and overlap little; 5 good ones are better than 10 mixed "
            "ones. Answer only JSON, best first: [{\"bbox_2d\": [x1, y1, x2, y2], \"label\": \"2-5 words\""
            + (", \"why\": \"what holds the eye, max 12 words\"}]." if reasons else "}].")), max_new=75 * max(5, limit)))
        for f in _boxes(ans, a):  # given as if the part were the whole photo: put them where the part is
            fx = [(x0 + v / a.width * (x1 - x0)) * k for v in (f["box"][0], f["box"][2])]
            fy = [(y0 + v / a.height * (y1 - y0)) * k for v in (f["box"][1], f["box"][3])]
            mx, my = 0.06 * (fx[1] - fx[0]), 0.06 * (fy[1] - fy[0])
            box = [max(0.0, fx[0] - mx), max(0.0, fy[0] - my), min(float(a.width), fx[1] + mx), min(float(a.height), fy[1] + my)]
            bw, bh = box[2] - box[0], box[3] - box[1]
            if not (0.05 * a.width <= bw <= 0.7 * a.width and 0.04 * a.height <= bh <= 0.85 * a.height):
                continue
            if any(_iou(box, o["box"]) > 0.35 for o in out):
                continue
            out.append({**f, "box": [round(v, 1) for v in box], "compose": True, "band": band_of(max(bw, bh * aspect), a, aspect)})
        progress(f"looked at {n + 1} of {len(parts)}: {len(out)} frames so far")
    return out[:limit]


def _tile(img: Image.Image, box, k: float, side: int = 336) -> Image.Image:
    t = img.crop(tuple(int(v * k) for v in box))
    t.thumbnail((side, side))
    return t


def _worth(score, tiles: list[Image.Image]) -> list[float]:
    """Aesthetic and interest of each tile on one scale (0 = average of these), from the pipeline's scorer."""
    from statistics import mean, pstdev

    try:
        got = score(tiles) if score else None
    except Exception:  # noqa: BLE001 - without the scorer the order the frames came in stands
        got = None
    if not got:
        return [0.0] * len(tiles)
    total = [0.0] * len(tiles)
    for key in ("aesthetic", "interest"):  # both: aesthetics alone likes empty sky
        v = [g[key] for g in got]
        sd = pstdev(v) or 1.0
        total = [t + (x - mean(v)) / sd for t, x in zip(total, v)]
    return total


def wider(a: Asset, master: Path, aspect: float, score=None, per: dict[str, int] | None = None, scanned: list[dict] | None = None,
          progress=lambda m: None) -> list[dict]:
    """Medium and wide frames, for every direction: windows of those sizes all over the photo, picked by the scorer.
    The quick scan has usually scored such windows already (`scanned`); otherwise they're scored here. (Asked for crops,
    the model took 20 s and almost never gave one of the right size.)"""
    from .rois import shape_box

    with Image.open(master) as im:
        k0 = im.width / a.width
        im.draft("RGB", (1600, 1600))
        img = im.convert("RGB")
    img.thumbnail((1600, 1600))  # plenty for 224 px tiles, and far quicker to cut up than the full photo
    k, fit = min(k0, img.width / a.width), _fit(a, aspect)
    out: list[dict] = []
    for band, shares in _WINDOWS.items():
        n = (per or {"medium": 4, "wide": 3})[band]
        lo, hi = BANDS[band]
        cands = [c for c in scanned or [] if str(c.get("source", "")).startswith("window")
                 and lo < (c["box"][2] - c["box"][0]) / fit <= hi and band_of(c["box"][2] - c["box"][0], a, aspect) == band]
        if len(cands) >= 2 * n:
            boxes = [[round(float(t), 1) for t in c["box"]] for c in cands]
            worth = _worth(lambda _: cands, boxes)
        else:
            boxes = []
            for share in shares:
                bw, bh = share * fit, share * fit / aspect
                nx, ny = (max(1, round(room / (0.45 * size)) + 1) if room > 1 else 1
                          for room, size in ((a.width - bw, bw), (a.height - bh, bh)))
                for i in range(nx):
                    for j in range(ny):
                        x = bw / 2 + (a.width - bw) * (i / (nx - 1) if nx > 1 else 0.5)
                        y = bh / 2 + (a.height - bh) * (j / (ny - 1) if ny > 1 else 0.5)
                        if v := shape_box(x, y, bw, aspect, float(a.width), float(a.height)):
                            boxes.append([round(t, 1) for t in v])
            worth = _worth(score, [_tile(img, b, k) for b in boxes])
        items = [{"box": b, "name": "", "why": "", "compose": True, "band": band} for b in boxes]
        got: list[dict] = []
        for i in sorted(range(len(items)), key=lambda i: (-worth[i], i)):
            f = finished(items[i], a, aspect)
            if len(got) < n and all(_iou(f, finished(o, a, aspect)) <= 0.4 for o in got):
                got.append(items[i])
        out += got
        progress(f"{band} frames: {len(got)} chosen from {len(items)}")
    return out


def _sheet(tiles: list[Image.Image]) -> Image.Image:
    """The pictures side by side, each with a number."""
    cols = 2 if len(tiles) <= 4 else 3
    cw, ch = max(t.width for t in tiles) + 6, max(t.height for t in tiles) + 6
    sheet = Image.new("RGB", (cols * cw, -(-len(tiles) // cols) * ch))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("arialbd.ttf", 30)
    except OSError:
        font = ImageFont.load_default()
    for i, t in enumerate(tiles):
        x, y = (i % cols) * cw, (i // cols) * ch
        sheet.paste(t, (x, y))
        draw.rectangle([x, y, x + 46, y + 36], fill=(220, 40, 40))
        draw.text((x + 6, y + 1), str(i + 1), fill=(255, 255, 255), font=font)
    return sheet


def name_scenes(d: Director, a: Asset, master: Path, items: list[dict], aspect: float) -> list[dict]:
    """Composed frames with a name each, from one look at all of them side by side (one by one took 4-7 s per frame).
    The model sees only what's inside each frame."""
    if not items:
        return []
    img = Image.open(master).convert("RGB")
    k = img.width / a.width
    names: dict[int, str] = {}
    for s in range(0, len(items), 9):
        part = items[s:s + 9]
        ans = parse_json(d.ask(_sheet([_tile(img, finished(it, a, aspect), k) for it in part]), (
            f"Name what each of these {len(part)} numbered pictures shows, in 2-5 words. Say plainly what is clearly "
            "visible in that picture; no guesses about events or places. Answer only JSON: "
            "[{\"picture\": number, \"name\": \"...\"}]."), 24 * len(part) + 40))
        for o in ans if isinstance(ans, list) else []:
            try:
                i = int(o["picture"]) - 1
            except (KeyError, TypeError, ValueError):
                continue
            if 0 <= i < len(part):
                names[s + i] = " ".join(str(o.get("name", "")).split())[:60]
    return [_found(it, {"thing": names.get(i) or it.get("name") or f"{it.get('band')} view", "certainty": "likely", "kind": "scene"}, 4)
            for i, it in enumerate(items)]


def _compare(d: Director, tiles: list[Image.Image], brief: str, reasons: bool = True) -> list[tuple[int, str]]:
    """One side-by-side comparison of numbered pictures: [(index, what it does well)], best first (what it ranked).
    Without `reasons` only the order is asked for, which is several times quicker."""
    b = parse_brief(brief)
    ans = parse_json(d.ask(_sheet(tiles), (
        f"These {len(tiles)} numbered pictures are frames for a video. Compare them and rank all of them, best first. The best "
        f"has: {b.get('REWARD', REWARD)}.{' ' + b['CHOOSE'] + '.' if b.get('CHOOSE') else ''} No ties. Answer only JSON, best first: "
        + ("[{\"picture\": number, \"strength\": \"what it does well, max 10 words\"}]." if reasons else "a list of the picture numbers, like [n, n, n].")),
        40 * len(tiles) + 40 if reasons else 6 * len(tiles) + 20))
    out: list[tuple[int, str]] = []
    for o in ans if isinstance(ans, list) else []:
        try:
            i = int(o["picture"] if isinstance(o, dict) else o) - 1
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= i < len(tiles) and all(i != k for k, _ in out):
            out.append((i, str(o.get("strength", "")).strip()[:160] if isinstance(o, dict) else ""))
    return out


def rank_frames(d: Director, a: Asset, master: Path, items: list[dict], brief: str, aspect: float, rounds: int = 3,
                progress=lambda m: None, score=None) -> list[dict]:
    """The same frames, best first, by comparing the finished crops side by side (the model's 1-5 ratings gave nearly
    everything 3 or 4). Its answer may depend on where a picture sits on the sheet, so the order is the average of
    several shuffled comparisons; `spread` is how far apart its places were (0 = it always agreed with itself). Those
    places wandered a lot (up to 9 of 10), so half the weight goes to `score`, a trained aesthetic scorer that always
    gives the same answer; `unsure` marks frames the comparisons or the two judges disagreed about."""
    if not items:
        return []
    import random

    img = Image.open(master).convert("RGB")
    k = img.width / a.width
    tiles = []
    for it in items:
        tiles.append(_tile(img, finished(it, a, aspect), k))
    places: dict[int, list[int]] = {i: [] for i in range(len(items))}
    why: dict[int, str] = {}
    rounds = rounds if len(items) > 1 else 1
    for n in range(rounds):
        perm = list(range(len(items)))
        random.Random(n).shuffle(perm)
        got = _compare(d, [tiles[i] for i in perm], brief, reasons=n == 0)
        for place, (i, text) in enumerate(got):
            places[perm[i]].append(place)
            if text:
                why.setdefault(perm[i], text)
        for i in set(range(len(items))) - {perm[i] for i, _ in got}:
            places[i].append(len(items))  # not ranked this time: after everything that was
        progress(f"compared the frames {n + 1} of {rounds} times")
    mean = {i: sum(v) / len(v) for i, v in places.items()}
    by_model = {i: n for n, i in enumerate(sorted(mean, key=lambda i: (mean[i], i)))}
    by_score = by_model
    if score is not None and len(items) > 1:
        try:
            values = score(tiles)
            by_score = {i: n for n, i in enumerate(sorted(range(len(items)), key=lambda i: (-values[i], i)))}
        except Exception as e:  # noqa: BLE001 - the comparisons alone still give an order
            progress(f"aesthetic scorer unavailable ({e}); ranked by comparison only")
    order = sorted(mean, key=lambda i: (by_model[i] + by_score[i], by_model[i]))
    far = max(2.0, len(items) / 2)
    spread = {i: max(v) - min(v) for i, v in places.items()}
    return [{**items[i], "rank": n + 1, "spread": spread[i],
             "unsure": spread[i] > far or abs(by_model[i] - by_score[i]) > far, "note": why.get(i) or items[i].get("why") or ""}
            for n, i in enumerate(order)]


def explore(d: Director, a: Asset, master: Path, brief: str, progress=lambda m: None) -> list[dict]:
    """Go over the photo tile by tile at full resolution and list small details a viewer would overlook."""
    img = Image.open(master).convert("RGB")
    k = img.width / a.width
    b = parse_brief(brief)
    idea = f"The video maker's idea: {b['ANY']}\n" if b.get("ANY") else ""
    found: list[dict] = []
    tiles = _grid(*img.size)
    for n, t in enumerate(tiles):
        tile = img.crop(t)
        tile.thumbnail((LONG_SIDE, LONG_SIDE))
        ans = parse_json(d.ask(tile, (
            f"{idea}This is one part of a larger photo. List up to 2 small, distinct things in it that most people would "
            f"overlook: {b.get('LOOK FOR', LOOK_FOR)}. Skip {b.get('SKIP', SKIP)}. "
            "Answer only JSON: [{\"bbox_2d\": [x1, y1, x2, y2], \"label\": "
            "\"2-4 words\"}], or [] if there is nothing."), max_new=150))
        tw, th = t[2] - t[0], t[3] - t[1]
        for it in ans if isinstance(ans, list) else []:
            if not isinstance(it, dict) or len(it.get("bbox_2d") or []) != 4:
                continue
            try:
                x0, y0, x1, y1 = (float(v) / 1000 for v in it["bbox_2d"])
            except (TypeError, ValueError):
                continue
            box = [(t[0] + x0 * tw) / k, (t[1] + y0 * th) / k, (t[0] + x1 * tw) / k, (t[1] + y1 * th) / k]
            bw, bh = box[2] - box[0], box[3] - box[1]
            if bw < 24 or bh < 24 or bw * bh > 0.04 * a.width * a.height:  # specks, or most of a tile
                continue
            if any(_same_place(box, o["box"]) for o in found):
                continue
            found.append({"box": [round(v, 1) for v in box], "name": str(it.get("label", "")).strip()[:60]})
        progress(f"looked at part {n + 1} of {len(tiles)}: {len(found)} details so far")
    return found  # at most 2 per part, so every part of the photo gets its turn


def verify(d: Director, a: Asset, master: Path, items: list[dict], progress=lambda m: None, brief: str = "") -> list[dict]:
    """Look at each detail again, up close and without being told its name; then test what it gives away: shown only
    that piece, what does the model think the whole photo is, and how right is that?"""
    img = Image.open(master).convert("RGB")
    whole = _image(master)
    reward = parse_brief(brief).get("REWARD", REWARD)
    test_guess = not best_first(brief)
    out = []
    for n, it in enumerate(items):
        scene = bool(it.get("compose") and it.get("band") in ("medium", "wide"))
        crop, area = _crop(img, a, it["box"], **({"pad": 1.0} if scene else {}))  # a scene is named by what's inside it
        see = _seen(d.ask(crop, (
            ("What does this picture show as a whole?" if scene else "What is the main thing in the centre of this picture?") + " Answer only JSON: {\"thing\": \"2-5 words\", "
            "\"certainty\": \"sure\" or \"likely\" or \"guess\", \"kind\": \"object\" or \"living\" or \"pattern\" or "
            "\"building\" or \"nothing\", \"discovery\": 1 to 5}. discovery: how rewarding is it to discover in a wide landscape (1 = dull, like bare ground, a plain pole or "
            "leaves; 3 = a small everyday thing; 5 = "
            f"{reward})?"), 80))
        try:
            worth = min(5, max(1, int(see.get("discovery", 2))))
        except (TypeError, ValueError):
            worth = 2
        # asked to rate clarity, the model called every one of 22 crops unclear; its choice of words is the better sign
        clear = not re.search(r"blur|smudge|spot|shape|dark hole", str(see.get("thing", "")).lower())
        if not it.get("mine") and not it.get("compose") and (not clear or worth < 2 or str(see.get("kind")) == "nothing"):
            progress(f"checked {n + 1} of {len(items)}: {see.get('thing')} (dropped: {'unclear' if not clear else 'dull'})")
            continue
        if not it.get("mine") and not it.get("compose"):  # the box was drawn before the close look: point at the thing that was actually named
            at = parse_json(d.ask(crop, f"Locate the {see.get('thing')} in the image. Answer only JSON: [{{\"bbox_2d\": "
                                        "[x1, y1, x2, y2]}] or [].", 40))
            it = {**it, "box": _from_crop(at, area) or it["box"]}
            if any(_same_place(it["box"], o["box"]) for o in out):
                progress(f"checked {n + 1} of {len(items)}: {see.get('thing')} (already found)")
                continue
        if not test_guess:
            out.append(_found(it, see, worth))
            progress(f"checked {n + 1} of {len(items)}: {out[-1]['name']}")
            continue
        guess = " ".join(d.ask(crop, "This is a small piece cut out of a much larger photo. In one short sentence, what do you "
                                     "think the whole photo shows?", 60).split())
        judged = parse_json(d.ask(whole, (
            f"Someone who saw only a tiny piece of this photo guessed: \"{guess}\" How close is the guess to what the whole "
            "photo shows? Answer only JSON: {\"guess\": \"right\" or \"partly\" or \"wrong\"}."), 25)) or {}
        g = str(judged.get("guess", "partly") if isinstance(judged, dict) else "partly").lower()
        out.append(_found(it, see, worth, guess, GUESS_HIDES.get(g, 0.5)))
        progress(f"checked {n + 1} of {len(items)}: {out[-1]['name']} ({out[-1]['certainty']}), guess {g}")
    return out


def _found(it: dict, see: dict, worth: int, guess: str = "", hides: float = 0.5) -> dict:
    return {**it, "first_name": it.get("name", ""), "name": str(see.get("thing") or it.get("name", "")).strip()[:60],
            "certainty": str(see.get("certainty", "guess")).lower(), "kind": str(see.get("kind", "object")).lower(),
            "guess": guess[:200], "hides": hides, "worth": worth}


def _spread_order(items: list[dict], a: Asset) -> list[dict]:
    """Best-hidden first, most telling last; among equals, the next stop is far from the last and a different thing."""
    rest, out = list(items), []
    diag = (a.width ** 2 + a.height ** 2) ** 0.5

    def centre(x):
        return (x["box"][0] + x["box"][2]) / 2, (x["box"][1] + x["box"][3]) / 2
    while rest:
        def score(x):
            far = 0.0
            if out:
                (ax, ay), (bx, by) = centre(out[-1]), centre(x)
                far = ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 / diag - (0.4 if x["kind"] == out[-1]["kind"] else 0.0)
            return x["hides"] + 0.3 * far
        best = max(rest, key=score)
        out.append(best)
        rest.remove(best)
    return out


_COMMON = {"small", "large", "with", "near", "pile", "piece", "parked", "object", "structure", "thing", "white", "black", "green", "blue",
           "red", "brick", "wooden", "concrete", "two", "some", "from", "and", "the", "on", "of", "in", "by", "at", "a", "an"}


def _nouns(name: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]+", name.lower()) if w not in _COMMON and len(w) > 2}


def _distinct(items: list[dict]) -> list[dict]:
    """One frame per kind of thing (five telephone poles are one idea): the most rewarding, surest one."""
    rank = {"sure": 0, "likely": 1, "guess": 2}
    out: list[dict] = []
    for it in sorted(items, key=lambda x: (not x.get("mine"), -x["worth"], rank.get(x["certainty"], 2))):
        # a house up close and the village it stands in are two ideas: only frames of one size repeat each other
        if it.get("mine") or not any(_nouns(it["name"]) & _nouns(o["name"]) for o in out if o.get("band") == it.get("band")):
            out.append(it)
    return out


def treatments(d: Director, a: Asset, master: Path, items: list[dict], brief: str, n: int,
               aspect: float = 16 / 9, progress=lambda m: None, score=None) -> list[dict]:
    """Versions of the video from verified details: one chosen by the model from the brief, one by the guess test alone,
    one from what the others left out. Frames the user made (`mine`) are in every version."""
    items = _sized(items, a, aspect)
    if best_first(brief):
        pool = items if any(i.get("compose") for i in items) else _distinct([i for i in items if _shows(i)])
        mine = [i for i in pool if i.get("mine")]
        ranked: list[dict] = []  # ranked within a size (a wide view shouldn't lose for being wide), then shared out
        for band, group in _by_band([i for i in pool if not i.get("mine")]).items():
            if group:
                ranked += rank_frames(d, a, master, group[:8], brief, aspect, progress=progress, score=score)
        chosen = _share_out(_by_band(ranked), max(0, n - len(mine)))
        frames = mine + [{**f, "rank": k + 1, "size_rank": f["rank"]} for k, f in enumerate(chosen)]
        if not frames:
            return []
        why = ("Ranked within each size by side-by-side comparison (three times, shuffled) and an aesthetic scorer; the best of "
               "each size come first. A ? marks an unsteady place.")
        # within a size the weaker first, so each size builds to its best
        wide = [f for band in BANDS for f in sorted(_by_band(frames)[band], key=lambda f: -f.get("rank", 0))]
        return [{"title": "Close to wide", "why": f"{why} Opens close and widens step by step into the reveal.", "order": "best", "frames": wide},
                {"title": "Best first", "why": why, "order": "best", "frames": sorted(frames, key=lambda f: f.get("rank", 0))}]
    usable = _distinct([i for i in items if _shows(i)])
    mine = [i for i in usable if i.get("mine")]
    ai = [i for i in usable if not i.get("mine")]
    room = max(0, n - len(mine))

    def version(title, why, chosen, notes=None):
        order = _close_to_wide(mine + chosen, a)
        return {"title": title, "why": why, "frames": [{**f, "note": (notes or {}).get(id(f)) or _note(f)} for f in order]}

    hidden = sorted(ai, key=lambda x: -(x["hides"] + x["worth"] / 4))
    out = [version("Hardest to guess", "Rewarding details that gave the model the least idea of the whole photo, most misleading first; close to wide.",
                   _share_out(_by_band(hidden), room))]
    b = parse_brief(brief)
    goal = ". ".join(b[k] for k in ("ANY", "GOAL") if b.get(k))
    rule = f" {b['CHOOSE']}." if b.get("CHOOSE") else ""
    if (goal or rule) and ai and room:
        listing = "\n".join(f"{i + 1}. {x['name']} ({x['band']} frame, {x['kind']}); alone it suggests: {x['guess']}" for i, x in enumerate(ai))
        ans = parse_json(d.ask(_image(master), (
            f"The video maker's goal: {goal}.\nThe video shows frames of this photo from close to wide, then zooms out to the "
            f"whole photo. Frames available:\n{listing}\nChoose the {min(room, len(ai))} that best serve the goal.{rule} Answer only JSON: "
            "[{\"detail\": number, \"why\": \"what makes this detail worth noticing, max 12 words\"}]."), 50 * room + 40))
        chosen, notes = [], {}
        for o in ans if isinstance(ans, list) else []:
            try:
                x = ai[int(o["detail"]) - 1]
            except (KeyError, TypeError, ValueError, IndexError):
                continue
            if int(o["detail"]) >= 1 and not any(x is c for c in chosen):
                chosen.append(x)
                notes[id(x)] = str(o.get("why", "")).strip()[:160]
        if chosen:  # the model's picks come first, but every size that has frames is in
            picked = _by_band(chosen)
            for band, group in _by_band(hidden).items():
                picked[band] += [x for x in group if not any(x is c for c in picked[band])] if not picked[band] else []
            for x in hidden:  # it sometimes picks very few
                if sum(map(len, picked.values())) >= min(room, 5):
                    break
                if not any(x is c for g in picked.values() for c in g):
                    picked[x["band"]].append(x)
            chosen = _share_out(picked, room)
            out.insert(0, version("Fits your direction", "Chosen by the model to serve your direction; close to wide, so the picture stays hidden longest.",
                                  chosen[:room], notes))
    used = {tuple(f["box"]) for v in out for f in v["frames"]}
    left = [x for x in hidden if tuple(x["box"]) not in used]
    if len(left) >= 2:
        out.append(version("What the others left out", "Verified frames the other versions don't use, close to wide.", _share_out(_by_band(left), room)))
    return out


def _sized(items: list[dict], a: Asset, aspect: float) -> list[dict]:
    """Each item with its size, and repeats dropped as they will look in the video (boxes around neighbours become the
    same view once video-shaped; a wide frame holding a close one is not a repeat)."""
    out: list[dict] = []
    for it in [i for i in items if i.get("mine")] + [i for i in items if not i.get("mine")]:
        f = finished(it, a, aspect)
        if it.get("mine") or all(_iou(f, o["_f"]) <= 0.4 for o in out):
            band = it.get("band") if it.get("compose") else None  # a composed frame is held to the size it was asked for
            out.append({**it, "band": band or band_of(f[2] - f[0], a, aspect), "_f": f})
    return [{k: v for k, v in i.items() if k != "_f"} for i in out]


def _shows(it: dict) -> bool:
    """Worth using: not plain ground. A composed scene counts even when no single thing stands out in its middle."""
    return bool(it.get("mine") or it.get("compose") or it["kind"] != "nothing")


def _share_out(groups: dict[str, list[dict]], n: int) -> list[dict]:
    """The first of each size, then the second of each, ... up to n: every size that has frames is in."""
    out: list[dict] = []
    for k in range(max((len(g) for g in groups.values()), default=0)):
        for band in BANDS:
            if k < len(groups.get(band, [])) and len(out) < n:
                out.append(groups[band][k])
    return out


def _close_to_wide(items: list[dict], a: Asset) -> list[dict]:
    """Close, then medium, then wide, so the picture comes together into the reveal; within a size the best-hidden first."""
    return [x for band in BANDS for x in _spread_order([i for i in items if i.get("band") == band], a)]


def _by_band(items: list[dict]) -> dict[str, list[dict]]:
    return {band: [i for i in items if i.get("band") == band] for band in BANDS}


def _note(f: dict) -> str:
    return f"Alone it suggests: {f['guess']}" if f.get("guess") else ""


def name_boxes(d: Director, a: Asset, master: Path, boxes: list) -> list[str]:
    """Short names for frames (source px), all in one call: the boxes are drawn as numbered marks."""
    img = _image(master)
    k = img.width / a.width
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arialbd.ttf", 26)
    except OSError:
        font = ImageFont.load_default()
    for i, b in enumerate(boxes):
        bb = [float(v) * k for v in b]
        draw.rectangle(bb, outline=(255, 60, 60), width=3)
        draw.rectangle([bb[0], bb[1], bb[0] + 34, bb[1] + 30], fill=(255, 60, 60))
        draw.text((bb[0] + 5, bb[1] + 1), str(i + 1), fill=(255, 255, 255), font=font)
    ans = parse_json(d.ask(img, (
        f"Name what each red numbered box (1-{len(boxes)}) shows, in 2-5 words, as a caption for a travel video. "
        "Answer only JSON: [{\"box\": number, \"name\": \"...\"}]."), max_new=20 * len(boxes) + 40))
    names = [""] * len(boxes)
    for o in ans if isinstance(ans, list) else []:
        try:
            i = int(o["box"]) - 1
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= i < len(boxes):
            names[i] = str(o.get("name", "")).strip()[:60]
    return names


def _scores(cache: AnalyzerCache):
    """The pipeline's aesthetic and interest scorer, on the CPU so the director stays loaded on the GPU."""
    loaded: list = []  # once per action: loading takes a few seconds

    def score(tiles: list[Image.Image]) -> list[dict[str, float]]:
        from . import vision_models as vm

        if not loaded:
            loaded.append(vm.load_clip("cpu", cache.root))
        return loaded[0].score(tiles)
    return score


def _scanned(cache: AnalyzerCache, a: Asset, aspect: float) -> list[dict] | None:
    """The quick scan's scored windows for this photo and video shape, if it has been scanned."""
    from ..core.config import TourParams
    from . import rois as roi_an

    tp = TourParams()
    return roi_an.cached_candidates(cache, a.id, aspect, use_florence=tp.use_florence, retention=tp.effective_retention)


def run(key: str, action: str, a: Asset, master: Path, cache: AnalyzerCache, *, n: int = 6, query: str = "",
        frames: list[dict] | None = None, brief: str = "", again: bool = False, aspect: float = 16 / 9, progress=lambda m: None) -> dict:
    """Load the model (one GPU model at a time), do one action, unload. Proposals are cached per photo + model."""
    if key not in MODELS:
        raise ValueError(f"unknown director model '{key}'; choose from {', '.join(MODELS)}")
    t0 = time.perf_counter()
    from ..core.models import warm_model

    progress(f"using {MODELS[key]['name']} (already loaded)" if warm_model() == key else f"loading {MODELS[key]['name']} (4-bit, ~30 s)")
    with gpu_model(key, _loader(key), keep_warm=True) as (d, _):  # stays loaded for the next director action
        t1 = time.perf_counter()
        progress(f"{MODELS[key]['name']} ready after {t1 - t0:.0f} s; {action}…")
        scores = _scores(cache)
        if action == "propose":
            res = {"details": propose(d, a, master, n, brief, aspect, scores, _scanned(cache, a, aspect))}
            cache.put(a.id, ANALYZER, VERSION, {"model": key}, res["details"])
        elif action == "find":
            res = {"found": find(d, a, master, query, progress), "query": query}
        elif action == "treatment":
            params = {"model": key, "search": search_key(brief)}
            seen = None if again else cache.get(a.id, EXPLORED, EXPLORED_VERSION, params)
            if seen is None:
                if searches_whole(brief):
                    found = compose(d, a, master, brief, aspect=aspect, progress=progress, reasons=False)
                else:
                    found = explore(d, a, master, brief, progress)
                if searches_whole(brief):  # compositions are never dropped or moved: they only need names
                    progress(f"naming {len(found)} frames")
                    seen = name_scenes(d, a, master, found, aspect)
                else:
                    seen = verify(d, a, master, found, progress, brief)
                cache.put(a.id, EXPLORED, EXPLORED_VERSION, params, seen)
            # medium and wide frames, the same for every direction
            params = {"model": key, "wider": 4, "aspect": round(aspect, 3)}
            larger = None if again else cache.get(a.id, EXPLORED, EXPLORED_VERSION, params)
            if larger is None:
                larger = name_scenes(d, a, master, wider(a, master, aspect, scores, scanned=_scanned(cache, a, aspect), progress=progress), aspect)
                progress(f"named {len(larger)} medium and wide frames")
                cache.put(a.id, EXPLORED, EXPLORED_VERSION, params, larger)
            seen = seen + larger
            mine = verify(d, a, master, [{**f, "mine": True} for f in frames or []], progress, brief) if frames else []
            for m, f in zip(mine, frames or []):  # the user's own names win
                m["name"] = f.get("name") or m["name"]
            # a wide frame around the user's close one isn't a repeat of it: compare finished frames
            pool = mine + [x for x in seen if not any(_iou(finished(x, a, aspect), m["box"]) > 0.4 for m in mine)]
            res = {"versions": treatments(d, a, master, pool, brief, n, aspect, progress, lambda tiles: [x["aesthetic"] for x in scores(tiles)]), "details": pool}
            for v in res["versions"]:
                for f in v["frames"]:
                    f["frame"] = finished(f, a, aspect)
        elif action == "name":  # names for suggestions, kept with the other captions (so the editor shows them)
            from . import rois as roi_an

            boxes = [f["box"] for f in frames or []]
            names = name_boxes(d, a, master, boxes)
            caps = roi_an.cached_captions(cache, a.id)
            caps.update({roi_an.box_key(b): nm for b, nm in zip(boxes, names) if nm})
            cache.put(a.id, roi_an.CAPTIONS, roi_an.CAPTIONS_VERSION, None, caps)
            res = {"names": names}
        else:
            raise ValueError(f"unknown director action '{action}'")
        d = None  # drop our reference before the slot closes, so the model's memory is really freed
    res.update(model=key, load_s=round(t1 - t0, 1), think_s=round(time.perf_counter() - t1, 1))
    return res


def cached_proposals(cache: AnalyzerCache, asset_id: str, key: str) -> list[dict] | None:
    return cache.get(asset_id, ANALYZER, VERSION, {"model": key})
