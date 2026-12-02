"""PLAN_002 UI-3: Tune. Gate U3: threshold changes re-score in < 2 s without re-analysis; a saved profile
reproduces the same plan from the CLI (--style)."""

from __future__ import annotations

import os
import time

import pytest
from fastapi.testclient import TestClient

from ssshots import ops
from ssshots.core.config import load_style
from ssshots.ui.server import create_app


@pytest.fixture(scope="module")
def tune_api(analyzed):
    ws, _, by = analyzed
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    yield client, ws, by, ws.out_dir.name
    for p in (ws.project_dir / "config" / "styles").glob("*.yaml"):
        p.unlink()


def test_schema_covers_every_setting_with_the_right_controls(tune_api):
    from ssshots.docs_gen import leaves

    client, *_ = tune_api
    s = client.get("/api/tune/schema").json()
    fields = {f["key"]: f for sec in s["sections"] for f in sec["fields"]}
    assert set(fields) == {k for k, _ in leaves()}  # all 86, each in exactly one tab
    assert fields["aspect"]["kind"] == "enum" and fields["aspect"]["options"][:2] == ["16:9", "9:16"]
    assert {"1:1", "4:5", "21:9"} <= set(fields["aspect"]["options"])
    assert fields["tour.use_florence"]["kind"] == "bool" and fields["tour.weights"]["kind"] == "dict"
    assert fields["tour.subject_labels"]["kind"] == "list" and fields["music"]["kind"] == "text"
    jm = fields["quality.jitter_max"]
    assert jm["kind"] == "float" and jm["cost"] == "verdict" and jm["lo"] < jm["default"] < jm["hi"]
    assert fields["tour.use_florence"]["cost"] == "analysis" and fields["tour.dwell_s"]["cost"] == "plan"


def test_gate_u3_live_rescoring_is_fast_and_writes_nothing(tune_api):
    client, ws, by, slug = tune_api
    before = os.path.getmtime(ws.assets_path)
    client.post(f"/api/{slug}/tune/evaluate", json={"values": {}})  # warm-up
    t = time.perf_counter()
    r = client.post(f"/api/{slug}/tune/evaluate", json={"values": {"quality.jitter_max": 0.05}}).json()
    assert time.perf_counter() - t < 2.0
    assert {"shaky.mp4"} <= {f["path"] for f in r["flips"] if f["after"] == "keep"}  # looser shake limit keeps it
    assert r["kept"] > len([a for a in by.values() if a.verdict == "keep"]) - 1
    assert os.path.getmtime(ws.assets_path) == before  # nothing written: it's a preview


def test_sweep_and_validation(tune_api):
    client, ws, by, slug = tune_api
    r = client.post(f"/api/{slug}/tune/sweep",
                    json={"values": {}, "key": "quality.jitter_max", "lo": 0.004, "hi": 0.05, "steps": 5}).json()
    kept = [p["kept"] for p in r["points"]]
    assert len(kept) == 5 and kept == sorted(kept)  # a looser limit never keeps fewer files
    assert client.post(f"/api/{slug}/tune/sweep", json={"key": "tour.dwell_s", "lo": 1, "hi": 3}).status_code == 400
    assert client.post("/api/tune/validate", json={"values": {"quality.jitter_max": "abc"}}).status_code == 400
    assert client.post("/api/tune/validate", json={"values": {"tour.nope": 1}}).status_code == 400
    ok = client.post("/api/tune/validate", json={"values": {"tour.dwell_s": 3.0, "fps": 30}}).json()
    assert ok["changes"] == {"tour.dwell_s": 3.0}  # values equal to the default are not "changes"


