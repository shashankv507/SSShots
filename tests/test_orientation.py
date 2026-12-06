"""Photos stored sideways without an orientation tag are stood upright, early: before any copy is made."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from fixtures.make import textured_image
from ssshots.analyzers import orientation
from ssshots.core.config import load_style
from ssshots.core.overrides import load_overrides
from ssshots.core.workspace import Workspace
from ssshots.ingest import proxies
from ssshots.ingest.analyze import analyze
from ssshots.ui import edits


@pytest.fixture
def sideways(tmp_path):
    """A folder with a landscape photo stored turned 90 degrees clockwise (portrait pixels, no EXIF) and a
    tagged photo (EXIF orientation present), which the detector must never be asked about."""
    inp = tmp_path / "in"
    inp.mkdir()
    textured_image(1600, 1200, seed=11).rotate(-90, expand=True).save(inp / "sideways.jpg", quality=90)
    exif = Image.Exif()
    exif[0x0112] = 1
    textured_image(1600, 1200, seed=12).save(inp / "tagged.jpg", quality=90, exif=exif)
    return Workspace(tmp_path / "project", inp)


def _fake(monkeypatch, turn):
    asked = []

    def detect_file(path: Path) -> dict:
        asked.append(path.name)
        return {"turn": turn, "confidence": 0.92, "scores": []}

    monkeypatch.setattr(orientation, "detect_file", detect_file)
    return asked


def test_untagged_sideways_photo_is_stood_upright_before_its_copies_are_made(sideways, monkeypatch):
    asked = _fake(monkeypatch, 270)
    r = analyze(sideways, load_style())
    by = {a.path: a for a in r.index.assets}
    a, tagged = by["sideways.jpg"], by["tagged.jpg"]
    assert asked == ["sideways.jpg"]  # tagged photos are trusted: the detector is not asked
    assert (a.turn, a.turn_source, a.width, a.height) == (270, "auto", 1600, 1200)
    assert tagged.turn == 0 and tagged.turn_source is None
    cache = sideways.cache()  # a fresh cache knows the turn from the index
    with Image.open(proxies.photo_proxy_path(cache, a.id)) as im:
        assert im.width > im.height  # the stored copy is upright (landscape)
    assert f"{a.id}~t270" in str(proxies.photo_proxy_path(cache, a.id))  # kept apart from sideways copies
    master = proxies.ensure_photo_master(cache, a, sideways.input_dir / a.path)
    with Image.open(master) as im:
        assert im.size == (1600, 1200)
    # a second analysis uses the stored answer: no second question
    analyze(sideways, load_style())
    assert asked == ["sideways.jpg"]


def test_your_turn_wins_and_automatic_comes_back(sideways, monkeypatch):
    _fake(monkeypatch, 270)
    analyze(sideways, load_style())
    a = next(x for x in sideways_index(sideways) if x.path == "sideways.jpg")
    edits.set_rotate(sideways.overrides_path, a.id, 0, None)  # "it was right as stored"
    ov = load_overrides(sideways.overrides_path)
    r = analyze(sideways, load_style(), ov)
    b = next(x for x in r.index.assets if x.path == "sideways.jpg")
    assert (b.turn, b.turn_source, b.width, b.height) == (0, "user", 1200, 1600)
    edits.set_rotate(sideways.overrides_path, a.id, 90, None)
    b = next(x for x in analyze(sideways, load_style(), load_overrides(sideways.overrides_path)).index.assets
             if x.path == "sideways.jpg")
    assert (b.turn, b.turn_source) == (90, "user")
    edits.set_rotate(sideways.overrides_path, a.id, None, None)  # back to automatic
    assert "rotate" not in sideways.overrides_path.read_text(encoding="utf-8")
    b = next(x for x in analyze(sideways, load_style(), load_overrides(sideways.overrides_path)).index.assets
             if x.path == "sideways.jpg")
    assert (b.turn, b.turn_source) == (270, "auto")


def test_auto_upright_off(sideways, monkeypatch):
    asked = _fake(monkeypatch, 270)
    r = analyze(sideways, load_style(overrides={"quality.auto_upright": False}))
    assert asked == [] and all(a.turn == 0 for a in r.index.assets)


def test_rotate_override_is_validated(tmp_path):
    p = tmp_path / "overrides.yaml"
    with pytest.raises(ValueError):
        edits.set_rotate(p, "ab40cdfdba1ff1498b7c8aa2e384ec5f", 45, None)
    p.write_text("rotate:\n  ab40cd: 270\n", encoding="utf-8")
    assert load_overrides(p).rotate == {"ab40cd": 270}


def sideways_index(ws):
    from ssshots.core.schema import MediaIndex

    return MediaIndex.model_validate_json(ws.assets_path.read_text(encoding="utf-8")).assets


def _model_cached() -> bool:
    hub = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
    return any(hub.glob("models--tinylens--image-orientation-small"))


SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "DSC06102.JPG"


@pytest.mark.skipif(not (_model_cached() and SAMPLE.exists()), reason="needs the cached model and the samples")
def test_real_detector_on_a_real_photo(monkeypatch):
    """The real model, on a real landscape photo turned each way (no download: skipped if not cached)."""
    from ssshots.ingest.images import open_display_rgb

    monkeypatch.delenv("SSSHOTS_UPRIGHT_MODEL", raising=False)
    up = open_display_rgb(SAMPLE, max_side=512)
    for stored_cw in (0, 90, 180, 270):
        found = orientation.detect(up.rotate(-stored_cw, expand=True))
        assert found["turn"] == (360 - stored_cw) % 360, (stored_cw, found)
        assert found["confidence"] >= orientation.MIN_CONFIDENCE
    assert np.isclose(sum(found["scores"]), 1.0, atol=0.05)
