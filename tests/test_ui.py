"""PLAN_002 UI-1: API over the pipeline's files, guarded edits, jobs, run records, gate U1."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from ssshots import ops
from ssshots.core.config import load_style
from ssshots.core.io import read_json
from ssshots.core.overrides import load_overrides
from ssshots.ui.server import create_app


@pytest.fixture(scope="module")
def ui(analyzed):
    ws, _, by = analyzed
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    return client, ws, by, ws.out_dir.name


def _wait(client, job_id, timeout=600):
    t = time.time()
    while time.time() - t < timeout:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.3)
    raise AssertionError("job did not finish")


def test_static_app_and_inputs(ui):
    client, ws, by, slug = ui
    assert "SSShots" in client.get("/").text
    inputs = client.get("/api/inputs").json()
    me = next(i for i in inputs if i["slug"] == slug)
    assert me["analyzed"] and me["assets"] == len(by)
    assert client.get("/api/nope/assets").status_code == 404


def test_assets_and_inspector(ui):
    client, ws, by, slug = ui
    rows = client.get(f"/api/{slug}/assets").json()
    assert {r["path"] for r in rows} == set(by)
    shaky = client.get(f"/api/{slug}/assets/{by['shaky.mp4'].id}").json()
    assert shaky["asset"]["verdict"] == "reject" and shaky["windows"]["cells"]
    assert any(d["reason"] == "too_shaky" for d in shaky["decisions"])
    photo = client.get(f"/api/{slug}/assets/{by['detail_12mp.jpg'].id}").json()
    assert photo["photo_metrics"]["sharp_p90"] > 0
    steady = client.get(f"/api/{slug}/assets/{by['steady.mp4'].id}").json()
    assert steady["audio"]["rms_db"]


def test_thumbs_and_seekable_preview(ui):
    client, ws, by, slug = ui
    for name in ("detail_12mp.jpg", "steady.mp4"):
        r = client.get(f"/api/{slug}/thumb/{by[name].id}")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    r = client.get(f"/api/{slug}/proxy/{by['steady.mp4'].id}", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100  # the inspector's video player can seek


def test_decisions_filter(ui):
    client, ws, by, slug = ui
    r = client.get(f"/api/{slug}/decisions", params={"stage": "video_quality", "verdict": "reject"}).json()
    paths = {row["path"] for row in r["rows"]}
    assert {"shaky.mp4", "blurry.mp4", "dark_pocket.mp4"} <= paths and "steady.mp4" not in paths
    assert client.get(f"/api/{slug}/decisions", params={"q": "too_shaky"}).json()["total"] >= 1


def test_files_outside_output_folder_are_refused(ui):
    client, ws, by, slug = ui
    assert client.get(f"/api/{slug}/file", params={"path": "../../pyproject.toml"}).status_code == 400
    assert client.get(f"/api/{slug}/runs/..%2F..%2Fpyproject").status_code in (400, 404)


def test_overrides_edit_keeps_comments_and_guards_against_stale_writes(ui):
    client, ws, by, slug = ui
    ws.overrides_path.parent.mkdir(parents=True, exist_ok=True)
    ws.overrides_path.write_text("# my notes: keep this comment\nban: [\"*nothing*\"]\n", encoding="utf-8")
    m0 = client.get(f"/api/{slug}/overrides").json()["mtime"]
    aid = by["blurry_photo.jpg"].id[:12]
    m1 = client.post(f"/api/{slug}/overrides/ban", json={"value": aid, "present": True, "mtime": m0}).json()["mtime"]
    text = ws.overrides_path.read_text(encoding="utf-8")
    assert "# my notes: keep this comment" in text and aid in text and "*nothing*" in text
    assert load_overrides(ws.overrides_path).is_banned(by["blurry_photo.jpg"])  # the pipeline reads it
    stale = client.post(f"/api/{slug}/overrides/ban", json={"value": aid, "present": False, "mtime": m0})
    assert stale.status_code == 409  # file changed since m0: refuse, don't overwrite
    client.post(f"/api/{slug}/overrides/ban", json={"value": aid, "present": False, "mtime": m1})
    assert not load_overrides(ws.overrides_path).is_banned(by["blurry_photo.jpg"])
    assert client.post(f"/api/{slug}/overrides/roi", json={"value": "x", "present": True}).status_code == 400
    ws.overrides_path.unlink()


def test_label_edit(ui):
    from ssshots.eval.quality import init_labels, load_labels

    client, ws, by, slug = ui
    path = ws.input_dir / "labels.yaml"
    path.unlink(missing_ok=True)
    try:
        init_labels(ws_index(ws), path)
        m = client.get(f"/api/{slug}/labels").json()["mtime"]
        r = client.post(f"/api/{slug}/labels", json={"path": "shaky.mp4", "label": "keep", "mtime": m})
        assert r.status_code == 200
        text = path.read_text(encoding="utf-8")
        assert text.startswith("# Quality labels")  # header comment kept
        line = next(ln for ln in text.splitlines() if "shaky.mp4" in ln)
        assert "keep" in line and "predicted" not in line  # now a human label
        assert load_labels(path)["shaky.mp4"] == "keep"
        bad = client.post(f"/api/{slug}/labels", json={"path": "shaky.mp4", "label": "maybe", "mtime": r.json()["mtime"]})
        assert bad.status_code == 400
    finally:
        path.unlink(missing_ok=True)


def ws_index(ws):
    from ssshots.core.schema import MediaIndex

    return MediaIndex.model_validate(read_json(ws.assets_path))


def test_gate_u1_plan_from_ui_equals_cli(ui):
    """A plan made through the UI job queue is byte-identical to the CLI's (same ops code path)."""
    client, ws, by, slug = ui
    sets = {"tour.use_florence": False}
    job = client.post("/api/jobs", json={"kind": "plan", "slug": slug,
                                         "params": {"stream": "detail_tour", "photos": ["detail_12mp.jpg"], "set": sets}}).json()
    done = _wait(client, job["id"])
    assert done["status"] == "done", done
    plan_path = ws.stream_dir("detail_tour") / "edit_plan.json"
    from_ui = plan_path.read_bytes()
    ops.plan(ws, "detail_tour", load_style(overrides=sets), photos=["detail_12mp.jpg"], sets=sets)
    assert plan_path.read_bytes() == from_ui

    # the job wrote a run record, visible through the API with stages and a summary
    run_id = done["run"].replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".json")
    rec = client.get(f"/api/{slug}/runs/{run_id}").json()
    assert rec["status"] == "ok" and rec["stages"][0]["seconds"] is not None and rec["summary"]["items"] == 1
    assert any(r["id"] == run_id for r in client.get(f"/api/{slug}/runs").json())

    # the event stream replays the log and ends with the final status
    with client.stream("GET", f"/api/jobs/{job['id']}/events") as s:
        body = "".join(s.iter_text())
    assert "data:" in body and "event: end" in body


