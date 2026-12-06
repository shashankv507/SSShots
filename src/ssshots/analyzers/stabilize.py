"""Video stabilisation by L1-optimal camera paths (PLAN_006).

The method of Grundmann, Kwatra and Essa, "Auto-Directed Video Stabilization with Robust L1 Optimal Camera Paths"
(CVPR 2011), the one behind YouTube's stabiliser, with a similarity motion model:

  * frame-to-frame camera motion F_t (similarity: shift, rotation, scale), measured by `estimate_motion`
    (Lucas-Kanade flow + RANSAC, the same tracker the quality analysis uses);
  * for every frame a crop transform B_t that maps the output window into the source frame;
  * the virtual camera path P_t = C_t B_t is made smooth by minimising the L1 norm of its first, second and third
    differences (weights 10 / 1 / 100). L1 makes those differences *sparse*, so the path is a sequence of
    still, constant-speed and eased segments: a tripod, a steady pan, a smooth start or stop, never a wobble;
  * hard linear constraints keep the four corners of the output window inside the source frame, so the result
    never shows a black or smeared border, whatever the shake.

All coordinates are centred on the frame and measured in frame diagonals. A crop of k shows (1 - k) of the frame's
width and height (a zoom of 1 / (1 - k)). `plan` solves once with the crop allowed up to a maximum, a small cost for
moving the window away from the original framing keeping it from using more than pays off, and reports the crop
the path really needs. Footage with nothing visible to fix, or that the path would not clearly improve, is left
alone.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

import cv2
import numpy as np
from scipy import sparse
from scipy.optimize import linprog

MOTION_LONG = 480  # long side of the frames the motion is measured on
W_VEL, W_ACC, W_JERK = 10.0, 1.0, 100.0  # Grundmann et al.
LIN_WEIGHT = 1.0  # a, b (scale/rotation) vs translation; both move the window's corners by about this much
MAX_SCALE = 0.02  # proximity: |a - 1| bound. Without it the solver zooms in past the crop to buy margin
MAX_ROTATE = 0.1  # |b| bound (about 6 degrees of roll correction)
DEV_WEIGHT = 30.0  # per second: cost of moving the window away from the original framing (keeps the crop small)


def _resize_long(img: np.ndarray, long_side: int) -> np.ndarray:
    h, w = img.shape[:2]
    s = long_side / max(h, w)
    return cv2.resize(img, (max(2, round(w * s)), max(2, round(h * s))), interpolation=cv2.INTER_AREA)


def small_gray(frame: np.ndarray) -> np.ndarray:
    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return _resize_long(gray, MOTION_LONG)


def estimate_motion(prev_small: np.ndarray, small: np.ndarray) -> tuple[float, float, float, float, float, float]:
    """Camera motion from one frame to the next: (dx, dy, da, ds, ok, subject).

    dx, dy: shift of the frame centre in frame diagonals; da: rotation (rad); ds: log scale change; ok: 1 if the
    estimate is trustworthy; subject: median residual flow after removing the camera motion."""
    sh, sw = small.shape
    diag = math.hypot(sw, sh)
    p0 = cv2.goodFeaturesToTrack(prev_small, maxCorners=300, qualityLevel=0.01, minDistance=8)
    if p0 is None or len(p0) < 15:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    p1, st, _ = cv2.calcOpticalFlowPyrLK(prev_small, small, p0, None, winSize=(21, 21), maxLevel=3)
    good = st.reshape(-1) == 1
    if good.sum() < 10:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    a, b = p0[good].reshape(-1, 2), p1[good].reshape(-1, 2)
    m, _inl = cv2.estimateAffinePartial2D(a, b, method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if m is None:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    centre = np.array([sw / 2, sh / 2, 1.0])
    moved = m @ centre
    dx, dy = (moved[0] - centre[0]) / diag, (moved[1] - centre[1]) / diag
    da = math.atan2(m[1, 0], m[0, 0])
    ds = math.log(max(1e-6, math.hypot(m[0, 0], m[1, 0])))
    pred = a @ m[:, :2].T + m[:, 2]
    subject = float(np.median(np.linalg.norm(b - pred, axis=1)) / diag)
    return dx, dy, da, ds, 1.0, subject


# ---------------------------------------------------------------------------
# similarity transforms as (a, b, tx, ty):  x' = a x - b y + tx,  y' = b x + a y + ty
# ---------------------------------------------------------------------------

def _mat(p: np.ndarray) -> np.ndarray:
    a, b, tx, ty = p
    return np.array([[a, -b, tx], [b, a, ty], [0.0, 0.0, 1.0]])


def _params(m: np.ndarray) -> np.ndarray:
    return np.array([(m[0, 0] + m[1, 1]) / 2, (m[1, 0] - m[0, 1]) / 2, m[0, 2], m[1, 2]])


def motion_matrices(dx, dy, da, ds) -> np.ndarray:
    """(n, 3, 3): M_t maps frame t-1 to frame t (centred, diagonal units); M_0 is the identity."""
    n = len(dx)
    out = np.tile(np.eye(3), (n, 1, 1))
    s = np.exp(np.asarray(ds, dtype=np.float64))
    out[:, 0, 0] = out[:, 1, 1] = s * np.cos(da)
    out[:, 1, 0] = s * np.sin(da)
    out[:, 0, 1] = -out[:, 1, 0]
    out[:, 0, 2], out[:, 1, 2] = dx, dy
    out[0] = np.eye(3)
    return out


def frame_size(aspect: float) -> tuple[float, float]:
    """Width and height of a frame of this aspect, in frame diagonals."""
    d = math.hypot(aspect, 1.0)
    return aspect / d, 1.0 / d


def _compose_coeffs(f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(K, k0) with params(F @ B) = K @ params(B) + k0 for a similarity F (F's own shift is the constant)."""
    fa, fb, fx, fy = _params(f)
    k = np.array([[fa, -fb, 0, 0],
                  [fb, fa, 0, 0],
                  [0, 0, fa, -fb],
                  [0, 0, fb, fa]])
    return k, np.array([0.0, 0.0, fx, fy])


