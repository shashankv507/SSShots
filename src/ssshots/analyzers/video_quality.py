"""Video quality (plan 2.6 - 2.10).

`video_metrics` (cached, threshold-independent) decodes the 15 fps analysis proxy once and
returns a per-frame matrix (columns in `COLS`):
  luma, luma_std, edges       brightness, contrast and Canny edge density (480 px)
  sharp                       Laplacian variance (960 px)
  dx, dy                      global camera translation of the frame centre between frames,
                              as a fraction of the frame diagonal (LK flow + partial affine)
  da, ds                      rotation (rad) and log-scale change
  motion_ok                   1 if the camera-motion estimate is trustworthy for that frame
  subject                     median residual flow after removing camera motion (subject motion)
  scene                       HSV histogram Bhattacharyya distance to the previous frame (0..1)

`evaluate_video` (cheap) turns that into shots, start/stop trims, dark/pocket runs, scored
candidate windows and verdicts. Clips are judged as they will look in the video: each shot is first stabilised
(`stabilize.plan`, the same L1 camera path the renderer applies), then its camera motion is split into the
*intended* path (Gaussian-smoothed trajectory) and the residual. The residual over a short scale (`jitter_sigma_s`)
is *shake*, which makes a clip `too_shaky`; over a longer scale (`sway_sigma_s`) it is *sway*, the hand following
people or wandering, which only lowers a window's steadiness score.
"""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d

from ..core.config import QualityParams
from . import stabilize
from ..core.schema import Window
from ..core.timebase import ProxyMap

ANALYZER = "video_metrics"
VERSION = 2  # 2: histogram-based scene signal
COLS = ["luma", "luma_std", "edges", "sharp", "dx", "dy", "da", "ds", "motion_ok", "subject", "scene"]
C = {name: i for i, name in enumerate(COLS)}
MOTION_LONG = 480
SCENE_LONG = 160


def _resize_long(img: np.ndarray, long_side: int) -> np.ndarray:
    h, w = img.shape[:2]
    s = long_side / max(h, w)
    return cv2.resize(img, (max(2, round(w * s)), max(2, round(h * s))), interpolation=cv2.INTER_AREA)


def video_metrics(proxy: Path) -> np.ndarray:
    cv2.setNumThreads(1)  # parallelism is across clips
    cap = cv2.VideoCapture(str(proxy))
    rows: list[list[float]] = []
    prev_small = prev_hsv = None
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            sharp = float(cv2.Laplacian(gray, cv2.CV_32F).var())
            small = _resize_long(gray, MOTION_LONG)
            sh, sw = small.shape
            diag = math.hypot(sw, sh)
            edges = float((cv2.Canny(small, 60, 150) > 0).mean())
            # Shot-cut signal: HSV histogram distance. Unlike a per-pixel difference it does not
            # react to camera shake or pans, only to a change of scene content.
            hsv = cv2.cvtColor(_resize_long(frame, SCENE_LONG), cv2.COLOR_BGR2HSV)
            hsv = cv2.calcHist([hsv], [0, 1, 2], None, [16, 8, 8], [0, 180, 0, 256, 0, 256])
            cv2.normalize(hsv, hsv)
            scene = float(cv2.compareHist(prev_hsv, hsv, cv2.HISTCMP_BHATTACHARYYA)) if prev_hsv is not None else 0.0

            dx = dy = da = ds = subject = 0.0
            motion_ok = 0.0
            if prev_small is not None:
                p0 = cv2.goodFeaturesToTrack(prev_small, maxCorners=300, qualityLevel=0.01, minDistance=8)
                if p0 is not None and len(p0) >= 15:
                    p1, st, _ = cv2.calcOpticalFlowPyrLK(prev_small, small, p0, None, winSize=(21, 21), maxLevel=3)
                    good = st.reshape(-1) == 1
                    if good.sum() >= 10:
                        a, b = p0[good].reshape(-1, 2), p1[good].reshape(-1, 2)
                        m, _inl = cv2.estimateAffinePartial2D(a, b, method=cv2.RANSAC, ransacReprojThreshold=2.0)
                        if m is not None:
                            centre = np.array([sw / 2, sh / 2, 1.0])
                            moved = m @ centre
                            dx, dy = (moved[0] - centre[0]) / diag, (moved[1] - centre[1]) / diag
                            da = math.atan2(m[1, 0], m[0, 0])
                            ds = math.log(max(1e-6, math.hypot(m[0, 0], m[1, 0])))
                            pred = a @ m[:, :2].T + m[:, 2]
                            subject = float(np.median(np.linalg.norm(b - pred, axis=1)) / diag)
                            motion_ok = 1.0
            rows.append([float(small.mean()), float(small.std()), edges, sharp, dx, dy, da, ds, motion_ok,
                         subject, scene])
            prev_small, prev_hsv = small, hsv
    finally:
        cap.release()
    return np.asarray(rows, dtype=np.float32).reshape(-1, len(COLS))


