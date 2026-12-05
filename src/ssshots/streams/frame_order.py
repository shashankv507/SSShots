"""Deterministic frame orders for detail tours (PLAN_005).

Every function here works from the frames' boxes (size and position) only: no randomness, no models. Frames are first
put in a canonical order (by box), every sort key is rounded and ends with (box, canonical index), and loops run in
canonical order, so the same frames always give the same order whatever order they arrive in. The final reveal (the
whole photo) is not a frame: orders cover only the chosen frames.

Geometry uses true proportions: centres and sizes are divided by the photo's longer side. Travel between two frames
is the van Wijk-Nuij camera path length between the views that show them (pan and zoom together).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cached_property
from typing import Callable, Sequence

import numpy as np

from ..renderers.camera import RHO, vwn_length

Box = tuple[float, float, float, float]
R = 6  # rounding of sort keys (decimal places)
EXACT_MAX = 12  # exact smooth-path search up to this many frames
LAMBDA_TURN = 0.15  # smooth path: weight of turning (radians) against travel
MU_CROSS = 2.0  # smooth path: cost of one self-crossing
GRID = 64  # coverage grid


def _r(x: float) -> float:
    return round(float(x), R)


@dataclass(frozen=True)
class Frame:
    box: Box
    cx: float  # centre / longer side of the photo
    cy: float
    s: float  # sqrt(area / photo area)
    z: float  # log s
    view: tuple[float, float, float]  # camera view showing the box: (cx, cy, w) in source pixels


class FrameSet:
    """The chosen frames of one photo, with everything the strategies and the scores share."""

    def __init__(self, boxes: Sequence[Sequence[float]], width: float, height: float, aspect: float = 16 / 9,
                 rho: float = RHO):
        self.W, self.H, self.aspect, self.rho = float(width), float(height), float(aspect), rho
        side = max(self.W, self.H)
        self.frames: list[Frame] = []
        for b in boxes:
            x0, y0, x1, y1 = (float(v) for v in b)
            w, h = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
            s = math.sqrt(w * h / (self.W * self.H))
            self.frames.append(Frame((x0, y0, x1, y1), (x0 + x1) / 2 / side, (y0 + y1) / 2 / side, s, math.log(s),
                                     ((x0 + x1) / 2, (y0 + y1) / 2, max(w, h * self.aspect))))
        self.n = len(self.frames)
        # canonical order: by box (then input index, for identical boxes)
        self.canon: list[int] = sorted(range(self.n), key=lambda i: (tuple(_r(v) for v in self.frames[i].box), i))
        self.diag = math.hypot(self.W, self.H) / side

    # --- shared geometry ----------------------------------------------------------------------------------------
    def key(self, i: int) -> tuple:
        """The final tie-break for frame i: its box, then its canonical position."""
        return (tuple(_r(v) for v in self.frames[i].box), self.canon.index(i))

    @cached_property
    def D(self) -> np.ndarray:
        """Travel (van Wijk-Nuij path length) between every two frames."""
        d = np.zeros((self.n, self.n))
        for i in range(self.n):
            for j in range(i + 1, self.n):
                d[i, j] = d[j, i] = vwn_length(self.frames[i].view, self.frames[j].view, self.rho)
        return d

    def centre(self, i: int) -> np.ndarray:
        return np.array([self.frames[i].cx, self.frames[i].cy])

    @cached_property
    def centroid(self) -> np.ndarray:
        return np.mean([self.centre(i) for i in self.canon], axis=0) if self.n else np.zeros(2)  # (canonical: same floats)

    @cached_property
    def axis(self) -> np.ndarray:
        """Unit main axis of the centres (PCA), its sign fixed so it starts at the end nearer the top-left."""
        if self.n < 2:
            return np.array([1.0, 0.0])
        pts = np.array([self.centre(i) for i in self.canon]) - self.centroid
        vals, vecs = np.linalg.eigh(pts.T @ pts)
        e = vecs[:, int(np.argmax(vals))]
        proj = pts @ e
        lo, hi = self.canon[int(np.argmin(proj))], self.canon[int(np.argmax(proj))]
        a, b = self.centre(lo).sum(), self.centre(hi).sum()
        if a > b + 1e-9 or (abs(a - b) <= 1e-9 and e[0] < 0):
            e = -e
        return e / np.linalg.norm(e)

    @cached_property
    def elongation(self) -> float:
        """l1 / (l1 + l2) of the centres' spread: 0.5 for a round cloud or a ring, 1.0 for a straight line."""
        if self.n < 2:
            return 0.5
        pts = np.array([self.centre(i) for i in self.canon]) - self.centroid
        vals = np.linalg.eigvalsh(pts.T @ pts)
        return float(vals[-1] / vals.sum()) if vals.sum() > 1e-12 else 0.5

    def travel(self, order: Sequence[int]) -> float:
        return float(sum(self.D[a, b] for a, b in zip(order, order[1:])))

    def turns(self, order: Sequence[int]) -> list[float]:
        """Turning angle (radians, 0 = straight on) at each inner frame of the centre polyline."""
        out = []
        for a, b, c in zip(order, order[1:], order[2:]):
            u, v = self.centre(b) - self.centre(a), self.centre(c) - self.centre(b)
            nu, nv = np.linalg.norm(u), np.linalg.norm(v)
            out.append(0.0 if nu < 1e-9 or nv < 1e-9 else float(math.acos(max(-1.0, min(1.0, float(u @ v) / (nu * nv))))))
        return out

    def crossings(self, order: Sequence[int]) -> int:
        """Self-crossings of the centre polyline (non-adjacent segments that properly intersect)."""
        segs = [(self.centre(a), self.centre(b)) for a, b in zip(order, order[1:])]
        return sum(1 for i in range(len(segs)) for j in range(i + 2, len(segs)) if _cross(*segs[i], *segs[j]))

    def path_cost(self, order: Sequence[int]) -> float:
        return self.travel(order) + LAMBDA_TURN * sum(self.turns(order)) + MU_CROSS * self.crossings(order)

    # --- strategies -----------------------------------------------------------------------------------------------
    def zoom_out(self) -> list[int]:
        """Smallest first, out to the largest; frames within ~10% of each other's size are visited nearest-first."""
        by_size = sorted(self.canon, key=lambda i: (_r(self.frames[i].s), self.key(i)))
        groups: list[list[int]] = []
        for i in by_size:
            if groups and self.frames[i].s <= self.frames[groups[-1][0]].s * 1.10:
                groups[-1].append(i)
            else:
                groups.append([i])
        out: list[int] = []
        for g in groups:
            rest = list(g)
            while rest:
                nxt = min(rest, key=lambda j: (_r(self.D[out[-1], j]) if out else 0.0, _r(self.frames[j].s), self.key(j)))
                out.append(nxt)
                rest.remove(nxt)
        return out

    def sweep(self, direction: Sequence[float]) -> list[int]:
        d = np.asarray(direction, float)
        d = d / np.linalg.norm(d)
        p = np.array([-d[1], d[0]])
        return sorted(self.canon, key=lambda i: (_r(self.centre(i) @ d), _r(self.centre(i) @ p), _r(self.frames[i].s), self.key(i)))

    def orbit(self, clockwise: bool = True) -> list[int]:
        """Around the centroid (clockwise on screen: y points down), starting just after the largest angular gap."""
        g = self.centroid
        ang = {i: math.atan2(*(self.centre(i) - g)[::-1]) % (2 * math.pi) for i in self.canon}
        ring = sorted(self.canon, key=lambda i: (_r(ang[i]), _r(np.linalg.norm(self.centre(i) - g)), self.key(i)))
        if len(ring) < 3:
            return ring if clockwise else ring[::-1]
        gaps = [((ang[ring[(k + 1) % len(ring)]] - ang[ring[k]]) % (2 * math.pi), k) for k in range(len(ring))]
        _, k = max(gaps, key=lambda t: (_r(t[0]), -t[1]))  # largest gap; ties: the earliest
        out = ring[k + 1:] + ring[:k + 1]
        return out if clockwise else out[::-1]

    def spiral_out(self) -> list[int]:
        """From the smallest frame outwards, ring by ring, turning clockwise."""
        g = self.centroid
        focus = min(self.canon, key=lambda i: (_r(self.frames[i].s), _r(np.linalg.norm(self.centre(i) - g)), self.key(i)))
        f = self.centre(focus)
        dist = {i: float(np.linalg.norm(self.centre(i) - f)) for i in self.canon}
        dmax = max(dist.values())
        rings_n = max(1, math.ceil(self.n / 4))
        width = dmax / rings_n if dmax > 0 else 1.0
        ring = {i: 0 if i == focus else min(rings_n - 1, int(dist[i] / width)) + 1 for i in self.canon}
        out, prev = [focus], 0.0
        for r in range(1, rings_n + 1):
            members = [i for i in self.canon if ring[i] == r and i != focus]
            ang = {i: math.atan2(*(self.centre(i) - f)[::-1]) % (2 * math.pi) for i in members}
            members.sort(key=lambda i: (_r((ang[i] - prev) % (2 * math.pi)), _r(dist[i]), self.key(i)))
            out += members
            if members:
                prev = ang[members[-1]]
        return out

    def smooth(self) -> list[int]:
        """Least travel, few sharp turns, no self-crossings: an exact shortest open path (up to EXACT_MAX frames,
        else nearest neighbour from the outermost frame), then 2-opt untangling on the full cost."""
        if self.n <= 2:
            return list(self.canon)
        order = self._shortest_open_path() if self.n <= EXACT_MAX else self._nearest_from_outermost()
        order = self._two_opt(order)
        rev = order[::-1]  # read like a page: start at the end nearer the top-left
        a, b = self.centre(order[0]).sum(), self.centre(rev[0]).sum()
        return rev if (a > b + 1e-9 or (abs(a - b) <= 1e-9 and self.key(rev[0]) < self.key(order[0]))) else order

    def coverage(self) -> list[int]:
        """The largest frame first, then the one showing the most new photo area per unit of travel."""
        gw, gh = GRID, max(1, round(GRID * self.H / self.W))
        masks = {}
        for i in self.canon:
            x0, y0, x1, y1 = self.frames[i].box
            m = np.zeros((gh, gw), bool)
            m[int(y0 / self.H * gh):max(int(y0 / self.H * gh) + 1, math.ceil(y1 / self.H * gh)),
              int(x0 / self.W * gw):max(int(x0 / self.W * gw) + 1, math.ceil(x1 / self.W * gw))] = True
            masks[i] = m
        first = min(self.canon, key=lambda i: (-_r(self.frames[i].s), self.key(i)))  # the largest; ties: box order
        out, seen, rest = [first], masks[first].copy(), [i for i in self.canon if i != first]
        while rest:
            def gain(j):
                new = int((masks[j] & ~seen).sum())
                return (-_r(new / (1e-3 + self.D[out[-1], j])), _r(self.D[out[-1], j]), self.key(j))
            nxt = min(rest, key=gain)
            out.append(nxt)
            seen |= masks[nxt]
            rest.remove(nxt)
        return out

    # --- helpers for smooth -------------------------------------------------------------------------------------
    def _shortest_open_path(self) -> list[int]:
        """Held-Karp over canonical positions: the open path of least travel (ties: lexicographically first)."""
        n, c = self.n, self.canon
        D = np.round(self.D[np.ix_(c, c)], 9)
        full = 1 << n
        dp = np.full((full, n), np.inf)
        parent = np.full((full, n), -1, int)
        for j in range(n):
            dp[1 << j, j] = 0.0
        for mask in range(1, full):
            row = dp[mask]
            for last in np.flatnonzero(np.isfinite(row)):
                base = row[last]
                for nxt in range(n):
                    if mask >> nxt & 1:
                        continue
                    m2, cost = mask | (1 << nxt), base + D[last, nxt]
                    if cost < dp[m2, nxt] - 1e-12:
                        dp[m2, nxt], parent[m2, nxt] = cost, last
        end = int(np.argmin(np.round(dp[full - 1], 9)))
        path, mask = [], full - 1
        while end != -1:
            path.append(end)
            prev = parent[mask, end]
            mask ^= 1 << end
            end = prev
        return [c[k] for k in reversed(path)]

    def _nearest_from_outermost(self) -> list[int]:
        g = self.centroid
        start = min(self.canon, key=lambda i: (-_r(np.linalg.norm(self.centre(i) - g)), self.key(i)))  # the outermost
        out, rest = [start], [i for i in self.canon if i != start]
        while rest:
            nxt = min(rest, key=lambda j: (_r(self.D[out[-1], j]), self.key(j)))
            out.append(nxt)
            rest.remove(nxt)
        return out

    def _two_opt(self, order: list[int]) -> list[int]:
        best, cost = list(order), self.path_cost(order)
        for _ in range(50):
            improved = False
            for i in range(len(best) - 1):
                for j in range(i + 2, len(best) + 1):
                    cand = best[:i] + best[i:j][::-1] + best[j:]
                    c = self.path_cost(cand)
                    if c < cost - 1e-9:
                        best, cost, improved = cand, c, True
            if not improved:
                break
        return best

    # --- path quality ---------------------------------------------------------------------------------------------
    @cached_property
    def shortest_travel(self) -> float:
        return self.travel(self.smooth()) if self.n > 1 else 0.0

    def quality(self, order: Sequence[int]) -> dict:
        """Q (0-100) for any order, the user's included, with the parts it's made of (see PLAN_005 section 3)."""
        order = list(order)
        if len(order) <= 2:
            return {"q": 100.0, "T": 1.0, "X": 0, "B": 0.0, "K": 0.0, "J": 0.0, "Zc": 0.0}
        t = self.travel(order) / max(self.shortest_travel, 1e-9)
        x = self.crossings(order)
        turns = self.turns(order)
        sharp = sum(1 for a in turns if a > math.radians(120))
        ax = self.axis
        overall = (self.centre(order[-1]) - self.centre(order[0])) @ ax
        against = 0
        for a, b in zip(order, order[1:]):
            step = self.centre(b) - self.centre(a)
            n = float(np.linalg.norm(step))
            if n > 1e-9 and abs(overall) > 1e-9 and (step @ ax) * overall < 0 and abs(step @ ax) > 0.25 * n:
                against += 1
        line = max(0.0, (self.elongation - 0.6) / 0.4)  # "against the main direction" only means something on a line
        b = (sharp + line * against) / (len(order) - 1)
        k = float(np.mean(turns)) / math.pi
        j = max(float(np.linalg.norm(self.centre(b2) - self.centre(a2))) for a2, b2 in zip(order, order[1:])) / self.diag
        zs = [self.frames[i].z for i in order]
        spread = max(zs) - min(zs)
        churn = sum(abs(q - p) for p, q in zip(zs, zs[1:])) - spread
        zc = min(churn / (spread + 0.5), 2.0) / 2.0
        w = Q_WEIGHTS
        bad = (w["T"] * min(t - 1.0, 1.5) + w["X"] * min(x, 4) + w["B"] * b + w["K"] * k + w["J"] * j + w["Z"] * zc)
        return {"q": round(100.0 * max(0.0, min(1.0, 1.0 - bad)), 1), "T": round(t, 3), "X": x, "B": round(b, 3),
                "K": round(k, 3), "J": round(j, 3), "Zc": round(zc, 3)}


