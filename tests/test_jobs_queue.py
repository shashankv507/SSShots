"""The job queue on disk (PLAN_003 R2, gate Q): restarts, cancel, retry, batches, one job at a time, and queued jobs
keeping the edits and plans they were queued with."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ssshots import ops
from ssshots.core import cancel
from ssshots.core.config import load_style
from ssshots.core.ffmpeg import FrameWriter
from ssshots.core.workspace import Workspace
from ssshots.ui import jobs as jobs_mod
from ssshots.ui.jobs import JobManager
from ssshots.ui.server import create_app

LOCAL = {"base_url": "http://127.0.0.1:8765", "headers": {"X-SSShots": "1"}}


@pytest.fixture()
def project(tmp_path):
    trip = tmp_path / "trip"
    trip.mkdir()
    ws = Workspace(tmp_path / "project", trip)
    ws.out_dir.mkdir(parents=True)
    return ws


def manager(ws: Workspace, run=None) -> JobManager:
    jm = JobManager(ws.project_dir, lambda slug: ws, start=False)
    if run is not None:
        jm._run = run
    return jm


def test_jobs_survive_a_restart(project):
    jm = manager(project)
    a = jm.submit("analyze", "s")
    b = jm.submit("plan", "s", {"stream": "detail_tour"})
    c = jm.submit("eval", "s")
    running = jm._next()  # a starts running ...
    assert running.id == a.id
    jm._save(running)  # ... and SSShots closes
    again = manager(project)
    assert again.get(a.id).status == "interrupted" and "closed" in again.get(a.id).log[-1]
    assert [again.get(i).status for i in (b.id, c.id)] == ["queued", "queued"]
    assert list(again._queue) == [b.id, c.id]  # still in order
    assert again.submit("doctor", "").id not in {a.id, b.id, c.id}  # ids stay unique after a restart


def test_cancel_a_waiting_job(project):
    jm = manager(project)
    a, b = jm.submit("analyze", "s"), jm.submit("eval", "s")
    jm.cancel(a.id)
    assert a.status == "cancelled" and a.id not in jm._queue
    assert jm._next().id == b.id
    with pytest.raises(ValueError):
        jm.cancel(a.id)


def test_cancel_a_running_job_between_steps(project):
    started = threading.Event()

    def slow(job, progress):
        for i in range(400):
            progress(f"step {i}")
            started.set()
            time.sleep(0.01)
        return {}

    jm = manager(project, slow)
    job = jm.submit("analyze", "s")
    t = threading.Thread(target=jm.run_one, args=(jm._next(),))
    t.start()
    assert started.wait(5)
    jm.cancel(job.id)
    t.join(5)
    assert job.status == "cancelled" and len([x for x in job.log if "step" in x]) < 400
    assert json.loads((jm.dir / f"{job.id}.json").read_text(encoding="utf-8"))["status"] == "cancelled"


def test_cancel_stops_an_external_tool(project):
    """ffmpeg/exiftool calls inside a job end as soon as it is cancelled (here: a 30 s ffmpeg run)."""
    from ssshots.core.ffmpeg import ffmpeg

    def run(job, progress):
        ffmpeg(["-re", "-f", "lavfi", "-i", "anullsrc=d=30", "-f", "null", "-"])
        return {}

    jm = manager(project, run)
    job = jm.submit("analyze", "s")
    t = threading.Thread(target=jm.run_one, args=(jm._next(),))
    t0 = time.monotonic()
    t.start()
    time.sleep(1.0)
    jm.cancel(job.id)
    t.join(10)
    assert job.status == "cancelled" and time.monotonic() - t0 < 6


def test_retry(project):
    def boom(job, progress):
        raise RuntimeError("no luck")

    jm = manager(project, boom)
    job = jm.submit("eval", "s", {"labels": "x.yaml"})
    jm.run_one(jm._next())
    assert job.status == "failed" and "no luck" in job.error
    again = jm.retry(job.id)
    assert again.status == "queued" and again.retry_of == job.id and again.params == job.params
    with pytest.raises(ValueError):
        jm.retry(again.id)  # not finished yet


def test_one_job_at_a_time(project):
    spans, lock = [], threading.Lock()

    def run(job, progress):
        t0 = time.monotonic()
        time.sleep(0.15)
        with lock:
            spans.append((t0, time.monotonic()))
        return {}

    jm = JobManager(project.project_dir, lambda slug: project, start=False)
    jm._run = run
    threading.Thread(target=jm._worker, daemon=True).start()
    ids = [j.id for j in jm.submit_many([{"kind": "analyze", "slug": "s"}] * 4)]
    t = time.monotonic()
    while not all(jm.get(i).status == "done" for i in ids):
        assert time.monotonic() - t < 10
        time.sleep(0.05)
    spans.sort()
    assert len(spans) == 4 and all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))


def test_queued_plan_uses_the_edits_it_was_queued_with(project):
    seen = {}

    def run(job, progress):
        ws = Workspace(project.project_dir, project.input_dir, overrides_file=jm.dir / job.frozen["overrides"]) \
            if "overrides" in job.frozen else project
        seen["edits"] = ws.overrides_path.read_text(encoding="utf-8")
        return {}

    project.overrides_path.write_text("ban: [aaa]\n", encoding="utf-8")
    jm = manager(project, run)
    job = jm.submit("plan", "s", {"stream": "detail_tour"})
    project.overrides_path.write_text("ban: [bbb]\n", encoding="utf-8")  # edited while it waits
    jm.run_one(jm._next())
    assert seen["edits"] == "ban: [aaa]\n"
    assert project.overrides_path.read_text(encoding="utf-8") == "ban: [bbb]\n"  # the user's file is never written
    assert not list(jm.dir.glob(f"{job.id}.overrides.yaml"))  # the copy is gone once it ran


def test_queued_plan_really_plans_from_the_frozen_edits(project, monkeypatch):
    captured = {}
    monkeypatch.setattr(ops, "plan", lambda ws, stream, style, **k: captured.setdefault("path", ws.overrides_path)
                        and captured.setdefault("text", ws.overrides_path.read_text(encoding="utf-8"))
                        and type("R", (), {"run": "r", "summary": {}})())
    project.overrides_path.write_text("ban: [aaa]\n", encoding="utf-8")
    jm = manager(project)
    jm.submit("plan", "s", {"stream": "detail_tour"})
    project.overrides_path.write_text("ban: [bbb]\n", encoding="utf-8")
    jm.run_one(jm._next())
    assert captured["text"] == "ban: [aaa]\n" and captured["path"].parent == jm.dir


def test_queued_preview_renders_the_plan_it_was_queued_with(project, monkeypatch):
    plan = project.stream_dir("detail_tour") / "edit_plan.json"
    plan.parent.mkdir(parents=True)
    plan.write_text('{"v": "old"}', encoding="utf-8")
    got = []
    monkeypatch.setattr(ops, "render", lambda ws, stream, plan_path=None, **k: got.append(
        Path(plan_path or plan).read_text(encoding="utf-8")) or type("R", (), {"run": "r", "summary": {}})())
    jm = manager(project)
    jm.submit("preview", "s", {"stream": "detail_tour"})
    plan.write_text('{"v": "new"}', encoding="utf-8")  # re-planned while it waits
    jm.run_one(jm._next())
    assert got == ['{"v": "old"}']


def test_preview_after_a_queued_plan_renders_that_plan(project):
    """Plan, then preview, queued together: the preview is meant for the new plan, so it isn't frozen."""
    jm = manager(project)
    plan = project.stream_dir("detail_tour") / "edit_plan.json"
    plan.parent.mkdir(parents=True)
    plan.write_text("{}", encoding="utf-8")
    jm.submit("plan", "s", {"stream": "detail_tour"})
    pv = jm.submit("preview", "s", {"stream": "detail_tour"})
    other = jm.submit("preview", "s", {"stream": "smart_montage"})  # another video: no plan ahead, but no plan yet either
    assert "plan" not in pv.frozen and "plan" not in other.frozen


