"""PLAN_002 UI-4: montage timeline (order override, pins/bans from the timeline) and render history."""

from __future__ import annotations

import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from ssshots import ops
from ssshots.core.overrides import Overrides
from ssshots.streams.smart_montage import apply_order
from ssshots.ui.server import create_app


class _A:
    def __init__(self, i):
        self.id = f"{i:02d}" + "ab" * 15


class _C:
    def __init__(self, i, t):
        self.asset, self.time, self.key = _A(i), t, (i,)


def test_apply_order_swaps_only_listed_files_into_their_slots():
    picked = [_C(i, float(i)) for i in range(6)]
    apply_order(picked, [_A(4).id[:8], _A(1).id[:8]])
    assert [c.asset.id[:2] for c in picked] == ["00", "04", "02", "03", "01", "05"]
    same = [_C(i, float(i)) for i in range(3)]
    apply_order(same, [])
    assert [c.asset.id[:2] for c in same] == ["00", "01", "02"]


@pytest.mark.parametrize("name, kept", [("preview", 3), ("final", 5)])
def test_archive_keeps_three_previews_and_every_export(tmp_path, name, kept):
    for k in range(5):
        for suffix in (".mp4", "_plan.json", "_report.txt"):
            p = tmp_path / f"{name}{suffix}"
            p.write_text(str(k))
            os.utime(p, (1_700_000_000 + k * 60,) * 2)
        assert ops.archive_render(tmp_path, name) is not None
        assert (tmp_path / f"{name}.mp4").exists()  # copied, so a failed render still leaves the current video
    hist = sorted(p.name for p in (tmp_path / "history").iterdir())
    assert len(hist) == 3 * kept and sum(n.endswith(f"_{name}.mp4") for n in hist) == kept
    assert ops.archive_render(tmp_path, "other") is None


def _fake_export(d, name, when, src="a" * 32, report=True):
    d.mkdir(parents=True, exist_ok=True)
    plan = {"meta": {"fps": 30, "width": 1920, "height": 1080}, "video_track": [{"src": src, "start_f": 0, "dur_f": 90}]}
    for suffix, text in ((".mp4", "video"), ("_plan.json", json.dumps(plan)), *([("_report.txt", "ok")] if report else [])):
        p = d / f"{name}{suffix}"
        p.write_text(text)
        os.utime(p, (when, when))


def test_every_export_is_listed_and_deleted_one_by_one(tmp_path):
    from ssshots.core.workspace import Workspace
    from ssshots.ui.server import create_app

    (tmp_path / "in").mkdir()
    ws = Workspace(tmp_path, tmp_path / "in")
    tour, montage, t = ws.stream_dir("detail_tour"), ws.stream_dir("smart_montage"), 1_700_000_000
    for k, src in enumerate("abc"):  # three tours of three photos, then a montage
        _fake_export(tour, "final", t + 60 * k, src * 32)
        ops.archive_render(tour, "final")
    _fake_export(montage, "final", t + 600)  # from before exports had their own copies
    c = TestClient(create_app(tmp_path, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    url = f"/api/{ws.out_dir.name}/exports"
    got = c.get(url).json()
    assert [x["stream"] for x in got] == ["smart_montage"] + ["detail_tour"] * 3 and len({x["file"] for x in got}) == 4
    assert all(x["seconds"] == 3.0 and x["size"] == "1920x1080" for x in got)
    newest, middle = got[1], got[2]
    assert c.delete(f"{url}/detail_tour/{middle['id']}").status_code == 200
    assert [x["id"] for x in c.get(url).json()] == [got[0]["id"], newest["id"], got[3]["id"]]
    assert (tour / "final.mp4").exists()  # another export is the working video
    assert c.delete(f"{url}/detail_tour/{newest['id']}").status_code == 200
    ops.archive_render(tour, "final")  # what the next export does first: a deleted one must not come back
    assert [x["id"] for x in c.get(url).json()] == [got[0]["id"], got[3]["id"]]
    assert c.delete(f"{url}/detail_tour/{newest['id']}").status_code == 404
    for bad in ("detail_tour/..%5C..%5Cx", "detail_tour/final", "media_index/20260101-000000"):
        assert c.delete(f"{url}/{bad}").status_code in (400, 404)
    _fake_export(tour, "final", t + 900, report=False)  # still rendering, or failed
    assert ops.archive_render(tour, "final") is None and len(c.get(url).json()) == 2


@pytest.fixture(scope="module")
def tl_api(analyzed):
    ws, _, by = analyzed
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    slug = ws.out_dir.name
    backup = ws.overrides_path.read_text(encoding="utf-8") if ws.overrides_path.exists() else None
    yield client, ws, slug
    if backup is None:
        ws.overrides_path.unlink(missing_ok=True)
    else:
        ws.overrides_path.write_text(backup, encoding="utf-8")


def _wait(client, job):
    t = time.time()
    while (j := client.get(f"/api/jobs/{job['id']}").json())["status"] not in ("done", "failed"):
        assert time.time() - t < 600
        time.sleep(0.3)
    assert j["status"] == "done", j


def test_timeline_reorder_and_render_history(tl_api):
    client, ws, slug = tl_api
    _wait(client, client.post("/api/jobs", json={"kind": "plan", "slug": slug, "params": {"stream": "smart_montage"}}).json())
    t = client.get(f"/api/{slug}/timeline/smart_montage").json()
    assert t["items"] and all("moment" in i and "pin_rules" in i for i in t["items"])
    assert t["duration_f"] == max(i["start_f"] + i["dur_f"] for i in t["items"])
    srcs = list(dict.fromkeys(i["src"] for i in t["items"]))
    if len(srcs) < 2:
        pytest.skip("montage too short to reorder")

    # move the last file first: the two swap slots, everything else keeps its place
    order = [srcs[-1][:12], srcs[0][:12]]
    r = client.post(f"/api/{slug}/overrides/order", json={"order": order, "mtime": t["overrides_mtime"]})
    assert r.status_code == 200
    assert client.post(f"/api/{slug}/overrides/order", json={"order": order, "mtime": 1}).status_code == 409
    assert client.post(f"/api/{slug}/overrides/order", json={"order": ["nothex!"]}).status_code == 400
    _wait(client, client.post("/api/jobs", json={"kind": "plan", "slug": slug, "params": {"stream": "smart_montage"}}).json())
    t2 = client.get(f"/api/{slug}/timeline/smart_montage").json()
    srcs2 = list(dict.fromkeys(i["src"] for i in t2["items"]))
    assert srcs2[0] == srcs[-1] and srcs2[-1] == srcs[0] and srcs2[1:-1] == srcs[1:-1]
    assert t2["order"] == order

    # two renders: the first is kept in history with its plan, so they can be compared
    for _ in range(2):
        _wait(client, client.post("/api/jobs", json={"kind": "preview", "slug": slug,
                                                       "params": {"stream": "smart_montage"}}).json())
    rs = client.get(f"/api/{slug}/renders/smart_montage").json()
    prev = [r for r in rs if r["name"] == "preview"]
    assert [r["where"] for r in prev][:2] == ["current", "history"]
    assert all(r["plan"] and r["summary"]["shots"] == len(t2["items"]) for r in prev[:2])
    assert client.get(f"/api/{slug}/file", params={"path": prev[1]["plan"]}).status_code == 200

    client.post(f"/api/{slug}/overrides/order", json={"order": []})
    assert Overrides.model_validate({}).order == [] and "order" not in ws.overrides_path.read_text(encoding="utf-8")