Q_WEIGHTS = {"T": 0.5, "X": 0.25, "B": 0.3, "K": 0.25, "J": 0.2, "Z": 0.15}


def _cross(p1, p2, p3, p4) -> bool:
    """Do segments p1-p2 and p3-p4 properly intersect (touching at an end doesn't count)?"""
    def orient(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) < 1e-12 else (1 if v > 0 else -1)
    o1, o2, o3, o4 = orient(p1, p2, p3), orient(p1, p2, p4), orient(p3, p4, p1), orient(p3, p4, p2)
    return o1 * o2 < 0 and o3 * o4 < 0


# --- the strategy table (more can be added: a key, a family, a plain name, a function of the FrameSet) -------------
SQ = 1 / math.sqrt(2)
STRATEGIES: dict[str, tuple[str, str, Callable[[FrameSet], list[int]]]] = {
    "zoom_out": ("zoom_out", "Zoom out", lambda fs: fs.zoom_out()),
    "sweep_lr": ("sweep", "Sweep left to right", lambda fs: fs.sweep((1, 0))),
    "sweep_rl": ("sweep", "Sweep right to left", lambda fs: fs.sweep((-1, 0))),
    "sweep_tb": ("sweep", "Sweep top to bottom", lambda fs: fs.sweep((0, 1))),
    "sweep_bt": ("sweep", "Sweep bottom to top", lambda fs: fs.sweep((0, -1))),
    "sweep_tl_br": ("sweep", "Sweep diagonally, top left to bottom right", lambda fs: fs.sweep((SQ, SQ))),
    "sweep_br_tl": ("sweep", "Sweep diagonally, bottom right to top left", lambda fs: fs.sweep((-SQ, -SQ))),
    "sweep_tr_bl": ("sweep", "Sweep diagonally, top right to bottom left", lambda fs: fs.sweep((-SQ, SQ))),
    "sweep_bl_tr": ("sweep", "Sweep diagonally, bottom left to top right", lambda fs: fs.sweep((SQ, -SQ))),
    "sweep_axis": ("sweep", "Sweep along the frames' line", lambda fs: fs.sweep(fs.axis)),
    "orbit_cw": ("orbit", "Orbit clockwise", lambda fs: fs.orbit(True)),
    "orbit_ccw": ("orbit", "Orbit anticlockwise", lambda fs: fs.orbit(False)),
    "spiral_out": ("spiral", "Spiral out", lambda fs: fs.spiral_out()),
    "smooth": ("smooth", "Smooth path", lambda fs: fs.smooth()),
    "coverage": ("coverage", "Coverage", lambda fs: fs.coverage()),
}