def test_logs_are_capped_on_disk(project):
    jm = manager(project)
    job = jm.submit("analyze", "s")
    job.log.extend(f"line {i}" for i in range(jobs_mod.LOG_KEEP + 500))
    jm._save(job)
    stored = json.loads((jm.dir / f"{job.id}.json").read_text(encoding="utf-8"))["log"]
    assert len(stored) == jobs_mod.LOG_KEEP + 1 and stored[-1] == f"line {jobs_mod.LOG_KEEP + 499}"


def test_old_finished_jobs_are_pruned(project, monkeypatch):
    monkeypatch.setattr(jobs_mod, "KEEP", 3)
    jm = manager(project, lambda job, progress: {})
    ids = [jm.submit("analyze", "s").id for _ in range(5)]
    for _ in ids:
        jm.run_one(jm._next())
    jm.submit("analyze", "s")
    assert [i for i in ids if jm.get(i)] == ids[2:] and len(list(jm.dir.glob("j*.json"))) == 4


def test_live_changes(project):
    jm = manager(project)
    v0 = jm.version
    a = jm.submit("analyze", "s")
    assert [j["id"] for j in jm.changed_since(v0)] == [a.id]
    v1 = jm.version
    jm.cancel(a.id)
    changed = jm.changed_since(v1)
    assert changed[0]["status"] == "cancelled" and "summary" not in changed[0]


def test_compact_list_leaves_out_big_parameters(project):
    jm = manager(project)
    jm.submit("director", "s", {"photo": "abc", "action": "propose", "brief": "x" * 2000, "frames": [{"box": [1, 2, 3, 4]}]})
    item = jm.list()[0]
    assert item["params"] == {"photo": "abc", "action": "propose"}
    assert jm.list(kind="director", photo="abcdef", status="queued")[0]["id"] == item["id"]
    assert jm.list(kind="render") == []


