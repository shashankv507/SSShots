"""Sync a detail tour to a music track (PLAN_004 I4): the camera arrives at and leaves every detail on a beat.

The anchors are the moments the camera starts or stops moving (the edges of every hold), plus each item's start and
end. Each anchor moves to the nearest beat, by at most half a beat and never squeezing a gap below half its length;
the frames between anchors are stretched or squeezed in proportion (camera keys, mattes, dissolves, item lengths),
so the moves keep their shape and only their timing changes. The track's start is the downbeat (among its first
ones) that needs the least moving. The track goes into the plan as its music, so the normal renderer mixes it and
normalises the loudness (-14 LUFS).
"""

from __future__ import annotations

import copy
from pathlib import Path

import numpy as np

MAX_STARTS = 8  # candidate starting downbeats (the first ones)
MIN_GAP = 0.5   # an anchor gap may shrink to this share of its length at most


def anchors(plan: dict) -> list[int]:
    """Absolute timeline frames where the camera starts or stops moving, and item edges (sorted, unique)."""
    out = {0}
    for it in plan["video_track"]:
        s = it["start_f"]
        out.add(s)
        out.add(s + it["dur_f"])
        keys = it.get("camera") or []
        for k0, k1 in zip(keys, keys[1:]):
            if all(abs(k0[x] - k1[x]) < 0.5 for x in ("cx", "cy", "w")):  # a hold: its two edges
                out.add(s + k0["f"])
                out.add(s + k1["f"])
    return sorted(out)


def snap(points: list[int], beats_f: np.ndarray, half_beat_f: float) -> list[float]:
    """Each point to its nearest beat, within half a beat, keeping order and at least MIN_GAP of every gap."""
    new = [float(points[0])]
    for prev, p in zip(points, points[1:]):
        floor = new[-1] + max(1.0, MIN_GAP * (p - prev))
        cand = beats_f[(np.abs(beats_f - p) <= half_beat_f) & (beats_f >= floor)]
        new.append(float(cand[np.argmin(np.abs(cand - p))]) if len(cand) else max(float(p), floor))
    return new


def plan_offset(points: list[int], beats_s: list[float], downbeats_s: list[float], fps: int) -> tuple[float, list[float], float]:
    """(music start in the track, snapped points, total shift in frames) for the best of the first downbeats."""
    beats = np.asarray(beats_s, float)
    half = 0.5 * float(np.median(np.diff(beats))) * fps if len(beats) > 2 else fps / 4
    best = None
    for start in (list(downbeats_s[:MAX_STARTS]) or [0.0]):
        bf = (beats[beats >= start - 1e-6] - start) * fps
        new = snap(points, bf, half)
        # a moment left off a beat (no beat near it, e.g. past the track's end) costs more than any allowed move
        off = sum(1 for n in new[1:] if not len(bf) or float(np.min(np.abs(bf - n))) > 0.5)
        cost = float(sum(abs(n - p) for n, p in zip(new, points))) + off * 2 * half
        if best is None or cost < best[2]:
            best = (float(start), new, cost)
    return best


def retime(plan: dict, old: list[int], new: list[float]) -> dict:
    """The plan with every frame number mapped through the piecewise-linear old -> new anchor map."""
    m = lambda t: float(np.interp(t, old, new))  # noqa: E731
    out = copy.deepcopy(plan)
    for it in out["video_track"]:
        s0 = it["start_f"]
        s = round(m(s0))
        rel = lambda f: round(m(s0 + f)) - s  # noqa: E731,B023
        it["start_f"] = s
        last = -1
        for k in it.get("camera") or []:
            f = max(rel(k["f"]), last + 1 if last >= 0 else 0)
            k["f"], last = f, f
        it["dur_f"] = max(rel(it["dur_f"]), last if last > 0 else 1)
        for mt in it.get("mattes") or []:
            mt["f0"], mt["f1"] = rel(mt["f0"]), max(rel(mt["f1"]), rel(mt["f0"]) + 1)
        for d in it.get("dissolves") or []:
            d["f"] = max(1, rel(d["f"]))
    return out


def sync(plan: dict, track: Path, music: dict, *, fade_in_s: float = 0.4, fade_out_s: float = 2.0) -> tuple[dict, dict]:
    """(synced plan with the track as its music, report). `music` is `analyzers.music.analyze_music`'s result."""
    fps = int(plan["meta"]["fps"])
    pts = anchors(plan)
    start, new, _ = plan_offset(pts, music["beats"], music["downbeats"], fps)
    out = retime(plan, pts, new)
    total = max(it["start_f"] + it["dur_f"] for it in out["video_track"])
    avail = int((music["duration_s"] - start) * fps)
    beats = np.asarray(music["beats"], float)
    on = [abs(float(np.min(np.abs((beats - start) * fps - f)))) <= 1.0 if len(beats) else False for f in new]
    out["audio_tracks"] = [{
        "id": "music", "role": "music", "src": str(track), "start_f": 0, "dur_f": max(1, min(total, avail)),
        "src_in_s": round(start, 4), "gain_db": 0.0, "fade_in_f": max(1, round(fade_in_s * fps)),
        "fade_out_f": max(1, round(fade_out_s * fps)), "gain_env": [],
        "reason": f"music {music['tempo_bpm']:.0f} bpm from {start:.2f}s; tour synced: {sum(on)}/{len(on)} moments on a beat"}]
    params = out["meta"].setdefault("params", {})
    params.update(audio_mode="music", target_lufs=params.get("target_lufs", -14.0))
    shifts = [round((n - p) / fps * 1000) for n, p in zip(new, pts)]
    report = {"start_s": round(start, 3), "anchors": len(pts), "on_beat": int(sum(on)), "max_shift_ms": max(map(abs, shifts), default=0),
              "seconds_before": round(max(p for p in pts) / fps, 2), "seconds_after": round(total / fps, 2),
              "anchor_frames": [round(n, 2) for n in new], "music_shorter": avail < total}
    return out, report
