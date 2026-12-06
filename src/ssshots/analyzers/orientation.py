"""Upright detection for photos that carry no EXIF orientation tag (forwarded through chat apps, some editors).

A camera writes an Orientation tag and `ingest.images` applies it; a photo whose tag was stripped can be stored
sideways with nothing to say so. For those (and only those) a small classifier looks at the whole picture: sky,
ground, trees, buildings, text, people. It is `tinylens/image-orientation-small` (Apache-2.0; DINOv2 ViT-S/14
fine-tuned for 0/90/180/270; about 93% on Open Images photos), loaded with timm on the CPU.

To be safe it is asked four times, with the photo turned by 0/90/180/270 degrees, and the answers must agree:
the score of "stored turned by c" is the mean, over the four test turns k, of the probability of (c + k). A turn
is applied only when that score is at least MIN_CONFIDENCE (on the user's tagged photos, correct answers scored
0.86-0.93 and wrong ones at most 0.83, before this averaging). The user can always set or undo a turn
(`rotate:` in overrides.yaml, or the rotate buttons in the photo panel).
"""

from __future__ import annotations

import logging
import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

log = logging.getLogger(__name__)

ANALYZER = "orientation"
VERSION = 1
MODEL = "hf-hub:tinylens/image-orientation-small"
MIN_CONFIDENCE = 0.85
SIZE = 224
_lock = threading.Lock()


def has_orientation_tag(path: Path) -> bool:
    """True if the file says how it should be displayed (EXIF Orientation present)."""
    from ..ingest.images import register_heif

    register_heif()
    with Image.open(path) as im:
        return 0x0112 in im.getexif()


@lru_cache(maxsize=1)
def _model():
    import timm
    import torch

    torch.set_num_threads(max(1, min(4, (os.cpu_count() or 4) // 2)))
    model = timm.create_model(MODEL, pretrained=True).eval()
    cfg = model.pretrained_cfg
    return model, np.array(cfg["mean"], np.float32), np.array(cfg["std"], np.float32)


def _letterbox(img: Image.Image) -> Image.Image:
    s = SIZE / max(img.size)
    img = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.Resampling.BICUBIC)
    out = Image.new("RGB", (SIZE, SIZE), (128, 128, 128))
    out.paste(img, ((SIZE - img.width) // 2, (SIZE - img.height) // 2))
    return out


def _probs(images: list[Image.Image]) -> np.ndarray:
    """(n, 4): probability that each image is turned clockwise by 0/90/180/270 degrees."""
    import torch

    model, mean, std = _model()
    x = np.stack([((np.asarray(_letterbox(im), np.float32) / 255 - mean) / std).transpose(2, 0, 1) for im in images])
    with _lock, torch.no_grad():
        return torch.softmax(model(torch.from_numpy(x)), -1).numpy()


def detect(img: Image.Image) -> dict:
    """{"turn": clockwise degrees that make the photo upright (0 if unsure), "confidence", "scores"}.

    `img` is the photo as displayed (EXIF already applied, which for an untagged file is as stored)."""
    if os.environ.get("SSSHOTS_UPRIGHT_MODEL", "").lower() == "off":  # tests: no 87 MB download
        return {"turn": 0, "confidence": 0.0, "scores": [], "skipped": True}
    img = img.convert("RGB")
    img.thumbnail((512, 512))
    p = _probs([img.rotate(-90 * k, expand=True) for k in range(4)])  # PIL rotates anticlockwise
    scores = [float(np.mean([p[k, (c + k) % 4] for k in range(4)])) for c in range(4)]
    c = int(np.argmax(scores))
    conf = scores[c]
    turn = (360 - 90 * c) % 360 if c and conf >= MIN_CONFIDENCE else 0
    return {"turn": turn, "confidence": round(conf, 3), "scores": [round(s, 3) for s in scores]}


def detect_file(path: Path) -> dict:
    from ..ingest.images import open_display_rgb

    try:
        return detect(open_display_rgb(path, max_side=512))
    except Exception as e:  # noqa: BLE001 - a missing model or a network error must not stop analysis
        log.warning("upright detection unavailable (%s); photos without an orientation tag are left as stored", e)
        return {"turn": 0, "confidence": 0.0, "scores": [], "error": str(e)[:200]}
