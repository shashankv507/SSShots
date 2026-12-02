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
    everything = D.propose(fake, _A(), master, 9)
    assert {g["band"] for g in everything if g.get("compose")} == {"medium", "wide"} and all(g["name"] for g in everything)
    got = [g for g in everything if not g.get("compose")]
    assert [g["name"] for g in got] == ["red house", "boat"]  # the near-identical repeat is dropped
    assert got[0]["box"] == [400.0, 600.0, 1200.0, 1200.0] and got[0]["why"] == "colour"  # 0-1000 grid -> pixels
    assert "most interesting" in fake.prompts[-1] and len(fake.prompts) == 2  # one look names all the larger frames


def _d(name, hides, x, kind="object", worth=3, **kw):
    return {"name": name, "hides": hides, "kind": kind, "worth": worth, "certainty": "likely", "guess": "g",
            "box": [x, 100, x + 100, 200], **kw}


def test_versions_hide_the_picture_longest_and_keep_the_users_frames(tmp_path):
    from PIL import Image

    master = tmp_path / "m.jpg"
    Image.new("RGB", (800, 600)).save(master)
    items = [_d("village houses", 0.0, 100), _d("motorcycle on dirt", 1.0, 900), _d("person walking", 0.5, 1700, "living", 4),
             _d("telephone pole", 0.5, 2500), _d("telephone poles", 0.5, 3300), _d("my frame", 0.5, 3700, mine=True, mine_index=0)]
    fake = FakeDirector('[{"detail": 2, "why": "unexpected"}, {"detail": 99, "why": "no such"}, {"detail": 3, "why": "a life"}]')
    vs = D.treatments(fake, _A(), master, items, "hide the whole", 4)
    assert [v["title"] for v in vs][:2] == ["Fits your direction", "Hardest to guess"]
    for v in vs:
        names = [f["name"] for f in v["frames"]]
        assert "my frame" in names and len([n for n in names if "pole" in n]) <= 1 and len(names) <= 4
    hardest = [f["name"] for f in vs[1]["frames"]]
    assert hardest[0] == "motorcycle on dirt"  # the least telling first
    assert "hide the whole" in fake.prompts[0]
    no_brief = D.treatments(fake, _A(), master, items, "", 4)
    assert all(v["title"] != "Fits your direction" for v in no_brief)


BRIEF = """Extra for this photo.
GOAL: Surprise with the whole.
LOOK FOR: people doing something; a lone object
  far from others
skip: plain ground
REWARD: a story
CHOOSE: All different.
MY WORDS: In this age of fast media: a long personal essay."""


def test_each_step_gets_only_its_part_of_the_brief(tmp_path):
    from PIL import Image

    master = tmp_path / "m.jpg"
    Image.new("RGB", (800, 600)).save(master)
    b = D.parse_brief(BRIEF)
    assert b["LOOK FOR"] == "people doing something; a lone object far from others" and b["SKIP"] == "plain ground"
    assert D.parse_brief("just a free text") == {"ANY": "just a free text"}

    d = FakeDirector("[]")
    D.explore(d, _A(), master, BRIEF)
    assert all("a lone object far" in p and "plain ground" in p and "Extra for this photo" in p for p in d.prompts)
    assert not any("Surprise" in p or "essay" in p or "All different" in p for p in d.prompts)
    d = FakeDirector('{"thing": "boat", "discovery": 4}')
    D.verify(d, _A(), master, [{"box": [1000, 1000, 1100, 1100], "name": "x"}], brief=BRIEF)
    assert "5 = a story)" in d.prompts[0]
    d = FakeDirector("[]")
    D.treatments(d, _A(), master, [_d("boat", 1.0, 100), _d("temple", 0.5, 900)], BRIEF, 2)
    assert "Surprise with the whole" in d.prompts[0] and "All different" in d.prompts[0] and "essay" not in d.prompts[0]
    # only the search parts need a new search
    assert D.search_key(BRIEF) == D.search_key(BRIEF.replace("Surprise", "Delight").replace("All different", "Any"))
    assert D.search_key(BRIEF) != D.search_key(BRIEF.replace("plain ground", "sky"))


