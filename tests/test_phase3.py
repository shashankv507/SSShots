"""Phase 3: camera maths, detail selection, frame renderer, colour pipeline, Detail Tour end to end."""

from __future__ import annotations

import math
import subprocess

import cv2
import numpy as np
import pytest

from ssshots.core.config import TourParams, load_style
from ssshots.core.ffmpeg import FrameWriter, ffprobe_json
from ssshots.core.schema import Asset, CameraKey, MediaKind
from ssshots.core.tools import require_tool
from ssshots.renderers import camera as cm
from ssshots.renderers.frames import PhotoFrameRenderer
from ssshots.analyzers.rois import iou as roi_iou
from ssshots.streams import detail_tour as dt

ID = "ab" * 16


# --- camera maths ------------------------------------------------------------------
@pytest.mark.parametrize("name", list(cm.EASES))
def test_eases_hit_endpoints(name):
    f = cm.EASES[name]
    assert f(1.0) == pytest.approx(1.0)
    if name != "hold":
        assert f(0.0) == pytest.approx(0.0)
        xs = [f(t / 100) for t in range(101)]
        assert all(b >= a - 1e-12 for a, b in zip(xs, xs[1:]))  # monotonic


def test_vwn_path_endpoints_and_zoom_out():
    p = cm.VWNPath((0, 0), 1000, (3000, 0), 800)
    assert p.at(0) == pytest.approx((0, 0, 1000))
    assert p.at(1) == pytest.approx((3000, 0, 800))
    assert max(p.at(t / 20)[2] for t in range(21)) > 2000  # far targets: zooms out on the way
    zoom = cm.VWNPath((5, 5), 1000, (5, 5), 250)
    assert zoom.at(1) == pytest.approx((5, 5, 250)) and zoom.length == pytest.approx(math.log(4) / cm.RHO)
    assert cm.vwn_length((0, 0, 100), (500, 0, 100)) == pytest.approx(cm.vwn_length((500, 0, 100), (0, 0, 100)))


def test_sample_and_clamp():
    keys = [CameraKey(f=0, cx=100, cy=100, w=200, ease="linear"), CameraKey(f=10, cx=900, cy=100, w=200, ease="linear")]
    cam = cm.sample(keys, 15)
    assert cam[0] == pytest.approx((100, 100, 200)) and cam[10] == pytest.approx((900, 100, 200))
    assert cam[14] == pytest.approx(cam[10])  # holds after the last key
    clamped = cm.clamp_view(np.array([[0.0, 0.0, 5000.0], [990.0, 10.0, 100.0]]), 1000, 750, 16 / 9, "fill")
    assert clamped[0, 2] == pytest.approx(1000) and clamped[0, 0] == pytest.approx(500)  # whole width, centred
    assert clamped[1, 0] == pytest.approx(950) and clamped[1, 1] == pytest.approx(100 / (16 / 9) / 2)
    blur = cm.clamp_view(np.array([[500.0, 375.0, 5000.0]]), 1000, 750, 16 / 9, "blurfill")
    assert blur[0, 2] == pytest.approx(750 * 16 / 9)  # whole photo visible, letterboxed


def test_motion_stats_linear_pan():
    cam = np.array([[100 + 10 * i, 100, 200] for i in range(31)], dtype=float)  # 10 px/frame, view 200 px
    st = cm.motion_stats(cam, 30)
    assert st["pan"] == pytest.approx(1.5) and st["zoom"] == pytest.approx(0)


# --- detail selection ---------------------------------------------------------------
def _asset(w=6000, h=4000) -> Asset:
    return Asset(id=ID, path="p.jpg", kind=MediaKind.image, size=1, ext=".jpg", width=w, height=h)


def _cand(x0, y0, bw, score, aspect=16 / 9, k=1.0) -> dict:
    return {"box": [x0, y0, x0 + bw, y0 + bw / aspect], "source": "window", "k_eff": k,
            "detail": score, "interest": score, "aesthetic": score, "saliency": score}


