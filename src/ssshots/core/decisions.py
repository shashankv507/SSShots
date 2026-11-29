"""Decisions log: one JSON line per keep/reject/trim/select verdict.

`render_report.txt` and the contact sheet are generated from this file, so every verdict anywhere
in the pipeline must go through `DecisionLog.record`.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pydantic import BaseModel


class Decision(BaseModel):
    stage: str  # e.g. "scan", "photo_quality", "video_quality", "detail_tour"
    subject: str  # asset id, or "<asset id>@<t0>-<t1>" for windows, or plan item id
    verdict: str  # keep | reject | trim | select | skip | override
    reason: str  # short machine-friendly code: blurry, too_shaky, duplicate_of:<id>, ...
    metrics: dict[str, Any] = {}
    note: str = ""


class DecisionLog:
    def __init__(self, path: Path, *, append: bool = False):
        """`append=False` starts the stage's log fresh, so it reflects only the latest run."""
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("a" if append else "w", encoding="utf-8")

    def record(self, stage: str, subject: str, verdict: str, reason: str, note: str = "", **metrics: Any) -> None:
        d = Decision(stage=stage, subject=subject, verdict=verdict, reason=reason, metrics=metrics, note=note)
        self._fh.write(d.model_dump_json() + "\n")

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> DecisionLog:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def read_decisions(path: Path) -> Iterator[Decision]:
    if not path.exists():
        return
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield Decision.model_validate(json.loads(line))