def order_by(key: str, boxes: Sequence[Sequence[float]], width: float, height: float, aspect: float = 16 / 9) -> list[int]:
    """One strategy's order (indices into `boxes`)."""
    if key not in STRATEGIES:
        raise ValueError(f"unknown order '{key}'; choose from {', '.join(STRATEGIES)}")
    return STRATEGIES[key][2](FrameSet(boxes, width, height, aspect))


# --- the matcher (PLAN_005 section 4) --------------------------------------------------------------------------------
FAMILY_PRIORITY = ["zoom_out", "sweep", "orbit", "spiral", "coverage", "smooth"]  # ties between families
MIN_SCORE = 0.35
MATCH_AGREEMENT = 0.8  # "your order matches ..." from this Kendall agreement
SMOOTH_BASELINE = 0.5


def _spearman(a: Sequence[float], b: Sequence[float]) -> float:
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: (_r(v[i]), i))
        r = [0.0] * len(v)
        k = 0
        while k < len(order):  # average ranks for ties
            j = k
            while j + 1 < len(order) and _r(v[order[j + 1]]) == _r(v[order[k]]):
                j += 1
            for m in range(k, j + 1):
                r[order[m]] = (k + j) / 2
            k = j + 1
        return np.array(r)
    ra, rb = ranks(a), ranks(b)
    if ra.std() < 1e-12 or rb.std() < 1e-12:
        return 0.0
    return float(np.corrcoef(ra, rb)[0, 1])


