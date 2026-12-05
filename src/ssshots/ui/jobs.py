"""Background jobs for the UI: one worker thread, so only one pipeline run (and one GPU model) at a time.

Every job goes through `ssshots.ops`, exactly like the CLI, so it writes the same plans, renders and
run records. Progress messages and pipeline warnings stream into the job's log for the browser.

The queue is kept on disk (PLAN_003 R2): one JSON file per job in `out/_jobs/`. Queued jobs carry on after a
restart; a job that was running when SSShots closed is marked `interrupted` and can be retried. A job can be cancelled.
A queued plan uses the edits (overrides.yaml) as they were when it was queued, and a queued preview or render the plan
as it was then, unless a planning job queued before it is still to run (then it renders that plan, as intended).
"""

from __future__ import annotations

import itertools
import json
import logging
import shutil
import threading
import time
import traceback
from collections import deque
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import ops
from ..core import cancel
from ..core.config import load_style
from ..core.io import atomic_write_text
from ..core.workspace import Workspace

KINDS = ("analyze", "plan", "preview", "render", "eval", "doctor", "suggest", "caption", "director", "post_words", "post_sync")
FINISHED = ("done", "failed", "cancelled", "interrupted")
KEEP = 200  # finished jobs kept on disk (oldest removed first)
LOG_KEEP = 2000  # log lines kept per job (the last ones)
SAVE_EVERY_S = 2.0  # a running job's file is rewritten at most this often (and always when its state changes)
_counter = itertools.count(1)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class Job:
    id: str
    kind: str
    slug: str
    params: dict[str, Any]
    status: str = "queued"  # queued | running | done | failed | cancelled | interrupted
    created: str = field(default_factory=_now)
    started: str | None = None
    ended: str | None = None
    log: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    run: str | None = None  # run record path
    retry_of: str | None = None
    frozen: dict[str, str] = field(default_factory=dict)  # {"overrides" | "plan": file in out/_jobs/}
    # not saved:
    v: int = field(default=0, repr=False, compare=False)  # change counter, for the live stream
    saved_at: float = field(default=0.0, repr=False, compare=False)

    def public(self, with_log: bool = False, compact: bool = False) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if f.name not in ("v", "saved_at", "frozen", "log")}
        if with_log:
            d["log"] = list(self.log)
        else:
            d["log_lines"] = len(self.log)
        if compact:  # for lists over mobile data: small parameters only, no results
            d["params"] = {k: v for k, v in self.params.items()
                           if isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) <= 80)}
            d.pop("summary")
        return d

    def stored(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if f.name not in ("v", "saved_at")}
        if len(self.log) > LOG_KEEP:
            d["log"] = ["[earlier lines left out]"] + self.log[-LOG_KEEP:]
        return d


class _JobLogHandler(logging.Handler):
    def __init__(self, job: Job, touch):
        super().__init__(level=logging.INFO)
        self.job, self.touch = job, touch

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith("ssshots"):
            self.job.log.append(f"[{record.levelname.lower()}] {record.getMessage()}")
            self.touch(self.job)


