"""PLAN_002 UI-2: Tour Studio. Gate U2: hand-picked frames (one kept below budget), my order vs auto order,
AI-assisted filling with dismissed suggestions, and a render that follows the frames and reports the soft one."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from ssshots import ops
from ssshots.core.config import load_style
from ssshots.core.overrides import load_overrides
from ssshots.renderers.render_plan import load_plan
from ssshots.ui.server import create_app

# detail_12mp.jpg is 4000x3000 and its master is the same size: at 1080p a frame needs >= 1536 px width
F_LEFT = {"box": [100, 100, 1800, 1056], "label": "left"}
F_RIGHT = {"box": [2100, 1900, 3900, 2912], "label": "right", "dwell_s": 3.0}
F_SOFT = {"box": [1800, 1200, 2600, 1650], "label": "tiny"}  # 800 px wide: below the budget


@pytest.fixture(scope="module")
def studio(analyzed):
    ws, _, by = analyzed
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    a = by["detail_12mp.jpg"]
    yield client, ws, a, ws.out_dir.name
    ws.overrides_path.unlink(missing_ok=True)


def _save(client, slug, a, spec):
    mtime = client.get(f"/api/{slug}/overrides").json()["mtime"]
    r = client.put(f"/api/{slug}/tour/{a.id}", json={"spec": spec, "mtime": mtime})
    assert r.status_code == 200, r.text


def _centres_order(plan, frames) -> list[int]:
    """Indices of `frames` in the order the camera first dwells on them."""
    keys = plan.video_track[0].camera
    seen = []
    for k in keys:
        for i, f in enumerate(frames):
            x0, y0, x1, y1 = f["box"]
            if abs(k.cx - (x0 + x1) / 2) < 2 and abs(k.cy - (y0 + y1) / 2) < 2 and i not in seen:
                seen.append(i)
    return seen


def test_info_tiles_and_frame(studio):
    client, ws, a, slug = studio
    info = client.get(f"/api/{slug}/tour/{a.id}").json()
    assert info["spec"]["mode"] == "assist" and info["spec"]["order"] == "keep"  # AI-assisted by default
    assert info["master"]["width"] == 4000 and info["output"]["width"] == 1920
    dzi = client.get(f"/api/{slug}/tiles/{a.id}.dzi")
    assert dzi.status_code == 200 and 'Width="4000"' in dzi.text
    tile = client.get(f"/api/{slug}/tiles/{a.id}_files/12/0_0.jpg")  # max level for 4000 px is 12
    assert tile.status_code == 200 and tile.content[:2] == b"\xff\xd8"
    assert client.get(f"/api/{slug}/tiles/{a.id}_files/12/99_99.jpg").status_code == 404
    jpg = client.get(f"/api/{slug}/tour/{a.id}/frame", params={"cx": 2000, "cy": 1500, "w": 2000})
    assert jpg.headers["content-type"] == "image/jpeg"


def test_check_flags_soft_frame_with_a_fix(studio):
    client, ws, a, slug = studio
    r = client.post(f"/api/{slug}/tour/{a.id}/check", json={"frames": [F_LEFT, F_SOFT]}).json()
    good, soft = r["frames"]
    assert not good["below_budget"] and soft["below_budget"] and soft["fix_box"]
    assert soft["r_eff"] < r["budget"] <= good["r_eff"]
    fixed = client.post(f"/api/{slug}/tour/{a.id}/check", json={"frames": [{"box": soft["fix_box"]}]}).json()
    assert not fixed["frames"][0]["below_budget"]  # "widen to sharpest" really is within budget
    fx0, fy0, fx1, fy1 = soft["fix_box"]
    assert ((fx0 + fx1) / 2, (fy0 + fy1) / 2) == pytest.approx((2200, 1425), abs=2)  # same centre
    overlap = client.post(f"/api/{slug}/tour/{a.id}/check",
                          json={"frames": [F_LEFT, {"box": [200, 150, 1700, 994]}]}).json()
    assert overlap["overlaps"]  # a frame inside another is warned about


def test_gate_u2_my_order_soft_frame_kept_then_auto_order(studio, tmp_path):
    from ssshots.renderers.render_plan import render_plan, write_render_report

    client, ws, a, slug = studio
    frames = [F_RIGHT, {**F_SOFT, "keep_soft": True}, F_LEFT]  # deliberately not the shortest path
    _save(client, slug, a, {"mode": "manual", "order": "keep", "frames": frames, "dismissed": []})
    spec = load_overrides(ws.overrides_path).tour_for(a)
    assert spec.mode == "manual" and [f.label for f in spec.frames] == ["right", "tiny", "left"]

    style = load_style(overrides={"tour.use_florence": False})
    plan = ops.plan(ws, "detail_tour", style, photos=["detail_12mp.jpg"]).value
    item = plan.video_track[0]
    assert _centres_order(plan, frames) == [0, 1, 2]  # visits follow my order exactly
    assert item.scores["user_frames"] == 3 and item.scores["below_budget"] == 1
    assert "below the sharpness budget, kept as drawn" in item.reason

    out = tmp_path / "t.mp4"
    res = render_plan(ws, plan, out, height=180)
    report = write_render_report(plan, res, tmp_path / "r.txt").read_text(encoding="utf-8")
    assert "BELOW budget" in report and "kept as drawn" in report  # the render says so too

    _save(client, slug, a, {"mode": "manual", "order": "auto", "frames": frames, "dismissed": []})
    auto = ops.plan(ws, "detail_tour", style, photos=["detail_12mp.jpg"]).value
    assert sorted(_centres_order(auto, frames)) == [0, 1, 2]
    assert _centres_order(auto, frames) != [0, 1, 2]  # the tool picked its own (shorter) order


def test_assist_fills_free_slots_and_respects_dismissed(studio):
    client, ws, a, slug = studio
    job = client.post("/api/jobs", json={"kind": "suggest", "slug": slug, "params": {"photos": [a.id[:12]]}}).json()
    t = time.time()
    while client.get(f"/api/jobs/{job['id']}").json()["status"] not in ("done", "failed"):
        assert time.time() - t < 600
        time.sleep(0.5)
    spec = {"mode": "assist", "order": "keep", "frames": [F_LEFT], "dismissed": []}
    s1 = client.post(f"/api/{slug}/tour/{a.id}/suggest", json={"spec": spec}).json()
    assert s1["ai_ready"] and s1["picks"], s1
    n_details = load_style().tour.n_details
    assert len(s1["picks"]) == n_details - 1  # my frame + AI fills the free slots
    gone = s1["picks"][0]["box"]
    s2 = client.post(f"/api/{slug}/tour/{a.id}/suggest", json={"spec": {**spec, "dismissed": [gone]}}).json()
    assert all(p["box"] != gone for p in s2["picks"])  # a dismissed suggestion never comes back
    path = client.post(f"/api/{slug}/tour/{a.id}/path", json={"spec": spec}).json()
    assert path["order"][0]["source"] == "user" and path["frames"] and path["duration_s"] > 5
    manual = client.post(f"/api/{slug}/tour/{a.id}/suggest", json={"spec": {**spec, "mode": "manual"}}).json()
    assert not manual["plays"] and manual["picks"]  # manual: suggestions are only shown for review...
    mpath = client.post(f"/api/{slug}/tour/{a.id}/path", json={"spec": {**spec, "mode": "manual"}}).json()
    assert all(d["source"] == "user" for d in mpath["order"])  # ...the video uses exactly my frames


def test_save_replaces_legacy_roi_and_rejects_bad_specs(studio):
    client, ws, a, slug = studio
    ws.overrides_path.write_text(f'# keep me\nroi:\n  "{a.id[:8]}": [[0, 0, 1600, 900]]\n', encoding="utf-8")
    assert load_overrides(ws.overrides_path).tour_for(a).mode == "manual"  # legacy roi read as manual frames
    _save(client, slug, a, {"mode": "assist", "order": "keep", "frames": [F_LEFT], "dismissed": []})
    text = ws.overrides_path.read_text(encoding="utf-8")
    assert "# keep me" in text and "roi:" not in text and "tour:" in text
    mtime = client.get(f"/api/{slug}/overrides").json()["mtime"]
    bad = client.put(f"/api/{slug}/tour/{a.id}", json={"spec": {"mode": "wild"}, "mtime": mtime})
    assert bad.status_code == 400
    stale = client.put(f"/api/{slug}/tour/{a.id}", json={"spec": {"mode": "auto"}, "mtime": str(int(mtime) - 1)})
    assert stale.status_code == 409


def test_manual_mode_still_offers_ai_ideas_for_review(studio):
    client, ws, a, slug = studio
    spec = {"mode": "manual", "order": "keep", "frames": [F_LEFT], "dismissed": []}
    r = client.post(f"/api/{slug}/tour/{a.id}/suggest", json={"spec": spec}).json()
    if not r["ai_ready"]:
        pytest.skip("candidates not computed in this session")
    assert r["picks"] and not r["plays"]  # nothing added to the video; the ideas are there to keep or remove


def test_asking_for_more_continues_the_list_and_never_repeats(studio):
    """The suggestions tray: more frames on request, never the ones the user has or removed, never reshuffled."""
    from ssshots.analyzers import rois as roi_an

    client, ws, a, slug = studio

    def more(**body):
        return client.post(f"/api/{slug}/tour/{a.id}/more", json={"aspect": "16:9", **body}).json()
    if not more(n=1)["ai_ready"]:
        job = client.post("/api/jobs", json={"kind": "suggest", "slug": slug, "params": {"photos": [a.id[:12]]}}).json()
        t = time.time()
        while client.get(f"/api/jobs/{job['id']}").json()["status"] not in ("done", "failed"):
            assert time.time() - t < 600
            time.sleep(0.5)
    boxes = lambda r: [f["box"] for f in r["frames"]]  # noqa: E731
    everything = boxes(more(n=50))
    assert len(everything) >= 3 and more(n=2)["left"] == len(everything) - 2
    first = boxes(more(n=2))
    assert first == everything[:2]
    assert boxes(more(n=1, have=first)) == everything[2:3]  # goes on where it stopped
    # removing one takes away that one only: the others keep their place
    assert boxes(more(n=50, removed=[everything[0]]))[: len(everything) - 1] == everything[1:]
    rest = boxes(more(n=50, have=first[:1], removed=first[1:]))
    assert all(roi_an.iou(b, k) < 0.5 for b in rest for k in first)
    assert more(n=5, have=everything)["frames"] == [] or all(b not in everything for b in boxes(more(n=5, have=everything)))
    assert client.post(f"/api/{slug}/tour/{a.id}/more", json={"have": [[1, 2]]}).status_code == 400
    assert client.get(f"/api/{slug}/tour/{a.id}").json()["saved"] in (True, False)
