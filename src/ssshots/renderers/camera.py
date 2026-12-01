"""Virtual camera maths for photo tours (pure functions, no I/O).

Camera state is (cx, cy, w): view centre and view width in *source display pixels*; the view
height is w / aspect. Zoom is perceived logarithmically, so non-path moves interpolate log(w).

Long moves use the van Wijk & Nuij (2003) optimal pan-zoom path: the camera zooms out while
travelling and back in on arrival, so the screen never races across a magnified image. Its path
length S is in "screen units", which also makes it a good distance for ordering details.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from ..core.schema import CameraKey

RHO = 1.42  # van Wijk-Nuij trade-off between zooming and panning (their recommended value)


# --- easing ------------------------------------------------------------------
def smootherstep(t: float) -> float:
    return t * t * t * (t * (6 * t - 15) + 10)


EASES: dict[str, Callable[[float], float]] = {
    "linear": lambda t: t,
    "smootherstep": smootherstep,
    "ease_out_expo": lambda t: 1.0 if t >= 1 else (1 - 2 ** (-10 * t)) / (1 - 2 ** -10),
    "hold": lambda t: 1.0 if t >= 1 else 0.0,
    "vwn": smootherstep,  # timing along the van Wijk-Nuij path
}


# --- van Wijk-Nuij -------------------------------------------------------------
@dataclass(frozen=True)
class VWNPath:
    c0: tuple[float, float]
    w0: float
    c1: tuple[float, float]
    w1: float
    rho: float = RHO

    def __post_init__(self) -> None:
        d = math.dist(self.c0, self.c1)
        object.__setattr__(self, "_d", d)
        rho, w0, w1 = self.rho, self.w0, self.w1
        if d < 1e-9 * max(w0, w1):  # pure zoom
            object.__setattr__(self, "_S", abs(math.log(w1 / w0)) / rho)
            return
        b0 = (w1 * w1 - w0 * w0 + rho**4 * d * d) / (2 * w0 * rho * rho * d)
        b1 = (w1 * w1 - w0 * w0 - rho**4 * d * d) / (2 * w1 * rho * rho * d)
        r0 = math.log(-b0 + math.sqrt(b0 * b0 + 1))
        r1 = math.log(-b1 + math.sqrt(b1 * b1 + 1))
        object.__setattr__(self, "_r0", r0)
        object.__setattr__(self, "_S", (r1 - r0) / rho)

    @property
    def length(self) -> float:
        return self._S  # type: ignore[attr-defined]

    def at(self, frac: float) -> tuple[float, float, float]:
        """Camera at fraction `frac` in [0, 1] of the path length."""
        s = self._S * frac  # type: ignore[attr-defined]
        rho, w0, d = self.rho, self.w0, self._d  # type: ignore[attr-defined]
        if d < 1e-9 * max(self.w0, self.w1):
            k = 1.0 if self.w1 >= w0 else -1.0
            return self.c0[0], self.c0[1], w0 * math.exp(k * rho * s)
        r0 = self._r0  # type: ignore[attr-defined]
        u = w0 / (rho * rho) * (math.cosh(r0) * math.tanh(rho * s + r0) - math.sinh(r0))
        w = w0 * math.cosh(r0) / math.cosh(rho * s + r0)
        ux, uy = (self.c1[0] - self.c0[0]) / d, (self.c1[1] - self.c0[1]) / d
        return self.c0[0] + ux * u, self.c0[1] + uy * u, w


def vwn_length(a: Sequence[float], b: Sequence[float], rho: float = RHO) -> float:
    return VWNPath((a[0], a[1]), a[2], (b[0], b[1]), b[2], rho).length


# --- sampling keys into per-frame camera states ------------------------------------
def interpolate(a: CameraKey, b: CameraKey, t: float, rho: float = RHO) -> tuple[float, float, float]:
    e = EASES[b.ease](min(1.0, max(0.0, t)))
    if b.ease == "vwn":
        return VWNPath((a.cx, a.cy), a.w, (b.cx, b.cy), b.w, rho).at(e)
    lw = math.log(a.w) + (math.log(b.w) - math.log(a.w)) * e
    return a.cx + (b.cx - a.cx) * e, a.cy + (b.cy - a.cy) * e, math.exp(lw)


def sample(keys: Sequence[CameraKey], n_frames: int, rho: float = RHO) -> np.ndarray:
    """(n_frames, 3) array of (cx, cy, w); holds the first/last key outside the key range."""
    if not keys:
        raise ValueError("camera needs at least one key")
    out = np.empty((n_frames, 3), dtype=np.float64)
    j = 0
    for f in range(n_frames):
        while j + 1 < len(keys) and keys[j + 1].f <= f:
            j += 1
        a = keys[j]
        if j + 1 >= len(keys) or f < keys[0].f:
            out[f] = (a.cx, a.cy, a.w)
            continue
        b = keys[j + 1]
        out[f] = interpolate(a, b, (f - a.f) / max(1, b.f - a.f), rho)
    return out


# --- constraints -----------------------------------------------------------------
def clamp_view(cam: np.ndarray, img_w: float, img_h: float, aspect: float, mode: str) -> np.ndarray:
    """Keep views inside the image ('fill'), or allow letterboxed full views ('blurfill')."""
    cam = cam.copy()
    fit_w = min(img_w, img_h * aspect)  # largest view fully inside the image
    max_w = fit_w if mode == "fill" else max(img_w, img_h * aspect)  # whole image visible
    cam[:, 2] = np.minimum(cam[:, 2], max_w)
    w, h = cam[:, 2], cam[:, 2] / aspect
    for axis, size, half in ((0, img_w, w / 2), (1, img_h, h / 2)):
        inside = half * 2 <= size + 1e-6
        lo, hi = half, size - half
        cam[:, axis] = np.where(inside, np.clip(cam[:, axis], lo, np.maximum(lo, hi)), size / 2)
    return cam


def motion_stats(cam: np.ndarray, fps: float) -> dict[str, float]:
    """Peak on-screen pan speed (view widths/s) and zoom rate (|d ln w| per s)."""
    if len(cam) < 2:
        return {"pan": 0.0, "zoom": 0.0}
    d = np.diff(cam, axis=0)
    wmid = (cam[1:, 2] + cam[:-1, 2]) / 2
    pan = np.hypot(d[:, 0], d[:, 1]) / wmid * fps
    zoom = np.abs(np.diff(np.log(cam[:, 2]))) * fps
    return {"pan": float(pan.max()), "zoom": float(zoom.max())}


def camera_frames(keys: Sequence[CameraKey], n_frames: int, img_w: float, img_h: float, aspect: float,
                  mode: str, rho: float = RHO) -> np.ndarray:
    """The exact per-frame camera the renderer uses: sampled keys, then clamped to the image."""
    cam = sample(keys, n_frames, rho)
    if mode == "blurfill":  # padding only where a frame or the reveal asks for it, never halfway through a move
        fit_w = min(img_w, img_h * aspect)
        for a, b in zip(keys, keys[1:]):
            part = cam[a.f:b.f + 1, 2]
            np.minimum(part, max(fit_w, a.w, b.w), out=part)
    return clamp_view(cam, img_w, img_h, aspect, mode)