# --- through the server ---------------------------------------------------------------------------------------
def test_batch_cancel_and_retry_endpoints(tmp_path):
    app = create_app(tmp_path, [])
    app.state.jobs._run = lambda job, progress: {}
    c = TestClient(app, **LOCAL)
    r = c.post("/api/jobs/batch", json={"jobs": [{"kind": "doctor"}, {"kind": "doctor"}, {"kind": "doctor"}]})
    assert r.status_code == 200 and len(r.json()) == 3
    assert c.post("/api/jobs/batch", json={"jobs": [{"kind": "doctor"}, {"kind": "nope"}]}).status_code == 400
    assert c.post("/api/jobs/batch", json={"jobs": []}).status_code == 400
    t = time.time()
    while any(j["status"] in ("queued", "running") for j in c.get("/api/jobs").json()):
        assert time.time() - t < 10
        time.sleep(0.05)
    assert len(c.get("/api/jobs").json()) == 3  # the bad batch queued nothing
    first = c.get("/api/jobs").json()[-1]["id"]
    assert c.post(f"/api/jobs/{first}/cancel", json={}).status_code == 409  # already done
    assert c.post(f"/api/jobs/{first}/retry", json={}).json()["retry_of"] == first
    assert c.post("/api/jobs/nope/cancel", json={}).status_code == 404


def test_cancelled_render_leaves_videos_and_edits_untouched(analyzed, monkeypatch):
    """A real final render, cancelled while it writes frames: final.mp4, every history copy and overrides.yaml stay
    byte-identical, and a later render still works."""
    from ssshots.ui import edits

    ws, _, by = analyzed
    backup = ws.overrides_path.read_text(encoding="utf-8") if ws.overrides_path.exists() else None
    try:
        # hand-made frames and no AI frame finder: no model loads (slow on the CPU), a short video
        edits.set_tour_spec(ws.overrides_path, by["detail_12mp.jpg"].id, {"mode": "manual", "frames": [
            {"box": [100, 100, 1800, 1056]}, {"box": [2100, 1900, 3900, 2912]}]}, None)
        style = load_style(overrides={"tour.use_florence": False, "resolution": "540p", "tour.dwell_s": 0.5, "tour.reveal_s": 1.0})
        ops.plan(ws, "detail_tour", style, photos=["detail_12mp.jpg"])
        _cancel_a_render(ws, monkeypatch)
    finally:
        if backup is None:
            ws.overrides_path.unlink(missing_ok=True)
        else:
            ws.overrides_path.write_text(backup, encoding="utf-8")


def _cancel_a_render(ws, monkeypatch):
    ops.render(ws, "detail_tour", name="final")
    stream = ws.stream_dir("detail_tour")

    def digest():
        files = [stream / "final.mp4", stream / "final_report.txt", ws.overrides_path, *sorted((stream / "history").glob("*"))]
        return {str(p.relative_to(ws.out_dir)): hashlib.sha1(p.read_bytes()).hexdigest() for p in files if p.is_file()}

    before = digest()
    writing = threading.Event()
    real_write = FrameWriter.write

    def slow_write(self, frame):
        writing.set()
        time.sleep(0.03)
        return real_write(self, frame)

    monkeypatch.setattr(FrameWriter, "write", slow_write)
    jm = JobManager(ws.project_dir, lambda slug: ws, start=False)
    job = jm.submit("render", ws.out_dir.name, {"stream": "detail_tour"})
    t = threading.Thread(target=jm.run_one, args=(jm._next(),))
    t.start()
    assert writing.wait(60)
    jm.cancel(job.id)
    t.join(60)
    assert job.status == "cancelled", job.log[-5:]
    assert digest() == before
    assert not [p for p in stream.glob("*.part.mp4")]
    monkeypatch.setattr(FrameWriter, "write", real_write)
    again = jm.retry(job.id)
    jm.run_one(jm._next())
    assert again.status == "done", again.error


def test_cancelled_is_not_swallowed_by_broad_handlers():
    with cancel.active(t := cancel.Token()):
        t.cancel()
        with pytest.raises(cancel.Cancelled):
            try:
                cancel.check()
            except Exception:  # noqa: BLE001 - the pipeline's skip-this-file handlers look like this
                pytest.fail("Cancelled was caught as an ordinary error")


def test_saving_one_job_from_many_threads(project):
    """Regression: the request thread and the worker saved the same job at once and Windows refused the replace."""
    jm = manager(project)
    job = jm.submit("analyze", "s")
    errors = []

    def hammer():
        try:
            for _ in range(40):
                jm._touch(job, save=True)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=hammer) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert json.loads((jm.dir / f"{job.id}.json").read_text(encoding="utf-8"))["id"] == job.id
