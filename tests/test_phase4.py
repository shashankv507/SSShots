"""Phase 4: Smart Montage selection logic, clip segments, frame-exact assembly, end to end."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from ssshots.core.config import load_style
from ssshots.core.ffmpeg import FrameWriter, ffprobe_json
from ssshots.core.schema import GPS, Asset, CameraKey, EditPlan, MediaKind, PlanMeta, Transition, VideoItem
from ssshots.renderers.render_plan import _assemble
from ssshots.renderers.segments import render_clip
from ssshots.streams import smart_montage as sm

T0 = datetime(2026, 5, 23, 6, 0, tzinfo=timezone.utc)


def _unit(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=512).astype(np.float32)
    return v / np.linalg.norm(v)


def _asset(i: int, kind=MediaKind.video, device="cam-a", gps=None) -> Asset:
    return Asset(id=f"{i:032x}", path=f"f{i}.{'mp4' if kind is MediaKind.video else 'jpg'}", kind=kind, size=1,
                 ext=".mp4", width=1920, height=1080, device_id=device, time_utc=T0, time_confidence=1.0, gps=gps)


def _clip(i: int, t_min: float, quality=0.5, emb_seed=None, t0=0.0, t1=5.0, asset=None, moment=0) -> sm.Cand:
    a = asset or _asset(i)
    return sm.Cand(key=f"{a.id}@{t0}", asset=a, kind="clip", t0=t0, t1=t1, time=T0 + timedelta(minutes=t_min),
                   emb=_unit(emb_seed if emb_seed is not None else i), quality=quality, moment=moment,
                   scores={"steady": 1.0, "sharp_rel": 1.0})


def _photo(i: int, t_min: float, quality=0.5, moment=0) -> sm.Cand:
    a = _asset(i, MediaKind.image)
    return sm.Cand(key=a.id, asset=a, kind="photo", time=T0 + timedelta(minutes=t_min), emb=_unit(i),
                   quality=quality, moment=moment)


# --- time --------------------------------------------------------------------------------------
def test_clock_offset_recovered_from_matching_shots():
    items = [("phone", T0 + timedelta(minutes=k), _unit(k)) for k in range(6)]  # reference: most media
    items += [("cam", T0 + timedelta(minutes=k) - timedelta(hours=3, seconds=20), _unit(k)) for k in range(4)]
    assert sm.estimate_clock_offsets(items) == {"cam": pytest.approx(3 * 3600 + 20, abs=1)}


def test_clock_offset_rejected_when_pairs_disagree_or_single_device():
    items = [("phone", T0 + timedelta(minutes=k), _unit(k)) for k in range(6)]
    items += [("cam", T0 + timedelta(minutes=k * 17), _unit(k)) for k in range(4)]  # inconsistent differences
    assert sm.estimate_clock_offsets(items) == {}
    assert sm.estimate_clock_offsets(items[:6]) == {}


def test_moments_split_on_time_gap_and_distance():
    near, far = GPS(lat=12.9, lon=77.5), GPS(lat=13.1, lon=77.5)  # ~22 km apart
    cs = [_clip(1, 0), _clip(2, 5), _clip(3, 60), _clip(4, 62)]
    cs[2].asset, cs[3].asset = _asset(3, gps=near), _asset(4, gps=far)
    assert sm.assign_moments(cs, gap_min=20, gps_m=500) == 3
    assert [c.moment for c in cs] == [0, 0, 1, 2]


# --- selection -----------------------------------------------------------------------------------
def _style(**kv):
    return load_style(overrides={"target_duration_s": 20, "pacing": "medium", **kv})


def test_near_duplicates_are_not_both_selected():
    cs = [_clip(1, 0, 0.9, emb_seed=7), _clip(2, 1, 0.8, emb_seed=7), *[_clip(i, i, 0.1) for i in range(3, 12)]]
    picked = sm.select(cs, _style(), 1)
    assert not ({cs[0].key, cs[1].key} <= {p.key for p in picked})


def test_duration_photo_rules_and_clip_spacing():
    style = _style(**{"montage.max_photo_ratio": 0.35})
    photos = [_photo(100 + i, i, quality=2.0) for i in range(12)]  # photos look better than every clip
    a = _asset(50)
    same_clip = [_clip(50, 0.1 * k, 0.6, emb_seed=500 + k, t0=k * 1.0, t1=k * 1.0 + 4, asset=a) for k in range(10)]
    clips = [_clip(i, i + 0.5, 0.3) for i in range(12)]
    picked = sm.select([*photos, *same_clip, *clips], style, 1)
    total = sum(p.dur_s for p in picked)
    assert total == pytest.approx(20, rel=0.05)
    ordered = sorted(picked, key=lambda c: (c.time, c.key))
    run = max_run = 0
    for c in ordered:
        run = run + 1 if c.kind == "photo" else 0
        max_run = max(max_run, run)
    assert max_run <= 2
    n_photos = sum(c.kind == "photo" for c in picked)
    assert n_photos <= int(0.35 * 20 / sm.PACING_SHOT_S["medium"])
    from_a = sorted((c for c in picked if c.asset.id == a.id), key=lambda c: c.t0)
    assert len(from_a) <= 2
    assert all(b.t0 - x.t1 >= 3.0 - 1e-6 for x, b in zip(from_a, from_a[1:]))


def test_every_moment_gets_screen_time():
    big = [_clip(i, i, 0.9, moment=0) for i in range(20)]  # a long, great first moment
    small = [_clip(100 + i, 300 + i, 0.0, moment=1) for i in range(4)]  # a short, average second one
    picked = sm.select([*big, *small], _style(), 2)
    assert {c.moment for c in picked} == {0, 1}


def test_clip_framing():
    style = _style(framing="blurfill")
    assert sm.clip_framing(_asset(1), 16 / 9, style) == "fill"
    portrait = _asset(2).model_copy(update={"width": 1080, "height": 1920})
    assert sm.clip_framing(portrait, 16 / 9, style) == "blurfill"


# --- clip segments --------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def frames_of():
    import subprocess

    from ssshots.core.tools import require_tool

    def read(path: Path, w: int, h: int) -> np.ndarray:
        raw = subprocess.run([str(require_tool("ffmpeg")), "-v", "error", "-i", str(path), "-f", "rawvideo",
                              "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)

    return read


@pytest.mark.parametrize("name, framing, stabilize", [
    ("portrait.mp4", "blurfill", False), ("portrait.mp4", "letterbox", False), ("portrait.mp4", "smartcrop", False),
    ("hlg_hdr.mov", "fill", False), ("vfr.mkv", "fill", False), ("shaky.mp4", "fill", True),
    ("rotated_meta.mp4", "blurfill", False),
])
def test_render_clip(analyzed, tmp_path, frames_of, name, framing, stabilize):
    ws, _, by = analyzed
    a = by[name]
    cam = [CameraKey(f=0, cx=a.width / 2, cy=a.height / 3, w=a.width)] if framing == "smartcrop" else []
    item = VideoItem(id="c", src=a.id, kind="clip", start_f=0, dur_f=45, src_in_s=0.5, framing=framing,
                     camera=cam, stabilize=stabilize)
    out = tmp_path / "c.mp4"
    render_clip(a, ws.input_dir / a.path, item, 320, 180, 30, out, ws.cache_dir)
    s = ffprobe_json(out)["streams"][0]
    assert (s["width"], s["height"], int(s["nb_frames"])) == (320, 180, 45)
    assert (s["color_primaries"], s["color_transfer"]) == ("bt709", "bt709")
    edge = frames_of(out, 320, 180)[20][:, :20].mean()
    if framing == "letterbox":
        assert edge < 25  # black bars, on request only
    else:
        assert edge > 40  # blurred fill / crop: never black bars


# --- assembly is frame-exact ------------------------------------------------------------------------
def test_assembly_frame_exact_at_any_dissolve_offset(tmp_path):
    """Regression: in microseconds frame 276 at 30 fps lands just before a 9.2 s xfade offset, which
    added a frame. Sweep offsets so float rounding can't sneak back in."""
    segs = {}

    def seg(n: int) -> Path:
        if n not in segs:
            p = tmp_path / f"s{n}.mp4"
            with FrameWriter(p, 32, 18, 30, tmp_path / "cache") as w:
                for _ in range(n):
                    w.write(np.full((18, 32, 3), 90, np.uint8))
            segs[n] = p
        return segs[n]

    class WS:
        cache_dir = tmp_path / "cache"

    for first in (266, 276, 277, 281, 299, 301, 333):
        spec = [(first + 12, 0), (40, 12), (31, 0)]
        items, start = [], 0
        for i, (d, x) in enumerate(spec):
            start -= x
            items.append(VideoItem(id=f"i{i}", src="x", kind="photo", start_f=start, dur_f=d,
                                   transition_in=Transition(kind="xfade", dur_f=x) if x else Transition()))
            start += d
        plan = EditPlan(meta=PlanMeta(stream="t", input_dir="x", style_hash="h", fps=30, width=32, height=18),
                        video_track=items)
        out = tmp_path / "o.mp4"
        _assemble(WS, plan, [seg(d) for d, _ in spec], out, 30)
        assert int(ffprobe_json(out)["streams"][0]["nb_frames"]) == plan.duration_f, first


