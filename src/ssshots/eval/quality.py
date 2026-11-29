"""Quality-filter evaluation against human labels (plan 2.13, gate G1).

labels.yaml (paths relative to the input folder):

    assets:
      IMG_0001.HEIC: keep
      VID_0003.MOV: reject:too_shaky     # reason is optional; checked when given
      IMG_0007.JPG: reject

`ssshots eval init` writes this file pre-filled with the current predictions, so labelling means
correcting only the ones you disagree with. `ssshots eval quality --sweep key=lo:hi:step` re-runs
only the cheap verdict step for each value, using cached metrics.
"""

from __future__ import annotations

import copy
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

from ..core.config import StyleConfig
from ..core.overrides import Overrides
from ..core.schema import MediaIndex
from ..core.workspace import Workspace
from ..ingest.analyze import analyze

HEADER = """\
# Quality labels for `ssshots eval quality`.
# One line per file: keep | reject | reject:<reason>
# Reasons: blurry, too_shaky, pocket, duplicate_of, low_resolution, too_short, overexposed, underexposed
# Pre-filled from the pipeline's current predictions: fix the ones you disagree with,
# then delete the `# predicted` comments if you like. Lines you leave unchanged count as agreement.
"""


def _norm(path: str) -> str:
    return path.replace("\\", "/")


def _verdict_string(verdict: str, reasons: list[str]) -> str:
    return "keep" if verdict == "keep" else f"reject:{reasons[0].split(':')[0]}" if reasons else "reject"


def init_labels(index: MediaIndex, path: Path) -> tuple[Path, int]:
    """Write/extend labels.yaml with predictions for files not yet labelled. Returns (path, added)."""
    existing = load_labels(path) if path.exists() else {}
    lines = [] if path.exists() else [HEADER, "assets:"]
    added = 0
    for a in sorted(index.assets, key=lambda a: a.path.lower()):
        key = _norm(a.path)
        if key in existing:
            continue
        lines.append(f"  {json.dumps(key, ensure_ascii=False)}: "
                     f"{_verdict_string(a.verdict, a.reasons)}   # predicted")
        added += 1
    with path.open("a" if path.exists() else "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path, added


def load_labels(path: Path) -> dict[str, str]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    labels = {_norm(str(k)): str(v).strip() for k, v in (data.get("assets") or {}).items()}
    bad = {k: v for k, v in labels.items() if v.split(":")[0] not in ("keep", "reject")}
    if bad:
        raise ValueError(f"labels must be keep|reject[:reason]; bad entries: {bad}")
    return labels


@dataclass
class EvalReport:
    labelled: int = 0
    agree: int = 0
    reason_checked: int = 0
    reason_agree: int = 0
    confusion: Counter = field(default_factory=Counter)  # (label, predicted) -> n
    disagreements: list[tuple[str, str, str]] = field(default_factory=list)  # path, label, predicted
    missing: list[str] = field(default_factory=list)  # labelled paths not in the index

    @property
    def agreement(self) -> float:
        return self.agree / self.labelled if self.labelled else 0.0

    @property
    def false_keeps(self) -> int:
        return self.confusion[("reject", "keep")]

    @property
    def false_rejects(self) -> int:
        return self.confusion[("keep", "reject")]


def evaluate(index: MediaIndex, labels: dict[str, str]) -> EvalReport:
    rep = EvalReport()
    by_path = {_norm(a.path): a for a in index.assets}
    for path, label in sorted(labels.items()):
        a = by_path.get(path)
        if a is None:
            rep.missing.append(path)
            continue
        want, _, want_reason = label.partition(":")
        got = a.verdict
        rep.labelled += 1
        rep.confusion[(want, got)] += 1
        ok = want == got
        if ok and want == "reject" and want_reason:
            rep.reason_checked += 1
            got_reasons = {r.split(":")[0] for r in a.reasons}
            if want_reason in got_reasons:
                rep.reason_agree += 1
            else:
                ok = False
        rep.agree += ok
        if not ok:
            rep.disagreements.append((path, label, _verdict_string(a.verdict, a.reasons)))
    return rep


def parse_sweep(spec: str) -> tuple[str, list[float]]:
    """'quality.jitter_max=0.004:0.012:0.001' -> ('quality.jitter_max', [0.004, ..., 0.012])."""
    key, _, rng = spec.partition("=")
    parts = [float(x) for x in rng.split(":")]
    if len(parts) != 3 or parts[2] <= 0 or parts[1] < parts[0]:
        raise ValueError(f"bad sweep '{spec}': use key=lo:hi:step")
    lo, hi, step = parts
    values = np.arange(lo, hi + step / 2, step)
    return key.strip(), [round(float(v), 10) for v in values]


def sweep(ws: Workspace, style: StyleConfig, labels: dict[str, str], key: str, values: list[float],
          overrides: Overrides | None = None) -> list[tuple[float, EvalReport]]:
    from ..core.config import _set_dotted

    results = []
    base = style.model_dump()
    for v in values:
        data = copy.deepcopy(base)
        _set_dotted(data, key, v)
        trial = StyleConfig.model_validate(data)
        r = analyze(ws, trial, overrides, write=False)
        results.append((v, evaluate(r.index, labels)))
    return results