def test_select_details_budget_overlap_and_count():
    a, tp = _asset(), TourParams(n_details=3)
    cands = [
        _cand(100, 100, 2000, 5.0),  # best
        _cand(300, 200, 2000, 4.0),  # overlaps the best
        _cand(3500, 2000, 2000, 3.0),
        _cand(200, 2600, 900, 2.9),  # 900 px wide -> 0.47 px/px at 1080p: below budget
        _cand(3800, 200, 2000, 2.0, k=2.0),  # effective factor 2 -> below budget
        _cand(2400, 1200, 2000, 1.0),
        _cand(0, 0, 5800, 0.5),  # nearly the full frame: not a detail
    ]
    sel, rej = dt.select_details(a, cands, master_w=6000, out_w=1920, aspect=16 / 9, tp=tp)
    reasons = {tuple(r["box"][:2]): r["reason"] for r in rej}
    assert [s["box"][:2] for s in sel] == [[100, 100], [3500, 2000], [2400, 1200]]
    assert reasons[(300, 200)] == "overlaps"
    assert reasons[(200, 2600)] == "low_resolution" and reasons[(3800, 200)] == "low_resolution"
    assert reasons[(0, 0)] == "too_wide"
    assert all(s["r_eff"] >= tp.min_native_ratio for s in sel)


def test_select_details_override_boxes():
    sel, _ = dt.select_details(_asset(), [], 6000, 1920, 16 / 9, TourParams(), override_boxes=[[10, 10, 1010, 600]])
    (box,) = [s["box"] for s in sel]
    assert box[2] - box[0] == pytest.approx(1000 * 1.0) or box[3] - box[1] == pytest.approx(590)
    assert (box[2] - box[0]) / (box[3] - box[1]) == pytest.approx(16 / 9)


def test_order_details_avoids_ping_pong():
    def d(x):
        return {"box": [x, 0, x + 100, 56], "view": (x + 50, 28, 100)}

    full = (2000, 500, 4000)
    order = dt.order_details([d(3000), d(0), d(1500)], full, 1.2)
    xs = [o["view"][0] for o in order]
    assert xs == sorted(xs) or xs == sorted(xs, reverse=True)


def test_camera_path_respects_speed_limits():
    a, tp = _asset(), TourParams()
    details = [{"view": (1000, 800, 2000)}, {"view": (4800, 3000, 2000)}, {"view": (2500, 1500, 2200)}]
    full = dt.full_view(a, 16 / 9, "fill", details)
    keys, n = dt.build_camera(a, details, full, 16 / 9, "fill", tp, 30)
    cam = cm.camera_frames(keys, n, a.width, a.height, 16 / 9, "fill", tp.rho)
    st = cm.motion_stats(cam, 30)
    assert st["pan"] <= tp.max_pan_speed * 1.02 and st["zoom"] <= tp.max_zoom_rate * 1.02
    assert cam[0][2] == pytest.approx(2000 * (1 + tp.drift))  # starts slightly wide on detail 1
    assert cam[-1][2] == pytest.approx(full[2] * 0.985)  # ends on the reveal
    # every planned dwell is reached exactly
    for d in details:
        assert any(np.allclose(c, d["view"], atol=1e-3) for c in cam)


# --- renderer ----------------------------------------------------------------------------
@pytest.fixture(scope="module")
def master(tmp_path_factory):
    from fixtures.make import textured_image

    p = tmp_path_factory.mktemp("m") / "master.jpg"
    textured_image(3200, 2400, seed=9).save(p, quality=97, subsampling=0)
    return p


def _psnr(a, b) -> float:
    mse = np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2)
    return 99.0 if mse == 0 else 10 * math.log10(255**2 / mse)


def test_render_one_to_one_crop_is_exact(master):
    r = PhotoFrameRenderer(master, 3200, 2400, 640, 360, "fill")
    img = cv2.imread(str(master))
    frame = r.render(1000 + 320, 800 + 180, 640)  # 1 source px per output px
    assert _psnr(frame, img[800:1160, 1000:1640]) > 45


def test_render_zoomed_out_matches_area_downscale(master):
    r = PhotoFrameRenderer(master, 3200, 2400, 640, 360, "fill")
    img = cv2.imread(str(master))
    frame = r.render(1600, 1200, 3200)  # 5 px per px: needs pyramid levels, no aliasing
    ref = cv2.resize(img[300:2100, 0:3200], (640, 360), interpolation=cv2.INTER_AREA)
    assert _psnr(frame, ref) > 27


