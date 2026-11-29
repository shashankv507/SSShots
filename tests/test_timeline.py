"""PLAN_002 UI-4: montage timeline (order override, pins/bans from the timeline) and render history."""

from __future__ import annotations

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


def test_archive_render_keeps_three_copies_with_their_plans(tmp_path):
    for k in range(5):
        for suffix in (".mp4", "_plan.json", "_report.txt"):
            p = tmp_path / f"final{suffix}"
            p.write_text(str(k))
            os.utime(p, (1_700_000_000 + k * 60,) * 2)
        assert ops.archive_render(tmp_path, "final") is not None
        assert (tmp_path / "final.mp4").exists()  # copied, so a failed render still leaves the current video
    hist = sorted(p.name for p in (tmp_path / "history").iterdir())
    assert len(hist) == 9 and sum(n.endswith("_final.mp4") for n in hist) == 3
    assert ops.archive_render(tmp_path, "preview") is None


@pytest.fixture(scope="module")
def tl_api(analyzed):
    ws, _, by = analyzed
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]))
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
