"""Tune screen backend (PLAN_002 UI-3): settings schema, profiles, live quality re-scoring, sweeps.

Profiles are ordinary style files in `<project>/config/styles/<name>.yaml` holding only the settings that
differ from the defaults, so `ssshots plan --style config/styles/<name>.yaml` reproduces exactly what the
UI shows. Re-scoring uses `analyze(write=False)`: cached measurements only, nothing written.
"""

from __future__ import annotations

import re
import typing
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from ..core.config import StyleConfig, load_style
from ..core.config_meta import META, SECTIONS
from ..core.io import atomic_write_text, read_json
from ..core.overrides import load_overrides
from ..core.schema import MediaIndex
from ..core.workspace import Workspace
from ..docs_gen import leaves

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
DEFAULTS = {k: v for k, v in leaves()}


class BadSettings(ValueError):
    pass


# --- schema -----------------------------------------------------------------------------------
def _field(dotted: str):
    model: type[BaseModel] = StyleConfig
    parts = dotted.split(".")
    for p in parts[:-1]:
        model = model.model_fields[p].annotation  # type: ignore[assignment]
    return model.model_fields[parts[-1]]


def _kind(dotted: str) -> tuple[str, list | None]:
    ann = _field(dotted).annotation
    origin = typing.get_origin(ann)
    if origin is typing.Literal:
        return "enum", list(typing.get_args(ann))
    args = [a for a in typing.get_args(ann) if a is not type(None)]
    base = args[0] if origin in (typing.Union, getattr(__import__("types"), "UnionType", None)) and args else ann
    if base is bool:
        return "bool", None
    if base is int:
        return "int", None
    if base is float:
        return "float", None
    if typing.get_origin(base) is list or base is list:
        return "list", None
    if typing.get_origin(base) is dict or base is dict:
        return "dict", None
    return "text", None


def schema() -> dict:
    out = []
    for sec, (title, keys) in SECTIONS.items():
        if keys is None:
            keys = [k for k in DEFAULTS if k.startswith(sec + ".")]
        fields = []
        for k in keys:
            kind, options = _kind(k)
            m = META[k]
            fields.append({"key": k, "kind": kind, "options": options, "default": DEFAULTS[k], "desc": m["desc"],
                           "when": m["when"], "cost": m["cost"], "lo": m.get("lo"), "hi": m.get("hi"),
                           "step": m.get("step")})
        out.append({"id": sec, "title": title, "fields": fields})
    return {"sections": out}