def solve_path(M: np.ndarray, aspect: float, crop: float, fps: float = 15.0) -> np.ndarray | None:
    """Crop transforms B_t (n, 3, 3) for a crop of `crop`, or None if the solver fails.

    M: (n, 3, 3) frame-to-frame motion (frame t-1 -> t). F_{t} = M_t^-1 maps frame t back to t-1, and the
    residual of the smoothed path between t and t+1 is F_{t+1} B_{t+1} - B_t (linear in B)."""
    n = len(M)
    if n < 4:
        return np.tile(np.eye(3), (n, 1, 1))
    w, h = frame_size(aspect)
    nb, nr1, nr2, nr3 = 4 * n, 4 * (n - 1), 4 * (n - 2), 4 * (n - 3)
    o1, o2, o3 = nb, nb + nr1, nb + nr1 + nr2
    od = o3 + nr3  # deviation from the identity: |a - 1|, |b|, |tx|, |ty| <= d
    nvar = od + nb
    pw = np.array([LIN_WEIGHT, LIN_WEIGHT, 1.0, 1.0])
    c = np.zeros(nvar)
    c[o1:o2] = W_VEL * np.tile(pw, n - 1)
    r = fps / 15.0  # the weights are set for 15 fps; differences shrink with the frame rate, sums grow
    c[o2:o3] = W_ACC * r * np.tile(pw, n - 2)
    c[o3:od] = W_JERK * r * r * np.tile(pw, n - 3)
    c[od:] = DEV_WEIGHT / fps * np.tile(pw, n)

    # residual R_t (4 rows) as a sparse map from the B variables: R_t = K_{t+1} p_{t+1} - p_t
    rr, rc, rv = [], [], []
    r0 = np.zeros(nr1)
    for t in range(n - 1):
        k, k0 = _compose_coeffs(np.linalg.inv(M[t + 1]))
        r0[4 * t:4 * t + 4] = k0
        for i in range(4):
            for j in range(4):
                if k[i, j] != 0.0:
                    rr.append(4 * t + i), rc.append(4 * (t + 1) + j), rv.append(k[i, j])
            rr.append(4 * t + i), rc.append(4 * t + i), rv.append(-1.0)
    R = sparse.csr_matrix((rv, (rr, rc)), shape=(nr1, nb))
    D1 = sparse.diags([-1.0, 1.0], [0, 4], shape=(nr2, nr1))  # R_{t+1} - R_t
    D2 = sparse.diags([1.0, -2.0, 1.0], [0, 4, 8], shape=(nr3, nr1))  # R_{t+2} - 2 R_{t+1} + R_t
    blocks, rhs = [], []
    for op, off, size in ((sparse.identity(nr1), o1, nr1), (D1, o2, nr2), (D2, o3, nr3)):
        expr, const = op @ R, op @ r0  # the difference is expr @ p + const
        e = sparse.csr_matrix((np.ones(size), (np.arange(size), off + np.arange(size))), shape=(size, nvar))
        full = sparse.hstack([expr, sparse.csr_matrix((size, nvar - nb))])
        blocks += [full - e, -full - e]  # |expr p + const| <= e
        rhs += [-const, const]
    # crop corners inside the frame: for each corner q, x = a qx - b qy + tx in [-w/2, w/2], y = b qx + a qy + ty
    hw, hh = (1 - crop) * w / 2, (1 - crop) * h / 2
    cr, cc, cv = [], [], []
    row = 0
    ub_c = []
    for t in range(n):
        base = 4 * t
        for qx, qy in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
            for coeffs, lim in (((qx, -qy, 1.0, 0.0), w / 2), ((qy, qx, 0.0, 1.0), h / 2)):
                for sign in (1.0, -1.0):
                    for j, v in enumerate(coeffs):
                        if v != 0.0:
                            cr.append(row), cc.append(base + j), cv.append(sign * v)
                    ub_c.append(lim)
                    row += 1
    C = sparse.csr_matrix((cv, (cr, cc)), shape=(row, nvar))
    ident = np.tile([1.0, 0.0, 0.0, 0.0], n)
    pb = sparse.hstack([sparse.identity(nb), sparse.csr_matrix((nb, nvar - nb))])
    db = sparse.hstack([sparse.csr_matrix((nb, od)), sparse.identity(nb)])
    A = sparse.vstack([*blocks, C, pb - db, -pb - db]).tocsc()
    b_ub = np.concatenate([*rhs, np.array(ub_c), ident, -ident])
    bounds = [(None, None)] * nvar
    for t in range(n):
        bounds[4 * t] = (1 - MAX_SCALE, 1 + MAX_SCALE)
        bounds[4 * t + 1] = (-MAX_ROTATE, MAX_ROTATE)
    for i in range(nb, nvar):
        bounds[i] = (0, None)
    res = linprog(c, A_ub=A, b_ub=b_ub, bounds=bounds, method="highs")
    if res.status != 0:
        return None
    p = res.x[:nb].reshape(n, 4)
    return np.stack([_mat(q) for q in p])