def test_tiles_cover_the_photo_and_frames_isolate_the_detail():
    tiles = D._grid(6144, 4096)
    assert len(tiles) == 12 and min(t[0] for t in tiles) == 0 and max(t[2] for t in tiles) == 6144 and max(t[3] for t in tiles) == 4096
    assert len(D._grid(4096, 6144)) == 12
    f = D.frame_for([2000, 1500, 2060, 1540], _A(), 16 / 9)
    assert f[2] - f[0] == pytest.approx(480, abs=2) and f[0] <= 2000 and f[2] >= 2060  # small things: no tighter than 480 px
    assert D._from_crop([{"bbox_2d": [0, 0, 500, 500]}], (100, 100, 300, 300)) == [100, 100, 200, 200]
    assert D._from_crop([], (0, 0, 10, 10)) is None


def test_a_wrong_first_name_is_corrected_up_close_and_smudges_are_dropped(tmp_path):
    from PIL import Image

    master = tmp_path / "m.jpg"
    Image.new("RGB", (800, 600)).save(master)

    class Scripted(FakeDirector):
        def ask(self, img, prompt, max_new=400):
            self.prompts.append(prompt)
            if "main thing" in prompt:
                return self.answer
            if "Locate" in prompt:
                return "[]"
            return '{"guess": "wrong"}' if "How close" in prompt else "A desert road."

    item = [{"box": [1000, 1000, 1100, 1100], "name": "black animal"}]
    d = Scripted('{"thing": "motorcycle", "certainty": "likely", "kind": "object", "discovery": 4}')
    (v,) = D.verify(d, _A(), master, item)
    assert v["name"] == "motorcycle" and v["first_name"] == "black animal" and v["hides"] == 1.0
    assert all("animal" not in p for p in d.prompts)  # never led by the first name
    assert D.verify(Scripted('{"thing": "dark spot", "certainty": "likely", "kind": "object", "discovery": 4}'), _A(), master, item) == []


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
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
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


def test_directions_are_named_editable_files(dapi):
    client, ws, a, slug = dapi
    folder = ws.project_dir / "config" / "directions"
    old = ws.project_dir / "config" / "my_brief.txt"
    assert not folder.exists() and not old.exists()  # a temporary project: the test never touches the real ones
    names = lambda: {x["name"]: x for x in client.get("/api/directions").json()}  # noqa: E731
    assert list(names()) == ["Overlooked details", "Photographer's picks"] and not folder.exists()

    old.parent.mkdir(exist_ok=True)
    old.write_text("GOAL: mine\nMY WORDS: essay\n", encoding="utf-8")  # the single brief from before directions
    assert names()["Overlooked details"]["text"] == "GOAL: mine\nMY WORDS: essay" and old.exists()
    assert D.search_key(names()["Overlooked details"]["text"]) == D.search_key("GOAL: mine\nSEARCH: parts\nORDER: hide")

    assert client.put("/api/directions/Street life", json={"text": "GOAL: people\nORDER: best"}).status_code == 200
    assert names()["Street life"]["edited"] and not names()["Street life"]["built_in"]
    client.put("/api/directions/Photographer's picks", json={"text": "GOAL: changed"})
    assert names()["Photographer's picks"]["text"] == "GOAL: changed"
    client.delete("/api/directions/Photographer's picks")
    assert "SEARCH: whole" in names()["Photographer's picks"]["text"]  # back to the original
    client.delete("/api/directions/Street life")
    assert "Street life" not in names()
    for bad in ("..%5Cx", ".hidden", "a" * 60):
        assert client.put(f"/api/directions/{bad}", json={"text": "x"}).status_code in (400, 404)
    assert client.put("/api/directions/Empty", json={"text": "  "}).status_code == 400
    for f in [*folder.glob("*"), old]:
        f.unlink()
    folder.rmdir()


PICKS = "GOAL: Strong pictures\nLOOK FOR: light\nSKIP: clutter\nREWARD: balance\nCHOOSE: Different moods\nSEARCH: whole\nORDER: best"


