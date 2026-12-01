"""Documentation must stay in step with the code: settings, commands and dependencies."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml
from pydantic import BaseModel

from ssshots.cli import app
from ssshots.core.config import DEFAULT_STYLE, StyleConfig

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def _leaves(model: type[BaseModel], prefix: str = "") -> dict[str, object]:
    out: dict[str, object] = {}
    for name, field in model.model_fields.items():
        ann = field.annotation
        if isinstance(ann, type) and issubclass(ann, BaseModel):
            out |= _leaves(ann, f"{prefix}{name}.")
        else:
            out[prefix + name] = field.default
    return out


def _yaml_value(data: dict, dotted: str):
    for part in dotted.split("."):
        if not isinstance(data, dict) or part not in data:
            raise KeyError(dotted)
        data = data[part]
    return data


def test_default_style_yaml_lists_every_setting_with_the_code_default():
    """Regression: tour.max_pan_speed was 0.25 in code but 0.15 in the YAML, which silently won."""
    data = yaml.safe_load(DEFAULT_STYLE.read_text(encoding="utf-8"))
    style = StyleConfig().model_dump(mode="json")
    missing, differ = [], []
    for key in _leaves(StyleConfig):
        try:
            got = _yaml_value(data, key)
        except KeyError:
            missing.append(key)
            continue
        want = _yaml_value(style, key)
        if got != want:
            differ.append(f"{key}: code {want!r} vs yaml {got!r}")
    assert not missing, f"settings missing from default_style.yaml: {missing}"
    assert not differ, f"default_style.yaml disagrees with code defaults: {differ}"


def test_configuration_doc_is_generated_and_current():
    """docs/CONFIGURATION.md is generated from the model + core/config_meta.py: every setting has a
    description and a cost, and the committed file is exactly the generator's output (`ssshots docs`)."""
    from ssshots.core.config_meta import META
    from ssshots.docs_gen import config_markdown

    keys = set(_leaves(StyleConfig))
    assert keys == set(META), f"config_meta out of step: missing {keys - set(META)}, extra {set(META) - keys}"
    assert all(m["desc"] and m["cost"] in ("verdict", "plan", "analysis") for m in META.values())
    committed = (DOCS / "CONFIGURATION.md").read_text(encoding="utf-8")
    assert committed == config_markdown(), "docs/CONFIGURATION.md is stale: run `uv run ssshots docs`"


def test_usage_doc_covers_every_command():
    text = (DOCS / "USAGE.md").read_text(encoding="utf-8")
    names = [c.name or c.callback.__name__ for c in app.registered_commands]
    names += [f"{g.name} {c.name}" for g in app.registered_groups for c in g.typer_instance.registered_commands]
    missing = [n for n in names if f"`{n}" not in text]
    assert not missing, f"docs/USAGE.md does not document commands: {missing}"


def test_dependencies_doc_covers_every_declared_package():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = list(project["project"]["dependencies"])
    for extra in project["project"].get("optional-dependencies", {}).values():
        declared += extra
    for group in project.get("dependency-groups", {}).values():
        declared += group
    text = (DOCS / "DEPENDENCIES.md").read_text(encoding="utf-8").lower()
    names = [re.split(r"[<>=!~\[ ]", d, maxsplit=1)[0].lower() for d in declared]
    missing = [n for n in names if n not in text and n.replace("-", "_") not in text]
    assert not missing, f"docs/DEPENDENCIES.md does not mention: {missing}"


def test_committed_schemas_are_current(tmp_path):
    from ssshots.core.schema import export_json_schemas

    for f in export_json_schemas(tmp_path):
        assert (DOCS / "schema" / f.name).read_text(encoding="utf-8") == f.read_text(encoding="utf-8"), \
            f"docs/schema/{f.name} is stale: run `uv run ssshots schema`"


def test_usage_doc_covers_every_tour_choice():
    """Every key a photo's `tour:` entry (and a frame in it) can have is shown in the overrides.yaml example."""
    from ssshots.core.overrides import Overrides, TourFrame, TourSpec

    text = (DOCS / "USAGE.md").read_text(encoding="utf-8")
    example = text[text.index("### overrides.yaml"):text.index("## Music")]
    missing = [k for m in (Overrides, TourSpec, TourFrame) for k in m.model_fields if f"{k}:" not in example]
    assert not missing, f"docs/USAGE.md's overrides.yaml example doesn't show: {missing}"