def test_render_no_popping_across_pyramid_levels(master):
    """Crossing a power-of-two scale (pyramid level switch) must change a frame no more than an equal
    zoom step that stays within one level: trilinear blending means no visible pop."""
    r = PhotoFrameRenderer(master, 3200, 2400, 640, 360, "fill")
    eps = 1e-4  # so small that the geometric change is ~0.03 px: any difference is the level switch itself

    def jump(scale: float) -> float:
        fa, fb = r.render(1600, 1200, 640 * (scale - eps)), r.render(1600, 1200, 640 * (scale + eps))
        return float(np.abs(fa.astype(int) - fb.astype(int)).mean())

    # measured: blended ~0.04 at the switch vs ~0.13 elsewhere; without blending the switch jumps ~1.3
    assert jump(2.0) < max(0.3, 2 * jump(1.7))


def test_blurfill_shows_background_outside_photo(master):
    r = PhotoFrameRenderer(master, 3200, 2400, 640, 360, "blurfill")
    frame = r.render(1600, 1200, 2400 * 16 / 9)  # whole 4:3 photo inside a 16:9 frame
    assert np.array_equal(frame[:, :5], r.bg[:, :5]) and not np.array_equal(frame[:, 320], r.bg[:, 320])


def test_frame_writer_colours_round_trip(tmp_path):
    colours = {"red": (0, 0, 220), "green": (0, 200, 0), "blue": (210, 0, 0), "grey": (128, 128, 128)}
    out = tmp_path / "c.mp4"
    with FrameWriter(out, 64, 64, 30, tmp_path / "cache", quality=10) as w:
        for bgr in colours.values():
            for _ in range(5):
                w.write(np.full((64, 64, 3), bgr, np.uint8))
    s = ffprobe_json(out)["streams"][0]
    assert (s["color_space"], s["color_transfer"], s["color_primaries"]) == ("bt709",) * 3
    raw = subprocess.run([str(require_tool("ffmpeg")), "-v", "error", "-i", str(out), "-f", "rawvideo",
                          "-pix_fmt", "bgr24", "-"], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 64, 64, 3)
    for i, bgr in enumerate(colours.values()):
        got = frames[i * 5 + 2, 32, 32].astype(int)
        assert np.abs(got - np.array(bgr)).max() <= 6, (bgr, got)  # BT.709 in and out: no colour shift


# --- end to end (uses CLIP; the 12 MP fixture photo) ------------------------------------------
@pytest.fixture(scope="module")
def tour(analyzed):
    ws, _, _ = analyzed
    style = load_style(overrides={"tour.use_florence": False})
    plan = dt.plan_detail_tour(ws, style, photos=["detail_12mp.jpg"])
    return ws, style, plan


def test_plan_detail_tour(tour):
    ws, style, plan = tour
    (item,) = plan.video_track
    assert item.kind == "photo" and len(item.camera) >= 6
    assert item.scores["min_r_eff"] >= style.tour.min_native_ratio
    assert (ws.stream_dir("detail_tour") / "edit_plan.json").exists()
    assert plan.meta.params["rho"] == style.tour.rho


def test_plan_is_deterministic(tour):
    ws, style, plan = tour
    again = dt.plan_detail_tour(ws, style, photos=["detail_12mp.jpg"])
    assert again.model_dump_json() == plan.model_dump_json()


def test_render_preview(tour, tmp_path):
    from ssshots.renderers.render_plan import render_plan

    ws, style, plan = tour
    out = tmp_path / "preview.mp4"
    r = render_plan(ws, plan, out, height=270)
    s = ffprobe_json(out)["streams"][0]
    assert (s["width"], s["height"]) == (480, 270)
    assert int(s["nb_frames"]) == plan.duration_f
    budget = style.tour.min_native_ratio * plan.meta.height / 270
    assert r.items["tour-0"].min_ratio >= budget - 1e-6


def test_two_photo_tour_crossfades(analyzed, tmp_path):
    from ssshots.renderers.render_plan import render_plan

    ws, _, _ = analyzed
    style = load_style(overrides={"tour.use_florence": False, "tour.min_native_ratio": 0.5, "tour.n_details": 2})
    plan = dt.plan_detail_tour(ws, style, photos=["detail_12mp.jpg", "phone.heic"])
    a, b = plan.video_track
    assert b.transition_in.kind == "xfade" and b.start_f == a.dur_f - b.transition_in.dur_f
    out = tmp_path / "two.mp4"
    render_plan(ws, plan, out, height=180)
    assert int(ffprobe_json(out)["streams"][0]["nb_frames"]) == plan.duration_f


