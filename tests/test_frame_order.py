"""Deterministic frame orders for detail tours (PLAN_005): strategies, path quality, determinism."""

from __future__ import annotations

import math
import random

import pytest

from ssshots.streams.frame_order import STRATEGIES, FrameSet, agreement, match, order_by

W, H = 6000, 4000


def box(cx, cy, s):
    """A 16:9-ish frame of width s centred at (cx, cy)."""
    return (cx - s / 2, cy - s * 0.28, cx + s / 2, cy + s * 0.28)


ROW = [box(800 + i * 1100, 2000, 600) for i in range(5)]                      # left to right, one line
RING = [box(3000 + 1500 * math.cos(a), 2000 + 1500 * math.sin(a), 500) for a in [k * 2 * math.pi / 7 for k in range(7)]]
NESTED = [box(3000, 2000, s) for s in (400, 900, 1700, 3000)]                 # each inside the next
SCATTER = [box(x, y, s) for x, y, s in [(900, 700, 600), (4800, 900, 700), (2600, 3300, 500), (5200, 3200, 650),
                                        (1500, 2600, 550), (3700, 1600, 600)]]
LAYOUTS = {"row": ROW, "ring": RING, "nested": NESTED, "scatter": SCATTER}


def boxes_in(order, frames):
    return [frames[i] for i in order]


def test_sweeps_follow_their_direction():
    fs = FrameSet(ROW, W, H)
    assert fs.sweep((1, 0)) == [0, 1, 2, 3, 4] and fs.sweep((-1, 0)) == [4, 3, 2, 1, 0]
    col = [box(3000, 500 + i * 800, 500) for i in range(4)]
    assert order_by("sweep_tb", col, W, H) == [0, 1, 2, 3] and order_by("sweep_bt", col, W, H) == [3, 2, 1, 0]
    diag = [box(500 + i * 1000, 500 + i * 700, 400) for i in range(5)]
    assert order_by("sweep_tl_br", diag, W, H) == [0, 1, 2, 3, 4] and order_by("sweep_br_tl", diag, W, H) == [4, 3, 2, 1, 0]
    assert order_by("sweep_axis", diag, W, H) == [0, 1, 2, 3, 4]               # the main axis starts at the top-left end
    anti = [box(5500 - i * 1000, 500 + i * 700, 400) for i in range(5)]
    assert order_by("sweep_tr_bl", anti, W, H) == [0, 1, 2, 3, 4] and order_by("sweep_bl_tr", anti, W, H) == [4, 3, 2, 1, 0]


def test_zoom_out_orbit_spiral_coverage():
    assert order_by("zoom_out", NESTED, W, H) == [0, 1, 2, 3]                 # smallest to largest
    cw = order_by("orbit_cw", RING, W, H)
    assert sorted(cw) == list(range(7)) and order_by("orbit_ccw", RING, W, H) == cw[::-1]
    steps = [(cw[(k + 1) % 7] - cw[k]) % 7 for k in range(6)]
    assert set(steps) == {1}                                                    # neighbour to neighbour, once round
    gap_ring = [RING[i] for i in (0, 1, 2, 3, 4)]                               # five of seven: a gap between 4 and 0
    assert order_by("orbit_cw", gap_ring, W, H) == [0, 1, 2, 3, 4]              # starts after the gap, never wraps back
    spiral = [box(3000, 2000, 300)] + [box(3000 + r * math.cos(a), 2000 + r * math.sin(a), 300 + r / 4)
                                        for r, a in [(700, 0.0), (900, 1.6), (1100, 3.1), (1300, 4.7), (1600, 0.8), (1800, 2.4)]]
    so = order_by("spiral_out", spiral, W, H)
    assert so[0] == 0 and so.index(1) < so.index(5) and so.index(2) < so.index(6)  # from the centre outwards
    cov = order_by("coverage", NESTED, W, H)
    assert cov[0] == 3                                                          # the largest frame first


def test_smooth_path_is_short_and_never_crosses():
    for frames in LAYOUTS.values():
        fs = FrameSet(frames, W, H)
        o = fs.smooth()
        assert sorted(o) == list(range(len(frames))) and fs.crossings(o) == 0
        assert fs.travel(o) <= min(fs.travel(v[2](fs)) for v in STRATEGIES.values()) + 1e-6
    big = [box(500 + (i * 977) % 5000, 400 + (i * 613) % 3200, 300 + (i * 131) % 500) for i in range(14)]  # beyond the exact search
    fs = FrameSet(big, W, H)
    assert fs.crossings(fs.smooth()) == 0


