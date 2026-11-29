"""CLIP embeddings + aesthetic/interest scores for montage selection (plan 4.1). Cached per asset.

Photos: one embedding of the 1024 px proxy. Videos: one embedding per second of the analysis proxy
(frames at 0.5 s, 1.5 s, ...). A window's embedding is the mean of the samples inside it, so the
cache stays valid when quality thresholds change which windows exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from ..core.cache import AnalyzerCache
from ..core.models import gpu_model
from ..core.schema import Asset, MediaKind
from ..ingest import proxies
from . import vision_models as vm

ANALYZER = "clip_embed"
VERSION = 1
SAMPLE_EVERY_S = 1.0


@dataclass
class Embedding:
    emb: np.ndarray  # (n, 512) unit vectors; n = 1 for photos
    times: list[float]  # source seconds of each sample (videos); [] for photos
    aesthetic: np.ndarray  # (n,)
    interest: np.ndarray  # (n,)

    def window(self, t0: float, t1: float) -> tuple[np.ndarray, float, float]:
        """Mean unit embedding, aesthetic and interest over samples in [t0, t1] (nearest if none)."""
        if not self.times:
            return self.emb[0], float(self.aesthetic[0]), float(self.interest[0])
        t = np.asarray(self.times)
        idx = np.flatnonzero((t >= t0) & (t <= t1))
        if len(idx) == 0:
            idx = np.array([int(np.argmin(np.abs(t - (t0 + t1) / 2)))])
        e = self.emb[idx].mean(0)
        return e / (np.linalg.norm(e) + 1e-9), float(self.aesthetic[idx].mean()), float(self.interest[idx].mean())


def _video_frames(asset: Asset, proxy: Path) -> tuple[list[Image.Image], list[float]]:
    cap = cv2.VideoCapture(str(proxy))
    fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    frames, times = [], []
    k = 0
    while True:
        t_proxy = (k + 0.5) * SAMPLE_EVERY_S
        f = int(t_proxy * fps)
        if f >= n:
            break
        cap.set(cv2.CAP_PROP_POS_FRAMES, f)
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
        times.append(asset.proxy_map.proxy_to_source(f / fps) if asset.proxy_map else f / fps)
        k += 1
    cap.release()
    if not frames and n > 0:  # clip shorter than one sample interval
        cap = cv2.VideoCapture(str(proxy))
        ok, frame = cap.read()
        cap.release()
        if ok:
            frames, times = [Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))], [0.0]
    return frames, times


def ensure_embeddings(assets: list[Asset], cache: AnalyzerCache, progress=lambda m: None) -> dict[str, Embedding]:
    out: dict[str, Embedding] = {}
    todo: list[Asset] = []
    for a in assets:
        arr = cache.get_array(a.id, ANALYZER, VERSION)
        meta = cache.get(a.id, ANALYZER, VERSION)
        if arr is None or meta is None:
            todo.append(a)
        else:
            out[a.id] = Embedding(arr, meta["times"], np.asarray(meta["aesthetic"]), np.asarray(meta["interest"]))
    if not todo:
        return out
    progress(f"embeddings: {len(todo)} file(s)")
    with gpu_model("clip-vit-b32", lambda d: vm.load_clip(d, cache.root)) as (clip, _):
        for a in todo:
            if a.kind is MediaKind.image:
                with Image.open(proxies.photo_proxy_path(cache, a.id)) as im:
                    images, times = [im.convert("RGB")], []
            else:
                images, times = _video_frames(a, proxies.video_proxy_path(cache, a.id))
            if not images:
                continue
            emb, interest, aes = clip.embed(images)
            cache.put_array(a.id, ANALYZER, VERSION, None, emb)
            cache.put(a.id, ANALYZER, VERSION, None, {"times": times, "aesthetic": aes.round(4).tolist(),
                                                      "interest": interest.round(4).tolist()})
            out[a.id] = Embedding(emb, times, aes, interest)
    return out