def test_failed_job_reports_error_and_records_run(ui):
    client, ws, by, slug = ui
    job = client.post("/api/jobs", json={"kind": "render", "slug": slug, "params": {"stream": "smart_montage_x"}}).json()
    done = _wait(client, job["id"])
    assert done["status"] == "failed" and done["error"]
    assert client.post("/api/jobs", json={"kind": "explode", "slug": slug}).status_code == 400


def test_version_stamps_survive_a_javascript_round_trip(tmp_path):
    """Regression: a numeric ns stamp came back from the browser rounded (2^53), so every UI save hit 409."""
    from ssshots.ui import edits

    f = tmp_path / "overrides.yaml"
    f.write_text("{}\n", encoding="utf-8")
    stamp = edits.mtime(f)
    assert isinstance(stamp, str)
    js_number = float(int(stamp))  # what JSON.parse would have made of a number
    if int(js_number) != int(stamp):  # this machine's stamp isn't exactly representable: the old bug would fire
        try:
            edits.set_list_member(f, "ban", "abcdef", True, int(js_number))
            raise AssertionError("rounded stamp must not match")
        except edits.Conflict:
            pass
    edits.set_list_member(f, "ban", "abcdef", True, stamp)  # the text stamp always matches


def test_browsers_always_check_for_a_newer_page(tmp_path):
    """Regression: without a cache rule, browsers kept running an old script after an update."""
    client = TestClient(create_app(tmp_path, []), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    for path in ("/", "/app.js", "/studio.js", "/style.css"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert client.get("/app.js", headers={"if-none-match": client.get("/app.js").headers["etag"]}).status_code == 304
