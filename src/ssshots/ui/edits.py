"""The only files the UI writes: overrides.yaml and labels.yaml (style profiles arrive in UI-3).

Edits are round-trip (ruamel.yaml), so comments and layout a person wrote by hand survive. Every
write is guarded by the file's modification time as the browser last saw it: if the file changed in
between (a hand edit, another tab), the write is refused with `Conflict` instead of overwriting.
"""

from __future__ import annotations

import io
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from ..core.io import atomic_write_text
from ..core.overrides import Overrides

OVERRIDES_HEADER = """\
# Hand edits for this input folder: honoured by `ssshots analyze` (ban) and `ssshots plan`.
# Written by you or by the SSShots UI (comments are preserved). Reference: docs/USAGE.md#overridesyaml
"""


class Conflict(Exception):
    """The file changed since the caller last read it."""


def _yaml() -> YAML:
    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.width = 120
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def mtime(path: Path) -> str:
    """The file's version stamp, as text: nanosecond times (~1.8e18) don't survive JavaScript numbers (2^53),
    so a numeric stamp came back from the browser rounded and every save looked like a conflict."""
    return str(path.stat().st_mtime_ns) if path.exists() else "0"


def _check(path: Path, expected_mtime: str | int | None) -> None:
    if expected_mtime is not None and mtime(path) != str(expected_mtime):
        raise Conflict(f"{path.name} changed since it was loaded; reload and try again")


def _load(path: Path, header: str) -> CommentedMap:
    y = _yaml()
    if path.exists() and path.read_text(encoding="utf-8").strip():
        data = y.load(path.read_text(encoding="utf-8"))
        return data if isinstance(data, CommentedMap) else CommentedMap()
    data = y.load(header + "{}\n") if header else CommentedMap()
    return data if isinstance(data, CommentedMap) else CommentedMap()


def _dump(path: Path, data: CommentedMap) -> str:
    buf = io.StringIO()
    _yaml().dump(data, buf)
    atomic_write_text(path, buf.getvalue())
    return mtime(path)


def read_text(path: Path) -> dict:
    return {"exists": path.exists(), "text": path.read_text(encoding="utf-8") if path.exists() else "",
            "mtime": mtime(path)}


def set_list_member(path: Path, key: str, value: str, present: bool, expected_mtime: str | int | None) -> str:
    """Add or remove `value` in the top-level list `key` (e.g. ban / pin). Returns the new mtime."""
    _check(path, expected_mtime)
    data = _load(path, OVERRIDES_HEADER)
    seq = data.get(key)
    if not isinstance(seq, CommentedSeq):
        seq = CommentedSeq(list(seq or []))
        data[key] = seq
    items = [str(v) for v in seq]
    if present and value not in items:
        seq.append(value)
    if not present:
        for i in reversed(range(len(seq))):
            if str(seq[i]) == value:
                del seq[i]
    if not seq:
        del data[key]
    Overrides.model_validate(_plain(data))  # never write something the pipeline would reject
    return _dump(path, data)


