"""AI director (vision-language model) and video formats. The model itself needs the GPU and an 8.9 GB download,
so these tests use a stand-in that answers like Qwen3-VL; the real model was checked by hand (see the log)."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ssshots.analyzers import director as D
from ssshots.core import models
from ssshots.core.config import load_style
from ssshots.ui.server import create_app


class FakeDirector:
    def __init__(self, answer: str):
        self.answer, self.prompts = answer, []

    def ask(self, img, prompt, max_new=400):
        self.prompts.append(prompt)
        return self.answer


class _A:
    id, path, width, height = "ab" * 16, "x.jpg", 4000, 3000


def test_formats_have_the_right_sizes():
    sizes = {a: load_style(overrides={"aspect": a}).output_size() for a in ("16:9", "9:16", "1:1", "4:5", "4:3", "3:2", "21:9")}
    assert sizes == {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350),
                     "4:3": (1440, 1080), "3:2": (1620, 1080), "21:9": (2520, 1080)}
    with pytest.raises(Exception):
        load_style(overrides={"aspect": "5:4"})


def test_answers_are_parsed_even_when_untidy():
    assert D.parse_json('```json\n[{"bbox_2d": [1, 2, 3, 4]}]\n```') == [{"bbox_2d": [1, 2, 3, 4]}]
    assert D.parse_json('Here you go: {"order": [2, 1]} hope it helps') == {"order": [2, 1]}
    cut = '[{"bbox_2d": [100, 100, 300, 300], "label": "a"}, {"bbox_2d": [500, 500, 6'  # ran out of length
    assert D.parse_json(cut) == [{"bbox_2d": [100, 100, 300, 300], "label": "a"}]
    assert D.parse_json("no json at all") is None


def test_proposals_become_photo_pixels_without_repeats(tmp_path):
    from PIL import Image

    master = tmp_path / "m.jpg"
    Image.new("RGB", (800, 600)).save(master)
    fake = FakeDirector('[{"bbox_2d": [100, 200, 300, 400], "label": "red house", "why": "colour"},'
                        ' {"bbox_2d": [102, 201, 299, 398], "label": "red house again"},'
                        ' {"bbox_2d": [900, 900, 1000, 1000], "label": "boat", "why": "life"}]')
    got = D.propose(fake, _A(), master, 5)
    assert [g["name"] for g in got] == ["red house", "boat"]  # the near-identical repeat is dropped
    assert got[0]["box"] == [400.0, 600.0, 1200.0, 1200.0] and got[0]["why"] == "colour"  # 0-1000 grid -> pixels
    assert "5 most interesting" in fake.prompts[0]


def test_story_orders_every_frame_and_keeps_the_notes(tmp_path):
    from PIL import Image

    master = tmp_path / "m.jpg"
    Image.new("RGB", (800, 600)).save(master)
    frames = [{"box": [0, 0, 1000, 1000], "name": n} for n in ("a", "b", "c")]
    fake = FakeDirector('{"order": [{"box": 3, "note": "opens"}, {"box": 1, "note": "then"}], "story": "A tale."}')
    s = D.story(fake, _A(), master, frames)
    assert s["order"] == [2, 0, 1] and s["notes"] == ["opens", "then", ""] and s["text"] == "A tale."  # 2 was forgotten: kept, last


def test_warm_model_is_reused_and_released_for_another():
    loads = []

    def loader(name):
        def load(device):
            loads.append(name)
            return object()
        return load

    models.release_warm()
    with models.gpu_model("vlm", loader("vlm"), prefer_gpu=False, keep_warm=True):
        pass
    assert models.warm_model() == "vlm"
    with models.gpu_model("vlm", loader("vlm"), prefer_gpu=False, keep_warm=True):
        pass
    assert loads == ["vlm"]  # loaded once
    with models.gpu_model("clip", loader("clip"), prefer_gpu=False):
        assert models.warm_model() is None  # another model's pass unloads the warm one first
    assert loads == ["vlm", "clip"] and models.warm_model() is None


@pytest.fixture(scope="module")
def dapi(analyzed):
    ws, _, by = analyzed
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]))
    backup = ws.overrides_path.read_text(encoding="utf-8") if ws.overrides_path.exists() else None
    yield client, ws, by["detail_12mp.jpg"], ws.out_dir.name
    if backup is None:
        ws.overrides_path.unlink(missing_ok=True)
    else:
        ws.overrides_path.write_text(backup, encoding="utf-8")


def test_director_picks_join_the_suggestions_first_and_are_saved(dapi):
    client, ws, a, slug = dapi
    # what a director run caches: tight boxes around subjects, with names and reasons
    props = [{"box": [2600, 2000, 3000, 2300], "name": "old boat", "why": "the story's subject"},
             {"box": [400, 400, 900, 800], "name": "temple roof", "why": "landmark"}]
    ws.cache().put(a.id, D.ANALYZER, D.VERSION, {"model": "qwen3-vl-4b"}, props)
    body = {"aspect": "16:9", "spec": {"mode": "assist", "frames": [], "ai_frames": 3, "director": "qwen3-vl-4b"}}
    picks = client.post(f"/api/{slug}/tour/{a.id}/suggest", json=body).json()["picks"]
    assert picks and picks[0]["source"] == "director" and picks[0]["label"] == "old boat" and picks[0]["why"]
    cx = (picks[0]["box"][0] + picks[0]["box"][2]) / 2
    assert abs(cx - 2800) < 400  # a video-shaped view around the subject (grown to stay sharp if needed)
    without = client.post(f"/api/{slug}/tour/{a.id}/suggest", json={**body, "spec": {**body["spec"], "director": None}}).json()["picks"]
    assert all(p["source"] != "director" for p in without)

    spec = {"mode": "manual", "frames": [{"box": [100, 100, 1800, 1056], "label": "old boat", "note": "opens the story"}],
            "director": "qwen3-vl-4b", "story": "A boat, then the temple.", "story_model": "qwen3-vl-4b"}
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    assert client.put(f"/api/{slug}/tour/{a.id}", json={"spec": spec, "mtime": m}).status_code == 200
    back = client.get(f"/api/{slug}/tour/{a.id}").json()["spec"]
    assert back["story"] == "A boat, then the temple." and back["frames"][0]["note"] == "opens the story"


def test_model_list_and_other_formats_in_the_editor(dapi):
    client, ws, a, slug = dapi
    ms = {m["key"]: m for m in client.get("/api/director/models").json()}
    assert set(ms) == {"qwen3-vl-2b", "qwen3-vl-4b"} and ms["qwen3-vl-4b"]["default"]
    assert ms["qwen3-vl-4b"]["vram_gb"] > ms["qwen3-vl-2b"]["vram_gb"] and "slower" in ms["qwen3-vl-4b"]["note"]
    for aspect in ("4:5", "1:1", "21:9"):
        r = client.post(f"/api/{slug}/tour/{a.id}/path",
                        json={"aspect": aspect, "spec": {"mode": "manual", "frames": [{"box": [100, 100, 1800, 1500]}]}}).json()
        cam = np.array(r["frames"])
        assert "error" not in r and len(cam) > 10
        img = client.get(f"/api/{slug}/tour/{a.id}/frame", params={"cx": 950, "cy": 800, "w": 1700, "aspect": aspect})
        from PIL import Image
        import io

        w, h = Image.open(io.BytesIO(img.content)).size
        ratio = {"4:5": 4 / 5, "1:1": 1.0, "21:9": 21 / 9}[aspect]
        assert abs(w / h - ratio) < 0.02
