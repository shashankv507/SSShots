"""Background jobs for the UI: one worker thread, so only one pipeline run (and one GPU model) at a time.

Every job goes through `ssshots.ops`, exactly like the CLI, so it writes the same plans, renders and
run records. Progress messages and pipeline warnings stream into the job's log for the browser.
"""

from __future__ import annotations

import itertools
import logging
import queue
import threading
import time
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import ops
from ..core.config import load_style
from ..core.workspace import Workspace

KINDS = ("analyze", "plan", "preview", "render", "eval", "doctor", "suggest", "caption", "director")
_ids = itertools.count(1)


@dataclass
class Job:
    id: str
    kind: str
    slug: str
    params: dict[str, Any]
    status: str = "queued"  # queued | running | done | failed
    created: str = field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))
    started: str | None = None
    ended: str | None = None
    log: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    run: str | None = None  # run record path

    def public(self, with_log: bool = False) -> dict:
        d = asdict(self)
        if not with_log:
            d["log_lines"] = len(d.pop("log"))
        return d


class _JobLogHandler(logging.Handler):
    def __init__(self, job: Job):
        super().__init__(level=logging.INFO)
        self.job = job

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith("ssshots"):
            self.job.log.append(f"[{record.levelname.lower()}] {record.getMessage()}")


class JobManager:
    def __init__(self, project_dir: Path, workspaces):
        self.project_dir = project_dir
        self.workspaces = workspaces  # callable slug -> Workspace
        self.jobs: dict[str, Job] = {}
        self._queue: queue.Queue[Job] = queue.Queue()
        self._lock = threading.Lock()
        threading.Thread(target=self._worker, name="ssshots-jobs", daemon=True).start()

    def submit(self, kind: str, slug: str, params: dict[str, Any] | None = None) -> Job:
        if kind not in KINDS:
            raise ValueError(f"unknown job kind '{kind}'")
        job = Job(id=f"j{next(_ids):04d}", kind=kind, slug=slug, params=params or {})
        with self._lock:
            self.jobs[job.id] = job
            for old in list(self.jobs)[:-50]:  # keep the last 50
                if self.jobs[old].status in ("done", "failed"):
                    del self.jobs[old]
        self._queue.put(job)
        return job

    def list(self) -> list[dict]:
        return [j.public() for j in reversed(self.jobs.values())]

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def busy(self) -> bool:
        return any(j.status in ("queued", "running") for j in self.jobs.values())

    # --- worker -------------------------------------------------------------------------
    def _worker(self) -> None:
        while True:
            job = self._queue.get()
            job.status = "running"
            job.started = datetime.now().astimezone().isoformat(timespec="seconds")
            handler = _JobLogHandler(job)
            logging.getLogger("ssshots").addHandler(handler)
            logging.getLogger("ssshots").setLevel(logging.INFO)
            t0 = time.perf_counter()

            def progress(msg: str) -> None:
                job.log.append(f"{time.perf_counter() - t0:7.1f}s  {msg}")

            try:
                job.summary = self._run(job, progress)
                job.status = "done"
            except Exception as e:  # noqa: BLE001 - report every failure to the UI
                job.status = "failed"
                job.error = f"{type(e).__name__}: {e}"
                job.log.append("[error] " + "".join(traceback.format_exception_only(e)).strip())
            finally:
                logging.getLogger("ssshots").removeHandler(handler)
                job.ended = datetime.now().astimezone().isoformat(timespec="seconds")
                progress(f"{job.status} after {time.perf_counter() - t0:.1f}s")

    def _run(self, job: Job, progress) -> dict:
        p = job.params
        if job.kind == "doctor":
            from ..doctor import collect_checks

            return {"checks": [asdict(c) for c in collect_checks(self.project_dir)]}
        ws: Workspace = self.workspaces(job.slug)
        sets = p.get("set") or {}
        style_path = Path(p["style"]) if p.get("style") else None
        if style_path is not None and not style_path.is_absolute():  # profiles are given relative to the project
            style_path = self.project_dir / style_path
        style = load_style(style_path, sets)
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
        elif job.kind == "suggest":
            res = ops.suggest(ws, style, p.get("photos") or [], progress=progress)
        elif job.kind == "preview":
            res = ops.render(ws, p.get("stream", "detail_tour"), name="preview", height=540, quality=23,
                             progress=progress)
        elif job.kind == "render":
            res = ops.render(ws, p.get("stream", "detail_tour"), name="final", quality=int(p.get("quality", 18)),
                             progress=progress)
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
