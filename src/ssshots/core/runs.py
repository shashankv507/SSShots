"""Run records: one JSON file per pipeline run, for observability (PLAN_002 UI-1).

    out/<input>/runs/<YYYYmmdd-HHMMSS>-<command>.json

Written by the CLI and by UI jobs alike (both go through `ssshots.ops`). A record holds the command
and settings, per-stage timings and recompute counts, the GPU models used with their peak memory,
the progress log, a result summary, and any error.
"""

from __future__ import annotations

import time
import traceback
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from . import models
from .io import read_json, write_json


class RunRecorder:
    def __init__(self, runs_dir: Path, command: str, input_dir: Path, settings: dict[str, Any] | None = None,
                 progress=None):
        self.runs_dir = runs_dir
        now = datetime.now().astimezone()
        self.data: dict[str, Any] = {
            "id": f"{now:%Y%m%d-%H%M%S}-{command}", "command": command, "input_dir": str(input_dir),
            "started": now.isoformat(timespec="seconds"), "ended": None, "seconds": None, "status": "running",
            "error": None, "settings": settings or {}, "stages": [], "models": [], "summary": {}, "log": [],
        }
        self._t0 = time.perf_counter()
        self._models_before = len(models.RUNS)
        self._progress = progress

    @property
    def path(self) -> Path:
        return self.runs_dir / f"{self.data['id']}.json"

    def log(self, msg: str) -> None:
        line = f"{time.perf_counter() - self._t0:7.1f}s  {msg}"
        self.data["log"].append(line)
        if self._progress:
            self._progress(msg)

    @contextmanager
    def stage(self, name: str):
        t = time.perf_counter()
        entry: dict[str, Any] = {"name": name, "seconds": None, "computed": None}
        self.data["stages"].append(entry)
        try:
            yield entry
        finally:
            entry["seconds"] = round(time.perf_counter() - t, 2)

    def add_stages(self, timings: dict[str, float], computed: dict[str, int] | None = None) -> None:
        """Stages measured inside a pipeline function (e.g. analyze's per-step timings)."""
        computed = computed or {}
        aliases = {"photo_quality": "photo_metrics", "video_quality": "video_metrics"}
        for name, secs in timings.items():
            self.data["stages"].append({"name": name, "seconds": secs,
                                        "computed": computed.get(name, computed.get(aliases.get(name, ""), None))})

    def finish(self, error: BaseException | None = None) -> Path:
        self.data["ended"] = datetime.now().astimezone().isoformat(timespec="seconds")
        self.data["seconds"] = round(time.perf_counter() - self._t0, 2)
        self.data["models"] = [{"name": r.name, "device": r.device, "peak_gb": round(r.peak_bytes / 1024**3, 3),
                                "seconds": round(r.seconds, 1)} for r in models.RUNS[self._models_before:]]
        if error is None:
            self.data["status"] = "ok"
        else:
            self.data["status"] = "failed"
            self.data["error"] = f"{type(error).__name__}: {error}"
            self.data["traceback"] = "".join(traceback.format_exception(error))[-4000:]
        write_json(self.path, self.data)
        return self.path


@contextmanager
def recorded(runs_dir: Path, command: str, input_dir: Path, settings: dict | None = None, progress=None):
    """`with recorded(...) as rec:` — the record is written even if the run fails (and the error re-raised)."""
    rec = RunRecorder(runs_dir, command, input_dir, settings, progress)
    try:
        yield rec
    except BaseException as e:
        rec.finish(e)
        raise
    else:
        rec.finish()


def list_runs(runs_dir: Path, limit: int = 100) -> list[dict]:
    """Newest first, without the bulky log/traceback."""
    out = []
    for p in sorted(runs_dir.glob("*.json"), reverse=True)[:limit]:
        try:
            d = read_json(p)
        except Exception:  # noqa: BLE001 - a half-written record must not break the listing
            continue
        d.pop("log", None)
        d.pop("traceback", None)
        out.append(d)
    return out
