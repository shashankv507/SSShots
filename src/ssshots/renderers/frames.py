"""Photo frame renderer (plan 3.9 / 3.10): sub-pixel camera moves over a still image.

Each output frame is an axis-aligned scale + translate of the render master. To avoid aliasing
when zoomed out and popping when zoom crosses a power of two, frames are rendered trilinearly:
from the two image-pyramid levels that bracket the needed scale, blended by the fractional level
(the same idea as GPU mipmapping). Interpolation is bicubic at float precision, so slow moves do
not stair-step the way FFmpeg's integer `zoompan` does.

`blurfill` mode composites the photo over a blurred, darkened copy of itself wherever the view
extends past the photo's edges (e.g. revealing a landscape photo in a 9:16 frame).
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from ..core.ffmpeg import FrameWriter


@dataclass
class RenderStats:
    frames: int = 0
    min_ratio: float = math.inf  # min master px per output px over all frames (< 1 means upscaling)
    max_ratio: float = 0.0
    seconds: float = 0.0
    notes: list[str] = field(default_factory=list)


class PhotoFrameRenderer:
    def __init__(self, master: Path, src_w: int, src_h: int, out_w: int, out_h: int, mode: str = "fill",
                 fill_colour: str | None = None):
        img = cv2.imread(str(master), cv2.IMREAD_COLOR)
        if img is None:
            raise FileNotFoundError(master)
        self.out_w, self.out_h, self.mode = out_w, out_h, mode
        self.m_per_src = img.shape[1] / src_w
        self.levels = [img]
        # halve until a level is narrower than the output, so the zoomed-out view always has a level pair
        while self.levels[-1].shape[1] > out_w // 2 and len(self.levels) < 10:
            prev = self.levels[-1]
            self.levels.append(cv2.resize(prev, (max(1, prev.shape[1] // 2), max(1, prev.shape[0] // 2)),
                                          interpolation=cv2.INTER_AREA))
        self.bg = (np.full((out_h, out_w, 3), hex_bgr(fill_colour), np.uint8) if fill_colour else self._background(img)) \
            if mode == "blurfill" else None

    def _background(self, img: np.ndarray) -> np.ndarray:
        h, w = img.shape[:2]
        s = max(self.out_w / w, self.out_h / h)
        small = cv2.resize(img, (max(1, int(w * s / 8)), max(1, int(h * s / 8))), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (0, 0), 6)
        big = cv2.resize(small, (int(w * s) + 2, int(h * s) + 2), interpolation=cv2.INTER_CUBIC)
        y0, x0 = (big.shape[0] - self.out_h) // 2, (big.shape[1] - self.out_w) // 2
        return (big[y0:y0 + self.out_h, x0:x0 + self.out_w].astype(np.float32) * 0.55).astype(np.uint8)

    def ratio(self, w_src: float) -> float:
        """Master pixels per output pixel for a view of width w_src (source px)."""
        return w_src * self.m_per_src / self.out_w

    def _warp(self, level: int, cx_m: float, cy_m: float, r: float) -> np.ndarray:
        img = self.levels[level]
        ls = img.shape[1] / self.levels[0].shape[1]  # level px per master px
        s = 1.0 / (r * ls)  # output px per level px
        cxl, cyl = cx_m * ls, cy_m * ls
        # continuous coords: u + 0.5 = (x + 0.5 - cxl) * s + W/2
        tx = 0.5 * s - cxl * s + self.out_w / 2 - 0.5
        ty = 0.5 * s - cyl * s + self.out_h / 2 - 0.5
        mat = np.array([[s, 0.0, tx], [0.0, s, ty]], dtype=np.float64)
        # blurfill crops the warped photo to its exact rectangle anyway; REPLICATE (not black CONSTANT) keeps the
        # bicubic kernel from pulling dark pixels into the outermost photo pixels (a faint dark fringe)
        border = cv2.BORDER_REFLECT101 if self.mode == "fill" else cv2.BORDER_REPLICATE
        return cv2.warpAffine(img, mat, (self.out_w, self.out_h), flags=cv2.INTER_CUBIC, borderMode=border)

    def render(self, cx: float, cy: float, w: float) -> np.ndarray:
        r = self.ratio(w)
        cx_m, cy_m = cx * self.m_per_src, cy * self.m_per_src
        lv = math.log2(r) if r > 1 else 0.0
        lo = min(int(lv), len(self.levels) - 1)
        frac = lv - lo if lo + 1 < len(self.levels) else 0.0
        frame = self._warp(lo, cx_m, cy_m, r)
        if frac > 0.01:
            frame = cv2.addWeighted(frame, 1 - frac, self._warp(lo + 1, cx_m, cy_m, r), frac, 0)
        if self.bg is not None:
            frame = self._composite(frame, cx_m, cy_m, r)
        return frame

    def _composite(self, frame: np.ndarray, cx_m: float, cy_m: float, r: float) -> np.ndarray:
        mh, mw = self.levels[0].shape[:2]
        s = 1.0 / r
        x0 = int(math.ceil(self.out_w / 2 - cx_m * s))
        x1 = int(math.floor(self.out_w / 2 + (mw - cx_m) * s))
        y0 = int(math.ceil(self.out_h / 2 - cy_m * s))
        y1 = int(math.floor(self.out_h / 2 + (mh - cy_m) * s))
        if x0 <= 0 and y0 <= 0 and x1 >= self.out_w and y1 >= self.out_h:
            return frame
        out = self.bg.copy()
        xa, xb, ya, yb = max(0, x0), min(self.out_w, x1), max(0, y0), min(self.out_h, y1)
        out[ya:yb, xa:xb] = frame[ya:yb, xa:xb]
        return out


def hex_bgr(colour: str | None) -> tuple[int, int, int]:
    c = (colour or "#000000").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    return b, g, r


def matte_frame(frame: np.ndarray, rect: tuple[float, float, float, float], alpha: float, style: str,
                colour: str = "#000000") -> np.ndarray:
    """Cover everything outside `rect` (output px) with a blur of the frame itself, or a solid colour."""
    if alpha <= 0.001:
        return frame
    h, w = frame.shape[:2]
    x0, y0 = max(0, int(round(rect[0]))), max(0, int(round(rect[1])))
    x1, y1 = min(w, int(round(rect[2]))), min(h, int(round(rect[3])))
    if style == "colour":
        fill = np.empty_like(frame)
        fill[:] = hex_bgr(colour)
    else:
        small = cv2.resize(frame, (max(1, w // 10), max(1, h // 10)), interpolation=cv2.INTER_AREA)
        fill = (cv2.resize(cv2.GaussianBlur(small, (0, 0), 3), (w, h), interpolation=cv2.INTER_LINEAR) * 0.55).astype(np.uint8)
    mask = np.ones((h, w), np.float32)
    if x1 > x0 and y1 > y0:
        mask[y0:y1, x0:x1] = 0.0
    a = (mask * alpha)[:, :, None]
    return (frame * (1 - a) + fill * a).astype(np.uint8)


def matte_at(i: int, view: tuple[float, float, float], mattes: list, out_w: int, out_h: int):
    """(rect in output px, alpha, style, colour) of the matte active at item frame i, or None."""
    for m in mattes:
        if m.f0 <= i <= m.f1:
            alpha = min(1.0, (i - m.f0) / m.fade_f, (m.f1 - i) / m.fade_f)
            cx, cy, w = view
            s = out_w / w
            x0, y0, x1, y1 = m.box
            rect = ((x0 - cx) * s + out_w / 2, (y0 - cy) * s + out_h / 2, (x1 - cx) * s + out_w / 2, (y1 - cy) * s + out_h / 2)
            return rect, max(0.0, alpha), m.style, m.colour
    return None


def render_photo_item(renderer: PhotoFrameRenderer, cam: np.ndarray, writer: FrameWriter, *, threads: int = 6,
                      chunk: int = 24, mattes: list | None = None, dissolves: list | None = None) -> RenderStats:
    """Render the camera path frame by frame (threads: OpenCV releases the GIL) into the writer, in order."""
    import time

    stats = RenderStats()
    t0 = time.perf_counter()
    ratios = [renderer.ratio(w) for w in cam[:, 2]]
    stats.min_ratio, stats.max_ratio = min(ratios), max(ratios)
    cv2.setNumThreads(1)
    try:
        with ThreadPoolExecutor(max_workers=threads) as pool:
            for i in range(0, len(cam), chunk):
                def view(j: int) -> np.ndarray:
                    frame = renderer.render(*cam[j])
                    m = matte_at(j, cam[j], mattes, renderer.out_w, renderer.out_h) if mattes else None
                    return matte_frame(frame, *m) if m else frame

                def one(j: int) -> np.ndarray:
                    frame = view(j)
                    for x in dissolves or []:
                        if x.f <= j < x.f + x.fade_f:  # blend out of the last frame before the jump
                            k = (j - x.f + 1) / (x.fade_f + 1)
                            frame = cv2.addWeighted(frame, k, view(x.f - 1), 1 - k, 0)
                    return frame

                for frame in pool.map(one, range(i, min(i + chunk, len(cam)))):
                    writer.write(frame)
                    stats.frames += 1
    finally:
        cv2.setNumThreads(-1)
    stats.seconds = time.perf_counter() - t0
    return stats