def test_picks_are_composed_from_the_whole_photo_and_ranked_side_by_side(tmp_path):
    from PIL import Image

    master = tmp_path / "m.jpg"
    Image.new("RGB", (800, 600)).save(master)
    d = FakeDirector('[{"bbox_2d": [100, 100, 400, 400], "label": "a", "why": "light"}, {"bbox_2d": [110, 110, 410, 410], "label": "again"},'
                     ' {"bbox_2d": [600, 600, 900, 900], "label": "b"}, {"bbox_2d": [0, 0, 990, 990], "label": "all of it"},'
                     ' {"bbox_2d": [500, 500, 510, 510], "label": "speck"}]')
    found = D.compose(d, _A(), master, PICKS)
    assert [f["name"] for f in found][:2] == ["a", "b"] and all(f["compose"] for f in found) and 2 < len(found) <= 10
    assert found[0]["box"] == pytest.approx([400 - 72, 300 - 54, 1600 + 72, 1200 + 54], abs=1)  # with breathing room
    assert len(d.prompts) == 3 and all(x in d.prompts[0] for x in ("experienced photographer", "Strong pictures", "light", "clutter"))
    assert not any("overlook most" in p for p in d.prompts)
    rest = [f["box"] for f in found[2:]]
    assert all(0 <= b[0] < b[2] <= 4000 and 0 <= b[1] < b[3] <= 3000 for b in rest) and any(b[0] > 1600 for b in rest)

    for aspect in (16 / 9, 9 / 16, 1.0):  # medium and wide frames exist whatever the model says, at their size
        fit = min(4000, 3000 * aspect)
        large = D.wider(_A(), master, aspect, lambda ts: [{"aesthetic": 1.0, "interest": 1.0} for _ in ts])
        assert [f["band"] for f in large].count("wide") >= 1 and [f["band"] for f in large].count("medium") >= 2
        for f in large:
            x0, y0, x1, y1 = D.finished(f, _A(), aspect)
            lo, hi = D.BANDS[f["band"]]
            assert lo * fit - 2 <= x1 - x0 <= hi * fit + 2 and x0 >= 0 and y0 >= 0 and x1 <= 4000 and y1 <= 3000
        for answer in ("no idea", "[]"):  # whatever the model says, each has a name
            assert all(f["name"] for f in D.name_scenes(FakeDirector(answer), _A(), master, large, aspect))
    assert D.wider(_A(), master, 16 / 9, lambda ts: 1 / 0)  # no scorer: still there
    scan = [{"box": [x, y, x + w, y + w * 9 / 16], "source": "window@x", "aesthetic": float(x), "interest": 0.0}
            for w in (1600, 2600) for x in range(0, 1400, 100) for y in (0, 700)]
    asked = []
    reused = D.wider(_A(), master, 16 / 9, lambda ts: asked.append(ts), scanned=scan)
    assert not asked and {f["band"] for f in reused} == {"medium", "wide"} and reused[0]["box"][0] == 1300.0  # already scored
    many = [{**reused[0]}] * 12
    d2 = FakeDirector('[{"picture": 1, "name": "boats"}, {"picture": 99, "name": "x"}]')
    named = D.name_scenes(d2, _A(), master, many, 16 / 9)
    assert len(d2.prompts) == 2 and named[0]["name"] == named[9]["name"] == "boats" and named[1]["name"] == "medium view"

    two = found[:2]
    seen = D.verify(FakeDirector('{"thing": "dark spot", "discovery": 1}'), _A(), master, two, brief=PICKS)
    assert [f["box"] for f in seen] == [f["box"] for f in two]  # compositions are named, not dropped or re-pointed

    class Judge(FakeDirector):  # always prefers the reddest picture, wherever it is on the sheet
        def ask(self, img, prompt, max_new=400):
            self.prompts.append(prompt)
            cw, ch = img.width // 2, img.height // 2
            red = [img.getpixel(((i % 2) * cw + 120, (i // 2) * ch + 60))[0] for i in range(3)]
            best = sorted(range(3), key=lambda i: -red[i])
            return "[" + ", ".join('{"picture": %d, "strength": "s%d"}' % (i + 1, red[i]) for i in best) + "]"
    im = Image.new("RGB", (800, 600))
    boxes = {"dark": [0, 0, 1600, 900], "red": [2000, 0, 3600, 900], "mid": [0, 2000, 1600, 2900]}
    for name, c in (("dark", (10, 0, 0)), ("red", (250, 0, 0)), ("mid", (120, 0, 0))):
        im.paste(c, tuple(int(v / 5) for v in boxes[name]))
    im.save(master, quality=95)
    frames = [{**seen[0], "box": b, "name": n} for n, b in boxes.items()]
    d = Judge("")
    last, best = D.treatments(d, _A(), master, frames, PICKS, 3)
    assert [f["name"] for f in best["frames"]] == ["red", "mid", "dark"] and [f["rank"] for f in best["frames"]] == [1, 2, 3]
    assert last["frames"] == best["frames"][::-1] and all(f["spread"] == 0 for f in best["frames"]) and len(d.prompts) == 3
    assert "balance" in d.prompts[0] and "Different moods" in d.prompts[0]
    tall = [{**frames[0], "box": b, "name": n} for b, n in (([1000, 500, 1300, 2000], "palm"), ([1500, 500, 1800, 2000], "next palm"))]
    (one, _) = D.treatments(FakeDirector("[]"), _A(), master, tall, PICKS, 5)
    assert [f["name"] for f in one["frames"]] == ["palm"]  # separate boxes, but the same view once video-shaped
    # the aesthetic scorer counts for half; a frame the two disagree about is marked
    pulled = D.rank_frames(Judge(""), _A(), master, frames, PICKS, 16 / 9, score=lambda tiles: [9.0, 1.0, 5.0])
    assert {f["name"]: f["rank"] for f in pulled} == {"red": 1, "mid": 2, "dark": 3}  # 0+2, 1+1, 2+0: a tie, the comparison decides
    assert not any(f["unsure"] for f in pulled)
    five = [{**frames[0], "name": str(i)} for i in range(5)]
    odd = D.rank_frames(FakeDirector("[]"), _A(), master, five, PICKS, 16 / 9, score=lambda tiles: [0, 1, 2, 3, 4])
    assert [f["unsure"] for f in sorted(odd, key=lambda f: f["name"])] == [True, False, False, False, True]
    alone = D.rank_frames(Judge(""), _A(), master, frames, PICKS, 16 / 9, score=lambda tiles: 1 / 0)
    assert [f["name"] for f in alone] == ["red", "mid", "dark"]  # no scorer: the comparisons alone
    short = D.rank_frames(FakeDirector('[{"picture": 1}]'), _A(), master, frames, PICKS, 16 / 9)
    assert sorted(f["name"] for f in short) == ["dark", "mid", "red"]  # whatever it leaves out is kept
    f = D.frame_for([0, 0, 1600, 1200], _A(), 16 / 9, tight=True)
    assert f[2] - f[0] == pytest.approx(1200 * 16 / 9, abs=2)  # the composition itself, in the video's shape


def _c(name, band, box, hides=0.5, **kw):
    return {"name": name, "band": band, "box": box, "compose": True, "kind": "nothing", "hides": hides, "worth": 3, "certainty": "likely", "guess": "g", **kw}


SIZES = [_c("tree", "close", [0, 0, 600, 338]), _c("hut", "close", [3300, 0, 3900, 338]), _c("cart", "close", [0, 2500, 600, 2838]),
         _c("lane", "medium", [1200, 0, 2600, 788]), _c("pond", "medium", [2400, 2000, 3900, 2844]), _c("valley", "wide", [300, 500, 3300, 2188])]


@pytest.mark.parametrize("brief", ["GOAL: hide it\nCHOOSE: variety", PICKS])
def test_every_version_mixes_all_sizes_from_close_to_wide(tmp_path, brief):
    from PIL import Image

    master = tmp_path / "m.jpg"
    Image.new("RGB", (800, 600)).save(master)
    for n in (3, 5):  # the model asks for close frames only: the other sizes are still in
        versions = D.treatments(FakeDirector('[{"detail": 1}, {"detail": 2}, {"detail": 3}]'), _A(), master, SIZES, brief, n)
        for v in versions[:2]:
            assert {f["band"] for f in v["frames"]} == set(D.BANDS) and len(v["frames"]) <= n, v["title"]
        order = [list(D.BANDS).index(f["band"]) for f in versions[0]["frames"]]
        assert order == sorted(order)
    few = D.treatments(FakeDirector('[{"detail": 1}]'), _A(), master, SIZES, brief, 8)[0]
    assert len(few["frames"]) >= 5  # the model picking a single frame doesn't make a one-frame version
    mine = {**_c("my own", None, [2000, 1000, 2600, 1338]), "mine": True, "compose": False}
    for v in D.treatments(FakeDirector("[]"), _A(), master, [mine, *SIZES], brief, 4)[:2]:
        assert "my own" in [f["name"] for f in v["frames"]]


def test_a_close_frame_and_the_wide_one_around_it_are_both_kept():
    inside = [_c("man", "close", [1000, 1000, 1600, 1338]), _c("man in his valley", "wide", [300, 500, 3300, 2188])]
    assert len(D._sized(inside, _A(), 16 / 9)) == 2 and len(D._distinct(D._sized(inside, _A(), 16 / 9))) == 2


def test_cut_moves_never_travel(dapi):
    client, ws, a, slug = dapi
    frames = [{"box": [100, 100, 1300, 775]}, {"box": [2600, 2200, 3800, 2875]}]
    spec = {"mode": "manual", "frames": frames, "moves": "cut", "reveal_s": 8}
    p = client.post(f"/api/{slug}/tour/{a.id}/path", json={"aspect": "16:9", "spec": spec}).json()
    cam = np.array(p["frames"])
    between = [c for c in cam[:, 0] if 1000 < c < 2900]
    jump = int(np.argmax(np.abs(np.diff(cam[:, 0]))))
    assert abs(cam[jump + 1, 0] - cam[jump, 0]) > 2000  # straight from one frame to the other, in one step
    first_half = cam[: jump + 2, 0]
    assert not any(1000 < c < 2900 for c in first_half) and between  # only the reveal crosses the photo
    swoop = client.post(f"/api/{slug}/tour/{a.id}/path", json={"aspect": "16:9", "spec": {**spec, "moves": "swoop"}}).json()
    assert p["duration_s"] < swoop["duration_s"]
    longer = client.post(f"/api/{slug}/tour/{a.id}/path", json={"aspect": "16:9", "spec": {**spec, "reveal_s": 13}}).json()
    assert longer["duration_s"] - p["duration_s"] == pytest.approx(5 + 0.4 * 5, abs=0.15)  # exact, plus a longer rest on the whole


def test_a_cut_renders_as_a_dissolve(dapi, tmp_path):
    import cv2

    from ssshots import ops
    from ssshots.renderers.render_plan import render_plan

    client, ws, a, slug = dapi
    spec = {"mode": "manual", "moves": "cut", "frames": [{"box": [100, 100, 1300, 775]}, {"box": [2600, 2200, 3800, 2875]}]}
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    assert client.put(f"/api/{slug}/tour/{a.id}", json={"spec": spec, "mtime": m}).status_code == 200
    plan = ops.plan(ws, "detail_tour", load_style(None), photos=[a.id[:12]]).value
    (item,) = plan.video_track
    (x,) = item.dissolves
    out = tmp_path / "cut.mp4"
    render_plan(ws, plan, out, height=180)
    cap = cv2.VideoCapture(str(out))

    def at(f):
        cap.set(cv2.CAP_PROP_POS_FRAMES, f)
        return cap.read()[1].astype(float)
    before, mid, after = at(x.f - 1), at(x.f + x.fade_f // 2), at(x.f + x.fade_f)
    cap.release()
    blend = np.abs(mid - (before + after) / 2).mean()
    assert blend < min(np.abs(mid - before).mean(), np.abs(mid - after).mean())  # half of each


def test_find_does_not_believe_a_wrong_match(tmp_path):
    from PIL import Image

    master = tmp_path / "m.jpg"
    Image.new("RGB", (1600, 1200)).save(master)

    class Finder(FakeDirector):
        def ask(self, img, prompt, max_new=400):
            if "Locate" in prompt:
                return '[{"bbox_2d": [400, 400, 600, 600], "label": "x"}]' if img.size == (1024, 768) else "[]"
            return '{"there": true}' if "in this picture" in prompt and "Is " in prompt else self.answer  # agrees with anything

    (f,) = D.find(Finder("motorcycle on dirt road"), _A(), master, "the black animal")  # plain words, not JSON
    assert f["seen"] == "motorcycle on dirt road" and f["agrees"] is False
    (f,) = D.find(Finder('{"thing": "parked motorcycle"}'), _A(), master, "the motorcycle")
    assert f["agrees"] is True
