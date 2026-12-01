"""Starter Idea #2 planner: Zoom & Pan Detail Tour (plan 3.4 - 3.8, 3.11, 3.12).

For each chosen photo: pick 2-5 non-overlapping detail regions that survive the pixel budget,
order them along a short camera path, then build camera keys:

    D1 (slightly wide) --push-in dwell--> D1 --vwn move--> D2 (wide) --dwell--> D2 ... --vwn reveal--> full view --hold

Every segment is sampled exactly as the renderer will draw it and stretched until on-screen pan
speed and zoom rate stay under the configured limits. The result is a deterministic EditPlan.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from ..analyzers import rois as roi_an
from ..analyzers import vision_models as vm
from ..analyzers.photo_quality import ANALYZER as PHOTO_METRICS, VERSION as PHOTO_METRICS_VERSION
from ..core.config import StyleConfig, TourParams
from ..core.io import read_json, write_json
from ..core.overrides import Overrides, TourFrame, TourSpec
from ..core.schema import ROI, Asset, CameraKey, Dissolve, EditPlan, Matte, MediaIndex, MediaKind, PlanMeta, Transition, VideoItem
from ..core.workspace import Workspace
from ..ingest.proxies import ensure_photo_master
from ..renderers.camera import camera_frames, clamp_view, flow, motion_stats, vwn_length

STREAM = "detail_tour"
View = tuple[float, float, float]  # cx, cy, w (source px)


@dataclass
class PhotoTour:
    asset: Asset
    details: list[dict]
    rejected: list[dict] = field(default_factory=list)
    rank: float = 0.0
    mode: str = "fill"  # reveal framing: fill | blurfill
    spec: TourSpec | None = None


# --- selection ----------------------------------------------------------------------
def _z(values: list[float]) -> list[float]:
    if len(values) < 2:
        return [0.0] * len(values)
    mu = sum(values) / len(values)
    sd = math.sqrt(sum((v - mu) ** 2 for v in values) / len(values)) or 1.0
    return [(v - mu) / sd for v in values]


def user_frame(asset: Asset, frame: TourFrame, master_w: int, out_w: int, aspect: float, tp: TourParams,
               master_gray=None) -> dict:
    """A user-chosen frame (any shape), viewed through the smallest output-aspect view that contains it, and
    measured against the sharpness budget. `frame_box` keeps the frame as drawn when its shape differs from the
    video's; `needs_pad` marks a view larger than the photo allows (padding past the photo's edges).

    Never rejected: below-budget frames are flagged (`below_budget`) with `fix_box`, the narrowest view
    around the same centre that would be within budget. Whether to fix or keep is the user's call."""
    img_w, img_h = float(asset.width), float(asset.height)
    m_per_src = master_w / img_w
    fit_w = min(img_w, img_h * aspect)
    x0, y0, x1, y1 = map(float, frame.box)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    view_w = max(x1 - x0, (y1 - y0) * aspect)
    free = abs((x1 - x0) / max(1.0, y1 - y0) / aspect - 1) > 0.02  # drawn in a shape other than the video's
    needs_pad = view_w > fit_w + 1
    if needs_pad:  # e.g. a full-height tower in a landscape video from a portrait photo: pad past the edges
        box = [cx - view_w / 2, cy - view_w / aspect / 2, cx + view_w / 2, cy + view_w / aspect / 2]
    else:
        box = list(roi_an.shape_box(cx, cy, view_w, aspect, img_w, img_h) or (0, 0, fit_w, fit_w / aspect))
    bw = box[2] - box[0]
    k = 1.0
    if master_gray is not None:
        measured = (x0, y0, x1, y1) if free else box  # the detail that will be on screen
        mx0, my0, mx1, my1 = (max(0, int(v * m_per_src)) for v in measured)
        crop = master_gray[my0:my1, mx0:mx1]
        if crop.size:
            k = roi_an.effective_factor(crop, tp.effective_retention)
    r_eff = (box[2] - box[0]) * m_per_src / k / out_w
    below = r_eff < tp.min_native_ratio - 1e-9
    fix = None
    if below:
        need = min(fit_w, tp.min_native_ratio * out_w * k / m_per_src * 1.001)
        if free:  # widen the frame as drawn (same shape, same centre) until its view is sharp
            f = need / bw
            hw, hh = (x1 - x0) * f / 2, (y1 - y0) * f / 2
            fx0, fy0 = min(max(0.0, cx - hw), img_w - 2 * hw), min(max(0.0, cy - hh), img_h - 2 * hh)
            fix = [max(0.0, fx0), max(0.0, fy0), min(img_w, fx0 + 2 * hw), min(img_h, fy0 + 2 * hh)]
        else:
            fix = list(roi_an.shape_box(cx, cy, need, aspect, img_w, img_h) or box)
    c = {"box": [float(v) for v in box], "source": "user", "label": frame.label or "", "dwell_s": frame.dwell_s,
         "arrive": frame.arrive, "frame_box": [x0, y0, x1, y1] if free else None, "needs_pad": needs_pad,
         "keep_soft": frame.keep_soft, "k_eff": k, "r_eff": round(r_eff, 3), "zoom": round(fit_w / (box[2] - box[0]), 2),
         "below_budget": below, "fix_box": [float(v) for v in fix] if fix else None, "score": 0.0}
    c["view"] = (*_centre(c), box[2] - box[0])
    return c


