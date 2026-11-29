"""GPU model manager: exactly one model resident at a time, with VRAM accounting.

    with gpu_model("clip-vit-b16", load_clip) as (model, device):
        ...

`loader(device)` builds the model on `device` ("cuda" or "cpu"). On exit the model is dropped and
the CUDA cache emptied before the next pass loads, which keeps the 4 GB card from fragmenting.
"""

from __future__ import annotations

import gc
import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

VRAM_WARN_BYTES = int(3.0 * 1024**3)
VRAM_LIMIT_BYTES = int(3.5 * 1024**3)


class ModelAlreadyLoaded(RuntimeError):
    pass


class VRAMBudgetExceeded(RuntimeError):
    pass


@dataclass
class ModelRun:
    name: str
    device: str
    peak_bytes: int
    seconds: float


RUNS: list[ModelRun] = []
_active: str | None = None


def _torch():
    try:
        import torch

        return torch
    except ImportError:
        return None


def pick_device(prefer_gpu: bool = True) -> str:
    torch = _torch()
    return "cuda" if prefer_gpu and torch is not None and torch.cuda.is_available() else "cpu"


@contextmanager
def gpu_model(name: str, loader: Callable[[str], Any], *, prefer_gpu: bool = True,
              limit_bytes: int = VRAM_LIMIT_BYTES) -> Iterator[tuple[Any, str]]:
    global _active
    if _active is not None:
        raise ModelAlreadyLoaded(f"cannot load '{name}' while '{_active}' is resident; finish that pass first")
    torch = _torch()
    device = pick_device(prefer_gpu)
    if device == "cuda":
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
    _active = name
    model = None
    start = time.perf_counter()
    try:
        model = loader(device)
        yield model, device
    finally:
        peak = torch.cuda.max_memory_allocated() if device == "cuda" else 0
        del model
        gc.collect()
        if device == "cuda":
            torch.cuda.empty_cache()
        _active = None
        run = ModelRun(name, device, peak, time.perf_counter() - start)
        RUNS.append(run)
        log.info("model %s on %s: peak %.2f GB, %.1fs", name, device, peak / 1024**3, run.seconds)
        if peak > VRAM_WARN_BYTES:
            log.warning("model %s peaked at %.2f GB VRAM (budget 3.0 GB)", name, peak / 1024**3)
    if peak > limit_bytes:
        raise VRAMBudgetExceeded(f"model {name} peaked at {peak / 1024**3:.2f} GB, over the "
                                 f"{limit_bytes / 1024**3:.1f} GB limit; use a smaller/quantized model")


def active_model() -> str | None:
    return _active
