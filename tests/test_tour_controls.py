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
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]))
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
    bad = client.put(f"/api/{slug}/tour/{a.id}", json={"spec": spec | {"speed": 10}, "mtime": m})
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
