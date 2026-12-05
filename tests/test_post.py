"""Instagram post kit (PLAN_004 I1): format checks, place from GPS (offline), hashtags, drafts, cover, endpoints."""

from __future__ import annotations

import json
from datetime import datetime, timezone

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
