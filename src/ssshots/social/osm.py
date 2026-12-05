"""Exact place from OpenStreetMap, only when the user presses "Find exact place" (PLAN_004 I3).

Sends only a position (rounded to ~10 m), never the photo, the user's name or the project: Nominatim (the town and
region around it) and Photon (komoot's OpenStreetMap search: named places within 300 m, such as sights, temples,
viewpoints, parks, peaks, beaches); Overpass when Photon fails. A generic User-Agent, at most one request per second
(Nominatim's policy), answers cached on disk.
"""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

NOMINATIM = "https://nominatim.openstreetmap.org/reverse"
PHOTON = "https://photon.komoot.io/reverse"
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]  # tried in turn
USER_AGENT = "SSShots/0.1 (local photo app)"
RADIUS_M = 300
MAX_PLACES = 10
TIMEOUT_S = 20
CACHE_VERSION = 1

_lock = threading.Lock()
_last = [0.0]

KINDS = [  # (tag, value pattern or None for any, words shown to the user)
    ("tourism", "attraction|viewpoint|museum|artwork|gallery|zoo|theme_park|aquarium", None),
    ("historic", None, "historic site"),
    ("amenity", "place_of_worship", "place of worship"),
    ("natural", "peak|beach|waterfall|bay|cliff|volcano|cave_entrance|spring|glacier|ridge", None),
    ("leisure", "park|garden|nature_reserve|marina", None),
    ("place", "square|neighbourhood|quarter|village|hamlet|island|islet|locality", None),
    ("waterway", "waterfall|dam", None),
    ("man_made", "lighthouse|tower|pier|bridge", None),
    ("bridge", "yes", "bridge"),
]


class LookupError_(RuntimeError):
    """OpenStreetMap couldn't be reached or answered badly (message for the user)."""


def _get(url: str, data: bytes | None = None) -> dict:
    with _lock:  # one request per second across the app
        wait = 1.0 - (time.monotonic() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, "Accept-Language": "en"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001 - any network or parse problem is the same for the user
        raise LookupError_("OpenStreetMap didn't answer. Try again in a minute, or type the place.") from e


def _query(lat: float, lon: float) -> str:
    sel = []
    for tag, pat, _ in KINDS:
        cond = f'["{tag}"~"^({pat})$"]' if pat else f'["{tag}"]'
        sel.append(f"nwr(around:{RADIUS_M},{lat},{lon})[name]{cond};")
    return f"[out:json][timeout:15];({''.join(sel)});out center tags 60;"


def _km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def _kind(tags: dict) -> str:
    for tag, pat, words in KINDS:
        v = tags.get(tag)
        if v and (pat is None or v in pat.split("|")):
            return words or v.replace("_", " ")
    v = next((v for k, v in tags.items() if k != "name" and not k.startswith("name:")), "")
    return "" if v in ("yes", "") else v.replace("_", " ")


def parse(lat: float, lon: float, address: dict, overpass: dict) -> dict:
    """{area: the town or city etc., places: [{name, kind, m, label, lat, lon}] nearest first}."""
    a = (address or {}).get("address", {})
    town = next((a[k] for k in ("village", "town", "city", "municipality", "hamlet", "suburb", "county") if a.get(k)), "")
    region, country = a.get("state", ""), a.get("country", "")
    seen, places = set(), []
    for el in (overpass or {}).get("elements", []):
        tags = el.get("tags", {})
        name = tags.get("name:en") or tags.get("name")
        la, lo = el.get("lat", el.get("center", {}).get("lat")), el.get("lon", el.get("center", {}).get("lon"))
        if not name or la is None or lo is None or name.lower() in seen:
            continue
        seen.add(name.lower())
        label = ", ".join(p for p in dict.fromkeys([name, town, region]) if p)
        places.append({"name": name, "kind": _kind(tags), "m": round(_km(lat, lon, la, lo) * 1000), "label": label,
                       "lat": la, "lon": lo, "region": region, "country": country, "source": "osm"})
    places.sort(key=lambda p: p["m"])
    area = {"name": town, "region": region, "country": country, "source": "osm",
            "label": ", ".join(p for p in dict.fromkeys([town, region, country]) if p)}
    return {"area": area, "places": places[:MAX_PLACES]}


SKIP_KEYS = {"highway", "boundary", "landuse", "power", "railway", "office", "shop", "craft", "emergency", "barrier"}
KEEP_AMENITY = {"place_of_worship", "marketplace", "fountain", "monastery"}


def photon_elements(photon: dict) -> dict:
    """Photon's features in Overpass's shape (elements with tags), so `parse` reads both."""
    els = []
    for f in (photon or {}).get("features", []):
        pr, (lo, la) = f.get("properties", {}), f.get("geometry", {}).get("coordinates", [None, None])
        key, val = pr.get("osm_key", ""), pr.get("osm_value", "")
        if not pr.get("name") or key in SKIP_KEYS or (key == "amenity" and val not in KEEP_AMENITY):
            continue
        els.append({"lat": la, "lon": lo, "tags": {"name": pr["name"], key: val}})
    return {"elements": els}


def exact(lat: float, lon: float, cache_dir: Path) -> dict:
    """Named places around a position (see module doc). Cached per ~10 m."""
    lat, lon = round(lat, 4), round(lon, 4)
    f = cache_dir / f"v{CACHE_VERSION}_{lat:+.4f}_{lon:+.4f}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    q = urllib.parse.urlencode({"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 16, "addressdetails": 1})
    address = _get(f"{NOMINATIM}?{q}")
    over = None
    try:
        q2 = urllib.parse.urlencode({"lat": lat, "lon": lon, "limit": 15, "radius": RADIUS_M / 1000, "lang": "en"})
        over = photon_elements(_get(f"{PHOTON}?{q2}"))
    except LookupError_:
        pass
    for url in OVERPASS if over is None else []:  # the main server is often busy (502/504): try the next
        try:
            over = _get(url, urllib.parse.urlencode({"data": _query(lat, lon)}).encode())
            break
        except LookupError_:
            continue
    out = parse(lat, lon, address, over or {})
    if over is None:  # the address alone is still worth showing; not cached, so a later try can find the places
        return out | {"note": "Nearby places couldn't be loaded just now (the map server is busy): try again later."}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out
