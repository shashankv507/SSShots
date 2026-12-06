"""PLAN_006: L1-optimal camera paths (analyzers/stabilize.py) and the shake verdict judged after stabilisation."""

from __future__ import annotations

import numpy as np
import pytest

from ssshots.analyzers import stabilize as st
from ssshots.analyzers.video_quality import COLS, C, evaluate_video
from ssshots.core.config import QualityParams
from ssshots.core.timebase import ProxyMap

FPS = 15


def _rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def _shake(n=150, amp=0.008, seed=0, pan=0.0):
    """Per-frame camera shifts (frame diagonals): random hand shake around a constant pan."""
    rng = np.random.default_rng(seed)
    pos = amp * rng.uniform(-1, 1, n) + pan * np.arange(n)
    return np.diff(pos, prepend=pos[0])


def _plan(dx, dy=None, crop=0.12, aspect=16 / 9):
    z = np.zeros(len(dx))
    return st.plan(dx, z if dy is None else dy, z, z, FPS, aspect, max_crop=crop)


def test_shake_is_removed_and_window_stays_in_frame():
    dx, dy = _shake(seed=1), _shake(seed=2)
    p = _plan(dx, dy)
    raw = np.stack([dx, dy, 0 * dx, 0 * dx], 1)
    before = _rms(st.wobble(raw, FPS, 0.15))
    after = _rms(st.wobble(p.motion, FPS, 0.15))
    assert 0 < p.crop <= 0.12 and after < before / 4
    assert st.needed_crop(p.B, 16 / 9) <= p.crop + 1e-6  # no frame shows past the source's edge


def test_smooth_pan_and_steady_footage_are_left_alone():
    assert _plan(np.full(150, 0.004)).crop == 0  # a steady pan: nothing to fix
    assert _plan(np.zeros(150)).crop == 0
    assert _plan(_shake(amp=0.0002)).crop == 0  # invisible shake is not worth a crop


def test_shake_on_a_pan_keeps_the_pan():
    dx = _shake(seed=3, pan=0.003)
    p = _plan(dx)
    assert p.crop > 0
    # the output still pans at the same speed: the camera's intention is kept
    assert np.mean(p.motion[10:-10, 0]) == pytest.approx(0.003 / (1 - p.crop), rel=0.25)


def test_portrait_uses_the_narrow_side_margin():
    p = _plan(_shake(seed=4, amp=0.004), aspect=9 / 16)
    assert p.crop > 0 and st.needed_crop(p.B, 9 / 16) <= p.crop + 1e-6


def test_off_switch():
    assert _plan(_shake(seed=5), crop=0).crop == 0


def test_pixel_warp_maps_the_output_into_the_frame():
    p = _plan(_shake(seed=6), _shake(seed=7))
    w, h = 1280, 720
    for b in p.B:
        m = st.pixel_warp(b, p.crop, w, h)
        corners = np.array([[0, 0, 1], [w, 0, 1], [w, h, 1], [0, h, 1]], float) @ m.T
        assert corners[:, 0].min() >= -1 and corners[:, 0].max() <= w + 1
        assert corners[:, 1].min() >= -1 and corners[:, 1].max() <= h + 1


def _metrics(dx, dy):
    m = np.zeros((len(dx), len(COLS)), np.float32)
    m[:, C["dx"]], m[:, C["dy"]] = dx, dy
    m[:, C["motion_ok"]] = 1.0
    m[:, C["sharp"]], m[:, C["luma"]], m[:, C["edges"]] = 300.0, 120.0, 0.05
    return m


def _pm(n):
    return ProxyMap(proxy_fps=str(FPS))


@pytest.mark.parametrize("amp, verdict", [(0.03, "keep"), (0.15, "reject")])
def test_verdict_is_judged_after_stabilisation(amp, verdict):
    """Shake the stabiliser can remove keeps a clip (stabilised, scored a little lower); shake bigger than its crop
    margin is still too_shaky. Without stabilisation the milder clip is rejected too."""
    n = 150
    m = _metrics(_shake(n, amp, seed=8), _shake(n, amp * 0.6, seed=9))
    r = evaluate_video("x", m, _pm(n), QualityParams())
    assert r["verdict"] == verdict, r["reasons"]
    off = evaluate_video("x", m, _pm(n), QualityParams(stabilize_max_crop=0))
    assert off["verdict"] == "reject" and off["reasons"] == ["too_shaky"]
    if verdict == "keep":
        w = max(r["windows"], key=lambda w: w["scores"]["steady"])["scores"]
        assert w["stab_crop"] > 0 and w["jitter"] < w["jitter_raw"] and w["steady"] < 1.0


def test_sway_lowers_steadiness_but_never_rejects():
    """Slow wandering (following people) is not shake: kept, but scored below a steady clip."""
    n = 150
    t = np.arange(n) / FPS
    pos = 0.06 * np.sin(2 * np.pi * 0.3 * t)  # +-6% of the diagonal, one swing every 3 s
    m = _metrics(np.diff(pos, prepend=pos[0]), np.zeros(n))
    r = evaluate_video("x", m, _pm(n), QualityParams(), aspect=9 / 16)
    steady = evaluate_video("x", _metrics(np.zeros(n), np.zeros(n)), _pm(n), QualityParams())
    assert r["verdict"] == "keep"
    best = max(w["scores"]["steady"] for w in r["windows"])
    assert best < max(w["scores"]["steady"] for w in steady["windows"])