def set_tour_spec(path: Path, asset_id: str, spec: dict | None, expected_mtime: str | int | None) -> str:
    """Write (or with None, remove) one photo's Tour Studio spec under `tour:`, keyed by a 12-char id prefix.
    Any other key for the same photo (a different prefix, or a legacy `roi:` entry) is replaced."""
    from ruamel.yaml.comments import CommentedSeq as Seq

    _check(path, expected_mtime)
    data = _load(path, OVERRIDES_HEADER)
    for section in ("tour", "roi"):
        block = data.get(section)
        if isinstance(block, dict):
            for key in [k for k in block if asset_id.startswith(str(k))]:
                del block[key]
            if not block:
                del data[section]
    if spec is not None:
        tour = data.get("tour")
        if not isinstance(tour, CommentedMap):
            tour = CommentedMap()
            data["tour"] = tour

        def flow(seq) -> Seq:
            s = Seq(seq)
            s.fa.set_flow_style()  # boxes on one line: [x1, y1, x2, y2]
            return s

        entry = CommentedMap()
        entry["mode"], entry["order"] = spec.get("mode", "assist"), spec.get("order", "keep")
        # pace and AI settings: written only when they differ from the defaults, to keep the file short
        for k, default in (("ai_frames", None), ("ai_close", False), ("speed", 1.0), ("dwell_s", None), ("arrive", "push"),
                           ("moves", "swoop"), ("surround", "photo"), ("surround_colour", "#000000"),
                           ("director", None), ("story", ""), ("story_model", None), ("reveal_s", None), ("brief", "")):
            if spec.get(k) is not None and spec.get(k) != default:
                entry[k] = spec[k]
        frames = Seq()
        for f in spec.get("frames", []):
            m = CommentedMap()
            m["box"] = flow([int(round(float(v))) for v in f["box"]])
            for k in ("dwell_s", "label", "keep_soft", "arrive", "note"):
                if f.get(k) not in (None, "", False):
                    m[k] = f[k]
            frames.append(m)
        entry["frames"] = frames
        if spec.get("dismissed"):
            entry["dismissed"] = Seq(flow([int(round(float(v))) for v in b]) for b in spec["dismissed"])
        tour[asset_id[:12]] = entry
    Overrides.model_validate(_plain(data))
    return _dump(path, data)


def default_brief(project_dir: Path) -> str:
    """The user's brief for every trip (config/my_brief.txt: local, not in git)."""
    p = project_dir / "config" / "my_brief.txt"
    return p.read_text(encoding="utf-8-sig").strip() if p.exists() else ""


def set_default_brief(project_dir: Path, text: str) -> None:
    p = project_dir / "config" / "my_brief.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, text.strip() + "\n")


def set_brief(path: Path, text: str, expected_mtime: str | int | None) -> str:
    """Write (or with empty text, remove) the trip's brief for the AI director."""
    _check(path, expected_mtime)
    data = _load(path, OVERRIDES_HEADER)
    if text.strip():
        data["brief"] = text.strip()
    else:
        data.pop("brief", None)
    Overrides.model_validate(_plain(data))
    return _dump(path, data)


def set_order(path: Path, order: list[str], expected_mtime: str | int | None) -> str:
    """Replace the top-level `order:` list (file id prefixes in the wanted montage sequence); empty removes it."""
    _check(path, expected_mtime)
    data = _load(path, OVERRIDES_HEADER)
    if order:
        seq = CommentedSeq([str(o) for o in order])
        seq.fa.set_flow_style()
        data["order"] = seq
    else:
        data.pop("order", None)
    Overrides.model_validate(_plain(data))
    return _dump(path, data)


def set_label(path: Path, rel_path: str, label: str | None, expected_mtime: str | int | None) -> str:
    """Set (or with None, remove) one file's label in labels.yaml, keeping the rest of the file intact."""
    from ..eval.quality import HEADER

    if label is not None and label.split(":")[0] not in ("keep", "reject"):
        raise ValueError("label must be keep | reject | reject:<reason>")
    _check(path, expected_mtime)
    data = _load(path, HEADER)
    assets = data.get("assets")
    if not isinstance(assets, CommentedMap):
        assets = CommentedMap(assets or {})
        data["assets"] = assets
    key = rel_path.replace("\\", "/")
    if label is None:
        assets.pop(key, None)
    else:
        assets[key] = label
        assets.ca.items.pop(key, None)  # drop a stale "# predicted" comment: this is now a human label
    return _dump(path, data)


def _plain(obj):
    """Plain data with every scalar as text: the pipeline reads overrides with YAML's BaseLoader (all strings,
    so id prefixes like 012345 stay intact) and lets pydantic coerce numbers, so validate the same way."""
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_plain(v) for v in obj]
    return str(obj)