def stabilized_motion(M: np.ndarray, B: np.ndarray, crop: float) -> np.ndarray:
    """(n, 4) motion of the *output* video, rows (dx, dy, da, ds) in output-frame diagonals (the window is shown
    zoomed by 1 / (1 - crop)). Output frame t-1 -> t is B_t^-1 M_t B_{t-1}."""
    n = len(M)
    out = np.zeros((n, 4))
    zoom = 1.0 / (1.0 - crop)
    for t in range(1, n):
        g = np.linalg.inv(B[t]) @ M[t] @ B[t - 1]
        a, b, tx, ty = _params(g)
        out[t] = (tx * zoom, ty * zoom, math.atan2(b, a), math.log(max(1e-9, math.hypot(a, b))))
    return out


def wobble(motion: np.ndarray, fps: float, sigma_s: float) -> np.ndarray:
    """Per-frame wobble: the camera position minus its smoothed path (the analysis's jitter measure)."""
    from .video_quality import motion_tracks  # same measure as the quality check
    m = np.zeros((len(motion), 11), dtype=np.float64)
    m[:, 4], m[:, 5] = motion[:, 0], motion[:, 1]
    m[0, 4] = m[0, 5] = 0.0
    return motion_tracks(m, fps, sigma_s)["jitter"]


