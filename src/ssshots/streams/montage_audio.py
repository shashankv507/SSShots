"""Montage sound planning (plan 5.1, 5.2, 5.4, 5.5). Pure functions over the selection and timeline.

- speech-safe spans: slide a clip inside its quality window so neither cut falls inside speech
- beat snapping: move cut points onto music beats (downbeats at moment changes) within limits
- audio items: clip sound with J/L-cuts inside a moment, music with a deterministic gain envelope
  (lower under clip sound in "mixed" mode, lower still under speech or featured ambience)
Everything is written into the EditPlan, so a person can inspect or override any of it.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..core.config import AudioParams
from ..core.schema import AudioItem, VideoItem

Seg = tuple[float, float]


# --- speech-safe cuts ----------------------------------------------------------------
def inside_speech(t: float, speech: Sequence[Seg], guard: float) -> bool:
    return any(a - guard < t < b + guard for a, b in speech)


def safe_span(t0: float, t1: float, win0: float, win1: float, speech: Sequence[Seg], guard: float,
              max_shift: float, step: float = 1 / 30) -> tuple[float, float] | None:
    """Shift [t0, t1] by the smallest amount (<= max_shift, staying inside [win0, win1]) so that
    neither end cuts through speech. None if impossible."""
    if not speech:
        return t0, t1
    n = int(max_shift / step + 1e-9)
    for k in range(n + 1):
        for s in ((0.0,) if k == 0 else (k * step, -k * step)):
            a, b = t0 + s, t1 + s
            if a < win0 - 1e-9 or b > win1 + 1e-9:
                continue
            if not inside_speech(a, speech, guard) and not inside_speech(b, speech, guard):
                return round(a, 4), round(b, 4)
    return None


# --- beat snapping -----------------------------------------------------------------------
@dataclass
class Shot:
    """What beat snapping needs to know about one selected shot (times in seconds)."""
    kind: str  # clip | photo
    dur: float
    moment: int
    t0: float = 0.0  # source span (clips)
    t1: float = 0.0
    win1: float = math.inf  # end of the clip's quality window: a cut can't move past it
    speech: tuple[Seg, ...] = ()


def snap_to_beats(shots: list[Shot], beats: Sequence[float], downbeats: Sequence[float], ap: AudioParams,
                  min_dur: float = 1.5) -> dict:
    """Adjust shot durations in place so cuts land on beats. Returns stats.

    `beats`/`downbeats` are on the montage timeline (music start = 0). A cut before a new moment
    prefers a downbeat. Clips may only move their end (inside the window, never into speech)."""
    b = np.asarray(beats, dtype=float)
    db = np.asarray(downbeats, dtype=float)
    t, snapped = 0.0, 0
    for i, s in enumerate(shots[:-1]):
        cut = t + s.dur
        tol = ap.photo_beat_snap_s if s.kind == "photo" else ap.beat_snap_s
        options = []
        if shots[i + 1].moment != s.moment and len(db):  # a new moment starts on the bar
            options.append((db, ap.photo_downbeat_snap_s if s.kind == "photo" else tol))
        options.append((b, tol))
        moved = False
        for grid, reach in options:
            if not len(grid):
                continue
            for target in sorted(grid[np.abs(grid - cut) <= reach], key=lambda x: abs(x - cut)):
                d = float(target - cut)
                new_dur = s.dur + d
                if new_dur < min_dur:
                    continue
                if s.kind == "clip":
                    end = s.t1 + d
                    if end > s.win1 + 1e-9 or inside_speech(end, s.speech, ap.speech_guard_s):
                        continue
                    s.t1 = round(end, 4)
                s.dur = round(new_dur, 4)
                moved = True
                break
            if moved:
                break
        snapped += moved
        t += s.dur
    return {"cuts": max(0, len(shots) - 1), "snapped": snapped}


# --- audio items ----------------------------------------------------------------------------
@dataclass
class ClipSound:
    """Sound facts for one video item (index-aligned with the plan's video track)."""
    has_audio: bool
    interest: float = 0.0
    speech: tuple[Seg, ...] = ()  # source seconds


def sync_items(video: list[VideoItem], sounds: list[ClipSound], moments: list[int], ap: AudioParams,
               fps: int, durations: dict[str, float]) -> list[AudioItem]:
    """Clip sound under each clip. Inside a moment, cuts between two clips with sound alternate
    J-cuts (next sound starts early) and L-cuts (previous sound runs on); elsewhere short fades."""
    jl = max(1, round(ap.jl_cut_s * fps))
    min_f = max(1, math.ceil(ap.min_fade_ms / 1000 * fps))
    items: dict[int, AudioItem] = {}
    for i, (v, snd) in enumerate(zip(video, sounds)):
        if v.kind != "clip" or not snd.has_audio:
            continue
        fade = max(min_f, v.transition_in.dur_f)
        span = (v.src_in_s, v.src_in_s + v.dur_f / fps)
        has_speech = any(a < span[1] and b > span[0] for a, b in snd.speech)
        # sound with nothing "featured" (waves, bells, laughter...) is turned down, but never speech:
        # the sound tagger doesn't count speech as ambience, and real talking clips scored as "dull"
        dull = snd.interest < ap.ambience_interest_min and not has_speech
        items[i] = AudioItem(id=f"a{i:03d}", role="sync", src=v.src, start_f=v.start_f, dur_f=v.dur_f,
                             src_in_s=v.src_in_s, fade_in_f=fade, fade_out_f=min_f,
                             gain_db=ap.dull_sync_gain_db if dull else 0.0,
                             reason="clip sound" + (" (speech)" if has_speech else
                                                    f" (dull, {ap.dull_sync_gain_db:+.0f} dB)" if dull else ""))
    if items:  # the montage's last sound fades out with the music instead of stopping on one frame
        last = max(items)
        end = max(x.start_f + x.dur_f for x in video)
        if items[last].start_f + items[last].dur_f >= end - 1:
            items[last].fade_out_f = max(items[last].fade_out_f,
                                         min(items[last].dur_f, round(ap.music_fade_out_s * fps)))
    pair = 0
    for i in range(len(video) - 1):
        a, b = items.get(i), items.get(i + 1)
        if a is None or b is None or moments[i] != moments[i + 1] or video[i + 1].transition_in.kind != "cut":
            if a is not None and i + 1 < len(video) and video[i + 1].transition_in.kind == "xfade":
                a.fade_out_f = max(a.fade_out_f, video[i + 1].transition_in.dur_f)
            continue
        src_dur_a = durations.get(a.src, math.inf)
        if pair % 2 == 0 and b.src_in_s - jl / fps >= 0:  # J-cut: hear the next place before seeing it
            b.start_f -= jl
            b.dur_f += jl
            b.src_in_s = round(b.src_in_s - jl / fps, 4)
            b.fade_in_f, a.fade_out_f = jl, max(a.fade_out_f, jl)
            b.reason += " · J-cut"
        elif a.src_in_s + (a.dur_f + jl) / fps <= src_dur_a:  # L-cut: the previous place lingers
            a.dur_f += jl
            a.fade_out_f = jl
            b.fade_in_f = max(b.fade_in_f, jl)
            a.reason += " · L-cut"
        pair += 1
    return [items[k] for k in sorted(items)]


def music_envelope(video: list[VideoItem], sync: list[AudioItem], sounds: list[ClipSound], ap: AudioParams,
                   fps: int, total_f: int, mode: str) -> list[tuple[int, float]]:
    """Music gain breakpoints (frame, dB). 'music' mode: flat. 'mixed': music sits at
    music_gain_mixed_db under clip sound, dips further under speech or featured ambience, and is at
    full level over photos. Dips start `attack` early and recover over `release`."""
    if mode != "mixed" or not sync:
        return [(0, 0.0), (total_f, 0.0)]
    target = np.zeros(total_f + 1)
    for i, (v, snd) in enumerate(zip(video, sounds)):
        if v.kind != "clip" or not snd.has_audio:
            continue
        lo, hi = max(0, v.start_f), min(total_f, v.start_f + v.dur_f)
        level = ap.music_gain_mixed_db + (ap.duck_ambience_db if snd.interest >= ap.ambience_interest_min else 0.0)
        target[lo:hi] = np.minimum(target[lo:hi], level)
        for s0, s1 in snd.speech:  # speech: source seconds -> timeline frames
            f0 = v.start_f + round((s0 - v.src_in_s) * fps)
            f1 = v.start_f + round((s1 - v.src_in_s) * fps)
            f0, f1 = max(lo, f0), min(hi, f1)
            if f1 > f0:
                target[f0:f1] = np.minimum(target[f0:f1], ap.music_gain_mixed_db + ap.duck_speech_db)
    attack = max(1, round(ap.duck_attack_ms / 1000 * fps))
    release = max(1, round(ap.duck_release_ms / 1000 * fps))
    pts: list[tuple[int, float]] = [(0, float(target[0]))]
    for f in range(1, total_f + 1):
        if target[f] == target[f - 1]:
            continue
        lo_v, hi_v = float(target[f - 1]), float(target[f])
        if hi_v < lo_v:  # duck: start early so the dip is complete when the sound begins
            pts += [(max(pts[-1][0], f - attack), lo_v), (f, hi_v)]
        else:  # recover after the sound ends
            pts += [(f, lo_v), (min(total_f, f + release), hi_v)]
    pts.append((total_f, float(target[total_f])))
    clean: list[tuple[int, float]] = []
    for f, g in sorted(pts, key=lambda p: p[0]):
        if clean and clean[-1][0] == f:
            clean[-1] = (f, g)
        else:
            clean.append((f, round(g, 2)))
    return clean


def music_item(path: str, music: dict, total_f: int, fps: int, ap: AudioParams, envelope: list[tuple[int, float]],
               music_in_s: float) -> AudioItem:
    available_f = int((music["duration_s"] - music_in_s) * fps)
    dur = max(1, min(total_f, available_f))
    return AudioItem(id="music", role="music", src=path, start_f=0, dur_f=dur, src_in_s=round(music_in_s, 4),
                     fade_in_f=max(1, round(ap.music_fade_in_s * fps)),
                     fade_out_f=max(1, round(ap.music_fade_out_s * fps)), gain_env=envelope,
                     reason=f"music {music['tempo_bpm']:.0f} bpm from {music_in_s:.2f}s (first downbeat)"
                            + ("" if available_f >= total_f else " · shorter than the montage"))
