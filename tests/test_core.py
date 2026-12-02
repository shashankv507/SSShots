from __future__ import annotations

import os
from fractions import Fraction

import numpy as np
import pytest
from pydantic import ValidationError

from ssshots.core import hashing
from ssshots.core.cache import AnalyzerCache, params_hash
from ssshots.core.config import QualityParams, load_style
from ssshots.core.decisions import DecisionLog, read_decisions
from ssshots.core.hashing import FileRegistry, content_id
from ssshots.core.models import ModelAlreadyLoaded, RUNS, gpu_model
from ssshots.core.overrides import Overrides, load_overrides
from ssshots.core.schema import Asset, CameraKey, EditPlan, MediaKind, PlanMeta, ROI, VideoItem, Window
from ssshots.core.timebase import ProxyMap, frame_to_sec, parse_rate, sec_to_frame

ID = "0123456789abcdef0123456789abcdef"


# hashing --------------------------------------------------------------------
def test_content_id_stable_across_rename_and_sensitive_to_content(tmp_path):
    a = tmp_path / "a.bin"
    a.write_bytes(os.urandom(10_000_000))  # > 2 chunks: exercises head+tail
    cid = content_id(a)
    b = tmp_path / "sub" / "renamed.bin"
    b.parent.mkdir()
    a.rename(b)
    assert content_id(b) == cid
    data = bytearray(b.read_bytes())
    data[-1] ^= 0xFF  # tail change
    b.write_bytes(bytes(data))
    assert content_id(b) != cid


def test_registry_fast_path_reads_no_bytes(tmp_path, monkeypatch):
    f = tmp_path / "x.jpg"
    f.write_bytes(b"hello" * 100)
    reg = FileRegistry(tmp_path / "files.json")
    first = reg.identify(f)
    reg.save()
    assert not first.cached

    calls = []
    monkeypatch.setattr(hashing, "content_id", lambda p, *a: calls.append(p) or "x")
    again = FileRegistry(tmp_path / "files.json").identify(f)
    assert again.cached and again.id == first.id and calls == []

    f.write_bytes(b"changed" * 100)  # size+mtime change -> rehash
    FileRegistry(tmp_path / "files.json").identify(f)
    assert calls == [f]


# cache ----------------------------------------------------------------------
def test_cache_keys_on_version_and_params(tmp_path):
    c = AnalyzerCache(tmp_path)
    p1 = QualityParams()
    c.put(ID, "video_quality", 1, p1, {"jitter": 0.1})
    assert c.get(ID, "video_quality", 1, p1) == {"jitter": 0.1}
    assert c.get(ID, "video_quality", 2, p1) is None  # analyzer upgraded
    assert c.get(ID, "video_quality", 1, QualityParams(jitter_max=0.01)) is None  # threshold changed
    assert c.get(ID, "photo_quality", 1, p1) is None  # other analyzer untouched


def test_get_or_compute_and_arrays(tmp_path):
    c = AnalyzerCache(tmp_path)
    calls = []
    for _ in range(2):
        val, hit = c.get_or_compute(ID, "a", 1, {"k": 1}, lambda: calls.append(1) or [1, 2])
    assert val == [1, 2] and hit and len(calls) == 1
    arr = np.arange(12, dtype=np.float32).reshape(3, 4)
    c.put_array(ID, "emb", 1, None, arr)
    np.testing.assert_array_equal(c.get_array(ID, "emb", 1), arr)


def test_params_hash_is_order_independent():
    assert params_hash({"a": 1, "b": 2}) == params_hash({"b": 2, "a": 1})
    assert params_hash({"a": 1}) != params_hash({"a": 2})


# config ---------------------------------------------------------------------
def test_style_defaults_and_overrides(tmp_path):
    s = load_style()
    assert s.output_size() == (1920, 1080)
    v = load_style(overrides={"aspect": "9:16", "tour.n_details": 4})
    assert v.output_size() == (1080, 1920) and v.tour.n_details == 4
    assert v.output_size("540p") == (540, 960)
    user = tmp_path / "s.yaml"
    user.write_text("resolution: 4k\nquality:\n  jitter_max: 0.01\n", encoding="utf-8")
    u = load_style(user)
    assert u.output_size() == (3840, 2160) and u.quality.jitter_max == 0.01
    assert u.quality.window_min_s == 1.5  # deep merge kept sibling keys
    with pytest.raises(ValidationError):
        load_style(overrides={"tour.typo": 1})  # unknown keys are errors, not silently ignored


# timebase -------------------------------------------------------------------
def test_rates_and_frames():
    assert parse_rate("30000/1001") == Fraction(30000, 1001)
    assert parse_rate("0/0") == 0
    assert parse_rate(29.97) == Fraction(2997, 100)
    for f in (0, 1, 29, 30, 1799, 54000):
        assert sec_to_frame(frame_to_sec(f, Fraction(30000, 1001)), Fraction(30000, 1001)) == f