def test_gate_u3_profile_reproduces_the_same_plan_from_the_cli(tune_api):
    client, ws, by, slug = tune_api
    values = {"tour.n_details": 2, "tour.max_pan_speed": 0.25, "tour.use_florence": False}
    saved = client.put("/api/tune/profiles/brisk", json={"values": values}).json()
    assert saved["path"] == "config/styles/brisk.yaml" and saved["changes"] == 3
    path = ws.project_dir / saved["path"]
    assert "--style config/styles/brisk.yaml" in path.read_text(encoding="utf-8")
    assert {p["name"] for p in client.get("/api/tune/profiles").json()} == {"brisk"}
    assert client.get("/api/tune/profiles/brisk").json()["values"] == values

    job = client.post("/api/jobs", json={"kind": "plan", "slug": slug, "params": {
        "stream": "detail_tour", "photos": ["detail_12mp.jpg"], "style": saved["path"]}}).json()
    t = time.time()
    while (j := client.get(f"/api/jobs/{job['id']}").json())["status"] not in ("done", "failed"):
        assert time.time() - t < 300
        time.sleep(0.3)
    assert j["status"] == "done", j
    plan_file = ws.stream_dir("detail_tour") / "edit_plan.json"
    from_ui = plan_file.read_bytes()
    ops.plan(ws, "detail_tour", load_style(path), photos=["detail_12mp.jpg"])  # what `--style` does
    assert plan_file.read_bytes() == from_ui
    assert len(__import__("json").loads(from_ui)["video_track"][0]["camera"]) > 0

    assert client.put("/api/tune/profiles/bad name!", json={"values": {}}).status_code == 400
    client.delete("/api/tune/profiles/brisk")
    assert not path.exists()


def test_music_list_and_folder_browser(tune_api, tmp_path):
    client, ws, by, slug = tune_api
    assert isinstance(client.get("/api/music").json(), list)
    (tmp_path / "trip").mkdir()
    (tmp_path / "trip" / "a.jpg").write_bytes(b"x")
    r = client.get("/api/fs", params={"path": str(tmp_path)}).json()
    assert [d["name"] for d in r["dirs"]] == ["trip"]
    assert client.get("/api/fs", params={"path": str(tmp_path / "trip")}).json()["media_files"] == 1
    assert client.get("/api/fs", params={"path": str(tmp_path / "missing")}).status_code == 404
    assert client.get("/api/fs").json()["dirs"]  # places and drives
    (tmp_path / "trip" / "day 2").mkdir()
    (tmp_path / "trip" / "day 2" / "b.mp4").write_bytes(b"x")
    r = client.get("/api/fs", params={"path": str(tmp_path)}).json()
    assert r["dirs"][0] | {"path": ""} == {"name": "trip", "path": "", "photos": 1, "clips": 1, "more": False}  # with subfolders
    assert (r["photos"], r["clips"], r["crumbs"][-1]["path"]) == (1, 1, str(tmp_path))
    for typed in (f'"{tmp_path}"', f"  {tmp_path}  ", str(tmp_path / "trip" / "a.jpg")):  # pasted: quotes, spaces, a file
        assert client.get("/api/fs", params={"path": typed}).json()["path"] in (str(tmp_path), str(tmp_path / "trip"))
    assert client.get("/api/fs", params={"path": "trip"}).status_code == 404  # relative to nothing


def test_windows_folder_window(tune_api, tmp_path, monkeypatch):
    from ssshots.ui import folders

    client, *_ = tune_api
    trip = tmp_path / "Üñí trip"
    trip.mkdir()
    answer = "import sys; sys.stdout.buffer.write({!r}.encode('utf-8'))"
    monkeypatch.setattr(folders, "_PICK", answer.format(str(trip).replace("\\", "/")))
    assert client.post("/api/fs/pick", json={"start": str(tmp_path)}).json()["path"] == str(trip)
    monkeypatch.setattr(folders, "_PICK", "pass")  # cancelled
    assert client.post("/api/fs/pick", json={}).json()["path"] is None
    monkeypatch.setattr(folders, "_PICK", "raise SystemExit('no screen')")
    assert client.post("/api/fs/pick", json={}).status_code == 500
    import threading
    import time

    monkeypatch.setattr(folders, "_PICK", "import time; time.sleep(60)")  # left open, then closed from the page
    got = []
    t = threading.Thread(target=lambda: got.append(folders.ask_windows()))
    t.start()
    time.sleep(1.0)
    assert client.post("/api/fs/pick/close", json={}).status_code == 200
    t.join(10)
    assert got == [None]
