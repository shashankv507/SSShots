"""AI director for the Detail Tour: a small vision-language model (Qwen3-VL, 4-bit on the GPU) that
  - proposes the photo's most interesting details, each with a name and a reason (cached per photo + model),
  - finds things you name ("the black animal on the road"),
  - orders frames into a small story, saying why (set-of-marks: the frames are drawn as numbered boxes).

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
def propose(d: Director, a: Asset, master: Path, n: int) -> list[dict]:
    text = d.ask(_image(master), (
        f"You are directing a slow pan-and-zoom video over this travel photo. Name the {n} most interesting, different "
        "details worth zooming into: people, animals, buildings, signs, boats, food, anything unusual or beautiful. "
        "Skip plain sky, plain fields or plain water. Answer only JSON: a list of {\"bbox_2d\": [x1, y1, x2, y2], "
        "\"label\": \"2-5 words\", \"why\": \"one short sentence\"}."), max_new=70 * n + 60)
    return _boxes(parse_json(text), a)


def find(d: Director, a: Asset, master: Path, query: str) -> list[dict]:
    text = d.ask(_image(master), (
        f"Locate {query} in the image. Answer only JSON: [{{\"bbox_2d\": [x1, y1, x2, y2], \"label\": \"short name\"}}], "
        "best match first, or [] if it is not in the image."), max_new=200)
    return _boxes(parse_json(text), a)


def story(d: Director, a: Asset, master: Path, frames: list[dict]) -> dict:
    """Order `frames` ({box (source px), name}) into a small story. Returns {order: [indices], text, notes}."""
    img = _image(master)
    k = img.width / a.width
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arialbd.ttf", 26)
    except OSError:
        font = ImageFont.load_default()
    for i, f in enumerate(frames):
        b = [v * k for v in f["box"]]
        draw.rectangle(b, outline=(255, 60, 60), width=3)
        draw.rectangle([b[0], b[1], b[0] + 34, b[1] + 30], fill=(255, 60, 60))
        draw.text((b[0] + 5, b[1] + 1), str(i + 1), fill=(255, 255, 255), font=font)
    listing = "\n".join(f"{i + 1}. {f.get('name') or 'unnamed'}" for i, f in enumerate(frames))
    text = d.ask(img, (
        f"The red numbered boxes are the stops of a slow camera move over this travel photo; afterwards the video ends "
        f"on the whole photo.\n{listing}\nPut ALL {len(frames)} stops in an order that tells a small story: context "
        "first, related things together, little back-and-forth across the photo, the strongest one last. Answer only "
        "JSON: {\"order\": [{\"box\": number, \"note\": \"why it comes here, a few words\"}], \"story\": \"one or two "
        "sentences\"}."), max_new=40 * len(frames) + 120)
    ans = parse_json(text)
    order, notes = [], {}
    for o in (ans or {}).get("order", []) if isinstance(ans, dict) else []:
        try:
            i = int(o["box"] if isinstance(o, dict) else o) - 1
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= i < len(frames) and i not in order:
            order.append(i)
            notes[i] = str(o.get("note", "")).strip()[:120] if isinstance(o, dict) else ""
    order += [i for i in range(len(frames)) if i not in order]  # anything it forgot keeps its place at the end
    return {"order": order, "text": str((ans or {}).get("story", "") if isinstance(ans, dict) else "").strip()[:400],
            "notes": [notes.get(i, "") for i in order], "raw": None if ans else text[:400]}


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


def run(key: str, action: str, a: Asset, master: Path, cache: AnalyzerCache, *, n: int = 6, query: str = "",
        frames: list[dict] | None = None, progress=lambda m: None) -> dict:
    """Load the model (one GPU model at a time), do one action, unload. Proposals are cached per photo + model."""
    if key not in MODELS:
        raise ValueError(f"unknown director model '{key}'; choose from {', '.join(MODELS)}")
    t0 = time.perf_counter()
    from ..core.models import warm_model

    progress(f"using {MODELS[key]['name']} (already loaded)" if warm_model() == key else f"loading {MODELS[key]['name']} (4-bit, ~30 s)")
    with gpu_model(key, _loader(key), keep_warm=True) as (d, _):  # stays loaded for the next director action
        t1 = time.perf_counter()
        progress(f"{MODELS[key]['name']} ready after {t1 - t0:.0f} s; {action}…")
        if action == "propose":
            res = {"details": propose(d, a, master, n)}
            cache.put(a.id, ANALYZER, VERSION, {"model": key}, res["details"])
        elif action == "find":
            res = {"found": find(d, a, master, query), "query": query}
        elif action == "story":
            res = story(d, a, master, frames or [])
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