# ---------------------------------------------------------------------------
# Evaluation (pure, fast)
# ---------------------------------------------------------------------------

def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """[start, end) index runs where mask is True."""
    runs, start = [], None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        elif not v and start is not None:
            runs.append((start, i))
            start = None
    if start is not None:
        runs.append((start, len(mask)))
    return runs


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x)))) if len(x) else 0.0


def motion_tracks(m: np.ndarray, fps: float, sigma_s: float) -> dict[str, np.ndarray]:
    """Split camera motion into the intended path and jitter (the residual).

    The intended path is the integral of the *smoothed velocity*. Smoothing the position instead
    (with edge padding) assumes the camera stops beyond the shot's ends, which bends a steady pan and
    made a perfectly smooth 0.1-0.2 diagonal/s pan read 2.5-5x over the shake limit in its first and
    last half second. Velocity padding assumes the motion continues, which is exact for a pan, while
    frame-to-frame shake is still removed by the same Gaussian."""
    dx, dy = m[:, C["dx"]].astype(np.float64), m[:, C["dy"]].astype(np.float64)
    x, y = np.cumsum(dx), np.cumsum(dy)
    sigma = max(1.0, sigma_s * fps)
    vx, vy = gaussian_filter1d(dx, sigma, mode="nearest"), gaussian_filter1d(dy, sigma, mode="nearest")
    xs, ys = np.cumsum(vx), np.cumsum(vy)
    # remove the constant offset between the two integrals (the raw first step vs its smoothed value)
    xs += np.mean(x - xs)
    ys += np.mean(y - ys)
    jitter = np.hypot(x - xs, y - ys)
    speed = np.hypot(vx, vy) * fps  # frame diagonals per second
    return {"jitter": jitter, "speed": speed}


def _window_stats(m: np.ndarray, tracks: dict[str, np.ndarray], dark: np.ndarray, a: int, b: int,
                  clip_sharp: float) -> dict[str, float]:
    sharp = float(np.median(m[a:b, C["sharp"]]))
    return {
        "sharp": round(sharp, 2),
        "sharp_rel": round(sharp / clip_sharp, 3) if clip_sharp > 0 else 0.0,
        "jitter": round(_rms(tracks["jitter"][a:b]), 5),  # shake left after stabilisation
        "jitter_raw": round(_rms(tracks["jitter_raw"][a:b]), 5),  # shake as filmed
        "sway": round(_rms(tracks["sway"][a:b]), 5),
        "stab_crop": round(float(tracks["crop"][a:b].max()) if b > a else 0.0, 3),
        "pan_speed": round(float(np.percentile(tracks["speed"][a:b], 90)), 4),
        "subject_motion": round(float(np.mean(m[a:b, C["subject"]])), 5),
        "dark_frac": round(float(dark[a:b].mean()), 3),
        "luma": round(float(np.mean(m[a:b, C["luma"]])), 1),
    }


def _reasons(s: dict[str, float], q: QualityParams) -> list[str]:
    r = []
    if s["dark_frac"] > 0.5:
        r.append("pocket")
    if s["sharp"] < q.video_sharpness_min or s["sharp_rel"] < q.sharpness_rel_min:
        r.append("blurry")
    if s["jitter"] > q.jitter_max:
        r.append("too_shaky")
    return r