def test_path_quality():
    fs = FrameSet(ROW, W, H)
    straight, zigzag = fs.quality([0, 1, 2, 3, 4]), fs.quality([0, 4, 1, 3, 2])
    assert straight["q"] > 90 and zigzag["q"] < straight["q"] - 30 and zigzag["B"] > 0 and zigzag["T"] > 1.5
    crossing = FrameSet(RING, W, H)
    assert crossing.quality([0, 3, 1, 4, 2, 5, 6])["X"] > 0
    assert crossing.quality([0, 3, 1, 4, 2, 5, 6])["q"] < crossing.quality(crossing.orbit())["q"]
    assert fs.quality([2, 0])["q"] == 100.0 and fs.quality([])["q"] == 100.0  # one or two frames: nothing to judge
    ring = FrameSet(RING, W, H)
    assert ring.quality(ring.orbit())["B"] == 0                                 # circling isn't "doubling back"


@pytest.mark.parametrize("name", list(LAYOUTS))
def test_same_input_same_order_and_shuffle_invariant(name):
    frames = LAYOUTS[name]
    base = {k: boxes_in(v[2](FrameSet(frames, W, H)), frames) for k, v in STRATEGIES.items()}
    again = {k: boxes_in(v[2](FrameSet(frames, W, H)), frames) for k, v in STRATEGIES.items()}
    assert base == again
    for seed in range(12):
        idx = list(range(len(frames)))
        random.Random(seed).shuffle(idx)
        shuffled = [frames[i] for i in idx]
        got = {k: boxes_in(v[2](FrameSet(shuffled, W, H)), shuffled) for k, v in STRATEGIES.items()}
        assert got == base, [k for k in base if got[k] != base[k]]


def test_identical_boxes_and_edge_cases():
    same = [box(1000, 1000, 400)] * 3
    for k in STRATEGIES:
        assert sorted(order_by(k, same, W, H)) == [0, 1, 2]
    assert order_by("smooth", [box(1000, 1000, 400)], W, H) == [0] and order_by("orbit_cw", [], W, H) == []
    with pytest.raises(ValueError):
        order_by("random", ROW, W, H)


# --- O2: the matcher -------------------------------------------------------------------------------------------------
SPIRAL = [box(3000, 2000, 300)] + [box(3000 + r * math.cos(a), 2000 + r * math.sin(a), 300 + r / 2)
                                    for r, a in [(600, 0.0), (800, 1.6), (1000, 3.1), (1200, 4.7), (1500, 0.8), (1700, 2.4)]]


@pytest.mark.parametrize("name,family", [("row", "sweep"), ("ring", "orbit"), ("nested", "zoom_out"), ("scatter", "smooth")])
def test_known_layouts_rank_the_expected_strategy_first(name, family):
    m = match(LAYOUTS[name], W, H)
    assert m["options"][0]["family"] == family, [(o["key"], o["score"]) for o in m["options"]]
    assert 1 <= len(m["options"]) <= 3 and all(o["score"] >= 0.35 for o in m["options"])
    assert all(o["reason"] and o["reason"][0].isupper() for o in m["options"])          # plain words, a sentence
    assert len({tuple(o["order"]) for o in m["options"]}) == len(m["options"])            # no two options alike


def test_spiral_layout_and_reasons():
    m = match(SPIRAL, W, H)
    assert m["options"][0]["key"] == "spiral_out"
    row = match(ROW, W, H)["options"][0]
    assert row["key"] == "sweep_lr" and "Smooth path" in row["also"] and "smoothest" in row["reason"]
    assert "line" in row["reason"] and "ring" in match(RING, W, H)["options"][0]["reason"]
    assert "holds the last" in match(NESTED, W, H)["options"][0]["reason"]


def test_matcher_is_stable_and_shuffle_proof():
    for frames in [*LAYOUTS.values(), SPIRAL]:
        a, b = match(frames, W, H), match(frames, W, H)
        assert a == b
        idx = list(range(len(frames)))
        random.Random(7).shuffle(idx)
        shuffled = [frames[i] for i in idx]
        c = match(shuffled, W, H, current=[idx.index(k) for k in range(len(frames))])  # the same current order
        assert [o["key"] for o in c["options"]] == [o["key"] for o in a["options"]]
        assert [boxes_in(o["order"], shuffled) for o in c["options"]] == [boxes_in(o["order"], frames) for o in a["options"]]
        assert c["current"]["quality"] == a["current"]["quality"]


def test_your_order_and_single_strategy():
    m = match(ROW, W, H, current=[0, 1, 2, 3, 4])
    assert m["current"]["quality"] > 90 and m["current"]["matches"][0]["key"] == "sweep_lr"
    assert len(m["current"]["matches"]) <= 2                                            # not every tie listed
    zig = match(ROW, W, H, current=[0, 4, 1, 3, 2])
    assert zig["current"]["quality"] < 60 and zig["current"]["matches"] == []
    assert agreement([0, 1, 2], [0, 1, 2]) == 1.0 and agreement([0, 1, 2], [2, 1, 0]) == 0.0
    one = match(RING, W, H, key="orbit_ccw")
    assert [o["key"] for o in one["options"]] == ["orbit_ccw"] and one["options"][0]["order"] == FrameSet(RING, W, H).orbit(False)
    with pytest.raises(ValueError):
        match(RING, W, H, key="nope")
    assert match([box(1000, 1000, 400)], W, H)["current"]["quality"] == 100.0