# --- values <-> files ---------------------------------------------------------------------------------
def flatten(d: dict, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and key not in DEFAULTS:  # nested section (tour.weights is a value)
            out |= flatten(v, key + ".")
        else:
            out[key] = v
    return out


def nest(flat: dict[str, Any]) -> dict:
    out: dict = {}
    for key, v in flat.items():
        node = out
        *head, last = key.split(".")
        for h in head:
            node = node.setdefault(h, {})
        node[last] = v
    return out


def validate(values: dict[str, Any]) -> StyleConfig:
    """Defaults + `values` (dotted keys). Raises BadSettings with readable messages."""
    unknown = [k for k in values if k not in DEFAULTS]
    if unknown:
        raise BadSettings(f"unknown settings: {', '.join(unknown)}")
    try:
        return load_style(overrides=dict(values))
    except ValidationError as e:
        raise BadSettings("; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors())) from e


def changed(values: dict[str, Any]) -> dict[str, Any]:
    """Only the settings that differ from the defaults (after validation/coercion)."""
    style = validate(values).model_dump(mode="json")
    flat = flatten(style)
    return {k: v for k, v in flat.items() if v != DEFAULTS[k] and not (DEFAULTS[k] is None and v is None)}


def profiles_dir(project_dir: Path) -> Path:
    return project_dir / "config" / "styles"


def list_profiles(project_dir: Path) -> list[dict]:
    out = []
    for p in sorted(profiles_dir(project_dir).glob("*.yaml")):
        try:
            data = flatten(yaml.safe_load(p.read_text(encoding="utf-8")) or {})
        except yaml.YAMLError:
            data = {}
        out.append({"name": p.stem, "path": str(p.relative_to(project_dir)).replace("\\", "/"), "changes": len(data)})
    return out


def load_profile(project_dir: Path, name: str) -> dict[str, Any]:
    p = _profile_path(project_dir, name)
    if not p.exists():
        raise FileNotFoundError(f"no profile '{name}'")
    return flatten(yaml.safe_load(p.read_text(encoding="utf-8")) or {})


def save_profile(project_dir: Path, name: str, values: dict[str, Any]) -> dict:
    diff = changed(values)
    p = _profile_path(project_dir, name)
    header = (f"# SSShots style profile '{name}' (saved from the Settings screen). Only settings that differ from\n"
              f"# config/default_style.yaml. Use with: uv run ssshots plan <folder> --style {p.relative_to(project_dir).as_posix()}\n")
    body = yaml.safe_dump(nest(diff), sort_keys=True, allow_unicode=True) if diff else "{}\n"
    atomic_write_text(p, header + body)
    return {"name": name, "path": str(p.relative_to(project_dir)).replace("\\", "/"), "changes": len(diff)}


def delete_profile(project_dir: Path, name: str) -> None:
    _profile_path(project_dir, name).unlink(missing_ok=True)


def _profile_path(project_dir: Path, name: str) -> Path:
    if not NAME_RE.match(name or ""):
        raise BadSettings("profile names: letters, digits, - and _, up to 40 characters")
    return profiles_dir(project_dir) / f"{name}.yaml"


# --- live re-scoring ---------------------------------------------------------------------------------------
def evaluate(ws: Workspace, values: dict[str, Any]) -> dict:
    """Keep/reject verdicts under these settings vs the current index (and your labels, if any)."""
    from ..ingest.analyze import analyze

    style = validate(values)
    current = MediaIndex.model_validate(read_json(ws.assets_path)).by_id() if ws.assets_path.exists() else {}
    r = analyze(ws, style, load_overrides(ws.overrides_path), write=False)
    flips = []
    for a in r.index.assets:
        before = current.get(a.id)
        if before is not None and before.verdict != a.verdict:
            flips.append({"id": a.id, "path": a.path, "kind": a.kind.value, "before": before.verdict, "after": a.verdict,
                          "reasons": a.reasons})
    out: dict[str, Any] = {
        "total": len(r.index.assets), "kept": r.kept, "rejected": dict(Counter(x.split(":")[0] for a in r.index.assets
                                                                                 for x in a.reasons).most_common()),
        "by_kind": {k: {"kept": sum(a.verdict == "keep" for a in r.index.assets if a.kind.value == k),
                        "total": sum(a.kind.value == k for a in r.index.assets)} for k in ("image", "video")},
        "flips": flips, "labels": None,
    }
    labels_path = ws.input_dir / "labels.yaml"
    if labels_path.exists():
        from ..eval import quality as ev

        rep = ev.evaluate(r.index, ev.load_labels(labels_path))
        out["labels"] = {"agreement": rep.agreement, "labelled": rep.labelled, "false_keeps": rep.false_keeps,
                         "false_rejects": rep.false_rejects, "disagreements": rep.disagreements[:50]}
    return out


def sweep(ws: Workspace, values: dict[str, Any], key: str, lo: float, hi: float, steps: int) -> dict:
    if not key.startswith("quality.") or META.get(key, {}).get("cost") != "verdict":
        raise BadSettings("sweeps are for quality thresholds (instant re-scoring)")
    steps = max(2, min(25, int(steps)))
    kind = _kind(key)[0]
    pts = []
    for i in range(steps):
        v = lo + (hi - lo) * i / (steps - 1)
        v = int(round(v)) if kind == "int" else round(v, 6)
        if pts and pts[-1]["value"] == v:
            continue
        e = evaluate(ws, {**values, key: v})
        pts.append({"value": v, "kept": e["kept"], "agreement": (e["labels"] or {}).get("agreement"),
                    "false_keeps": (e["labels"] or {}).get("false_keeps"),
                    "false_rejects": (e["labels"] or {}).get("false_rejects")})
    return {"key": key, "points": pts}