def evaluate_video(asset_id: str, m: np.ndarray, proxy_map: ProxyMap, q: QualityParams, aspect: float = 16 / 9) -> dict:
    """`aspect`: display width / height of the clip (the stabiliser's crop depends on it)."""
    fps = float(proxy_map.fps)
    n = len(m)
    to_src = proxy_map.proxy_frame_to_source
    result: dict = {"asset_id": asset_id, "proxy_fps": proxy_map.proxy_fps, "frames": n,
                    "duration_s": round(n / fps, 3), "shots": [], "trim": [0.0, 0.0], "pocket": [],
                    "cells": [], "windows": [], "verdict": "reject", "reasons": []}
    min_frames = int(round((q.window_min_s + 2 * q.trim_min_s) * fps))
    if n < min_frames:
        result["reasons"] = ["too_short"]
        return result

    dark = (m[:, C["luma"]] < q.dark_luma_max) | (m[:, C["edges"]] < q.edge_density_min)

    # shots: a sharp colour change is a cut only if the camera was nearly still on both sides. A whip pan
    # onto different content (sky, ground) changes colour just as sharply, but the camera moves through it
    # (real phone clip: 0.75-0.96 diag/s around two false "cuts"; a real cut had 0.0 on both sides).
    cam_speed = np.hypot(m[:, C["dx"]], m[:, C["dy"]]) * fps
    half = max(2, int(round(0.5 * fps)))
    cuts = [0]
    min_shot = int(q.min_shot_s * fps)
    for i in np.flatnonzero(m[:, C["scene"]] > q.shot_cut_threshold):
        before = cam_speed[max(0, i - half):max(0, i - 1)]
        after = cam_speed[i + 2:i + 2 + half]
        moving = max(float(np.median(before)) if len(before) else 0.0,
                     float(np.median(after)) if len(after) else 0.0) > q.cut_max_camera_speed
        if not moving and i - cuts[-1] >= min_shot:
            cuts.append(int(i))
    shots = list(zip(cuts, cuts[1:] + [n]))

    # Camera motion is only meaningful within a shot: the "motion" measured across a cut is
    # spurious, and smoothing must not blend two shots. Build the tracks shot by shot.
    # Each shot is stabilised first, so it is judged as it will be rendered.
    tracks = {k: np.zeros(n) for k in ("jitter", "jitter_raw", "sway", "speed", "crop")}
    for sa, sb in shots:
        seg = m[sa:sb].copy()
        seg[0, [C["dx"], C["dy"], C["da"], C["ds"]]] = 0.0
        tracks["jitter_raw"][sa:sb] = motion_tracks(seg, fps, q.jitter_sigma_s)["jitter"]
        tracks["speed"][sa:sb] = motion_tracks(seg, fps, q.sway_sigma_s)["speed"]
        p = stabilize.plan(seg[:, C["dx"]], seg[:, C["dy"]], seg[:, C["da"]], seg[:, C["ds"]], fps, aspect,
                           max_crop=q.stabilize_max_crop, edge_s=q.trim_max_s)
        out = seg.copy()
        out[:, [C["dx"], C["dy"], C["da"], C["ds"]]] = p.motion
        tracks["jitter"][sa:sb] = motion_tracks(out, fps, q.jitter_sigma_s)["jitter"]
        tracks["sway"][sa:sb] = motion_tracks(out, fps, q.sway_sigma_s)["jitter"]
        tracks["crop"][sa:sb] = p.crop

    # record-start/stop trims: first/last stretch where short-term jitter settles
    look = max(2, int(q.trim_settle_s * fps))
    lo, hi = int(q.trim_min_s * fps), int(q.trim_max_s * fps)

    def settle(order: range) -> int:
        for k, i in enumerate(order):
            if k < lo:
                continue
            if k >= hi:
                return hi
            seg = tracks["jitter"][i:i + look] if order.step > 0 else tracks["jitter"][max(0, i - look + 1):i + 1]
            if _rms(seg) <= q.jitter_max:
                return k
        return hi

    t_start = settle(range(0, n))
    t_end = settle(range(n - 1, -1, -1))
    usable = (t_start, n - t_end)
    result["trim"] = [round(t_start / fps, 3), round(t_end / fps, 3)]

    pocket_runs = [(a, b) for a, b in _runs(dark) if b - a >= q.pocket_min_s * fps]
    result["pocket"] = [[to_src(a), to_src(b)] for a, b in pocket_runs]
    result["shots"] = [[to_src(a), to_src(b)] for a, b in shots]

    clip_sharp = float(np.median(m[usable[0]:usable[1], C["sharp"]])) if usable[1] > usable[0] else 0.0

    # 0.5 s cells for the contact-sheet timeline
    cell = max(1, int(round(0.5 * fps)))
    for a in range(0, n, cell):
        b = min(n, a + cell)
        s = _window_stats(m, tracks, dark, a, b, clip_sharp)
        trimmed = b <= usable[0] or a >= usable[1]
        reasons = ["trimmed"] if trimmed else _reasons(s, q)
        result["cells"].append({"t0": to_src(a), "t1": to_src(b), "reason": reasons[0] if reasons else "",
                                "jitter": s["jitter"], "sharp": s["sharp"], "dark_frac": s["dark_frac"]})

    # candidate windows inside each shot, inside the trims
    wmin, wmax, step = (int(round(x * fps)) for x in (q.window_min_s, q.window_max_s, q.window_step_s))
    windows: list[Window] = []
    for sa, sb in shots:
        a0, b0 = max(sa, usable[0]), min(sb, usable[1])
        if b0 - a0 < wmin:
            continue
        starts = list(range(a0, max(a0, b0 - wmax) + 1, step))
        if starts[-1] + wmax < b0 and b0 - wmax > starts[-1]:
            starts.append(b0 - wmax)
        for a in starts:
            b = min(b0, a + wmax)
            if b - a < wmin:
                continue
            s = _window_stats(m, tracks, dark, a, b, clip_sharp)
            # share of frames whose camera motion could be measured: where the tracker had nothing to follow
            # (fog, water, open sky), jitter reads 0 by default; that is "unknown", not "perfectly steady"
            s["tracking"] = round(float(m[max(a, 1):b, C["motion_ok"]].mean()), 3)
            # shake decides most of it; sway (following people, wandering) costs up to half at `sway_max`,
            # and a clip that needed a crop to get there scores a little lower than one that was steady as filmed
            steady = (max(0.0, 1.0 - s["jitter"] / q.jitter_max) * (1.0 - 0.5 * min(1.0, s["sway"] / q.sway_max))
                      * (1.0 - 0.5 * s["stab_crop"]))
            if s["tracking"] < q.min_tracking:
                steady, s["low_tracking"] = min(steady, 0.5), 1.0
            s["steady"] = round(steady, 3)
            reasons = _reasons(s, q)
            windows.append(Window(asset_id=asset_id, t0=to_src(a), t1=to_src(b), scores=s,
                                  verdict="reject" if reasons else "keep", reasons=reasons))
    result["windows"] = [w.model_dump() for w in windows]

    kept = [w for w in windows if w.verdict == "keep"]
    if kept:
        result["verdict"], result["reasons"] = "keep", []
    elif windows:
        counts: dict[str, int] = {}
        for w in windows:
            for r in w.reasons:
                counts[r] = counts.get(r, 0) + 1
        result["reasons"] = [max(counts, key=lambda r: (counts[r], r))]
    else:
        result["reasons"] = ["too_short"]
    result["summary"] = {
        "windows": len(windows), "kept": len(kept),
        "jitter_rms": round(_rms(tracks["jitter"][usable[0]:usable[1]]), 5),
        "jitter_raw_rms": round(_rms(tracks["jitter_raw"][usable[0]:usable[1]]), 5),
        "sway_rms": round(_rms(tracks["sway"][usable[0]:usable[1]]), 5),
        "stab_crop": round(float(tracks["crop"].max()) if n else 0.0, 3),
        "clip_sharp": round(clip_sharp, 2),
        "motion_ok_frac": round(float(m[:, C["motion_ok"]].mean()), 3),
        "low_tracking_windows": sum(1 for w in windows if w.scores.get("low_tracking")),
    }
    return result