# --- end to end --------------------------------------------------------------------------------------
def test_montage_end_to_end(analyzed, tmp_path):
    from ssshots.renderers.render_plan import render_plan

    ws, _, _ = analyzed
    # synthetic textures all look alike to CLIP (cosine 0.93-0.99), so duplicate filtering is off here;
    # it is covered by the unit tests above
    style = load_style(overrides={"target_duration_s": 20, "montage.near_duplicate": 1.01})
    plan = sm.plan_smart_montage(ws, style)
    kinds = {i.kind for i in plan.video_track}
    assert kinds == {"clip", "photo"}
    shown = plan.duration_f / plan.meta.fps
    assert shown == pytest.approx(20, rel=0.06)
    starts = [i.start_f for i in plan.video_track]
    assert starts == sorted(starts) and starts[0] == 0
    for a, b in zip(plan.video_track, plan.video_track[1:]):  # contiguous, overlapping only by the dissolve
        assert b.start_f == a.start_f + a.dur_f - b.transition_in.dur_f
    out = tmp_path / "m.mp4"
    render_plan(ws, plan, out, height=180)
    s = ffprobe_json(out)["streams"][0]
    assert int(s["nb_frames"]) == plan.duration_f and s["height"] == 180
    log = (ws.out_dir / "logs" / "smart_montage.jsonl").read_text(encoding="utf-8")
    assert '"verdict":"select"' in log.replace(" ", "")


def test_dissolve_pre_roll_stays_inside_the_approved_window():
    """Regression: a dissolve pulled 0.4 s before the clip's approved window (e.g. the trimmed record-start)."""
    fps = 30
    # plenty of room before t0: pre-roll taken just before it
    assert sm.clip_source_start(5.0, 2.0, 9.0, 90 + 12, 12, fps) == pytest.approx(4.6)
    # t0 at the window start: shift later instead of reading rejected footage before win0
    assert sm.clip_source_start(2.0, 2.0, 9.0, 90 + 12, 12, fps) == pytest.approx(2.0)
    # never past the window end either
    s = sm.clip_source_start(6.0, 2.0, 9.0, 90 + 12, 12, fps)
    assert s + (90 + 12) / fps <= 9.0 + 1e-6
    # window too short for shot + dissolve: None (the planner then cuts instead)
    assert sm.clip_source_start(2.0, 2.0, 5.2, 90 + 12, 12, fps) is None