def _dismissed(box, dismissed) -> bool:
    return any(roi_an.iou(box, d) >= 0.5 or _overlap_small(box, d) >= 0.6 for d in dismissed)


def director_candidates(asset: Asset, proposals: list[dict], master_w: int, aspect: float, tp: TourParams,
                        master_gray=None) -> list[dict]:
    """The AI director's proposals (tight boxes around subjects) as tour candidates: a video-shaped view around each
    subject, measured for real detail like any other candidate; the director's name and reason come along."""
    img_w, img_h = float(asset.width), float(asset.height)
    m_per_src = master_w / img_w
    out = []
    for rank, p in enumerate(proposals):
        x0, y0, x1, y1 = p["box"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        view = roi_an.shape_box(cx, cy, max(x1 - x0, (y1 - y0) * aspect) * 1.15, aspect, img_w, img_h)
        if not view:
            continue
        k = 1.0
        if master_gray is not None:
            crop = master_gray[max(0, int(view[1] * m_per_src)):int(view[3] * m_per_src), max(0, int(view[0] * m_per_src)):int(view[2] * m_per_src)]
            if crop.size:
                k = roi_an.effective_factor(crop, tp.effective_retention)
        out.append({"box": [float(v) for v in view], "source": "director", "label": p.get("name", ""), "why": p.get("why", ""),
                    "rank": rank, "subject_box": list(p["box"]), "k_eff": k})
    return out


def spec_params(tp: TourParams, spec: TourSpec | None) -> TourParams:
    """The tour params for one photo under its Tour Studio spec: speed scales every move limit, and the
    spec's seconds-per-frame replace the style's."""
    if spec is None or (spec.speed == 1.0 and spec.dwell_s is None and spec.reveal_s is None):
        return tp
    k = spec.speed
    return tp.model_copy(update={"move_rate": tp.move_rate * k, "max_pan_speed": tp.max_pan_speed * k,
                                 "max_zoom_rate": tp.max_zoom_rate * k, "dwell_s": tp.dwell_s if spec.dwell_s is None else spec.dwell_s,
                                 "reveal_s": spec.reveal_s or tp.reveal_s / k,
                                 # a long reveal also rests longer on the whole photo
                                 "end_hold_s": max(tp.end_hold_s, 0.4 * spec.reveal_s) if spec.reveal_s else tp.end_hold_s})


def select_details(asset: Asset, cands: list[dict], master_w: int, out_w: int, aspect: float, tp: TourParams,
                   override_boxes: list | None = None, *, spec: TourSpec | None = None,
                   master_gray=None) -> tuple[list[dict], list[dict]]:
    """Return (selected, rejected-with-reason). Boxes are source px; views are (cx, cy, w).

    With a Tour Studio `spec`: manual = the user's frames only; assist = the user's frames, then AI
    details for free slots (up to n_details), avoiding them and dismissed suggestions; auto = AI only
    (still avoiding dismissed suggestions). User frames come first, in the user's order."""
    if override_boxes and spec is None:  # legacy `roi:` override
        spec = TourSpec(mode="manual", order="auto", frames=[TourFrame(box=tuple(map(int, b))) for b in override_boxes])
    img_w, img_h = float(asset.width), float(asset.height)
    m_per_src = master_w / img_w
    fit_w = min(img_w, img_h * aspect)
    diag = math.hypot(img_w, img_h)

    user = [user_frame(asset, f, master_w, out_w, aspect, tp, master_gray) for f in spec.frames] \
        if spec and spec.mode != "auto" else []
    if spec and spec.mode == "manual":
        return user, []
    dismissed = list(spec.dismissed) if spec else []
    if spec is not None and spec.ai_close:  # the user asked for denser suggestions: relax the spacing rules
        tp = tp.model_copy(update={"max_iou": max(tp.max_iou, 0.5), "max_overlap_small": max(tp.max_overlap_small, 0.75),
                                   "min_center_dist": min(tp.min_center_dist, 0.05)})

    pool = [dict(c) for c in cands if c.get("k_eff")]
    for k in tp.weights:  # a candidate without a measurement (the AI director's) counts as average, not as zero
        known = [c[k] for c in pool if k in c]
        avg = sum(known) / len(known) if known else 0.0
        for c in pool:
            c.setdefault(k, avg)
    metrics = {k: _z([c[k] for c in pool]) for k in tp.weights}
    for i, c in enumerate(pool):
        bonus = 0.0
        if c["source"] == "florence":  # a detected object is worth a visit; a person or animal even more
            is_subject = str(c.get("label", "")).lower() in {s.lower() for s in tp.subject_labels}
            bonus = tp.subject_bonus if is_subject else tp.detector_bonus
        elif c["source"] == "director":  # the vision-language model's picks, in its order of preference
            bonus = max(0.0, tp.director_bonus - 0.05 * c.get("rank", 0))
        c["score"] = round(sum(tp.weights[k] * metrics[k][i] for k in tp.weights) + bonus, 4)
    pool.sort(key=lambda c: (-c["score"], c["box"]))

    from ..analyzers.director import BANDS, band_of

    def size(c: dict) -> str:
        return band_of(c["box"][2] - c["box"][0], asset, aspect)

    # close, medium and wide take turns, best of each first, so the tour leads up to the reveal in steps
    groups = {band: [c for c in pool if size(c) == band] for band in BANDS}
    turn = {id(c): k for g in groups.values() for k, c in enumerate(g)}
    pool.sort(key=lambda c: (turn[id(c)], list(BANDS).index(size(c))))

    selected: list[dict] = list(user)
    rejected: list[dict] = []
    if spec is not None and spec.ai_frames is not None:  # the user chose how many AI frames to add
        target = len(user) + spec.ai_frames if spec.mode != "auto" else max(1, spec.ai_frames)
    else:
        target = max(tp.n_details, len(user))
    for c in pool:
        x0, y0, x1, y1 = c["box"]
        bw = x1 - x0
        # A *detected* subject smaller than the pixel budget allows is not dropped: the view grows around it
        # (same centre, less zoom); small subjects such as a person or a bird are often the best details.
        # Generic windows are not grown: their scores describe the small crop, and larger windows exist anyway.
        min_bw = tp.min_native_ratio * out_w * c["k_eff"] / m_per_src
        if bw < min_bw and c["source"] in ("florence", "director"):
            grown = roi_an.shape_box((x0 + x1) / 2, (y0 + y1) / 2, min_bw * 1.001, aspect, img_w, img_h)
            if grown:
                c["box"], c["grown_from"] = list(grown), round(bw, 1)
                x0, y0, x1, y1 = c["box"]
                bw = x1 - x0
        c["r_eff"] = round(bw * m_per_src / c["k_eff"] / out_w, 3)
        c["zoom"] = round(fit_w / bw, 2)
        reason = None
        if _dismissed(c["box"], dismissed):
            reason = "dismissed"
        elif c["r_eff"] < tp.min_native_ratio:
            reason = "low_resolution"
        elif c["zoom"] < tp.min_zoom:
            reason = "too_wide"
        # a wide frame around a close one isn't a repeat of it: nesting and nearness only count within a size
        elif any(roi_an.iou(c["box"], s["box"]) >= tp.max_iou or (
                size(s) == size(c) and _overlap_small(c["box"], s["box"]) >= tp.max_overlap_small) for s in selected):
            reason = "overlaps"
        elif any(size(s) == size(c) and math.dist(_centre(c), _centre(s)) < tp.min_center_dist * diag for s in selected):
            reason = "too_close"
        if reason is None and len(selected) < target:
            c["view"] = (*_centre(c), bw)
            selected.append(c)
        else:
            rejected.append({**c, "reason": reason or "not_needed"})
    return selected, rejected


def _overlap_small(a, b) -> float:
    """Intersection over the smaller box: 1.0 when one view sits entirely inside the other."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix * iy / small if small > 0 else 0.0


def _centre(c: dict) -> tuple[float, float]:
    x0, y0, x1, y1 = c["box"]
    return ((x0 + x1) / 2, (y0 + y1) / 2)


def full_view(asset: Asset, aspect: float, mode: str, details: list[dict]) -> View:
    img_w, img_h = float(asset.width), float(asset.height)
    if mode == "blurfill":
        return (img_w / 2, img_h / 2, max(img_w, img_h * aspect))
    w = min(img_w, img_h * aspect)
    h = w / aspect
    # when the output crops the photo, keep the crop where the details are
    cx = sum(d["view"][0] for d in details) / len(details) if details else img_w / 2
    cy = sum(d["view"][1] for d in details) / len(details) if details else img_h / 2
    return (min(max(cx, w / 2), img_w - w / 2), min(max(cy, h / 2), img_h - h / 2), w)


def order_with_spec(details: list[dict], full: View, spec: TourSpec | None, rho: float) -> list[dict]:
    """order: keep -> the user's frames in their order, then any AI additions along the shortest path
    from the last of them; order: auto (or no user frames) -> the shortest path through everything."""
    users = [d for d in details if d["source"] == "user"]
    if spec is None or spec.order != "keep" or not users:
        return order_details(details, full, rho)
    rest = [d for d in details if d["source"] != "user"]
    out, cur = list(users), users[-1]
    while rest:
        nxt = min(rest, key=lambda d: (vwn_length(cur["view"], d["view"], rho), d["box"]))
        out.append(nxt)
        rest.remove(nxt)
        cur = nxt
    return out


def order_details(details: list[dict], full: View, rho: float) -> list[dict]:
    """Shortest van Wijk-Nuij path through all details, ending near the reveal; few direction flips.
    Exhaustive up to 7 details; beyond that, nearest-neighbour from the detail farthest from the reveal."""
    if len(details) > 7:
        start = max(details, key=lambda d: (vwn_length(d["view"], full, rho), d["box"]))
        out, rest = [start], [d for d in details if d is not start]
        while rest:
            nxt = min(rest, key=lambda d: (vwn_length(out[-1]["view"], d["view"], rho), d["box"]))
            out.append(nxt)
            rest.remove(nxt)
        return out
    best, best_cost = details, float("inf")
    for perm in itertools.permutations(details):
        cost = sum(vwn_length(a["view"], b["view"], rho) for a, b in zip(perm, perm[1:]))
        cost += 0.5 * vwn_length(perm[-1]["view"], full, rho)
        dx = [b["view"][0] - a["view"][0] for a, b in zip(perm, perm[1:])]
        cost += 0.3 * sum(1 for p, q in zip(dx, dx[1:]) if p * q < 0)
        key = (round(cost, 9), [d["box"] for d in perm])
        if key[0] < best_cost - 1e-9:
            best, best_cost = list(perm), key[0]
    return list(best)


# --- camera path -------------------------------------------------------------------------
def _fit_duration(start: View, end: View, ease: str, dur_s: float, asset: Asset, aspect: float, mode: str,
                  tp: TourParams, fps: int) -> float:
    """Stretch a segment until its peak pan speed and zoom rate are within limits."""
    for _ in range(6):
        n = max(2, round(dur_s * fps) + 1)
        keys = [CameraKey(f=0, cx=start[0], cy=start[1], w=start[2], ease="linear"),
                CameraKey(f=n - 1, cx=end[0], cy=end[1], w=end[2], ease=ease)]
        cam = camera_frames(keys, n, float(asset.width), float(asset.height), aspect, mode, tp.rho)
        st = motion_stats(cam, fps)
        factor = max(st["pan"] / tp.max_pan_speed, st["zoom"] / tp.max_zoom_rate)
        if factor <= 1.0:
            return dur_s
        dur_s *= factor * 1.03
    return dur_s


RAMP_S = 0.3


def _fit_flow(views: list[View], durs: list[float], fixed: list[bool], swoop: bool, asset: Asset, aspect: float, mode: str,
              tp: TourParams, fps: int) -> list[float]:
    """Stretch each part of a flowing move (see camera.flow) until its peak pan speed and zoom rate are within limits,
    and it takes at least RAMP_S to reach them (a short move between neighbours would jolt: nothing eases it any more)."""
    durs = list(durs)
    ramp = (tp.max_pan_speed + tp.max_zoom_rate) / RAMP_S
    for _ in range(16):
        n = [max(2, round(s * fps)) for s in durs]
        cam = clamp_view(_flow(views, n, swoop, asset, aspect, tp, fps), float(asset.width), float(asset.height), aspect, mode)
        v = np.hypot(*np.diff(cam[:, :2], axis=0).T) / cam[:-1, 2] + np.abs(np.diff(np.log(cam[:, 2])))
        jolt = np.abs(np.diff(v)) * fps * fps
        worst, f = 1.0, 0
        for k, c in enumerate(n):
            st = motion_stats(cam[f:f + c + 1], fps)
            part = jolt[f:f + c - 2]  # within this part: the next one may be a reveal of fixed length
            f += c
            factor = max(st["pan"] / tp.max_pan_speed, st["zoom"] / tp.max_zoom_rate, math.sqrt(part.max(initial=0.0) / ramp))
            if factor > 1.0 and not fixed[k]:
                durs[k] *= factor * 1.02
                worst = max(worst, factor)
        if worst <= 1.0:
            break
    return durs


def _flow(views: list[View], n: list[int], swoop: bool, asset: Asset, aspect: float, tp: TourParams, fps: int):
    return flow(views, n, fps, 0.6 * tp.max_pan_speed, swoop, tp.rho, min(float(asset.width), asset.height * aspect))


MIN_CUT_REST_S = 0.4  # with cuts each frame stays at least this long: shorter would be a flicker, not a dissolve


def build_camera(asset: Asset, details: list[dict], full: View, aspect: float, mode: str, tp: TourParams,
                 fps: int, duration_override: float | None = None, *, arrive: str = "push",
                 moves: str = "swoop", speed: float = 1.0, rests: list | None = None,
                 exact_reveal: bool = False) -> tuple[list[CameraKey], int]:
    """Camera keys through the details. At each frame the camera pushes in (arrives slightly wide and creeps in),
    holds still, or pulls back slightly (`arrive`, per frame or for the tour); between frames it swoops (van
    Wijk-Nuij: zooms out while travelling) or glides (straight, smooth)."""
    def wide(v: View) -> View:
        return (v[0], v[1], v[2] * (1 + tp.drift))

    def rest(d: dict) -> float:  # a user frame may set its own; 0 = pass through
        s = tp.dwell_s if d.get("dwell_s") is None else d["dwell_s"]
        return max(s, MIN_CUT_REST_S) if moves == "cut" else s

    def ends(d: dict) -> tuple[View, View]:  # (where the camera arrives, where the dwell ends)
        how = d.get("arrive") or arrive
        v = d["view"]
        if rest(d) == 0:  # no time to push in or pull back
            return (v, v)
        return (v, v) if how == "hold" else (v, wide(v)) if how == "pull" else (wide(v), v)

    move_ease = "smootherstep" if moves in ("glide", "cut") else "vwn"
    segments: list[tuple[View, str, float]] = []  # (target, ease, seconds)
    rest_of: dict[int, int] = {}  # segment index -> detail index, for the dwell segments
    start = ends(details[0])[0]
    if tp.establishing_s > 0:
        start = full
        segments.append((full, "linear", tp.establishing_s))
        segments.append((ends(details[0])[0], move_ease, vwn_length(full, ends(details[0])[0], tp.rho) / tp.move_rate))
    prev = start
    for i, d in enumerate(details):
        arrive_at, dwell_end = ends(d)
        if i > 0 and moves == "cut":  # jump (the renderer dissolves): no travel to show where the frames are
            segments.append((arrive_at, "hold", 1 / fps))
        elif i > 0:
            segments.append((arrive_at, move_ease, max(1.2 / speed, vwn_length(prev, arrive_at, tp.rho) / tp.move_rate)))
        rest_of[len(segments)] = i
        segments.append((dwell_end, "linear", rest(d)))
        prev = dwell_end
    reveal_at = len(segments)  # a reveal length the user set is exact: the speed limits don't stretch it
    segments.append((full, move_ease, tp.reveal_s if exact_reveal else max(tp.reveal_s, vwn_length(prev, full, tp.rho) / tp.move_rate)))
    # a slow creep in, except when the whole photo is on screen: creeping would cut its edges again
    whole = full[2] >= 0.99 * max(float(asset.width), asset.height * aspect)
    segments.append(((full[0], full[1], full[2] * (1.0 if whole else 0.985)), "linear", tp.end_hold_s))

    # moves with no rest between them become one flowing move: {first segment: (its moves, their start view)}
    flows: dict[int, tuple[list[int], View]] = {}
    si, cur = 0, start
    while si < len(segments):
        if segments[si][1] == move_ease and moves != "cut":
            run = [si]
            while run[-1] + 2 < len(segments) and segments[run[-1] + 1][2] == 0 and run[-1] + 1 in rest_of \
                    and segments[run[-1] + 2][1] == move_ease:
                run.append(run[-1] + 2)
            if len(run) > 1:
                flows[si] = (run, cur)
            cur, si = segments[run[-1]][0], run[-1] + 1
        else:
            cur, si = segments[si][0], si + 1
    in_flow = {k for first, (run, _) in flows.items() for k in range(first, run[-1] + 1)}
    flow_durs: dict[int, float] = {}
    for run, view in flows.values():
        durs = _fit_flow([view, *(segments[k][0] for k in run)], [segments[k][2] for k in run],
                         [exact_reveal and k == reveal_at for k in run], move_ease == "vwn", asset, aspect, mode, tp, fps)
        flow_durs |= dict(zip(run, durs))

    fitted = []
    cur = start
    for si, (target, ease, dur) in enumerate(segments):
        fitted.append((target, ease, flow_durs.get(si, 0.0)) if si in in_flow else (target, ease, dur if ease == "hold" or (exact_reveal and si == reveal_at) else _fit_duration(cur, target, ease, dur, asset, aspect, mode, tp, fps)))
        cur = target
    if duration_override:
        total = sum(d for _, _, d in fitted)
        scale = duration_override / total
        if scale < 1:  # never speed past the limits: only allow slowing down
            scale = 1.0
        fitted = [(t, e, d if e == "hold" else d * scale) for t, e, d in fitted]  # (flowing moves too)

    keys = [CameraKey(f=0, cx=start[0], cy=start[1], w=start[2], ease="linear")]
    f = 0
    for si, (target, ease, dur) in enumerate(fitted):
        if si in flows:  # the whole flowing move, as one key per frame
            run, view = flows[si]
            n = [max(2, round(fitted[k][2] * fps)) for k in run]
            cam = _flow([view, *(fitted[k][0] for k in run)], n, move_ease == "vwn", asset, aspect, tp, fps)
            keys += [CameraKey(f=f + j, cx=round(float(c[0]), 3), cy=round(float(c[1]), 3), w=round(float(c[2]), 3), ease="linear")
                     for j, c in enumerate(cam) if j]
            at = f
            for k, c in zip(run, n):
                at += c
                if rests is not None and k + 1 in rest_of and k != run[-1]:
                    rests.append((rest_of[k + 1], at, at))
            f += sum(n)
        if si in in_flow:
            continue
        f0 = f
        f += max(1, round(dur * fps))
        keys.append(CameraKey(f=f, cx=round(target[0], 3), cy=round(target[1], 3), w=round(target[2], 3), ease=ease))
        if rests is not None and si in rest_of:
            rests.append((rest_of[si], f0, f))
    return keys, f + 1


# --- photo choice + plan ---------------------------------------------------------------------
def _reveal_mode(a: Asset, aspect: float, tp: TourParams, spec: TourSpec | None = None) -> str:
    """\"fill\" (crop to the output aspect) or \"blurfill\" (whole photo over a blurred or coloured background)."""
    want = {"crop": "crop", "blur": "blurfill", "colour": "blurfill"}.get(spec.reveal if spec else None, tp.reveal_mode)
    if want == "crop":
        return "fill"
    w, h = float(a.width), float(a.height)
    crop_w = min(w, h * aspect)
    kept = crop_w * (crop_w / aspect) / (w * h)  # share of the photo a full-aspect crop shows
    # a photo already in the video's shape (to within 1%) has nothing to pad: no hairline bars
    return "fill" if kept >= (tp.auto_crop_min_area if want == "auto" else 0.99) else "blurfill"


def _match(index: MediaIndex, names: list[str]) -> list[Asset]:
    out = []
    for n in names:
        key = n.replace("\\", "/").lower()
        hits = [a for a in index.assets if a.kind is MediaKind.image and
                (a.path.replace("\\", "/").lower() == key or Path(a.path).name.lower() == key or a.id.startswith(key))]
        if not hits:
            raise ValueError(f"photo '{n}' not found in the media index")
        out.append(hits[0])
    return out


def plan_detail_tour(ws: Workspace, style: StyleConfig, overrides: Overrides | None = None, *,
                     photos: list[str] | None = None, progress=lambda m: None) -> EditPlan:
    tp = style.tour
    overrides = overrides or Overrides()
    index = MediaIndex.model_validate(read_json(ws.assets_path))
    out_w, out_h = style.output_size()
    aspect = out_w / out_h
    cache = ws.cache()

    if photos:
        chosen = _match(index, photos)
    else:
        pool = [a for a in index.assets if a.kind is MediaKind.image and a.verdict == "keep"
                and not overrides.is_banned(a)]

        def prerank(a: Asset) -> float:
            m = cache.get(a.id, PHOTO_METRICS, PHOTO_METRICS_VERSION) or {}
            mine = 1000.0 if (s := overrides.tour_for(a)) and s.frames else 0.0  # photos you framed come first
            return mine + (a.width or 0) * (a.height or 0) / 1e6 + m.get("sharp_p90", 0) / 100

        chosen = sorted(pool, key=lambda a: (-prerank(a), a.path))[: max(6, 3 * tp.max_photos)]
    if not chosen:
        raise ValueError("no usable photos: run `ssshots analyze` and check the contact sheet")

    masters = {a.id: ensure_photo_master(cache, a, ws.input_dir / a.path) for a in chosen}
    need_ai = [a for a in chosen if not ((s := overrides.tour_for(a)) and s.mode == "manual")]
    cands = roi_an.compute_candidates([(a, masters[a.id]) for a in need_ai], cache, aspect,
                                      use_florence=tp.use_florence, retention=tp.effective_retention, progress=progress)
    from ..analyzers import director as director_an

    for a in chosen:
        s = overrides.tour_for(a)
        if s and s.director and (props := director_an.cached_proposals(cache, a.id, s.director)):
            with Image.open(masters[a.id]) as im:
                mw = im.width
            cands[a.id] = list(cands.get(a.id, [])) + director_candidates(a, props, mw, aspect, tp, _master_gray(masters[a.id]))
    tours: list[PhotoTour] = []
    for a in chosen:
        t = photo_tour(a, overrides.tour_for(a), cands.get(a.id, []), masters[a.id], out_w, aspect, tp)
        _write_rois(ws, a, t.details, t.rejected)
        if len(t.details) >= (1 if any(d["source"] == "user" for d in t.details) else 2):
            tours.append(t)
    if photos:
        order = {a.id: i for i, a in enumerate(chosen)}
        tours.sort(key=lambda t: order[t.asset.id])
    else:
        tours.sort(key=lambda t: (-t.rank, t.asset.path))
    tours = tours[: (len(photos) if photos else tp.max_photos)]
    if not tours:
        raise ValueError("no photo has 2+ detail regions within the pixel budget; try higher-resolution photos, "
                         "a lower output resolution, or --set tour.min_native_ratio=0.7")

    items: list[VideoItem] = []
    start = 0
    xfade = round(tp.crossfade_s * style.fps)
    for i, t in enumerate(tours):
        if i > 0:
            start -= xfade
        item, _ = tour_item(t, f"tour-{i}", start, xfade if i > 0 else 0, aspect, tp, style.fps,
                            overrides.duration.get(f"tour-{i}"))
        items.append(item)
        start += item.dur_f
    plan = EditPlan(meta=PlanMeta(stream=STREAM, input_dir=str(ws.input_dir), style_hash=style.hash(), seed=style.seed,
                                  fps=style.fps, width=out_w, height=out_h,
                                  models={"detector": vm.FLORENCE_ID if tp.use_florence else "none",
                                          "clip": f"{vm.CLIP_ARCH}/{vm.CLIP_WEIGHTS}", "rois": f"v{roi_an.VERSION}"},
                                  params={"rho": tp.rho, "min_native_ratio": tp.min_native_ratio}),
                    video_track=items)
    write_json(ws.stream_dir(STREAM) / "edit_plan.json", plan.model_dump(mode="json"))
    return plan


def _master_gray(master: Path):
    import cv2

    return cv2.imread(str(master), cv2.IMREAD_GRAYSCALE)


def photo_tour(a: Asset, spec: TourSpec | None, cands: list[dict], master: Path, out_w: int, aspect: float,
               tp: TourParams, master_gray=None) -> PhotoTour:
    """Selected/rejected details for one photo under its Tour Studio spec."""
    with Image.open(master) as im:
        master_w = im.width
    if master_gray is None and spec and spec.frames and spec.mode != "auto":
        master_gray = _master_gray(master)  # to measure each user frame's real detail (k_eff)
    sel, rej = select_details(a, cands, master_w, out_w, aspect, tp, spec=spec, master_gray=master_gray)
    rank = sum(d.get("interest", 0) + d.get("aesthetic", 0) for d in sel) / max(1, len(sel))
    mode = "blurfill" if any(d.get("needs_pad") for d in sel) else _reveal_mode(a, aspect, tp, spec)  # pad when a frame needs it
    return PhotoTour(a, sel, rej, rank, mode, spec)


def pad_colour(spec: TourSpec | None) -> str | None:
    """The colour past the photo's edges, or None for blur. The reveal's choice, else the same as around frames."""
    if spec is None:
        return None
    return spec.surround_colour if (spec.reveal or spec.surround) == "colour" else None


def tour_item(t: PhotoTour, item_id: str, start: int, xfade: int, aspect: float, tp: TourParams, fps: int,
              duration_override: float | None = None) -> tuple[VideoItem, list[dict]]:
    """The plan item (camera keys) for one photo tour, plus its details in visiting order."""
    tp = spec_params(tp, t.spec)
    full = full_view(t.asset, aspect, _reveal_mode(t.asset, aspect, tp, t.spec), t.details)  # padded frames don't pad the ending
    ordered = order_with_spec(t.details, full, t.spec, tp.rho)
    if not any(d["source"] == "user" for d in ordered):  # chosen automatically: close to wide, into the reveal
        from ..analyzers.director import BANDS, band_of

        ordered.sort(key=lambda d: list(BANDS).index(band_of(d["box"][2] - d["box"][0], t.asset, aspect)))
    rests: list = []
    keys, n = build_camera(t.asset, ordered, full, aspect, t.mode, tp, fps, duration_override, rests=rests,
                           arrive=t.spec.arrive if t.spec else "push", moves=t.spec.moves if t.spec else "swoop",
                           speed=t.spec.speed if t.spec else 1.0, exact_reveal=bool(t.spec and t.spec.reveal_s))
    mine = sum(d["source"] == "user" for d in ordered)
    soft = [i + 1 for i, d in enumerate(ordered) if d.get("below_budget")]
    labels = ", ".join(d.get("label") or (f"frame {i + 1}" if d["source"] == "user" else d["source"].split("@")[0])
                       for i, d in enumerate(ordered))
    how = (f"{mine} of yours ({t.spec.mode}, order {t.spec.order}); " if t.spec and mine else
           f"({t.spec.mode}); " if t.spec else "")
    reason = (f"detail tour of {Path(t.asset.path).name}: {len(ordered)} details ({labels}); {how}"
              f"max zoom {max(d['zoom'] for d in ordered):.1f}x; min source px per output px "
              f"{min(d['r_eff'] for d in ordered):.2f}"
              + (f"; frame(s) {', '.join(map(str, soft))} below the sharpness budget, kept as drawn" if soft else ""))
    dissolves = []
    if t.spec and t.spec.moves == "cut":
        dissolves = [Dissolve(f=f0, fade_f=max(1, min(round(0.5 * fps), (f1 - f0) // 2))) for i, f0, f1 in rests if i > 0]
    surround = t.spec.surround if t.spec else "photo"
    mattes = []
    if surround != "photo":  # cover what's outside each free-shape frame while the camera rests on it
        for i, f0, f1 in rests:
            if ordered[i].get("frame_box") and f1 - f0 > 2:  # a frame only passed through: a cover would just blink
                fade = max(1, min(round(0.4 * fps), (f1 - f0) // 3))
                if dissolves:  # covered from its first frame, so the dissolve never shows what's around it
                    f0, fade = max(0, f0 - 1), 1
                mattes.append(Matte(f0=f0, f1=f1, fade_f=fade, box=tuple(round(v, 1) for v in ordered[i]["frame_box"]),
                                    style=surround, colour=t.spec.surround_colour))
    item = VideoItem(id=item_id, src=t.asset.id, kind="photo", start_f=start, dur_f=n, framing=t.mode, camera=keys,
                     mattes=mattes, dissolves=dissolves, fill_colour=pad_colour(t.spec),
                     transition_in=Transition(kind="xfade", dur_f=xfade) if xfade else Transition(), reason=reason,
                     scores={"rank": round(t.rank, 3), "min_r_eff": min(d["r_eff"] for d in ordered),
                             "user_frames": mine, "below_budget": len(soft)})
    return item, ordered


def _write_rois(ws: Workspace, a: Asset, sel: list[dict], rej: list[dict]) -> None:
    rois = []
    for c, verdict in [(c, "keep") for c in sel] + [(c, "reject") for c in rej[:30]]:
        x0, y0, x1, y1 = (int(round(v)) for v in c["box"])
        rois.append(ROI(asset_id=a.id, box=(max(0, x0), max(0, y0), x1, y1), label=c.get("label"),
                        scores={k: c[k] for k in ("score", "detail", "saliency", "interest", "aesthetic", "r_eff", "zoom")
                                if isinstance(c.get(k), (int, float))},
                        max_safe_scale=c.get("zoom"), verdict=verdict,
                        reasons=[] if verdict == "keep" else [c.get("reason", "")]).model_dump(mode="json"))
    write_json(ws.index_dir / "rois" / f"{a.id}.json", rois)