def descriptors(fs: FrameSet) -> dict:
    """The layout's shape, from frame sizes and positions (PLAN_005 section 1)."""
    c = fs.canon
    zs = [fs.frames[i].z for i in c]
    pairs = [(a, b) for k, a in enumerate(c) for b in c[k + 1:]]

    def inside(small, big) -> float:
        x0, y0, x1, y1 = fs.frames[small].box
        X0, Y0, X1, Y1 = fs.frames[big].box
        ix, iy = max(0.0, min(x1, X1) - max(x0, X0)), max(0.0, min(y1, Y1) - max(y0, Y0))
        return ix * iy / max((x1 - x0) * (y1 - y0), 1e-9)

    def small_big(a, b):
        return (a, b) if fs.frames[a].s <= fs.frames[b].s else (b, a)

    nesting = float(np.mean([inside(*small_big(a, b)) >= 0.9 for a, b in pairs])) if pairs else 0.0
    overlap = float(np.mean([inside(*small_big(a, b)) for a, b in pairs])) if pairs else 0.0
    g = fs.centroid
    r = np.array([np.linalg.norm(fs.centre(i) - g) for i in c])
    cv = float(r.std() / r.mean()) if len(r) and r.mean() > 0.02 else math.inf
    ang = sorted(math.atan2(*(fs.centre(i) - g)[::-1]) % (2 * math.pi) for i in c)
    gap = max(((ang[(k + 1) % len(ang)] - ang[k]) % (2 * math.pi) for k in range(len(ang))), default=2 * math.pi) if len(ang) > 1 else 2 * math.pi
    focus = min(c, key=lambda i: (_r(fs.frames[i].s), _r(np.linalg.norm(fs.centre(i) - g)), fs.key(i)))
    dist = [float(np.linalg.norm(fs.centre(i) - fs.centre(focus))) for i in c]
    return {"n": fs.n, "spread": max(zs) - min(zs) if zs else 0.0, "nesting": nesting, "overlap": overlap,
            "elongation": fs.elongation, "radius_cv": cv, "coverage_deg": math.degrees(2 * math.pi - gap) if fs.n > 1 else 0.0,
            "spiral": _spearman(dist, [fs.frames[i].s for i in c]) if fs.n >= 4 else 0.0,
            "radius_spread": (max(dist) - min(d for d in dist if d > 0)) / max(dist) if fs.n > 2 and max(dist) > 0 and any(d > 0 for d in dist) else 0.0}


