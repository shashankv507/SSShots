"""Starter Idea #1 planner: Smart Mixed Montage (plan 4.2 - 4.7, 4.10).

1. Candidates: every kept video window (quality-filtered in Phase 2) and every kept photo.
2. Time: capture times corrected per device by matching near-identical shots across devices.
3. Moments: the timeline splits where the time gap or GPS jump is large.
4. Score: steadiness/sharpness for clips, CLIP aesthetic + "interest" for all (z-scored jointly).
5. Select greedily by maximal marginal relevance (quality vs. similarity to what is already in),
   with a per-moment quota so the whole trip is covered, under hard constraints:
   photo share, <= 2 photos in a row, spacing/count of windows from one clip, no near-duplicates.
6. Order chronologically; dissolve at moment changes, cut inside a moment; photos get a slow
   Ken Burns drift toward their salient region.
Deterministic for a given index + style + overrides.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

from ..analyzers.audio_tags import ensure_tags, window_interest
from ..analyzers.embeddings import Embedding, ensure_embeddings
from ..analyzers.music import analyze_music
from ..analyzers.rois import saliency_map
from ..core.config import StyleConfig
from ..core.io import read_json, write_json
from ..core.overrides import Overrides
from ..core.schema import (Asset, AudioItem, CameraKey, EditPlan, MediaIndex, MediaKind, PlanMeta, Transition,
                           VideoItem)
from ..core.workspace import Workspace
from ..ingest import proxies
from . import montage_audio as ma

STREAM = "smart_montage"
PACING_SHOT_S = {"calm": 3.5, "medium": 2.6, "energetic": 1.8}
LENGTH_PATTERN = (1.0, 1.25, 0.85, 1.1, 0.9, 1.35, 0.8, 1.05)  # deterministic rhythm around the mean


@dataclass
class Cand:
    key: str
    asset: Asset
    kind: str  # clip | photo
    t0: float = 0.0  # source seconds (clips): the shot span (selection centres it in the window)
    t1: float = 0.0
    win0: float = 0.0  # the quality window the span must stay inside
    win1: float = 0.0
    time: datetime | None = None  # corrected capture time of what is shown
    emb: np.ndarray = field(default_factory=lambda: np.zeros(512, np.float32))
    aesthetic: float = 0.0
    interest: float = 0.0
    scores: dict = field(default_factory=dict)
    quality: float = 0.0
    moment: int = 0
    dur_s: float = 0.0
    last_reason: str = "not_considered"


# --- time ------------------------------------------------------------------------------
def estimate_clock_offsets(items: list[tuple[str, datetime, np.ndarray]], *, min_sim: float = 0.9,
                           max_gap_s: float = 15 * 3600, min_pairs: int = 3, max_mad_s: float = 60) -> dict[str, float]:
    """Seconds to add to each device's clock so it agrees with the device that has the most media.

    Pairs of near-identical shots (CLIP cosine >= min_sim) from two devices were very likely taken
    at about the same moment; the median of their time differences is the clock offset, accepted
    only if the pairs agree (median absolute deviation <= max_mad_s). The search window spans any
    time-zone mistake (a camera left on home time), up to 15 h."""
    devices = Counter(d for d, _, _ in items if d)
    if len(devices) < 2:
        return {}
    ref = sorted(devices, key=lambda d: (-devices[d], d))[0]
    refs = [(t, e) for d, t, e in items if d == ref]
    offsets: dict[str, float] = {}
    for dev in sorted(devices):
        if dev == ref:
            continue
        diffs = []
        for d, t, e in items:
            if d != dev:
                continue
            best = max(refs, key=lambda r: float(r[1] @ e))
            if float(best[1] @ e) >= min_sim and abs((best[0] - t).total_seconds()) <= max_gap_s:
                diffs.append((best[0] - t).total_seconds())
        if len(diffs) >= min_pairs:
            med = float(np.median(diffs))
            if float(np.median(np.abs(np.asarray(diffs) - med))) <= max_mad_s:
                offsets[dev] = round(med, 1)
    return offsets


def _haversine_m(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a.lat, a.lon, b.lat, b.lon))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def assign_moments(cands: list[Cand], gap_min: float, gps_m: float) -> int:
    """Set `moment` on time-sorted candidates; returns the number of moments."""
    cands.sort(key=lambda c: (c.time, c.key))
    m = 0
    for prev, cur in zip(cands, cands[1:]):
        gap = (cur.time - prev.time).total_seconds() / 60
        far = prev.asset.gps and cur.asset.gps and _haversine_m(prev.asset.gps, cur.asset.gps) > gps_m
        if gap > gap_min or far:
            m += 1
        cur.moment = m
    return m + 1 if cands else 0


# --- scoring --------------------------------------------------------------------------------
def _z(vals: list[float]) -> list[float]:
    if len(vals) < 2:
        return [0.0] * len(vals)
    a = np.asarray(vals, dtype=float)
    sd = a.std() or 1.0
    return list((a - a.mean()) / sd)


def score_candidates(cands: list[Cand]) -> None:
    za, zi = _z([c.aesthetic for c in cands]), _z([c.interest for c in cands])
    for c, a, i in zip(cands, za, zi):
        look = 0.6 * a + 0.4 * i
        if c.kind == "clip":
            steady = c.scores.get("steady", 0.5)
            sharp = min(1.5, c.scores.get("sharp_rel", 1.0)) / 1.5
            motion = min(1.0, c.scores.get("subject_motion", 0.0) / 0.004)  # something happening
            sound = max(-1.0, min(1.0, c.scores.get("audio_interest", 0.0)))  # waves, bells, laughter ...
            c.quality = round(0.55 * look + 0.25 * (steady - 0.5) * 2 + 0.1 * (sharp - 0.5) * 2 + 0.1 * motion
                              + 0.15 * sound, 4)
        else:
            c.quality = round(look, 4)


# --- selection --------------------------------------------------------------------------------
@dataclass
class Selection:
    picked: list[Cand]
    rejected: list[Cand]
    offsets: dict[str, float]
    moments: int


def pinned(cands: list[Cand], overrides: Overrides) -> list[Cand]:
    """Candidates forced in by `overrides.yaml` pins: for each pin, the best window of the asset
    (or, for `id@t0-t1`, the window overlapping that range most), or the photo itself."""
    out: list[Cand] = []
    for pin in overrides.pins():
        mine = [c for c in cands if c.asset.id.startswith(pin.id_prefix)]
        if not mine:
            continue
        if pin.t0 is not None and pin.t1 is not None:
            def overlap(c: Cand) -> float:
                return min(c.win1, pin.t1) - max(c.win0, pin.t0)
            best = max(mine, key=lambda c: (overlap(c), c.quality))
            if best.kind == "clip" and overlap(best) > 0:
                best.t0, best.t1 = max(best.win0, pin.t0), min(best.win1, pin.t1)
        else:
            best = max(mine, key=lambda c: (c.quality, c.key))
        if best not in out:
            best.last_reason = "override:pin"
            out.append(best)
    return out


def select(cands: list[Cand], style: StyleConfig, n_moments: int, pins: list[Cand] | None = None) -> list[Cand]:
    mp = style.montage
    mean_len = PACING_SHOT_S[style.pacing]
    budget = style.target_duration_s
    expected_n = max(3, budget / mean_len)
    max_photos = max(1, int(mp.max_photo_ratio * expected_n))
    sizes = Counter(c.moment for c in cands)
    weight = {m: math.sqrt(n) for m, n in sizes.items()}
    quota = {m: budget * w / sum(weight.values()) for m, w in weight.items()}

    picked: list[Cand] = []
    used_s: Counter = Counter()
    total = 0.0
    for c in pins or []:  # the user's pins go in first, whatever the scores say
        c.dur_s = min(c.t1 - c.t0, 4.5) if c.kind == "clip" else _duration(c, len(picked), mean_len, style) or 3.0
        if c.kind == "clip":
            mid = (c.t0 + c.t1) / 2
            c.t0, c.t1 = round(mid - c.dur_s / 2, 3), round(mid + c.dur_s / 2, 3)
        picked.append(c)
        used_s[c.moment] += c.dur_s
        total += c.dur_s
    taken = {id(c) for c in picked}
    pool = sorted((c for c in cands if id(c) not in taken and not any(
        p.kind == "photo" and p.asset.id == c.asset.id for p in picked)), key=lambda c: c.key)
    photo_rules = True  # the photo share / run rules balance photos against clips ...
    while total < budget * 0.98 and pool:
        best, best_val = None, -math.inf
        for c in pool:
            c.last_reason = "outranked"  # unless a rule below blocks it this round
            dur = _duration(c, len(picked), mean_len, style)
            if dur is None:
                c.last_reason = "too_short"
                continue
            reason = _violates(c, dur, picked, max_photos if photo_rules else 10**9, mp.max_windows_per_clip,
                               photo_runs=photo_rules)
            if reason:
                c.last_reason = reason
                continue
            sim = max((float(c.emb @ p.emb) for p in picked), default=0.0)
            if sim >= mp.near_duplicate:
                c.last_reason = "near_duplicate"
                continue
            over = max(0.0, used_s[c.moment] + dur - quota[c.moment]) / max(quota[c.moment], 1e-6)
            # past its quota a moment only wins if no other moment has anything usable left
            val = mp.mmr_lambda * c.quality - (1 - mp.mmr_lambda) * sim * 3 - over - (2.0 if over > 0.15 else 0.0)
            if val > best_val + 1e-12:
                best, best_val = c, val
        if best is None:
            if photo_rules and any(c.kind == "photo" for c in pool):
                photo_rules = False  # ... so once clips run out, photos may fill the rest of the target
                continue
            break
        best.dur_s = _duration(best, len(picked), mean_len, style) or 0.0
        remaining = budget - total
        if best.dur_s > remaining:  # land on the target length (photos and clips), never below 1.5 s
            best.dur_s = round(max(remaining, min(best.dur_s, style.quality.window_min_s)), 3)
        if best.kind == "clip":  # centre the shot inside its window
            mid = (best.t0 + best.t1) / 2
            best.t0, best.t1 = round(mid - best.dur_s / 2, 3), round(mid + best.dur_s / 2, 3)
        picked.append(best)
        used_s[best.moment] += best.dur_s
        total += best.dur_s
        pool = [c for c in pool if c is not best and not (c.asset.id == best.asset.id and c.kind == "photo")]
    return picked


def _duration(c: Cand, i: int, mean_len: float, style: StyleConfig) -> float | None:
    rhythm = LENGTH_PATTERN[i % len(LENGTH_PATTERN)]
    if c.kind == "photo":
        return round(style.montage.photo_duration_s * mean_len / PACING_SHOT_S["medium"] * rhythm, 3)
    want = min(4.5, max(style.quality.window_min_s, mean_len * rhythm))
    have = c.t1 - c.t0
    return round(min(want, have), 3) if have >= style.quality.window_min_s else None


def _span(c: Cand, dur: float) -> tuple[float, float]:
    mid = (c.t0 + c.t1) / 2
    return mid - dur / 2, mid + dur / 2


def _violates(c: Cand, dur: float, picked: list[Cand], max_photos: int, max_per_clip: int, *,
              photo_runs: bool = True) -> str | None:
    if c.kind == "photo":
        if sum(p.kind == "photo" for p in picked) >= max_photos:
            return "photo_share"
        if not photo_runs:
            return None
        seq = sorted([*picked, c], key=lambda x: (x.time, x.key))
        run = best_run = 0
        for x in seq:
            run = run + 1 if x.kind == "photo" else 0
            best_run = max(best_run, run)
        if best_run > 2:
            return "three_photos_in_a_row"
        return None
    same = [p for p in picked if p.asset.id == c.asset.id and p.kind == "clip"]
    if len(same) >= max_per_clip:
        return "clip_already_used"
    a0, a1 = _span(c, dur)
    for p in same:
        if a0 < p.t1 + 3.0 and p.t0 < a1 + 3.0:
            return "too_close_to_used_window"
    return None


# --- building the plan ------------------------------------------------------------------------
def _photo_mode(a: Asset, aspect: float) -> str:
    w, h = float(a.width), float(a.height)
    crop_w = min(w, h * aspect)
    return "fill" if crop_w * crop_w / aspect / (w * h) >= 0.75 else "blurfill"


def _salient_point(cache, a: Asset) -> tuple[float, float]:
    """Centroid of the top 10% saliency of the photo proxy, in source display px."""
    p = proxies.photo_proxy_path(cache, a.id) if a.kind is MediaKind.image else None
    gray = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE) if p and p.exists() else None
    if gray is None:
        return a.width / 2, a.height / 2
    sal = saliency_map(gray)
    ys, xs = np.nonzero(sal >= np.percentile(sal, 90))
    s = a.width / gray.shape[1]
    return float(xs.mean() * s), float(ys.mean() * s)


def photo_drift(cache, a: Asset, aspect: float, mode: str, n: int, drift: float, zoom_in: bool) -> list[CameraKey]:
    w_img, h_img = float(a.width), float(a.height)
    full_w = min(w_img, h_img * aspect) if mode == "fill" else max(w_img, h_img * aspect)
    sx, sy = _salient_point(cache, a)
    wide = (w_img / 2 if mode == "blurfill" else sx, h_img / 2 if mode == "blurfill" else sy, full_w)
    tight_w = full_w * (1 - drift)
    tight = (wide[0] + (sx - wide[0]) * 0.5, wide[1] + (sy - wide[1]) * 0.5, tight_w)
    a_, b_ = (wide, tight) if zoom_in else (tight, wide)
    return [CameraKey(f=0, cx=round(a_[0], 2), cy=round(a_[1], 2), w=round(a_[2], 2), ease="linear"),
            CameraKey(f=n - 1, cx=round(b_[0], 2), cy=round(b_[1], 2), w=round(b_[2], 2), ease="linear")]


def clip_framing(a: Asset, aspect: float, style: StyleConfig) -> str:
    if abs((a.width / a.height) / aspect - 1) < 0.05:
        return "fill"
    return style.framing


def _load_windows(ws: Workspace, a: Asset) -> list[dict]:
    p = ws.index_dir / "windows" / f"{a.id}.json"
    return [w for w in read_json(p)["windows"] if w["verdict"] == "keep"] if p.exists() else []


def build_candidates(ws: Workspace, index: MediaIndex, overrides: Overrides, embs: dict[str, Embedding]) -> list[Cand]:
    cands: list[Cand] = []
    for a in index.assets:
        if a.verdict != "keep" or overrides.is_banned(a) or a.id not in embs or a.time_utc is None:
            continue
        e = embs[a.id]
        if a.kind is MediaKind.image:
            emb, aes, intr = e.window(0, 0)
            cands.append(Cand(key=a.id, asset=a, kind="photo", time=a.time_utc, emb=emb, aesthetic=aes, interest=intr))
            continue
        for w in _load_windows(ws, a):
            emb, aes, intr = e.window(w["t0"], w["t1"])
            origin = a.proxy_map.source_origin_s if a.proxy_map else 0.0
            cands.append(Cand(key=f"{a.id}@{w['t0']:.3f}", asset=a, kind="clip", t0=w["t0"], t1=w["t1"],
                              win0=w["t0"], win1=w["t1"],
                              time=a.time_utc + timedelta(seconds=w["t0"] - origin), emb=emb, aesthetic=aes,
                              interest=intr, scores=w["scores"]))
    return cands


def plan_smart_montage(ws: Workspace, style: StyleConfig, overrides: Overrides | None = None, *,
                       progress=lambda m: None) -> EditPlan:
    overrides = overrides or Overrides()
    index = MediaIndex.model_validate(read_json(ws.assets_path))
    cache = ws.cache()
    usable = [a for a in index.assets if a.verdict == "keep" and not overrides.is_banned(a)]
    embs = ensure_embeddings(usable, cache, progress)
    cands = build_candidates(ws, index, overrides, embs)
    if not cands:
        raise ValueError("no usable media: run `ssshots analyze` and check the contact sheet")

    # 2. per-device clock correction (photos and each video's first sample)
    items = [(c.asset.device_id or "", c.time, c.emb) for c in cands if (c.asset.time_confidence or 0) >= 0.4]
    offsets = estimate_clock_offsets(items)
    for c in cands:
        if c.asset.device_id in offsets:
            c.time = c.time + timedelta(seconds=offsets[c.asset.device_id])
    # photos with unreliable times sit next to their most similar clip (photo <-> video pairing)
    clips = [c for c in cands if c.kind == "clip" and (c.asset.time_confidence or 0) >= 0.4]
    for c in cands:
        if c.kind == "photo" and (c.asset.time_confidence or 0) < 0.4 and clips:
            mate = max(clips, key=lambda k: float(k.emb @ c.emb))
            c.time = mate.time + timedelta(milliseconds=1)

    # sound: ambient interest per clip window (PANNs), speech segments (VAD) per asset
    ap, audio_mode = style.audio, style.audio_mode
    sound_assets = [a for a in usable if a.kind is MediaKind.video and a.has_audio]
    audio_meta = {a.id: _audio_meta(ws, a) for a in sound_assets}
    tags = ensure_tags(sound_assets, cache, {k: v.get("origin_s", 0.0) for k, v in audio_meta.items()}, progress)
    for c in cands:
        if c.kind == "clip" and c.asset.id in tags:
            c.scores["audio_interest"] = round(window_interest(tags[c.asset.id], c.win0, c.win1), 4)

    # 3-5. moments, scores, selection
    n_moments = assign_moments(cands, style.montage.moment_gap_min, style.montage.moment_gps_m)
    score_candidates(cands)
    picked = select(cands, style, n_moments, pinned(cands, overrides))
    if not picked:
        raise ValueError("nothing could be selected; lower quality thresholds or add media")
    picked.sort(key=lambda c: (c.time, c.key))
    apply_order(picked, overrides.order)

    # 5.1 speech-safe cuts: slide each clip inside its window so no cut lands mid-sentence
    speech = {aid: tuple(tuple(s) for s in (m.get("speech") or [])) for aid, m in audio_meta.items()}
    speech_moved = 0
    for c in picked:
        if c.kind == "clip" and speech.get(c.asset.id):
            span = ma.safe_span(c.t0, c.t1, c.win0, c.win1, speech[c.asset.id], ap.speech_guard_s, ap.speech_shift_s)
            if span and span != (c.t0, c.t1):
                c.t0, c.t1 = span
                speech_moved += 1

    # 5.4 music + beat snapping
    music, music_in, snap_stats = None, 0.0, {}
    if style.music and audio_mode in ("music", "mixed"):
        music_path = Path(style.music) if Path(style.music).is_absolute() else ws.project_dir / style.music
        if not music_path.exists():
            raise ValueError(f"music file not found: {music_path}")
        music = analyze_music(music_path, cache)
        music["path"] = str(music_path)
        grid = music["downbeats"] or music["beats"]
        music_in = grid[0] if grid else 0.0
        shots = [ma.Shot(kind=c.kind, dur=c.dur_s, moment=c.moment, t0=c.t0, t1=c.t1, win1=c.win1,
                         speech=speech.get(c.asset.id, ())) for c in picked]
        snap_stats = ma.snap_to_beats(shots, [b - music_in for b in music["beats"] if b >= music_in],
                                      [b - music_in for b in music["downbeats"] if b >= music_in], ap)
        for c, s in zip(picked, shots):
            c.dur_s, c.t1 = s.dur, s.t1 if c.kind == "clip" else c.t1

    # 6. items; cut frames come from cumulative times, so rounding never accumulates past a beat
    out_w, out_h = style.output_size()
    aspect = out_w / out_h
    fps = style.fps
    xfade = round(style.montage.crossfade_s * fps)
    items: list[VideoItem] = []
    start = 0
    names = {a.id: Path(a.path).name for a in index.assets}
    ends = np.round(np.cumsum([c.dur_s for c in picked]) * fps).astype(int)
    for i, c in enumerate(picked):
        n = max(1, int(ends[i] - (ends[i - 1] if i else 0)))
        moment_change = i > 0 and c.moment != picked[i - 1].moment
        tr = Transition(kind="xfade", dur_f=xfade) if moment_change and xfade else Transition()
        src_in = 0.0
        if c.kind == "clip":
            # the dissolve needs `xfade` frames of pre-roll; take them from inside the approved window
            src_in = clip_source_start(c.t0, c.win0, c.win1, n + tr.dur_f, tr.dur_f, fps)
            if src_in is None:  # the window can't also hold the dissolve: cut instead of showing rejected footage
                tr = Transition()
                fallback = clip_source_start(c.t0, c.win0, c.win1, n, 0, fps)
                src_in = c.t0 if fallback is None else fallback
        if tr.kind == "xfade":
            start -= tr.dur_f
            n += tr.dur_f  # keep the shot's visible length despite the overlap
        why = (f"moment {c.moment + 1}/{n_moments} · {c.kind} {names[c.asset.id]}"
               + (f" {c.t0:.1f}-{c.t1:.1f}s" if c.kind == "clip" else "")
               + f" · quality {c.quality:+.2f} (aesthetic {c.aesthetic:.2f}"
               + (f", steady {c.scores.get('steady', 0):.2f}" if c.kind == "clip" else "") + ")")
        if c.kind == "photo":
            pmode = _photo_mode(c.asset, aspect)
            items.append(VideoItem(id=f"m{i:03d}", src=c.asset.id, kind="photo", start_f=start, dur_f=n, framing=pmode,
                                   camera=photo_drift(cache, c.asset, aspect, pmode, n, style.montage.photo_drift,
                                                      zoom_in=i % 2 == 0),
                                   transition_in=tr, reason=why, scores={"quality": c.quality, "moment": c.moment + 1}))
        else:
            framing = clip_framing(c.asset, aspect, style)
            cam = []
            if framing == "smartcrop":
                sx, sy = _clip_salient_point(cache, c.asset, c.t0, c.t1)
                cam = [CameraKey(f=0, cx=round(sx, 1), cy=round(sy, 1), w=min(c.asset.width, c.asset.height * aspect))]
            stab_crop = c.scores.get("stab_crop", 0.0)
            items.append(VideoItem(id=f"m{i:03d}", src=c.asset.id, kind="clip", start_f=start, dur_f=n,
                                   src_in_s=round(src_in, 3),
                                   framing=framing, camera=cam, transition_in=tr,
                                   stabilize=stab_crop > 0, stabilize_crop=round(stab_crop, 3),
                                   reason=why, scores={"quality": c.quality, "moment": c.moment + 1, **{k: c.scores[k] for k in
                                                                                ("steady", "jitter", "sway", "stab_crop", "sharp_rel") if k in c.scores}}))
        start += n

    # 5.2 / 5.5 audio items
    total_f = max(i.start_f + i.dur_f for i in items)
    sounds = [ma.ClipSound(has_audio=bool(c.kind == "clip" and c.asset.has_audio and c.asset.id in audio_meta
                                          and audio_mode != "music"),
                           interest=c.scores.get("audio_interest", 0.0), speech=speech.get(c.asset.id, ()))
              for c in picked]
    durations = {a.id: a.duration_s or math.inf for a in usable}
    audio: list[AudioItem] = []
    if audio_mode in ("sync", "mixed"):
        audio += ma.sync_items(items, sounds, [c.moment for c in picked], ap, fps, durations)
    if music is not None:
        env = ma.music_envelope(items, audio, sounds, ap, fps, total_f, audio_mode)
        audio.append(ma.music_item(music["path"], music, total_f, fps, ap, env, music_in))
    if not audio:
        progress("no sound: no clip has audio and no music was given (--set music=music/<file>)")

    plan = EditPlan(meta=PlanMeta(stream=STREAM, input_dir=str(ws.input_dir), style_hash=style.hash(), seed=style.seed,
                                  fps=fps, width=out_w, height=out_h,
                                  models={"clip": "ViT-B-32/openai", "embeddings": "v1",
                                          **({"audio_tags": "panns-cnn14"} if tags else {})},
                                  params={"target_s": style.target_duration_s, "pacing": style.pacing,
                                          "moments": n_moments, "rho": 1.42, "audio_mode": audio_mode,
                                          "target_lufs": ap.target_lufs, "true_peak_db": ap.true_peak_db,
                                          "loudness_range": ap.loudness_range, "speech_shifts": speech_moved,
                                          **({"music_bpm": music["tempo_bpm"], "beat_snapped_cuts":
                                              snap_stats.get("snapped", 0), "cuts": snap_stats.get("cuts", 0)}
                                             if music else {})}),
                    video_track=items, audio_tracks=audio)
    write_json(ws.stream_dir(STREAM) / "edit_plan.json", plan.model_dump(mode="json"))
    _log(ws, picked, cands, offsets)
    return plan


def apply_order(picked: list[Cand], order: list[str]) -> None:
    """`overrides.yaml` order: the listed files (id prefixes) take the slots their shots already occupy, in the
    listed sequence; every other shot stays where chronology put it. Several shots of one file keep their own order."""
    if not order:
        return

    def rank(c: Cand) -> int | None:
        return next((i for i, pref in enumerate(order) if c.asset.id.startswith(pref)), None)

    slots = [i for i, c in enumerate(picked) if rank(c) is not None]
    moved = sorted((picked[i] for i in slots), key=lambda c: (rank(c), c.time, c.key))
    for i, c in zip(slots, moved):
        picked[i] = c


def clip_source_start(t0: float, win0: float, win1: float, n_frames: int, pre_frames: int, fps: int) -> float | None:
    """Source start for a clip segment of `n_frames` that should show `t0` after `pre_frames` of pre-roll,
    kept inside the approved window [win0, win1] (shifted if needed). None if the window is too short."""
    need = n_frames / fps
    if win1 - win0 + 1e-6 < need:
        return None
    return round(min(max(t0 - pre_frames / fps, win0), win1 - need), 4)


def _audio_meta(ws: Workspace, a: Asset) -> dict:
    p = ws.index_dir / "audio" / f"{a.id}.json"
    return read_json(p) if p.exists() else {}


def _clip_salient_point(cache, a: Asset, t0: float, t1: float) -> tuple[float, float]:
    """Mean saliency centroid of proxy frames in [t0, t1], in source display px (static smart crop)."""
    cap = cv2.VideoCapture(str(proxies.video_proxy_path(cache, a.id)))
    fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    origin = a.proxy_map.source_origin_s if a.proxy_map else 0.0
    pts = []
    for t in np.linspace(t0, t1, 5):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int((t - origin) * fps))
        ok, frame = cap.read()
        if not ok:
            continue
        sal = saliency_map(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        ys, xs = np.nonzero(sal >= np.percentile(sal, 90))
        s = a.width / frame.shape[1]
        pts.append((xs.mean() * s, ys.mean() * s))
    cap.release()
    return tuple(np.mean(pts, axis=0)) if pts else (a.width / 2, a.height / 2)  # type: ignore[return-value]


def _log(ws: Workspace, picked: list[Cand], cands: list[Cand], offsets: dict[str, float]) -> None:
    chosen = {id(c) for c in picked}
    with ws.decision_log(STREAM) as log:
        for dev, off in offsets.items():
            log.record(STREAM, dev, "adjust", "clock_offset", seconds=off)
        for c in picked:
            log.record(STREAM, c.key, "select", f"moment_{c.moment}", quality=c.quality, dur_s=c.dur_s)
        runners_up = sorted((c for c in cands if id(c) not in chosen), key=lambda c: -c.quality)[:25]
        for c in runners_up:
            log.record(STREAM, c.key, "skip", c.last_reason, quality=c.quality)
