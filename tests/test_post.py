"""Instagram post kit (PLAN_004 I1): format checks, place from GPS (offline), hashtags, drafts, cover, endpoints."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ssshots.core.ffmpeg import ffmpeg
from ssshots.core.overrides import load_overrides
from ssshots.core.schema import GPS, MediaIndex
from ssshots.social import post
from ssshots.social.places import nearest
from ssshots.ui.server import create_app

INFO = {"width": 1080, "height": 1920, "fps": 30.0, "vcodec": "h264", "acodec": "aac", "seconds": 20.0, "mb": 12.0}


def _states(info):
    return [i["state"] for i in post.checks(info)["items"]]


def test_checks_against_instagram_limits():
    assert post.checks(INFO)["verdict"] == "reel" and set(_states(INFO)) == {"ok"}
    assert post.checks(INFO | {"width": 1080, "height": 1350})["verdict"] == "feed"
    wide = post.checks(INFO | {"width": 1920, "height": 1080})
    assert wide["verdict"] == "wide" and wide["shape"] == "16:9" and wide["items"][0]["state"] == "bad"
    assert "bad" in _states(INFO | {"seconds": 2.0}) and "bad" in _states(INFO | {"seconds": 901.0})
    assert "warn" in _states(INFO | {"seconds": 200.0})        # over 3 min: not shown to non-followers
    assert "warn" in _states(INFO | {"mb": 400.0})             # too big for the API, fine from the phone
    assert "bad" in _states(INFO | {"fps": 15.0})
    assert "warn" in _states(INFO | {"width": 540, "height": 960})
    silent = post.checks(INFO | {"acodec": ""})["items"]
    assert any("No sound" in i["text"] for i in silent) and "warn" not in [i["state"] for i in silent]


def test_place_from_gps_offline():
    p = nearest(15.335, 76.46)  # Hampi
    assert (p["name"], p["region"], p["country"], p["cc"]) == ("Hampi", "Karnataka", "India", "IN")
    assert p["label"] == "Hampi, Karnataka, India" and p["source"] == "offline"
    assert nearest(48.8584, 2.2945)["label"].startswith("near ")   # a few km from the nearest named place
    far = nearest(0.0, -150.0)                                      # mid-Pacific: no town named
    assert far["name"] == "" and not far["label"].startswith("near")


def test_hashtags_from_the_place():
    assert post.tag("Tamil Nadu") == "#TamilNadu" and post.tag("São Paulo") == "#SãoPaulo" and post.tag("--") == ""
    tags = post.hashtags({"name": "Hampi", "region": "Karnataka", "country": "India"})
    assert tags == ["#Hampi", "#Karnataka", "#India", "#photowalk", "#travelphotography"]
    assert post.hashtags({"name": "Singapore", "region": "", "country": "Singapore"}) == ["#Singapore", "#photowalk", "#travelphotography"]
    assert post.hashtags(None) == ["#photowalk", "#travelphotography"]
    assert post.caption("", "Hampi, Karnataka", "May 2026") == "📍 Hampi, Karnataka · May 2026"
    assert post.post_text("Hello", ["#a", "#b"]) == "Hello\n\n#a #b"


def test_draft_validation():
    d = post.clean_draft({"caption": "x", "hashtags": ["Hampi", "#India"], "cover_t": 99, "place": {"label": "Hampi", "x": 1}}, 16.5)
    assert d["hashtags"] == ["#Hampi", "#India"] and d["cover_t"] == 16.5 and d["place"] == {"label": "Hampi"}
    for bad, msg in [({"hashtags": [f"#t{i}" for i in range(6)]}, "5 hashtags"), ({"hashtags": ["#a b"]}, "Not a hashtag"),
                     ({"caption": "x" * 2201}, "2200"), ({"cover_t": "soon"}, "cover_t")]:
        with pytest.raises(ValueError, match=msg):
            post.clean_draft(bad, 10)


@pytest.fixture
def export(analyzed):
    """A small 9:16 export of one photo (made with FFmpeg, not rendered), removed afterwards."""
    ws, _, by = analyzed
    photo = next(a for a in by.values() if a.kind == "image")
    hist = ws.stream_dir("detail_tour") / "history"
    hist.mkdir(parents=True, exist_ok=True)
    video = hist / "20261205-120000_final.mp4"
    ffmpeg(["-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=30:duration=4", "-pix_fmt", "yuv420p", "-c:v", "libx264", video])
    plan = {"meta": {"fps": 30, "width": 1080, "height": 1920},
            "video_track": [{"src": photo.id, "start_f": 0, "dur_f": 120}], "audio_tracks": []}
    (hist / "20261205-120000_final_plan.json").write_text(json.dumps(plan), encoding="utf-8")
    yield ws, photo, video
    for f in hist.glob("20261205-120000_final*"):
        f.unlink()
    for f in (ws.out_dir / "instagram").glob("detail_tour_20261205-120000.json"):
        f.unlink()


def test_kit_endpoints_and_drafts(export):
    ws, photo, video = export
    before = ws.overrides_path.read_bytes() if ws.overrides_path.exists() else None
    c = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    slug, url = ws.out_dir.name, f"/api/{ws.out_dir.name}/post/detail_tour/20261205-120000"
    k = c.get(url).json()
    assert k["check"]["verdict"] == "reel" and k["info"]["seconds"] == pytest.approx(4, abs=0.1)
    assert k["photos"] == [photo.id] and k["draft"] is None and len(k["suggested"]["hashtags"]) <= 5
    assert k["download"].startswith("DetailTour_") and k["file"].endswith("20261205-120000_final.mp4")
    cover = c.get(url + "/cover?t=2")
    assert cover.status_code == 200 and cover.content[:2] == b"\xff\xd8"
    assert c.put(url, json={"caption": "hi", "hashtags": [f"#t{i}" for i in range(6)]}).status_code == 400
    saved = c.put(url, json={"caption": "hi", "hashtags": ["#Hampi"], "cover_t": 1.5, "place": {"label": "Hampi"}}).json()
    assert saved["hashtags"] == ["#Hampi"] and (ws.out_dir / "instagram" / "detail_tour_20261205-120000.json").exists()
    assert c.get(url).json()["draft"]["caption"] == "hi"
    assert c.get(f"/api/{slug}/post/detail_tour/20991231-000000").status_code == 404
    assert c.get(f"/api/{slug}/post/elsewhere/20261205-120000").status_code == 400
    assert any(x["id"] == "20261205-120000" for x in c.get(f"/api/{slug}/exports").json())
    after = ws.overrides_path.read_bytes() if ws.overrides_path.exists() else None
    assert after == before  # the kit never touches the user's edits


def test_kit_place_and_month_from_the_photo(export):
    ws, photo, _ = export
    from ssshots.ops import exports

    e = next(e for e in exports(ws) if e["id"] == "20261205-120000")
    hampi = photo.model_copy(update={"gps": GPS(lat=15.335, lon=76.46), "time_confidence": 1.0,
                                     "time_utc": datetime(2026, 5, 3, 10, tzinfo=timezone.utc)})
    index = MediaIndex(input_dir=str(ws.input_dir), created=datetime.now(timezone.utc), assets=[hampi])
    k = post.kit(ws, e, index, load_overrides(ws.overrides_path))
    assert k["gps"] and k["place"]["label"] == "Hampi, Karnataka, India" and k["when"] == "May 2026"
    assert k["suggested"]["caption"] == "📍 Hampi, Karnataka, India · May 2026"
    assert k["suggested"]["hashtags"][:3] == ["#Hampi", "#Karnataka", "#India"]
    unsure = hampi.model_copy(update={"time_confidence": 0.1})  # a file date, not the capture time: no month
    assert post.month_of(unsure) == ""


def _asset(photo, i, lat=None, minutes=0.0, trusted=True):
    from datetime import timedelta

    return photo.model_copy(update={"id": f"{i:032x}", "path": f"f{i}.jpg", "gps": GPS(lat=lat, lon=76.46) if lat is not None else None,
                                    "time_utc": datetime(2026, 5, 3, 10, tzinfo=timezone.utc) + timedelta(minutes=minutes),
                                    "time_confidence": 1.0 if trusted else 0.1})


def test_folder_suggestions_for_a_photo_without_gps(analyzed):
    from ssshots.social.places import suggestions

    _, _, by = analyzed
    photo = next(a for a in by.values() if a.kind == "image")
    target = _asset(photo, 1)
    others = [_asset(photo, 2, 15.335, minutes=300), _asset(photo, 3, 15.335, minutes=-4),   # Hampi, 4 min apart
              _asset(photo, 4, 12.97, minutes=90), _asset(photo, 5, 13.5, trusted=False),   # elsewhere; a file date
              _asset(photo, 6)]                                                               # no GPS: not offered
    s = suggestions([target], [target, *others])
    assert s[0]["name"] == "Hampi" and [g["minutes"] for g in s] == [4, 90, None] and s[0]["minutes"] == 4 and s[0]["file"] == "f3.jpg"
    assert s[0]["files"] == 2 and s[-1]["minutes"] is None and all(g["source"] == "folder" for g in s)
    assert suggestions([target], [target]) == []


def test_exact_place_parsing_and_cache(tmp_path, monkeypatch):
    from ssshots.social import osm

    photon = {"features": [
        {"properties": {"name": "Vijaya Vitthala Temple", "osm_key": "amenity", "osm_value": "place_of_worship"}, "geometry": {"coordinates": [76.47547, 15.34229]}},
        {"properties": {"name": "Stone Chariot", "osm_key": "tourism", "osm_value": "attraction"}, "geometry": {"coordinates": [76.4759, 15.34226]}},
        {"properties": {"name": "Some Road", "osm_key": "highway", "osm_value": "residential"}, "geometry": {"coordinates": [76.475, 15.342]}},
        {"properties": {"name": "ATM", "osm_key": "amenity", "osm_value": "atm"}, "geometry": {"coordinates": [76.475, 15.342]}}]}
    address = {"address": {"village": "Hampi", "state": "Karnataka", "country": "India"}}
    calls = []

    def fake_get(url, data=None):
        calls.append(url)
        return address if "nominatim" in url else photon

    monkeypatch.setattr(osm, "_get", fake_get)
    r = osm.exact(15.34251, 76.47553, tmp_path)
    assert r["area"]["label"] == "Hampi, Karnataka, India"
    assert [p["name"] for p in r["places"]] == ["Vijaya Vitthala Temple", "Stone Chariot"]  # no roads, no ATMs
    assert r["places"][0]["label"] == "Vijaya Vitthala Temple, Hampi, Karnataka" and r["places"][0]["m"] < 50
    assert r["places"][0]["kind"] == "place of worship" and r["places"][1]["kind"] == "attraction"
    assert all("15.3425" in u for u in calls)  # only the rounded position is sent
    n = len(calls)
    osm.exact(15.34249, 76.47551, tmp_path)  # same ~10 m: from the cache
    assert len(calls) == n


def test_exact_place_endpoint(export, monkeypatch):
    from ssshots.social import osm

    ws, _, _ = export
    c = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    url = f"/api/{ws.out_dir.name}/post/detail_tour/20261205-120000/exact"
    seen = []
    monkeypatch.setattr(osm, "exact", lambda lat, lon, d: seen.append((lat, lon)) or {"area": {"label": "X"}, "places": []})
    assert c.post(url, json={"lat": 15.3, "lon": 76.4}).json()["area"]["label"] == "X" and seen == [(15.3, 76.4)]
    assert c.post(url, json={"lat": 95, "lon": 0}).status_code == 400 and c.post(url, json={}).status_code == 400

    def down(*a):
        raise osm.LookupError_("OpenStreetMap didn't answer.")

    monkeypatch.setattr(osm, "exact", down)
    r = c.post(url, json={"lat": 15.3, "lon": 76.4})
    assert r.status_code == 502 and "didn't answer" in r.json()["detail"]
    # the kit itself never goes online: it works with the network lookup broken
    assert c.get(url.removesuffix("/exact")).status_code == 200
    d = c.put(url.removesuffix("/exact"), json={"place": {"label": "Hampi", "lat": 15.3, "lon": 76.4, "source": "folder", "file": "a.jpg", "minutes": 4}}).json()
    assert d["place"]["lat"] == 15.3 and d["place"]["minutes"] == 4
    assert c.put(url.removesuffix("/exact"), json={"place": {"label": "x", "lat": "north"}}).status_code == 400


# --- I2: AI captions (model mocked) and carousel photos ---------------------------------------------------------
def test_caption_answers_are_checked():
    from ssshots.social import words

    plan = {"video_track": [{"reason": "detail tour of x.jpg: 3 details (two pigeons, moss on the wall, two pigeons); ..."}]}
    f = words.facts_from_plan(plan, "Rain all morning")
    assert f == {"subjects": ["two pigeons", "moss on the wall"], "story": "Rain all morning"}
    p = words.prompt(f, montage=False)
    assert "two pigeons; moss on the wall" in p and "Do NOT name or guess any place" in p and '"question"' in p
    r = words.clean({"story": "Pigeons on wet stone. #birds", "detail": "Built in 1890, this wall is a hidden gem.",
                     "question": "Seen 3 of these today?", "tags": ["#Stone Wall", "birds", "#a", "#birds", "x y z", "#six", "#seven"]}, f)
    assert r["options"] == [{"goal": "story", "text": "Pigeons on wet stone."}]          # hashtags moved out of the text
    assert r["dropped"] == ["detail", "question"]                                         # a date, a cliché, a number
    assert r["tags"] == ["#stonewall", "#birds", "#xyz", "#six", "#seven"]                # sanitised, no repeats, max 5
    assert words.clean("not json", f) == {"options": [], "tags": [], "dropped": []}


def test_post_words_job_saves_its_answer(export, monkeypatch):
    from ssshots import ops
    from ssshots.social import words

    ws, photo, _ = export
    seen = {}

    def fake_write(key, pics, facts, montage, progress=lambda m: None):
        seen.update(n=len(pics), exist=all(p.exists() for p in pics), montage=montage, key=key)
        return {"options": [{"goal": "story", "text": "Quiet water."}], "tags": ["#water"], "dropped": [], "model": key, "facts": facts}

    monkeypatch.setattr(words, "write", fake_write)
    r = ops.post_words(ws, "detail_tour", "20261205-120000")
    assert seen == {"n": 1, "exist": True, "montage": False, "key": "qwen3-vl-4b"} and r.summary["options"] == 1
    c = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    k = c.get(f"/api/{ws.out_dir.name}/post/detail_tour/20261205-120000").json()
    assert k["ai"]["options"][0]["text"] == "Quiet water." and k["ai"]["at"]
    with pytest.raises(ValueError, match="isn't in the exports"):
        ops.post_words(ws, "detail_tour", "20991231-000000")


def test_carousel_geometry():
    from ssshots.social import carousel

    keys = [{"f": 0, "cx": 500, "cy": 400, "w": 800}, {"f": 30, "cx": 500, "cy": 400, "w": 800},     # stop 1
            {"f": 60, "cx": 2000, "cy": 1500, "w": 640}, {"f": 90, "cx": 2000, "cy": 1500, "w": 640},  # stop 2
            {"f": 120, "cx": 2000, "cy": 1500, "w": 640}, {"f": 150, "cx": 3000, "cy": 2000, "w": 3900},
            {"f": 180, "cx": 3000, "cy": 2000, "w": 3900}]                                            # the reveal: left out
    s = carousel.stops({"camera": keys}, 4000, 3000, 1920, 1080)
    assert [x[:3] for x in s] == [(500, 400, 800), (2000, 1500, 640)] and s[0][3] == pytest.approx(450)
    x0, y0, x1, y1 = carousel.window_45(500, 400, 800, 450, 4000, 3000)
    assert (x1 - x0) / (y1 - y0) == pytest.approx(0.8) and x1 - x0 >= 0.85 * 800 - 1e-6   # 4:5, keeps 85% of the width
    assert x0 >= 0 and y0 >= 0                                                              # pushed inside the photo
    x0, y0, x1, y1 = carousel.window_45(100, 100, 3000, 2900, 1000, 1000)                  # bigger than the photo: shrunk
    assert x1 - x0 <= 1000 + 1e-6 and y1 - y0 <= 1000 + 1e-6 and (x1 - x0) / (y1 - y0) == pytest.approx(0.8)


def test_carousel_endpoint(export):
    from PIL import Image

    ws, photo, _ = export
    plan_f = ws.stream_dir("detail_tour") / "history" / "20261205-120000_final_plan.json"
    plan = json.loads(plan_f.read_text(encoding="utf-8"))
    w = photo.width / 6
    plan["meta"].update(width=1920, height=1080)
    plan["video_track"][0]["camera"] = [{"f": 0, "cx": photo.width / 2, "cy": photo.height / 2, "w": w},
                                        {"f": 30, "cx": photo.width / 2, "cy": photo.height / 2, "w": w},
                                        {"f": 60, "cx": photo.width / 2, "cy": photo.height / 2, "w": photo.width}]
    plan_f.write_text(json.dumps(plan), encoding="utf-8")
    c = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    base = f"/api/{ws.out_dir.name}/post/detail_tour/20261205-120000"
    r = c.post(base + "/carousel").json()
    assert [s["kind"] for s in r["slides"]] == ["detail", "whole"]
    img = c.get(f"/api/{ws.out_dir.name}/file", params={"path": r["slides"][0]["file"]})
    assert img.headers["content-type"] == "image/jpeg"
    import io

    assert Image.open(io.BytesIO(img.content)).size == (1080, 1350)
    assert c.get(base).json()["carousel"]["slides"][1]["kind"] == "whole"   # kept for the next visit
    assert c.post(f"/api/{ws.out_dir.name}/post/smart_montage/20261205-120000/carousel").status_code in (400, 404)


def test_post_words_reads_clips_of_a_montage(analyzed, monkeypatch):
    from ssshots import ops
    from ssshots.social import words

    ws, _, by = analyzed
    clip = next(a for a in by.values() if a.kind == "video")
    hist = ws.stream_dir("smart_montage") / "history"
    hist.mkdir(parents=True, exist_ok=True)
    base = hist / "20261205-130000_final"
    ffmpeg(["-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=30:duration=4", "-pix_fmt", "yuv420p", "-c:v", "libx264", f"{base}.mp4"])
    plan = {"meta": {"fps": 30, "width": 1920, "height": 1080}, "audio_tracks": [],
            "video_track": [{"src": clip.id, "start_f": 0, "dur_f": 30, "src_in_s": 0.2}, {"src": clip.id, "start_f": 30, "dur_f": 30}]}
    Path(f"{base}_plan.json").write_text(json.dumps(plan), encoding="utf-8")
    seen = {}
    monkeypatch.setattr(words, "write", lambda key, pics, facts, montage, progress=None: seen.update(
        n=len(pics), jpg=all(p.suffix == ".jpg" and p.stat().st_size > 1000 for p in pics), montage=montage)
        or {"options": [], "tags": [], "dropped": [], "model": key, "facts": facts})
    try:
        ops.post_words(ws, "smart_montage", "20261205-130000")
        assert seen == {"n": 1, "jpg": True, "montage": True}   # the clip once (its first use), as a frame
    finally:
        for f in hist.glob("20261205-130000_final*"):
            f.unlink()
        for f in (ws.out_dir / "instagram").glob("smart_montage_20261205-130000*"):
            f.unlink()


# --- I4: music -------------------------------------------------------------------------------------------------
def test_music_licences_and_pace(tmp_path):
    from ssshots.social import music

    readme = tmp_path / "README.md"
    readme.write_text("| File | Title | Source | Licence | Required credit |\n|---|---|---|---|---|\n"
                      "| `a.mp3` | \"A\" by X | https://x | CC BY 4.0 | \"A\" X, CC BY 4.0 |\n"
                      "| `b.mp3` | \"B\" by Y | https://y | Pixabay Content License | — |\n", encoding="utf-8")
    lic = music.licences(readme)
    assert set(lic) == {"a.mp3", "b.mp3"} and music.needs_credit(lic["a.mp3"]) and not music.needs_credit(lic["b.mp3"])
    assert lic["b.mp3"]["credit"] == "" and music.licences(tmp_path / "none.md") == {}
    assert music.pace_of_track(80, 1.5) == "calm" and music.pace_of_track(120.2, 2.7) == "calm"      # sparse: calm at any tempo
    assert music.pace_of_track(95.7, 5.2) == "steady" and music.pace_of_track(110, 5.38) == "steady"
    assert music.pace_of_track(127.6, 6.22) == "lively" and music.pace_of_track(140, 3.5) == "lively"
    slow = {"bpm": 160.0, "pace": "calm", "duration_s": 200.0, "start_s": 1.0}   # double time of 80 feels like 80
    assert music.score(slow, "calm", 30)[0] < music.score(slow | {"bpm": 120.0}, "calm", 30)[0]
    s, why = music.score(slow | {"duration_s": 20.0}, "calm", 30)
    assert "shorter than the video" in why[-1]
    plan = {"meta": {"width": 1920, "height": 1080}, "video_track": [{"kind": "clip"}] * 12}
    assert music.pace_of_video(plan, 30) == ("steady", 24.0) and music.pace_of_video(plan, 20)[0] == "lively"
    assert music.pace_of_video(plan, 120)[0] == "calm"


def test_music_versions_endpoint(export):
    from ssshots.social import music

    ws, _, video = export
    mdir = ws.project_dir / "music"
    mdir.mkdir(exist_ok=True)
    ffmpeg(["-f", "lavfi", "-i", "sine=frequency=440:duration=30", "-f", "lavfi", "-i", "anoisesrc=d=30:a=0.05",
            "-filter_complex", "amix=inputs=2", "-c:a", "libmp3lame", mdir / "tone.mp3"])
    ffmpeg(["-f", "lavfi", "-i", "sine=frequency=220:duration=30", "-c:a", "libmp3lame", mdir / "unlicensed.mp3"])
    (mdir / "README.md").write_text("| File | Title | Source | Licence | Required credit |\n|---|---|---|---|---|\n"
                                    "| `tone.mp3` | \"Tone\" by Test | local | CC BY 4.0 | \"Tone\" Test, CC BY 4.0 |\n", encoding="utf-8")
    c = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    base = f"/api/{ws.out_dir.name}/post/detail_tour/20261205-120000"
    try:
        shelf = c.get(base + "/music").json()
        assert [t["name"] for t in shelf["tracks"]] == ["tone.mp3", "unlicensed.mp3"]   # unlicensed last
        assert shelf["tracks"][0]["credit"] and shelf["tracks"][1]["licence"] is None and shelf["pace"] in music.PACES
        assert c.post(base + "/music", json={"track": "unlicensed.mp3"}).status_code == 409
        assert c.post(base + "/music", json={"track": "../README.md"}).status_code == 400
        v = c.post(base + "/music", json={"track": "tone.mp3"}).json()
        assert v["kind"] == "music" and v["credit"] and v["file"].startswith("instagram/music/")
        made = ws.out_dir / v["file"]
        info = post.probe(made)
        assert info["acodec"] == "aac" and info["seconds"] == pytest.approx(4, abs=0.15) and info["vcodec"] == "h264"
        assert abs(music.loudness(made) - music.TARGET_LUFS) < 1.5
        s = c.post(base + "/music", json={"silent": True}).json()
        assert s["kind"] == "silent" and post.probe(ws.out_dir / s["file"])["acodec"] == ""
        k = c.get(base).json()
        assert [x["kind"] for x in k["versions"]] == ["music", "silent"]
        assert c.put(base, json={"video": v["file"]}).json()["video"] == v["file"]
        assert c.put(base, json={"video": "../../final.mp4"}).status_code == 400
        assert c.get("/api/music/file", params={"name": "tone.mp3"}).status_code == 200
        assert c.get("/api/music/file", params={"name": "../README.md"}).status_code == 404
        assert video.exists()  # the export itself is untouched
    finally:
        import shutil

        shutil.rmtree(mdir, ignore_errors=True)
        shutil.rmtree(ws.out_dir / "instagram" / "music", ignore_errors=True)


def test_finding_music_only_usable_licences(tmp_path, monkeypatch):
    from ssshots.social import music, music_get as mg

    catalog = [
        {"title": "Sunny Walk", "filename": "Sunny Walk.mp3", "length": "00:03:00", "bpm": "104", "feel": "Bright, Uplifting",
         "instruments": "Guitar", "description": "A happy stroll."},
        {"title": "Night Fog", "filename": "Night Fog.mp3", "length": "00:03:00", "bpm": "100", "feel": "Dark, Eerie",
         "instruments": "Synth", "description": "Spooky."},
        {"title": "Tiny Loop", "filename": "Tiny Loop.mp3", "length": "00:00:08", "bpm": "100", "feel": "Bright", "instruments": "", "description": ""},
        {"title": "Slow Piano", "filename": "Slow Piano.mp3", "length": "00:02:40", "bpm": "70", "feel": "Calming, Relaxed",
         "instruments": "Piano", "description": ""}]
    got = mg.search_incompetech(catalog, "", "steady")
    assert [x["title"] for x in got][0] == "Sunny Walk" and "Night Fog" not in [x["title"] for x in got]   # no dark moods unasked
    assert "Tiny Loop" not in [x["title"] for x in got]                                                    # too short
    assert [x["title"] for x in mg.search_incompetech(catalog, "spooky", "steady")] == ["Night Fog"]       # unless searched
    assert mg.search_incompetech(catalog, "", "calm")[0]["title"] == "Slow Piano"
    assert got[0]["credit"].startswith('"Sunny Walk" Kevin MacLeod (incompetech.com)') and got[0]["licence"] == "CC BY 4.0"

    ok = {"id": "0" * 8 + "-0000-0000-0000-" + "0" * 12, "license": "by", "license_version": "3.0", "duration": 200000,
          "url": "https://prod-1.storage.jamendo.com/?trackid=1&format=mp32", "title": "T", "creator": "C",
          "attribution": '"T" by C is licensed under CC BY 3.0.', "foreign_landing_url": "https://www.jamendo.com/track/1"}
    assert mg._openverse_item(ok)["licence"] == "CC BY 3.0"
    assert mg._openverse_item(ok | {"license": "by-nc"}) is None          # non-commercial: left out
    assert mg._openverse_item(ok | {"license": "by-nd"}) is None
    assert mg._openverse_item(ok | {"url": "https://elsewhere.example/x.mp3"}) is None
    assert mg._openverse_item(ok | {"license": "cc0"})["credit"] == ""
    with pytest.raises(ValueError):
        mg.jamendo_by_id("../../etc")

    # a download is checked, kept under a new name, and its licence row goes into the table
    tone = tmp_path / "tone.mp3"
    ffmpeg(["-f", "lavfi", "-i", "sine=frequency=440:duration=25", "-c:a", "libmp3lame", tone])
    mdir = tmp_path / "music"
    mdir.mkdir()
    (mdir / "README.md").write_text("# music/\n\n| File | Title / artist | Source | Licence | Required credit |\n|---|---|---|---|---|\n"
                                    "| `old.mp3` | \"Old\" by X | x | CC0 1.0 | — |\n\nAdd a row here for every new track.\n", encoding="utf-8")
    (mdir / "sunny_walk_kevin_macleod.mp3").write_bytes(b"taken")
    monkeypatch.setattr(mg, "_open", lambda url, max_bytes=None: tone.read_bytes())
    r = mg.download(got[0], mdir)
    assert r["file"] == "sunny_walk_kevin_macleod_2.mp3" and (mdir / "sunny_walk_kevin_macleod.mp3").read_bytes() == b"taken"
    text = (mdir / "README.md").read_text(encoding="utf-8")
    assert text.index("`sunny_walk_kevin_macleod_2.mp3`") < text.index("Add a row here")   # inside the table
    assert music.licences(mdir / "README.md")["sunny_walk_kevin_macleod_2.mp3"]["licence"] == "CC BY 4.0"
    monkeypatch.setattr(mg, "_open", lambda url, max_bytes=None: b"<html>not audio</html>")
    with pytest.raises(mg.SourceError, match="wasn't an audio file"):
        mg.download(got[0], mdir)
    assert not list(mdir.glob("*.part"))


def test_music_find_and_get_endpoints(analyzed, monkeypatch):
    from ssshots.social import music_get as mg

    ws, _, _ = analyzed
    c = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    item = {"source": "incompetech", "id": "Sunny Walk.mp3", "title": "Sunny Walk", "creator": "Kevin MacLeod", "licence": "CC BY 4.0",
            "credit": "c", "page": "p", "listen": "l", "seconds": 180, "bpm": 104, "tags": [], "about": "", "instruments": ""}
    monkeypatch.setattr(mg, "search", lambda source, q, pace, cache: [item] if source == "incompetech" else (_ for _ in ()).throw(ValueError("source")))
    assert c.get("/api/music/find", params={"source": "incompetech"}).json()["items"][0]["title"] == "Sunny Walk"
    assert c.get("/api/music/find", params={"source": "elsewhere"}).status_code == 400
    sent = []
    monkeypatch.setattr(mg, "lookup", lambda source, i, cache: sent.append((source, i)) or item)
    monkeypatch.setattr(mg, "download", lambda it, d: {"file": "sunny.mp3", "title": it["title"]})
    mdir = ws.project_dir / "music"
    mdir.mkdir(exist_ok=True)
    readme = mdir / "README.md"
    try:
        r = c.post("/api/music/get", json={"source": "incompetech", "id": "Sunny Walk.mp3", "licence": "made up"})
        assert r.json()["file"] == "sunny.mp3" and sent == [("incompetech", "Sunny Walk.mp3")]  # looked up again, by id
        readme.write_text('| File | T | S | L | C |\n|---|---|---|---|---|\n| `sunny.mp3` | "Sunny Walk" by Kevin MacLeod | p | CC BY 4.0 | c |\n', encoding="utf-8")
        r = c.post("/api/music/get", json={"source": "incompetech", "id": "Sunny Walk.mp3"})
        assert r.status_code == 409 and "sunny.mp3" in r.json()["detail"]
        monkeypatch.setattr(mg, "lookup", lambda *a: (_ for _ in ()).throw(mg.SourceError("down")))
        assert c.post("/api/music/get", json={"source": "jamendo", "id": "x"}).status_code == 502
    finally:
        import shutil

        shutil.rmtree(mdir, ignore_errors=True)


def test_tour_sync_puts_moves_on_beats():
    from ssshots.social import sync

    fps = 30
    keys = [{"f": 0, "cx": 100, "cy": 100, "w": 500, "ease": "linear"}, {"f": 50, "cx": 100, "cy": 100, "w": 500, "ease": "linear"},
            {"f": 95, "cx": 900, "cy": 600, "w": 400, "ease": "vwn"}, {"f": 160, "cx": 900, "cy": 600, "w": 400, "ease": "linear"},
            {"f": 230, "cx": 2000, "cy": 1500, "w": 4000, "ease": "vwn"}, {"f": 300, "cx": 2000, "cy": 1500, "w": 4000, "ease": "linear"}]
    plan = {"meta": {"fps": fps, "width": 1080, "height": 1920, "params": {}},
            "video_track": [{"id": "tour-0", "src": "x", "kind": "photo", "start_f": 0, "dur_f": 300, "camera": keys,
                             "mattes": [{"f0": 90, "f1": 165, "fade_f": 8, "box": [0, 0, 1, 1]}], "dissolves": [{"f": 95, "fade_f": 6}]}],
            "audio_tracks": []}
    assert sync.anchors(plan) == [0, 50, 95, 160, 230, 300]
    beat = 0.6  # 100 BPM
    music = {"beats": [round(0.3 + i * beat, 4) for i in range(40)], "downbeats": [round(0.3 + i * 4 * beat, 4) for i in range(10)],
             "tempo_bpm": 100.0, "duration_s": 24.3}
    out, rep = sync.sync(plan, Path("C:/music/x.mp3"), music)
    it = out["video_track"][0]
    start = out["audio_tracks"][0]["src_in_s"]
    beats_f = (np.asarray(music["beats"]) - start) * fps
    for a in sync.anchors(out)[1:]:
        assert np.min(np.abs(beats_f - a)) <= 1.0                 # every move starts and ends on a beat (within a frame)
    assert rep["on_beat"] == rep["anchors"] and rep["max_shift_ms"] <= 300 + 34
    assert [k["f"] for k in it["camera"]] == sorted({k["f"] for k in it["camera"]})   # still in order, no two on one frame
    assert it["dur_f"] == it["camera"][-1]["f"]
    assert it["mattes"][0]["f0"] < it["camera"][2]["f"] < it["mattes"][0]["f1"]       # the matte still spans the hold
    assert it["dissolves"][0]["f"] == it["camera"][2]["f"]
    a = out["audio_tracks"][0]
    assert a["role"] == "music" and a["src"].endswith("x.mp3") and a["dur_f"] == it["dur_f"] and start in music["downbeats"]
    assert out["meta"]["params"]["audio_mode"] == "music" and plan["video_track"][0]["camera"][1]["f"] == 50  # input unchanged
    # a gap is never squeezed below half its length, and nothing moves more than half a beat
    pts = [0, 10, 12, 40]
    new = sync.snap(pts, np.arange(0, 100, 18.0), 9.0)
    assert all(b - a >= 0.5 * (q - p) - 1e-9 for (a, b), (p, q) in zip(zip(new, new[1:]), zip(pts, pts[1:])))
    assert all(abs(n - p) <= 9.0 + 1e-9 or n == p for n, p in zip(new, pts))