def _clip(x: float) -> float:
    return max(0.0, min(1.0, x))


def fits(d: dict) -> dict[str, float]:
    """How well each family suits the layout, 0-1 (PLAN_005 section 4; thresholds pinned by the layout tests)."""
    n = d["n"]
    return {
        "zoom_out": _clip(0.7 * d["nesting"] + 0.3 * min(1.0, d["spread"] / 1.5)) if n >= 2 else 0.0,
        "sweep": _clip((d["elongation"] - 0.75) / 0.2) if n >= 3 else 0.0,
        "orbit": _clip(1 - d["radius_cv"] / 0.3) * _clip((d["coverage_deg"] - 180) / 120) if n >= 4 else 0.0,
        # (sizes must really differ: a few percent lining up with distance by chance isn't a spiral)
        "spiral": _clip((d["spiral"] - 0.5) / 0.4) * _clip(d["radius_spread"] / 0.5) * _clip(d["spread"] / 0.7) if n >= 5 else 0.0,
        "coverage": _clip(0.8 * min(1.0, d["spread"] / 1.5) * (1 - d["overlap"])) if n >= 3 else 0.0,
        "smooth": SMOOTH_BASELINE,
    }


def agreement(a: Sequence[int], b: Sequence[int]) -> float:
    """Kendall agreement of two orders of the same frames: 1 = the same order, 0 = reversed."""
    pos = {f: k for k, f in enumerate(b)}
    pairs = [(x, y) for k, x in enumerate(a) for y in a[k + 1:]]
    if not pairs:
        return 1.0
    return sum(1 for x, y in pairs if pos[x] < pos[y]) / len(pairs)


