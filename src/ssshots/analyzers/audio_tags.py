"""Non-speech sound tags (plan 5.3): PANNs CNN14 (AudioSet, 527 classes) on the 16 kHz audio proxy.

Per second of audio: the top tags and an `interest` score = strongest "featured ambience" class
(waves, bells, birds, sizzling food, laughter, ...) minus strongest "nuisance" class (wind noise,
rustle, hum). Clip windows rank higher when their sound is interesting; the mixer lets that sound
through (music ducks) and turns dull sound down. Optional: if the model can't load, interest is 0.

The model (~330 MB) downloads on first use to ~/panns_data (Zenodo, public, CC BY 4.0).
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from ..core.cache import AnalyzerCache
from ..core.models import gpu_model
from ..core.schema import Asset
from ..ingest import proxies
from .audio_basic import read_wav

log = logging.getLogger(__name__)

ANALYZER = "audio_tags"
VERSION = 1
SR_IN, SR_MODEL = 16000, 32000
WIN_S = 2.0  # analysis window (CNN14 needs some context), centred every second

FEATURED = ["Ocean", "Waves, surf", "Stream", "Waterfall", "Rain", "Thunder", "Bird", "Bird vocalization, bird call, song",
            "Chirp, tweet", "Bell", "Church bell", "Chime", "Wind chime", "Laughter", "Giggle", "Applause", "Cheering",
            "Crowd", "Children playing", "Frying (food)", "Sizzle", "Boiling", "Train", "Boat, Water vehicle",
            "Music", "Singing", "Drum", "Animal", "Dog", "Rooster", "Cattle, bovinae", "Insect", "Cricket", "Footsteps",
            "Fireworks", "Splash, splatter"]
NUISANCE = ["Wind noise (microphone)", "Wind", "Rustle", "Hum", "Static", "White noise", "Pink noise", "Mechanical fan",
            "Air conditioning", "Sine wave"]


PANNS_DIR = Path.home() / "panns_data"
PANNS_FILES = {  # public: AudioSet ontology (CC BY 4.0) and the PANNs CNN14 checkpoint (Zenodo record 3987831)
    "class_labels_indices.csv":
        "http://storage.googleapis.com/us_audioset/youtube_corpus/v1/csv/class_labels_indices.csv",
    "Cnn14_mAP=0.431.pth": "https://zenodo.org/record/3987831/files/Cnn14_mAP%3D0.431.pth?download=1",
}


def _ensure_panns_files() -> Path:
    """panns_inference downloads with `wget` via os.system, which does not exist on Windows."""
    import urllib.request

    PANNS_DIR.mkdir(parents=True, exist_ok=True)
    for name, url in PANNS_FILES.items():
        target = PANNS_DIR / name
        if target.exists() and target.stat().st_size > 0:
            continue
        tmp = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(url, timeout=300) as r, open(tmp, "wb") as f:  # noqa: S310 - fixed public URLs
            while chunk := r.read(1 << 20):
                f.write(chunk)
        tmp.replace(target)
    return PANNS_DIR / "Cnn14_mAP=0.431.pth"


def _load(device: str):
    checkpoint = _ensure_panns_files()  # must precede the import: panns_inference reads the labels at import
    from panns_inference import AudioTagging

    return AudioTagging(checkpoint_path=str(checkpoint), device=device)


def _tags(model, audio16: np.ndarray, origin_s: float) -> dict:
    import librosa
    from panns_inference import labels

    audio = librosa.resample(audio16, orig_sr=SR_IN, target_sr=SR_MODEL)
    win, n = int(WIN_S * SR_MODEL), max(1, int(len(audio) / SR_MODEL))
    chunks = []
    for k in range(n):
        c = int((k + 0.5) * SR_MODEL)
        seg = audio[max(0, c - win // 2): c + win // 2]
        chunks.append(np.pad(seg, (0, win - len(seg))))
    clipwise, _ = model.inference(np.stack(chunks).astype(np.float32))
    idx = {lbl: i for i, lbl in enumerate(labels)}
    fi = [idx[c] for c in FEATURED if c in idx]
    ni = [idx[c] for c in NUISANCE if c in idx]
    per_s = []
    for k, p in enumerate(clipwise):
        top = np.argsort(-p)[:3]
        per_s.append({"t": round(origin_s + k + 0.5, 2),
                      "interest": round(float(p[fi].max() - p[ni].max()), 4),
                      "top": [[labels[i], round(float(p[i]), 3)] for i in top]})
    return {"per_second": per_s}


def ensure_tags(assets: list[Asset], cache: AnalyzerCache, origins: dict[str, float],
                progress=lambda m: None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    todo = []
    for a in assets:
        hit = cache.get(a.id, ANALYZER, VERSION)
        if hit is not None:
            out[a.id] = hit
        elif proxies.audio_proxy_path(cache, a.id).exists():
            todo.append(a)
    if not todo:
        return out
    progress(f"audio tags: {len(todo)} clip(s)")
    try:
        with gpu_model("panns-cnn14", _load) as (model, _):
            for a in todo:
                res = _tags(model, read_wav(proxies.audio_proxy_path(cache, a.id)), origins.get(a.id, 0.0))
                cache.put(a.id, ANALYZER, VERSION, None, res)
                out[a.id] = res
    except Exception as e:  # noqa: BLE001 - tags refine ranking and mixing; never block a montage
        log.warning("audio tagging unavailable (%s); ambient interest treated as neutral", e)
    return out


def window_interest(tags: dict | None, t0: float, t1: float) -> float:
    if not tags:
        return 0.0
    vals = [s["interest"] for s in tags["per_second"] if t0 <= s["t"] <= t1]
    return float(np.mean(vals)) if vals else 0.0


def top_tags(tags: dict | None, t0: float, t1: float, k: int = 2) -> list[str]:
    if not tags:
        return []
    score: dict[str, float] = {}
    for s in tags["per_second"]:
        if t0 <= s["t"] <= t1:
            for name, p in s["top"]:
                score[name] = max(score.get(name, 0.0), p)
    return [n for n, _ in sorted(score.items(), key=lambda kv: -kv[1])[:k]]


__all__ = ["ensure_tags", "window_interest", "top_tags", "Path"]
