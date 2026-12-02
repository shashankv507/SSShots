"""Detail tour controls: camera speed and seconds per frame set the length, push-in / hold / pull-back at each
frame, swoop vs glide between frames, and how many AI frames to suggest (played or only shown)."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ssshots.core.overrides import load_overrides
from ssshots.ui.server import create_app

# detail_12mp.jpg is 4000x3000: two well-separated frames, wide enough to be sharp at 1080p
F_A = {"box": [100, 100, 1800, 1056]}
F_B = {"box": [2100, 1900, 3900, 2912]}


@pytest.fixture(scope="module")
def tour(analyzed):
    ws, _, by = analyzed
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    backup = ws.overrides_path.read_text(encoding="utf-8") if ws.overrides_path.exists() else None
    yield client, ws, by["detail_12mp.jpg"], ws.out_dir.name
    if backup is None:
        ws.overrides_path.unlink(missing_ok=True)
    else:
        ws.overrides_path.write_text(backup, encoding="utf-8")


def _path(client, slug, a, **spec):
    body = {"aspect": "16:9", "spec": {"mode": "manual", "frames": [F_A, F_B]} | spec}
    r = client.post(f"/api/{slug}/tour/{a.id}/path", json=body).json()
    assert "error" not in r, r
    return r


def test_speed_and_seconds_set_the_length(tour):
    client, ws, a, slug = tour
    base = _path(client, slug, a)["duration_s"]
    fast, slow = _path(client, slug, a, speed=2.0)["duration_s"], _path(client, slug, a, speed=0.5)["duration_s"]
    assert fast < base < slow
    short = _path(client, slug, a, dwell_s=1.0)["duration_s"]
    long_ = _path(client, slug, a, dwell_s=5.0)["duration_s"]
    assert short < base < long_ and long_ - short == pytest.approx(2 * 4.0, abs=0.15)  # 2 frames x 4 s more


def _dwell_motion(r, frame_box):
    """Width change while the camera rests on a frame (the key pair whose end is that frame's view)."""
    keys = r["keys"]
    target_w = frame_box[2] - frame_box[0]
    for k0, k1 in zip(keys, keys[1:]):
        if k1["ease"] == "linear" and abs(k1["cx"] - k0["cx"]) < 1e-6 and abs(k1["cy"] - k0["cy"]) < 1e-6 \
                and min(abs(k0["w"] - target_w), abs(k1["w"] - target_w)) < 1:
            return k1["w"] - k0["w"]
    raise AssertionError("no dwell found")


def test_push_hold_and_pull_at_each_frame(tour):
    client, ws, a, slug = tour
    assert _dwell_motion(_path(client, slug, a), F_A["box"]) < 0              # push in: the view narrows
    assert _dwell_motion(_path(client, slug, a, arrive="hold"), F_A["box"]) == 0
    assert _dwell_motion(_path(client, slug, a, arrive="pull"), F_A["box"]) > 0  # pull back: it widens
    # one frame can differ from the tour's setting
    r = _path(client, slug, a, arrive="hold", frames=[F_A | {"arrive": "push"}, F_B])
    assert _dwell_motion(r, F_A["box"]) < 0 and _dwell_motion(r, F_B["box"]) == 0


def test_glide_does_not_zoom_out_between_frames(tour):
    client, ws, a, slug = tour

    def widest_between(r):
        cam = np.array(r["frames"])
        w_a, w_b = F_A["box"][2] - F_A["box"][0], F_B["box"][2] - F_B["box"][0]
        k = [kk["f"] for kk in r["keys"]]
        between = cam[k[1]:k[2] + 1]  # first dwell end -> arrival at the second frame
        return between[:, 2].max() / max(w_a, w_b)

    assert widest_between(_path(client, slug, a)) > 1.3            # swoop: zooms out on the way
    assert widest_between(_path(client, slug, a, moves="glide")) < 1.1


def test_ai_suggestion_count_and_whether_they_play(tour):
    client, ws, a, slug = tour

    def sugg(**spec):
        body = {"aspect": "16:9", "spec": {"frames": [F_A]} | spec}
        return client.post(f"/api/{slug}/tour/{a.id}/suggest", json=body).json()

    if not sugg(mode="assist")["ai_ready"]:  # compute the photo's AI candidates once (cached afterwards)
        import time

        job = client.post("/api/jobs", json={"kind": "suggest", "slug": slug, "params": {"photos": [a.id[:12]]}}).json()
        t = time.time()
        while client.get(f"/api/jobs/{job['id']}").json()["status"] not in ("done", "failed"):
            assert time.time() - t < 600
            time.sleep(0.5)
    one, many = sugg(mode="assist", ai_frames=1), sugg(mode="assist", ai_frames=8)
    assert len(one["picks"]) == 1 and len(many["picks"]) > 1 and one["plays"]
    assert many["available"] >= len(many["picks"])
    shown = sugg(mode="manual", ai_frames=4)
    assert not shown["plays"] and len(shown["picks"]) >= 1  # only shown for review
    plays = client.post(f"/api/{slug}/tour/{a.id}/path", json={"aspect": "16:9", "spec": {"mode": "manual", "frames": [F_A], "ai_frames": 4}}).json()
    assert len(plays["order"]) == 1  # the video uses only the kept frame
    assert len(sugg(mode="assist", ai_frames=0)["picks"]) == 0


def test_settings_are_saved_for_the_command_line_too(tour):
    client, ws, a, slug = tour
    spec = {"mode": "manual", "frames": [F_A | {"arrive": "hold"}, F_B], "ai_frames": 6, "speed": 1.5,
            "dwell_s": 2.0, "arrive": "pull", "moves": "glide"}
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    assert client.put(f"/api/{slug}/tour/{a.id}", json={"spec": spec, "mtime": m}).status_code == 200
    saved = load_overrides(ws.overrides_path).tour_for(a)
    assert (saved.ai_frames, saved.speed, saved.dwell_s, saved.arrive, saved.moves) == (6, 1.5, 2.0, "pull", "glide")
    assert saved.frames[0].arrive == "hold" and saved.frames[1].arrive is None
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    bad = client.put(f"/api/{slug}/tour/{a.id}", json={"spec": spec | {"speed": 12}, "mtime": m})
    assert bad.status_code == 400
    # defaults are not written out, so a plain tour stays short in the file
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    client.put(f"/api/{slug}/tour/{a.id}", json={"spec": {"mode": "assist", "frames": [F_A], "speed": 1.0}, "mtime": m})
    text = ws.overrides_path.read_text(encoding="utf-8")
    assert "speed" not in text and "moves" not in text


def test_caption_text_is_tidied():
    from ssshots.analyzers.vision_models import short_caption

    assert short_caption("A group of houses sitting on top of a hill.") == "group of houses sitting on top of a hill"
    assert short_caption("An old boat </s>".replace("</s>", "")) == "old boat"
    assert len(short_caption("A " + "very " * 30 + "long caption")) <= 60
    assert short_caption("TV tower on a hill") == "TV tower on a hill"  # acronyms keep their case


def test_no_fixed_cap_closer_spacing_and_named_suggestions(tour):
    client, ws, a, slug = tour

    def sugg(**spec):
        return client.post(f"/api/{slug}/tour/{a.id}/suggest", json={"aspect": "16:9", "spec": spec}).json()

    many = sugg(mode="assist", ai_frames=500)  # any number is accepted; the photo's room is the limit
    assert len(many["picks"]) == many["available"] >= 1
    close = sugg(mode="assist", ai_frames=500, ai_close=True)
    assert close["available"] >= many["available"]

    # naming: a caption job gives every suggestion a short caption, cached for next time
    todo = many["uncaptioned"]
    if todo:
        import time

        job = client.post("/api/jobs", json={"kind": "caption", "slug": slug, "params": {"photo": a.id[:12], "boxes": todo}}).json()
        t = time.time()
        while (j := client.get(f"/api/jobs/{job['id']}").json())["status"] not in ("done", "failed"):
            assert time.time() - t < 600
            time.sleep(0.5)
        assert j["status"] == "done", j.get("error")
    named = sugg(mode="assist", ai_frames=500)
    assert not named["uncaptioned"] and all(isinstance(p["caption"], str) and p["caption"] for p in named["picks"])


def test_free_shape_frames_get_a_matte_only_when_asked(tour):
    client, ws, a, slug = tour
    tall = {"box": [1500, 200, 2300, 2800]}  # 800 x 2600: much taller than a 16:9 view
    photo = _path(client, slug, a, frames=[tall])
    assert photo["mattes"] == [] and photo["reveal_mode"] in ("fill", "blurfill")
    blur = _path(client, slug, a, frames=[tall], surround="blur")
    (m,) = blur["mattes"]
    assert m["style"] == "blur" and m["box"] == [1500, 200, 2300, 2800] and m["f1"] > m["f0"]
    # the camera's view while resting there contains the whole frame (the video shows it whole)
    cam = np.array(blur["frames"])[m["f0"] + m["fade_f"]]
    cx, cy, w = cam
    assert w >= 2600 * 16 / 9 - 2 and abs(cy - 1500) < 2
    full_height = _path(client, slug, a, frames=[{"box": [1500, 0, 2300, 3000]}])
    assert full_height["reveal_mode"] == "blurfill"  # the view must go past the photo's edges: padded


def test_matte_compositing_and_fades():
    from ssshots.core.schema import Matte
    from ssshots.renderers.frames import matte_at, matte_frame

    frame = np.full((90, 160, 3), 200, np.uint8)
    out = matte_frame(frame, (40, 0, 120, 90), 1.0, "colour", "#102030")
    assert tuple(out[45, 10]) == (48, 32, 16) and tuple(out[45, 80]) == (200, 200, 200)  # BGR outside, untouched inside
    half = matte_frame(frame, (40, 0, 120, 90), 0.5, "colour", "#000000")
    assert 95 <= half[45, 10, 0] <= 105
    m = [Matte(f0=10, f1=50, fade_f=10, box=(100, 0, 200, 100), style="blur")]
    assert matte_at(5, (150, 50, 400), m, 160, 90) is None
    assert matte_at(15, (150, 50, 400), m, 160, 90)[1] == pytest.approx(0.5)
    rect, alpha, *_ = matte_at(30, (150, 50, 400), m, 160, 90)
    assert alpha == 1.0 and rect[0] == pytest.approx(60) and rect[2] == pytest.approx(100)


def test_preview_frames_show_the_fill_and_faster_speeds(tour):
    import io

    from PIL import Image

    client, ws, a, slug = tour
    q = {"cx": 1900, "cy": 1500, "w": 2600 * 16 / 9, "aspect": "16:9", "box": "1500,200,2300,2800",
         "surround": "colour", "colour": "#ff0000"}
    img = np.asarray(Image.open(io.BytesIO(client.get(f"/api/{slug}/tour/{a.id}/frame", params=q).content)).convert("RGB"))
    assert img[270, 20, 0] > 200 and img[270, 20, 1] < 60  # left of the frame: the chosen red
    assert client.get(f"/api/{slug}/tour/{a.id}/frame", params=q | {"colour": "red"}).status_code == 400
    assert _path(client, slug, a, speed=8.0)["duration_s"] < _path(client, slug, a, speed=3.0)["duration_s"]
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    too_fast = client.put(f"/api/{slug}/tour/{a.id}", json={"spec": {"frames": [F_A], "speed": 11}, "mtime": m})
    assert too_fast.status_code == 400


def test_rendered_video_shows_the_matte(tour, tmp_path):
    import cv2

    from ssshots import ops
    from ssshots.core.config import load_style
    from ssshots.renderers.render_plan import render_plan

    client, ws, a, slug = tour
    spec = {"mode": "manual", "frames": [{"box": [1500, 200, 2300, 2800]}], "surround": "colour", "surround_colour": "#ff0000"}
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    assert client.put(f"/api/{slug}/tour/{a.id}", json={"spec": spec, "mtime": m}).status_code == 200
    plan = ops.plan(ws, "detail_tour", load_style(None), photos=[a.id[:12]]).value
    (item,) = plan.video_track
    (mt,) = item.mattes
    out = tmp_path / "matte.mp4"
    render_plan(ws, plan, out, height=180)
    cap = cv2.VideoCapture(str(out))
    cap.set(cv2.CAP_PROP_POS_FRAMES, (mt.f0 + mt.f1) // 2)
    ok, frame = cap.read()
    cap.release()
    assert ok
    b, g, r = (int(v) for v in frame[90, 8])  # left edge, outside the tall frame: the chosen red
    assert r > 180 and g < 70 and b < 70
    b, g, r = (int(v) for v in frame[90, 160])  # centre: the photo itself
    assert not (r > 180 and g < 70 and b < 70)


def test_zero_seconds_passes_through_every_frame(tour):
    client, ws, a, slug = tour
    one, none = _path(client, slug, a, dwell_s=1.0), _path(client, slug, a, dwell_s=0)
    assert none["duration_s"] < one["duration_s"] - 1.2  # 2 s less rest, slightly longer moves
    for w in (F["box"][2] - F["box"][0] for F in (F_A, F_B)):  # still reaches each frame exactly
        assert min(abs(c[2] - w) for c in none["frames"]) < 2
    cut0, cut4 = _path(client, slug, a, dwell_s=0, moves="cut"), _path(client, slug, a, dwell_s=0.4, moves="cut")
    assert abs(cut0["duration_s"] - cut4["duration_s"]) < 0.05  # cuts never flicker
    own = _path(client, slug, a, dwell_s=3.0, frames=[F_A | {"dwell_s": 0}, F_B])
    assert own["duration_s"] < _path(client, slug, a, dwell_s=3.0)["duration_s"] - 2.5


def test_zero_seconds_is_saved(tour):
    client, ws, a, slug = tour
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    spec = {"mode": "manual", "frames": [F_A | {"dwell_s": 0, "keep_soft": False}, F_B], "dwell_s": 0}
    assert client.put(f"/api/{slug}/tour/{a.id}", json={"spec": spec, "mtime": m}).status_code == 200
    saved = load_overrides(ws.overrides_path).tour_for(a)
    assert saved.dwell_s == 0 and saved.frames[0].dwell_s == 0 and saved.frames[1].dwell_s is None


@pytest.mark.parametrize("aspect", ["16:9", "9:16", "1:1", "4:5", "3:2", "21:9"])
def test_the_reveal_shows_the_whole_photo_in_every_shape(tour, aspect):
    client, ws, a, slug = tour  # 4000x3000
    def path(**spec):
        return client.post(f"/api/{slug}/tour/{a.id}/path", json={"aspect": aspect, "spec": {"mode": "manual", "frames": [F_A, F_B]} | spec}).json()
    x, y = map(int, aspect.split(":"))
    r = path()
    peak = max(c[2] for c in r["frames"])  # the widest view: contains the photo both ways
    assert r["reveal_mode"] == "blurfill" and peak >= 4000 - 2 and peak * y / x >= 3000 - 2 and r["pad_colour"] is None
    assert r["frames"][-1][2] == pytest.approx(peak, abs=2)  # to the very last frame
    first_moves = r["frames"][: int(len(r["frames"]) * 0.3)]
    frames_w = max(F["box"][2] - F["box"][0] for F in (F_A, F_B)) * 1.061  # (a wide frame in a tall video is padded itself)
    assert max(c[2] for c in first_moves) <= max(min(4000, 3000 * x / y), frames_w) + 1  # else none before the reveal
    crop = path(reveal="crop")
    assert crop["frames"][-1][2] <= min(4000, 3000 * x / y) + 1  # also when a frame before it is padded
    assert crop["reveal_mode"] == ("blurfill" if frames_w / 1.061 > min(4000, 3000 * x / y) + 1 else "fill")
    assert path(reveal="colour", surround_colour="#102030")["pad_colour"] == "#102030"
    assert path(reveal="blur", surround="colour", surround_colour="#102030")["pad_colour"] is None


def test_a_photo_already_in_the_videos_shape_has_no_bars(tour):
    client, ws, a, slug = tour
    assert client.post(f"/api/{slug}/tour/{a.id}/path", json={"aspect": "4:3", "spec": {"mode": "manual", "frames": [F_A, F_B]}}).json()["reveal_mode"] == "fill"


def test_the_whole_photo_can_be_a_frame(tour):
    client, ws, a, slug = tour
    whole = {"box": [0, 0, 4000, 3000]}
    r = client.post(f"/api/{slug}/tour/{a.id}/path", json={"aspect": "9:16", "spec": {"mode": "manual", "frames": [whole, F_A], "dwell_s": 2, "arrive": "hold"}}).json()
    assert r["frames"][10][2] == pytest.approx(4000, abs=2)  # all 4000 px across in a tall video
    got = client.get(f"/api/{slug}/tour/{a.id}/frame", params={"cx": 2000, "cy": 1500, "w": 4000, "aspect": "9:16", "mode": "blurfill", "pad": "#ff0000"})
    import io

    from PIL import Image
    px = Image.open(io.BytesIO(got.content)).getpixel((20, 10))
    assert px[0] > 230 and px[1] < 30  # padded with the chosen colour
    assert client.get(f"/api/{slug}/tour/{a.id}/frame", params={"cx": 1, "cy": 1, "w": 100, "pad": "red"}).status_code == 400


F_C = {"box": [300, 1900, 2000, 2856]}


@pytest.mark.parametrize("moves", ["glide", "swoop"])
@pytest.mark.parametrize("speed", [1.0, 4.0])
def test_zero_seconds_never_stops_at_a_frame(tour, moves, speed):
    """Regression: at 0 seconds each move still eased down to a standstill at every frame."""
    client, ws, a, slug = tour
    r = _path(client, slug, a, frames=[F_A, F_B, F_C], dwell_s=0, moves=moves, speed=speed)
    cam = np.array(r["frames"])
    v = np.hypot(*np.diff(cam[:, :2], axis=0).T) / cam[:-1, 2] + np.abs(np.diff(np.log(cam[:, 2])))  # on-screen motion
    centres = [((F["box"][0] + F["box"][2]) / 2, (F["box"][1] + F["box"][3]) / 2, F["box"][2] - F["box"][0]) for F in (F_B, F_C)]
    for cx, cy, w in centres:  # passes exactly through each frame, still moving
        k = int(np.argmin(np.hypot(cam[:, 0] - cx, cam[:, 1] - cy) / w + np.abs(np.log(cam[:, 2] / w))))
        assert abs(cam[k, 0] - cx) < 3 and abs(cam[k, 1] - cy) < 3 and abs(cam[k, 2] - w) < 3
        assert v[max(0, k - 8):k + 8].min() > 0.15 * np.median(v[v > 1e-6])
    assert np.abs(np.diff(v[3:-3])).max() < 0.35 * v.max()  # no jerks
    pan = np.hypot(*np.diff(cam[:, :2], axis=0).T) / ((cam[:-1, 2] + cam[1:, 2]) / 2) * r["fps"]
    assert pan.max() <= 0.15 * speed * 1.08  # the speed limit still holds
    assert _path(client, slug, a, frames=[F_A, F_B, F_C], dwell_s=1, moves=moves, speed=speed)["duration_s"] > r["duration_s"] + 2.5


def test_a_frame_with_its_own_seconds_still_rests_between_flowing_ones(tour):
    client, ws, a, slug = tour
    r = _path(client, slug, a, frames=[F_A, F_B | {"dwell_s": 2, "arrive": "hold"}, F_C], dwell_s=0, moves="glide", reveal_s=4)
    cam = np.array(r["frames"])
    still = (np.abs(np.diff(cam, axis=0)).max(1) < 1e-6).sum() / r["fps"]
    assert 2.0 <= still <= 2.0 + 2.0 + 0.4  # its 2 s, plus the hold on the whole photo at the end