SWEEP_WORDS = {"sweep_lr": "left-to-right", "sweep_rl": "right-to-left", "sweep_tb": "top-to-bottom", "sweep_bt": "bottom-to-top",
               "sweep_tl_br": "diagonal (top left to bottom right)", "sweep_br_tl": "diagonal (bottom right to top left)",
               "sweep_tr_bl": "diagonal (top right to bottom left)", "sweep_bl_tr": "diagonal (bottom left to top right)",
               "sweep_axis": "along-the-line"}


SWEEP_WAY = {"sweep_lr": "left to right", "sweep_rl": "right to left", "sweep_tb": "top to bottom", "sweep_bt": "bottom to top",
             "sweep_tl_br": "top left to bottom right", "sweep_br_tl": "bottom right to top left",
             "sweep_tr_bl": "top right to bottom left", "sweep_bl_tr": "bottom left to top right", "sweep_axis": "along the frames' main line"}


def reason(key: str, d: dict, fit: float = 1.0) -> str:
    """Why this order, in plain words. A pattern ("a line", "a ring") is only claimed when the layout fits it."""
    fam = STRATEGIES[key][0]
    strong = fit >= 0.5
    if fam == "sweep":
        words = SWEEP_WORDS[key]
        return (f"Your frames lie along a line: a {words} sweep never doubles back." if strong else
                f"One direction across the photo, {SWEEP_WAY[key]}: the camera never turns back on itself for long.")
    if fam == "orbit":
        way = "clockwise" if key == "orbit_cw" else "anticlockwise"
        return f"The frames sit on a ring: the camera circles once, {way}." if strong else f"The camera goes round the frames once, {way}."
    if fam == "zoom_out":
        return ("Each frame holds the last: zooming out builds to the reveal." if d["nesting"] >= 0.5 else
                "From the smallest detail to the widest view: it builds to the reveal.")
    if fam == "spiral":
        return ("The frames grow away from the smallest one: spiralling out widens step by step." if strong else
                "From the smallest frame outwards, turning as it goes.")
    if fam == "coverage":
        return "It starts with the widest frame, then each one shows the most new ground."
    return "The shortest camera path through your frames, without crossing itself."