SHAKE_SIGMA_S, SWAY_SIGMA_S = 0.15, 0.5
MIN_VISIBLE = 0.001  # below this (shake + sway / 4), there is nothing worth a crop
MIN_GAIN = 0.15  # a stabilised path must cut (shake + sway / 4) by this share, or the clip is left as it is


@dataclass
class Plan:
    crop: float  # 0 = not stabilised
    B: np.ndarray  # (n, 3, 3) crop transforms (identity when crop is 0)
    motion: np.ndarray  # (n, 4) output motion, rows (dx, dy, da, ds)


def _badness(motion: np.ndarray, fps: float, inner: slice) -> float:
    return _rms(wobble(motion, fps, SHAKE_SIGMA_S)[inner]) + _rms(wobble(motion, fps, SWAY_SIGMA_S)[inner]) / 4


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x)))) if len(x) else 0.0


_CACHE: dict[str, Plan] = {}


def needed_crop(B: np.ndarray, aspect: float) -> float:
    """Smallest crop for which every frame's window, placed by B, stays inside the frame."""
    w, h = frame_size(aspect)
    worst = 1.0  # largest allowed (1 - crop)
    for b in B:
        a_, b_, tx, ty = _params(b)
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            qx, qy = sx * w / 2, sy * h / 2
            for u, t, lim in ((a_ * qx - b_ * qy, tx, w / 2), (b_ * qx + a_ * qy, ty, h / 2)):
                if abs(u) > 1e-12:
                    worst = min(worst, (lim - t * np.sign(u)) / abs(u))
    return float(min(1.0, max(0.0, 1.0 - worst)))


def plan(dx, dy, da, ds, fps: float, aspect: float, *, max_crop: float, edge_s: float = 0.0) -> Plan:
    """The stabilised camera path for one shot: one L1 solve with the window allowed up to `max_crop`; the crop
    reported (and used) is what that path actually needs, rounded up to 0.5%. A clip with nothing visible to fix,
    or whose path would not clearly improve it, is left alone (crop 0). max_crop 0 = off. `edge_s` seconds at
    each end are left out of that judgement (they are trimmed as record start/stop)."""
    dx, dy, da, ds = (np.asarray(v, dtype=np.float64) for v in (dx, dy, da, ds))
    n = len(dx)
    raw = np.stack([dx, dy, da, ds], axis=1)
    if n:
        raw[0] = 0.0
    off = Plan(0.0, np.tile(np.eye(3), (n, 1, 1)), raw)
    if max_crop <= 0 or n < 4:
        return off
    key = hashlib.sha1(raw.tobytes() + repr((round(fps, 4), round(aspect, 5), max_crop, edge_s)).encode()).hexdigest()
    if key in _CACHE:
        return _CACHE[key]
    e = min(int(edge_s * fps), max(0, (n - 4) // 2))
    inner = slice(e, n - e)
    before = _badness(raw, fps, inner)
    result = off
    if before > MIN_VISIBLE:
        M = motion_matrices(dx, dy, da, ds)
        B = solve_path(M, aspect, max_crop, fps)
        if B is not None:
            crop = min(max_crop, math.ceil(needed_crop(B, aspect) * 200 - 1e-6) / 200)
            mo = stabilized_motion(M, B, crop)
            if crop > 0 and _badness(mo, fps, inner) <= (1 - MIN_GAIN) * before:
                result = Plan(crop, B, mo)
    if len(_CACHE) > 512:
        _CACHE.clear()
    _CACHE[key] = result
    return result


def pixel_warp(B: np.ndarray, crop: float, width: int, height: int) -> np.ndarray:
    """2x3 matrix mapping *output* pixels to *source* pixels for cv2.warpAffine(..., WARP_INVERSE_MAP).
    The output has the source's size and shows the crop window zoomed to fill it."""
    diag = math.hypot(width, height)
    to_c = np.array([[(1 - crop) / diag, 0, -(1 - crop) * width / 2 / diag],
                     [0, (1 - crop) / diag, -(1 - crop) * height / 2 / diag],
                     [0, 0, 1.0]])
    from_c = np.array([[diag, 0, width / 2], [0, diag, height / 2], [0, 0, 1.0]])
    return (from_c @ B @ to_c)[:2]
