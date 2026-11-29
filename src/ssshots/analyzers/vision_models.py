"""Local vision models, each loaded through `core.models.gpu_model` (one resident at a time).

- Florence-2-base (fp16, ~0.5 GB): object detection boxes with labels.
- CLIP ViT-B-32 (OpenAI weights) + LAION aesthetic predictor v1 (a linear head on the CLIP
  embedding): semantic "interest" via text prompts and an aesthetic score per crop.
All weights are public and download anonymously on first use (Hugging Face / GitHub).
"""

from __future__ import annotations

import logging
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

log = logging.getLogger(__name__)

FLORENCE_ID = "florence-community/Florence-2-base"
CLIP_ARCH, CLIP_WEIGHTS = "ViT-B-32", "openai"
AESTHETIC_URL = "https://github.com/LAION-AI/aesthetic-predictor/raw/main/sa_0_4_vit_b_32_linear.pth"

POSITIVE = [
    "a close-up photo of intricate details", "an ornate carving", "a colourful textile pattern",
    "street food close-up", "a hand-painted sign with lettering", "a person's face", "an interesting architectural detail",
    "a weathered texture full of character", "a small animal", "flowers", "a decorated doorway", "a statue",
    # travel scenery (added after the first real sample set: a canal bridge scored low)
    "a bridge over a river", "a winding river or canal", "a village with houses", "a temple or church",
    "people sitting or walking", "a boat", "a waterfall", "a bird",
]
NEGATIVE = [
    "a blank wall", "empty sky", "a plain floor", "a blurry photo", "an empty road", "a plain water surface",
    "a dark shadow", "a cropped piece of nothing in particular",
]
PROMPTS_VERSION = 2


# --- Florence-2 -------------------------------------------------------------------
@dataclass
class Florence:
    model: object
    processor: object
    device: str

    def detect(self, image: Image.Image, task: str = "<OD>") -> list[tuple[tuple[float, float, float, float], str]]:
        import torch

        dtype = torch.float16 if self.device == "cuda" else torch.float32
        inputs = self.processor(text=task, images=image.convert("RGB"), return_tensors="pt").to(self.device, dtype)
        with torch.inference_mode():
            ids = self.model.generate(**inputs, max_new_tokens=512, num_beams=3, do_sample=False)
        text = self.processor.batch_decode(ids, skip_special_tokens=False)[0]
        parsed = self.processor.post_process_generation(text, task=task, image_size=image.size)[task]
        return [(tuple(map(float, b)), str(lbl)) for b, lbl in zip(parsed.get("bboxes", []), parsed.get("labels", []))]

    def caption(self, image: Image.Image) -> str:
        """A short description of the image (Florence-2 <CAPTION>)."""
        import torch

        dtype = torch.float16 if self.device == "cuda" else torch.float32
        inputs = self.processor(text="<CAPTION>", images=image.convert("RGB"), return_tensors="pt").to(self.device, dtype)
        with torch.inference_mode():
            ids = self.model.generate(**inputs, max_new_tokens=32, num_beams=3, do_sample=False)
        text = self.processor.batch_decode(ids, skip_special_tokens=False)[0]
        return short_caption(self.processor.post_process_generation(text, task="<CAPTION>", image_size=image.size)["<CAPTION>"])


def short_caption(text: str, max_len: int = 60) -> str:
    """Florence's caption as a frame name: 'A group of houses on a hill.' -> 'group of houses on a hill'."""
    t = " ".join(str(text).replace("<pad>", "").split()).strip().rstrip(".")
    for art in ("A ", "An ", "The "):
        if t.startswith(art):
            t = t[len(art):]
            break
    if t.lower().startswith("in this image we can see "):
        t = t[len("in this image we can see "):]
    if len(t) > max_len:
        t = t[:max_len].rsplit(" ", 1)[0]
    return t[:1].lower() + t[1:] if t[:2] != t[:2].upper() else t


def load_florence(device: str) -> Florence:
    import torch
    from transformers import AutoProcessor, Florence2ForConditionalGeneration

    dtype = torch.float16 if device == "cuda" else torch.float32
    model = Florence2ForConditionalGeneration.from_pretrained(FLORENCE_ID, dtype=dtype).to(device).eval()
    return Florence(model, AutoProcessor.from_pretrained(FLORENCE_ID), device)


# --- CLIP + aesthetics ----------------------------------------------------------------
@dataclass
class ClipScorer:
    model: object
    preprocess: object
    text_pos: object  # (P, D) normalized
    text_neg: object
    aesthetic: object | None  # nn.Linear(512, 1) or None
    device: str

    def embed(self, images: list[Image.Image], batch: int = 32) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(N, 512) unit-norm embeddings, (N,) interest, (N,) aesthetic."""
        import torch

        embs, ints, aess = [], [], []
        for i in range(0, len(images), batch):
            x = torch.stack([self.preprocess(c.convert("RGB")) for c in images[i:i + batch]]).to(self.device)
            with torch.inference_mode():
                with torch.autocast(self.device, enabled=self.device == "cuda"):
                    emb = self.model.encode_image(x).float()
                emb = emb / emb.norm(dim=-1, keepdim=True)
                interest = (emb @ self.text_pos.T).topk(2, dim=-1).values.mean(-1) - (emb @ self.text_neg.T).max(-1).values
                aes = self.aesthetic(emb).squeeze(-1) if self.aesthetic is not None else torch.zeros(len(emb))
            embs.append(emb.cpu().numpy())
            ints.append(interest.float().cpu().numpy() * 100)
            aess.append(aes.float().cpu().numpy())
        if not embs:
            return np.zeros((0, 512), np.float32), np.zeros(0), np.zeros(0)
        return np.concatenate(embs).astype(np.float32), np.concatenate(ints), np.concatenate(aess)

    def score(self, crops: list[Image.Image], batch: int = 32) -> list[dict[str, float]]:
        out: list[dict[str, float]] = []
        _, interest, aes = self.embed(crops, batch)
        for k in range(len(interest)):
            out.append({"interest": round(float(interest[k]), 3), "aesthetic": round(float(aes[k]), 3)})
        return out


def _aesthetic_head(cache_dir: Path, device: str):
    import torch

    path = cache_dir / "models" / "laion_aesthetic_vit_b_32_linear.pth"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with urllib.request.urlopen(AESTHETIC_URL, timeout=60) as r:  # noqa: S310 - fixed public URL
                path.write_bytes(r.read())
        except OSError as e:
            log.warning("aesthetic head download failed (%s); aesthetic scores will be 0", e)
            return None
    head = torch.nn.Linear(512, 1)
    head.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    return head.to(device).eval()


def load_clip(device: str, cache_dir: Path) -> ClipScorer:
    import open_clip
    import torch

    model, _, preprocess = open_clip.create_model_and_transforms(CLIP_ARCH, pretrained=CLIP_WEIGHTS, device=device)
    model.eval()
    tok = open_clip.get_tokenizer(CLIP_ARCH)
    with torch.inference_mode():
        def enc(texts: list[str]):
            t = model.encode_text(tok(texts).to(device)).float()
            return t / t.norm(dim=-1, keepdim=True)

        pos, neg = enc(POSITIVE), enc(NEGATIVE)
    return ClipScorer(model, preprocess, pos, neg, _aesthetic_head(cache_dir, device), device)


def as_numpy(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("RGB"))