# --- lessons from the first real sample set ----------------------------------------------
def test_small_subject_grows_to_budget_instead_of_being_dropped():
    a, tp = _asset(), TourParams()
    person = {**_cand(3000, 3000, 400, 1.0), "source": "florence", "label": "person"}  # far too small to zoom into
    sel, _ = dt.select_details(a, [person, _cand(100, 100, 2000, 0.1)], 6000, 1920, 16 / 9, tp)
    grown = next(s for s in sel if s.get("label") == "person")
    assert grown["grown_from"] == 400 and grown["r_eff"] >= tp.min_native_ratio
    cx, cy = dt._centre(grown)
    assert (cx, cy) == pytest.approx((3200, 3000 + 400 / (16 / 9) / 2), abs=1)  # still centred on the subject


def test_nested_detail_is_rejected_within_a_size_only():
    # same size (49% and 27%, both medium), one inside the other: a repeat that only overlap/smaller catches
    a, tp = _asset(), TourParams(max_iou=0.5, min_center_dist=0.0)
    big, inner = _cand(0, 0, 2950, 2.0), _cand(200, 200, 1600, 1.0)
    assert roi_iou(big["box"], inner["box"]) < tp.max_iou
    sel, rej = dt.select_details(a, [big, inner], 6000, 1920, 16 / 9, tp)
    assert len(sel) == 1 and rej[0]["reason"] == "overlaps"
    # a wide view (67%) around a medium one (30%): two steps of the same reveal
    wide, inside = _cand(0, 0, 4000, 2.0), _cand(200, 200, 1800, 1.0)
    sel, _ = dt.select_details(a, [wide, inside], 6000, 1920, 16 / 9, TourParams())
    assert len(sel) == 2


def test_automatic_tours_take_a_frame_of_each_size():
    a, tp = _asset(), TourParams(n_details=3)
    close = [_cand(x, 0, 1540, 5.0) for x in (0, 2000, 4000)]  # the best-scoring three are all close
    sel, _ = dt.select_details(a, [*close, _cand(0, 2000, 2400, 1.0), _cand(1900, 500, 4000, 0.5)], 6000, 1920, 16 / 9, tp)
    assert sorted(round(s["box"][2] - s["box"][0]) for s in sel) == [1540, 2400, 4000]


def test_detected_person_with_average_scores_makes_the_tour():
    """Texture windows score high on detail; a person often doesn't. With average metrics, the subject
    bonus must still get the person into a 2-detail tour ahead of four better-textured windows."""
    a, tp = _asset(), TourParams(n_details=2)
    slots = [(x, y) for y in (0, 1300, 2600) for x in (0, 2000, 4000)]  # 3x3 grid of non-overlapping 1950 px views
    texture = [_cand(*slots[i], 1950, v) for i, v in enumerate([1.0, 0.8, 0.6, 0.4, 0.2, 0.0])]
    person = {**_cand(*slots[7], 1950, 0.5), "source": "florence", "label": "man"}
    sel, _ = dt.select_details(a, [*texture, person], 6000, 1920, 16 / 9, tp)
    assert "man" in [s.get("label") for s in sel]


@pytest.mark.parametrize("w, h, expected", [(6000, 4000, "fill"), (4000, 3000, "fill"), (4000, 6000, "blurfill")])
def test_auto_reveal_mode(w, h, expected):
    assert dt._reveal_mode(_asset(w, h), 16 / 9, TourParams(reveal_mode="auto")) == expected


def test_blurfill_has_no_dark_fringe_at_photo_edges(tmp_path):
    """Regression: black BORDER_CONSTANT let the bicubic kernel darken the outermost photo pixels."""
    from PIL import Image

    p = tmp_path / "white.jpg"
    Image.new("RGB", (1600, 1200), (255, 255, 255)).save(p, quality=95)
    r = PhotoFrameRenderer(p, 1600, 1200, 640, 360, "blurfill")
    frame = r.render(800, 600, 1200 * 16 / 9)  # whole photo, pillarboxed
    row = frame[180]
    inside = np.flatnonzero(row.min(axis=1) > 200)  # columns showing the photo
    assert inside.size and row[inside[0]].min() >= 245 and row[inside[-1]].min() >= 245