class JobManager:
    def __init__(self, project_dir: Path, workspaces, *, start: bool = True):
        self.project_dir = project_dir
        self.workspaces = workspaces  # callable slug -> Workspace
        self.dir = project_dir / "out" / "_jobs"
        self.jobs: dict[str, Job] = {}
        self.version = 0
        self._queue: deque[str] = deque()
        self._cond = threading.Condition()
        self._save_lock = threading.Lock()
        self._tokens: dict[str, cancel.Token] = {}
        self._load()
        if start:
            threading.Thread(target=self._worker, name="ssshots-jobs", daemon=True).start()

    # --- storage ------------------------------------------------------------------------
    def _path(self, job_id: str) -> Path:
        return self.dir / f"{job_id}.json"

    def _save(self, job: Job) -> None:
        """One save at a time (the request thread and the worker may save the same job at once, and Windows refuses a
        second replace of the same file meanwhile); a file briefly locked by e.g. a virus scanner is tried again."""
        with self._save_lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            text = json.dumps(job.stored(), ensure_ascii=False)
            for attempt in range(5):
                try:
                    atomic_write_text(self._path(job.id), text)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            job.saved_at = time.monotonic()

    def _touch(self, job: Job, *, save: bool = False) -> None:
        """Something about the job changed: tell the live stream, and save (now, or soon for log lines)."""
        with self._cond:
            self.version += 1
            job.v = self.version
            self._cond.notify_all()
        if save:
            self._save(job)
        elif time.monotonic() - job.saved_at >= SAVE_EVERY_S:
            try:  # (only new log lines: a failed save is caught up by the next one)
                self._save(job)
            except OSError:
                pass

    def _load(self) -> None:
        if not self.dir.is_dir():
            return
        found: list[Job] = []
        names = {f.name for f in fields(Job)} - {"v", "saved_at"}
        for p in self.dir.glob("j*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                found.append(Job(**{k: v for k, v in d.items() if k in names}))
            except Exception:  # noqa: BLE001 - a damaged record must not stop the app
                logging.getLogger("ssshots").warning("skipped an unreadable job record: %s", p.name)
        found.sort(key=lambda j: (j.created, j.id))
        for j in found:
            self.jobs[j.id] = j
            if j.status == "running":  # SSShots closed while it ran
                j.status, j.ended = "interrupted", _now()
                j.log.append("[stopped] SSShots was closed while this was running. Retry to run it again.")
                self._unfreeze(j)
                self._save(j)
            elif j.status == "queued":
                self._queue.append(j.id)
        self._prune()

    def _prune(self) -> None:
        done = [j for j in self.jobs.values() if j.status in FINISHED]
        for j in done[:max(0, len(done) - KEEP)]:
            del self.jobs[j.id]
            self._unfreeze(j)
            self._path(j.id).unlink(missing_ok=True)

    def _freeze(self, job: Job) -> None:
        """Keep the edits (plan) or the plan (preview/render) as they are now, for when the job runs."""
        if job.kind not in ("plan", "preview", "render"):
            return
        ws: Workspace = self.workspaces(job.slug)
        self.dir.mkdir(parents=True, exist_ok=True)
        if job.kind == "plan":
            dst = self.dir / f"{job.id}.overrides.yaml"
            if ws.overrides_path.exists():
                shutil.copyfile(ws.overrides_path, dst)
            else:
                dst.write_text("", encoding="utf-8")  # no edits yet: plan without any, even if some are made meanwhile
            job.frozen["overrides"] = dst.name
            return
        stream = job.params.get("stream", "detail_tour")
        ahead = any(o.kind == "plan" and o.slug == job.slug and o.params.get("stream", "detail_tour") == stream
                    and o.status in ("queued", "running") for o in self.jobs.values() if o.id != job.id)
        plan = ws.stream_dir(stream) / "edit_plan.json"
        if not ahead and plan.exists():
            dst = self.dir / f"{job.id}.plan.json"
            shutil.copyfile(plan, dst)
            job.frozen["plan"] = dst.name

    def _unfreeze(self, job: Job) -> None:
        for name in job.frozen.values():
            (self.dir / name).unlink(missing_ok=True)

    # --- public -------------------------------------------------------------------------
    def submit(self, kind: str, slug: str, params: dict[str, Any] | None = None, *, retry_of: str | None = None) -> Job:
        if kind not in KINDS:
            raise ValueError(f"unknown job kind '{kind}'")
        with self._cond:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            job_id = f"j{stamp}-{next(_counter):03d}"
            while job_id in self.jobs or self._path(job_id).exists():
                job_id = f"j{stamp}-{next(_counter):03d}"
            job = Job(id=job_id, kind=kind, slug=slug, params=params or {}, retry_of=retry_of)
            self._freeze(job)
            self.jobs[job.id] = job
            self._queue.append(job.id)
            self._prune()
        self._touch(job, save=True)
        return job

    def submit_many(self, items: list[dict]) -> list[Job]:
        bad = [i.get("kind") for i in items if i.get("kind") not in KINDS]
        if bad:
            raise ValueError(f"unknown job kind '{bad[0]}'")
        return [self.submit(i["kind"], i.get("slug", ""), i.get("params") or {}) for i in items]

    def cancel(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        with self._cond:
            if job.status == "queued":
                if job_id in self._queue:
                    self._queue.remove(job_id)
                job.status, job.ended = "cancelled", _now()
                job.log.append("[cancelled] before it started")
                self._unfreeze(job)
            elif job.status == "running":
                self._tokens[job_id].cancel()
                job.log.append("[cancel] stopping at the next safe point…")
            else:
                raise ValueError(f"this job has already {job.status if job.status != 'done' else 'finished'}")
        self._touch(job, save=True)
        return job

    def retry(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        if job.status not in FINISHED:
            raise ValueError("this job hasn't finished")
        return self.submit(job.kind, job.slug, job.params, retry_of=job.id)

    def list(self, *, kind: str | None = None, photo: str | None = None, status: str | None = None,
             compact: bool = True) -> list[dict]:
        out = []
        for j in reversed(self.jobs.values()):
            mine = str(j.params.get("photo", ""))  # photo ids may be given in full or as a prefix, on either side
            if (kind and j.kind != kind) or (status and j.status != status) \
                    or (photo and not (mine and (mine.startswith(photo) or photo.startswith(mine)))):
                continue
            out.append(j.public(compact=compact))
        return out

    def changed_since(self, version: int) -> list[dict]:
        return [j.public(compact=True) for j in self.jobs.values() if j.v > version]

    def wait_change(self, version: int, timeout: float) -> int:
        with self._cond:
            self._cond.wait_for(lambda: self.version != version, timeout=timeout)
            return self.version

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def busy(self) -> bool:
        return any(j.status in ("queued", "running") for j in self.jobs.values())

    # --- worker -------------------------------------------------------------------------
    def _next(self) -> Job:
        with self._cond:
            while True:
                while self._queue:
                    job = self.jobs.get(self._queue.popleft())
                    if job is not None and job.status == "queued":
                        job.status, job.started = "running", _now()
                        self._tokens[job.id] = cancel.Token()
                        return job
                self._cond.wait()

    def _worker(self) -> None:
        while True:
            self.run_one(self._next())

    def run_one(self, job: Job) -> None:
        self._touch(job, save=True)
        handler = _JobLogHandler(job, self._touch)
        logging.getLogger("ssshots").addHandler(handler)
        logging.getLogger("ssshots").setLevel(logging.INFO)
        t0 = time.perf_counter()
        token = self._tokens.setdefault(job.id, cancel.Token())

        def progress(msg: str) -> None:
            cancel.check()
            job.log.append(f"{time.perf_counter() - t0:7.1f}s  {msg}")
            self._touch(job)

        try:
            with cancel.active(token):
                job.summary = self._run(job, progress)
            job.status = "done"
        except cancel.Cancelled:
            job.status = "cancelled"
            job.log.append("[cancelled] stopped; nothing it made replaced your videos or edits")
        except Exception as e:  # noqa: BLE001 - report every failure to the UI
            job.status = "failed"
            job.error = f"{type(e).__name__}: {e}"
            job.log.append("[error] " + "".join(traceback.format_exception_only(e)).strip())
        finally:
            logging.getLogger("ssshots").removeHandler(handler)
            self._tokens.pop(job.id, None)
            self._unfreeze(job)
            job.ended = _now()
            job.log.append(f"{time.perf_counter() - t0:7.1f}s  {job.status} after {time.perf_counter() - t0:.1f}s")
            self._touch(job, save=True)

    def _run(self, job: Job, progress) -> dict:
        p = job.params
        if job.kind == "doctor":
            from ..doctor import collect_checks

            return {"checks": [asdict(c) for c in collect_checks(self.project_dir)]}
        ws: Workspace = self.workspaces(job.slug)
        if "overrides" in job.frozen:
            ws = Workspace(ws.project_dir, ws.input_dir, overrides_file=self.dir / job.frozen["overrides"])
        sets = p.get("set") or {}
        style_path = Path(p["style"]) if p.get("style") else None
        if style_path is not None and not style_path.is_absolute():  # profiles are given relative to the project
            style_path = self.project_dir / style_path
        style = load_style(style_path, sets)
        plan_path = self.dir / job.frozen["plan"] if "plan" in job.frozen else None
        if job.kind == "analyze":
            res = ops.analyze(ws, style, sets=sets, style_path=style_path, progress=progress)
        elif job.kind == "plan":
            res = ops.plan(ws, p.get("stream", "detail_tour"), style, photos=p.get("photos") or None, sets=sets,
                           style_path=style_path, progress=progress)
        elif job.kind == "director":
            from ..core.config import ASPECTS

            res = ops.director(ws, p["photo"], p["action"], model=p.get("model"), n=int(p.get("n", 6)),
                               query=str(p.get("query", "")), frames=p.get("frames"),
                               brief=str(p.get("brief", "")), again=bool(p.get("again")),
                               aspect=ASPECTS.get(p.get("aspect"), 16 / 9), progress=progress)
        elif job.kind == "caption":
            res = ops.caption(ws, p["photo"], p.get("boxes") or [], progress=progress)
        elif job.kind == "post_words":
            res = ops.post_words(ws, p.get("stream", ""), p.get("export", ""), model=p.get("model"), progress=progress)
        elif job.kind == "post_sync":
            res = ops.post_sync(ws, p.get("stream", ""), p.get("export", ""), track=p.get("track") or None, progress=progress)
        elif job.kind == "suggest":
            res = ops.suggest(ws, style, p.get("photos") or [], progress=progress)
        elif job.kind == "preview":
            res = ops.render(ws, p.get("stream", "detail_tour"), name="preview", height=540, quality=23,
                             plan_path=plan_path, progress=progress)
        elif job.kind == "render":
            res = ops.render(ws, p.get("stream", "detail_tour"), name="final", quality=int(p.get("quality", 18)),
                             plan_path=plan_path, progress=progress)
        else:  # eval
            return self._eval(ws, p, progress)
        job.run = str(res.run)
        return res.summary

    @staticmethod
    def _eval(ws: Workspace, p: dict, progress) -> dict:
        from ..core.io import read_json
        from ..core.schema import MediaIndex
        from ..eval import quality as ev

        labels_path = Path(p["labels"]) if p.get("labels") else ws.input_dir / "labels.yaml"
        rep = ev.evaluate(MediaIndex.model_validate(read_json(ws.assets_path)), ev.load_labels(labels_path))
        progress(f"agreement {rep.agreement:.1%} ({rep.agree}/{rep.labelled})")
        return {"agreement": rep.agreement, "labelled": rep.labelled, "false_keeps": rep.false_keeps,
                "false_rejects": rep.false_rejects, "disagreements": rep.disagreements, "missing": rep.missing}