def match(boxes: Sequence[Sequence[float]], width: float, height: float, aspect: float = 16 / 9,
          current: Sequence[int] | None = None, top: int = 3, key: str | None = None) -> dict:
    """Score the frames against every strategy (PLAN_005 section 4).

    Returns {current: {quality, matches}, options: [...]}: up to `top` options scoring at least MIN_SCORE, best first,
    each {key, family, name, reason, order, quality, fit, score, agreement, also}. With `key`, just that strategy.
    `current` is the user's order (default: the order of `boxes`)."""
    fs = FrameSet(boxes, width, height, aspect)
    cur = list(current) if current is not None else list(range(fs.n))
    d = descriptors(fs)
    f = fits(d)
    rows = []
    for k, (fam, name, fn) in STRATEGIES.items():
        o = fn(fs)
        qd = fs.quality(o)
        q = qd["q"]
        rows.append({"key": k, "family": fam, "name": name, "order": o, "quality": q, "parts": qd, "fit": round(f[fam], 3),
                     "score": round(0.6 * f[fam] + 0.4 * q / 100, 4), "agreement": round(100 * agreement(cur, o))})
    for r in rows:
        r["reason"] = reason(r["key"], d, r["fit"])
    cur_parts = fs.quality(cur)
    current_q = cur_parts["q"]
    # "your order matches ...": one per family (its closest variant), only families that suit the layout, at most 2
    close: dict[str, dict] = {}
    for r in rows:
        if r["agreement"] >= 100 * MATCH_AGREEMENT and (f[r["family"]] >= 0.3 or r["family"] == "smooth"):
            if r["family"] not in close or r["agreement"] > close[r["family"]]["agreement"]:
                close[r["family"]] = r
    matches = [{"key": r["key"], "name": r["name"], "agreement": r["agreement"]}
               for r in sorted(close.values(), key=lambda r: (-r["agreement"], -r["score"], list(STRATEGIES).index(r["key"])))][:2]
    if key is not None:
        if key not in STRATEGIES:
            raise ValueError(f"unknown order '{key}'")
        return {"current": {"quality": current_q, "parts": cur_parts, "order": cur, "matches": matches},
                "options": [r | {"also": []} for r in rows if r["key"] == key],
                "descriptors": d}
    # each family's best variant: highest quality; ties: the table's reading order
    best: dict[str, dict] = {}
    for r in rows:
        b = best.get(r["family"])
        if b is None or r["quality"] > b["quality"] + 1e-9:
            best[r["family"]] = r
    ranked = sorted(best.values(), key=lambda r: (-r["score"], FAMILY_PRIORITY.index(r["family"])))
    options: list[dict] = []
    for r in ranked:  # merge strategies that give the same order into the better-ranked one
        same = next((o for o in options if o["order"] == r["order"]), None)
        if same is not None:
            if r["family"] == "smooth" or r["fit"] >= 0.5:
                same["also"].append(r["name"])
            continue
        options.append(r | {"also": []})
    for o in options:
        if any(a == "Smooth path" for a in o["also"]):
            o["reason"] += " It's also the smoothest path."
    options = [o for o in options if o["score"] >= MIN_SCORE][:top]
    return {"current": {"quality": current_q, "parts": cur_parts, "order": cur, "matches": matches}, "options": options,
            "descriptors": d}
