"""The only files the UI writes: overrides.yaml and labels.yaml (style profiles arrive in UI-3).

Edits are round-trip (ruamel.yaml), so comments and layout a person wrote by hand survive. Every
write is guarded by the file's modification time as the browser last saw it: if the file changed in
between (a hand edit, another tab), the write is refused with `Conflict` instead of overwriting.
"""

from __future__ import annotations

import io
import re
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
                           ("director", None), ("story", ""), ("story_model", None), ("reveal_s", None), ("reveal", None), ("brief", "")):
            if spec.get(k) is not None and spec.get(k) != default:
                entry[k] = spec[k]
        frames = Seq()
        for f in spec.get("frames", []):
            m = CommentedMap()
            m["box"] = flow([int(round(float(v))) for v in f["box"]])
            for k in ("dwell_s", "label", "keep_soft", "arrive", "note"):
                v = f.get(k)
                if v is not None and v is not False and v != "":  # 0 seconds is a choice (and 0 == False)
                    m[k] = f[k]
            frames.append(m)
        entry["frames"] = frames
        if spec.get("dismissed"):
            entry["dismissed"] = Seq(flow([int(round(float(v))) for v in b]) for b in spec["dismissed"])
        tour[asset_id[:12]] = entry
    Overrides.model_validate(_plain(data))
    return _dump(path, data)


# --- directions: named briefs for the AI director, as text files the user owns (config/directions, not in git) ---
BUILT_IN = {
    "Overlooked details": """GOAL: Show small, overlooked pieces of this photo before revealing the whole of it
LOOK FOR: an object, a living thing, a trace of people, an abstract pattern, something out of place
SKIP: plain vegetation, ground, sky, water, bare poles and wires, and anything blurry
REWARD: people, a story, something surprising or beautiful
CHOOSE: Pick details that differ from each other
SEARCH: parts
ORDER: hide""",
    "Photographer's picks": """GOAL: Show the strongest photographs hidden inside this photo, each able to stand alone as a picture that holds the eye
LOOK FOR: a clear subject set apart from its surroundings; light or shadow that shapes the scene; leading lines or a natural frame; repetition, symmetry or texture; strong or contrasting colour; a person or animal in a telling moment; layers that give depth
SKIP: clutter with no clear subject; subjects cut off at the edge; flat or hazy areas; blur; plain sky, ground or vegetation
REWARD: one clear subject, pleasing light and a balanced composition that makes you keep looking
CHOOSE: Prefer frames a photographer would print, and frames that differ in subject, mood and scale
SEARCH: whole
ORDER: best""",
}
DIRECTION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 '&()_-]{0,49}")


def _directions_dir(project_dir: Path) -> Path:
    return project_dir / "config" / "directions"


def list_directions(project_dir: Path) -> list[dict]:
    """Built-in directions and the user's own (a file with a built-in's name replaces it)."""
    d = _directions_dir(project_dir)
    old = project_dir / "config" / "my_brief.txt"
    if old.exists() and not d.exists():  # the single brief from before directions: kept, under a name
        d.mkdir(parents=True)
        atomic_write_text(d / "Overlooked details.txt", old.read_text(encoding="utf-8-sig"))
    texts = dict(BUILT_IN)
    own = {p.stem: p.read_text(encoding="utf-8-sig").strip() for p in sorted(d.glob("*.txt"))} if d.exists() else {}
    texts.update(own)
    return [{"name": n, "text": t, "built_in": n in BUILT_IN, "edited": n in own} for n, t in texts.items()]


def save_direction(project_dir: Path, name: str, text: str) -> None:
    if not DIRECTION_NAME.fullmatch(name) or name != name.strip():
        raise ValueError("a name has up to 50 letters, digits, spaces and - _ & ' ( )")
    if not text.strip() or len(text) > 6000:
        raise ValueError("a direction has 1 to 6000 characters")
    d = _directions_dir(project_dir)
    list_directions(project_dir)  # carry the old single brief over first
    d.mkdir(parents=True, exist_ok=True)
    atomic_write_text(d / f"{name}.txt", text.strip() + "\n")


def delete_direction(project_dir: Path, name: str) -> None:
    """Remove the user's file (a built-in goes back to its original text)."""
    if not DIRECTION_NAME.fullmatch(name):
        raise ValueError("no such direction")
    (_directions_dir(project_dir) / f"{name}.txt").unlink(missing_ok=True)


def set_rotate(path: Path, asset_id: str, turn: int | None, expected_mtime: str | int | None) -> str:
    """Set (or with None, remove) one photo's turn under `rotate:`, keyed by a 12-char id prefix."""
    _check(path, expected_mtime)
    data = _load(path, OVERRIDES_HEADER)
    key = asset_id[:12]
    m = data.get("rotate")
    if not isinstance(m, CommentedMap):
        m = CommentedMap(dict(m or {}))
        data["rotate"] = m
    for k in [k for k in m if asset_id.startswith(str(k)) or str(k).startswith(key)]:
        del m[k]
    if turn is not None:
        m[key] = int(turn)
    if not m:
        del data["rotate"]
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