def test_proxy_map_round_trip():
    m = ProxyMap(source_origin_s=0.233, proxy_fps="15")
    for t in (0.233, 1.0, 12.3456):
        assert m.proxy_to_source(m.source_to_proxy(t)) == pytest.approx(t, abs=1e-6)
    assert m.proxy_frame_to_source(15) == pytest.approx(1.233)
    assert m.source_to_proxy_frame(1.233) == 15


# schema ---------------------------------------------------------------------
def _meta() -> PlanMeta:
    return PlanMeta(stream="t", input_dir="x", style_hash="h", fps=30, width=1920, height=1080)


def test_plan_validation():
    item = VideoItem(id="p0", src=ID, kind="photo", start_f=0, dur_f=90,
                     camera=[CameraKey(f=0, cx=10, cy=10, w=100), CameraKey(f=90, cx=20, cy=20, w=50)])
    plan = EditPlan(meta=_meta(), video_track=[item])
    assert plan.duration_f == 90
    assert EditPlan.model_validate_json(plan.model_dump_json()) == plan
    with pytest.raises(ValidationError, match="beyond dur_f"):
        VideoItem(id="p1", src=ID, kind="photo", start_f=0, dur_f=10, camera=[CameraKey(f=20, cx=0, cy=0, w=1)])
    with pytest.raises(ValidationError, match="duplicate item ids"):
        EditPlan(meta=_meta(), video_track=[item, item])
    with pytest.raises(ValidationError):
        Window(asset_id=ID, t0=3, t1=2)
    with pytest.raises(ValidationError, match="invalid box"):
        ROI(asset_id=ID, box=(10, 10, 5, 20))


def test_schema_export(tmp_path):
    from ssshots.core.schema import export_json_schemas

    paths = export_json_schemas(tmp_path)
    assert {p.name for p in paths} >= {"media_index.schema.json", "edit_plan.schema.json"}


# overrides ------------------------------------------------------------------
def test_overrides(tmp_path):
    f = tmp_path / "overrides.yaml"
    f.write_text(
        'ban: ["*IMG_0042*", "abcdef"]\npin: ["0123456789@1.5-4.0", "fedcba"]\n'
        "roi:\n  012345: [[0, 0, 100, 50]]\nduration:\n  tour-0: 4.0\n",
        encoding="utf-8",
    )
    o = load_overrides(f)
    a = Asset(id=ID, path="day1/IMG_0001.jpg", kind=MediaKind.image, size=1, ext=".jpg")
    assert o.is_banned(a) is None
    assert o.is_banned(a.model_copy(update={"path": "day1\\IMG_0042.HEIC"})) == "*IMG_0042*"
    assert o.is_banned(a.model_copy(update={"id": "abcdef" + ID[6:]})) == "abcdef"
    (pin,) = o.pins_for(a)
    assert (pin.t0, pin.t1) == (1.5, 4.0)
    assert o.rois_for(a) == [(0, 0, 100, 50)]
    assert load_overrides(tmp_path / "missing.yaml") == Overrides()
    for bad in ({"pin": ["xyz"]}, {"pin": ["abcdef@5-2"]}, {"roi": {"zz": [[0, 0, 1, 1]]}},
                {"duration": {"a": 0}}, {"unknown": 1}):
        with pytest.raises(ValidationError):
            Overrides.model_validate(bad)


# decisions ------------------------------------------------------------------
def test_decision_log_round_trip(tmp_path):
    p = tmp_path / "logs" / "q.jsonl"
    with DecisionLog(p) as log:
        log.record("video_quality", f"{ID}@0.0-2.0", "reject", "too_shaky", jitter=0.02)
    with DecisionLog(p, append=True) as log:
        log.record("video_quality", ID, "keep", "ok")
    ds = list(read_decisions(p))
    assert [d.reason for d in ds] == ["too_shaky", "ok"] and ds[0].metrics == {"jitter": 0.02}
    with DecisionLog(p) as log:  # fresh run truncates
        pass
    assert list(read_decisions(p)) == []


# model manager --------------------------------------------------------------
def test_gpu_model_one_at_a_time():
    unloaded = []

    class Dummy:
        def __del__(self):
            unloaded.append(True)

    with gpu_model("dummy", lambda device: Dummy(), prefer_gpu=False) as (m, device):
        assert device == "cpu" and isinstance(m, Dummy)
        with pytest.raises(ModelAlreadyLoaded):
            with gpu_model("other", lambda d: None):
                pass
        del m
    assert unloaded and RUNS[-1].name == "dummy"
    with gpu_model("again", lambda d: 1, prefer_gpu=False):  # slot released
        pass


@pytest.mark.skipif(not __import__("torch").cuda.is_available(), reason="no CUDA")
def test_gpu_model_tracks_vram():
    import torch

    before = torch.cuda.memory_allocated()  # (earlier tests in the same run may keep a small model loaded)
    with gpu_model("tensor", lambda d: torch.zeros(64 * 1024 * 1024 // 4, device=d)) as (t, device):
        assert device == "cuda"
        del t
    assert RUNS[-1].peak_bytes >= 64 * 1024 * 1024
    assert torch.cuda.memory_allocated() == before
