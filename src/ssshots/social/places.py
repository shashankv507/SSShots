"""Where a photo was taken, offline: the nearest named place (GeoNames, places of 1000+ people, through the
`reverse_geocoder` package's data), its region and country. No network; nothing leaves the laptop.

The exact spot (a viewpoint, a temple) needs an online lookup, which only runs when the user asks (PLAN_004 I3).
"""

from __future__ import annotations

import csv
import math
import threading
from pathlib import Path

import numpy as np

from .countries import NAMES

_lock = threading.Lock()
_table: tuple[object, list[tuple[str, str, str, str]]] | None = None
EARTH_KM = 6371.0
NEAR_KM = 2.0   # farther than this from the nearest named place: "near ..."
FAR_KM = 25.0   # farther than this: only the region and country


def _data_file() -> Path:
    import reverse_geocoder

    return Path(reverse_geocoder.__file__).with_name("rg_cities1000.csv")


def _xyz(lat, lon) -> np.ndarray:
    la, lo = np.radians(lat), np.radians(lon)
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=-1)


def _load():
    global _table
    with _lock:
        if _table is None:
            from scipy.spatial import cKDTree

            coords, rows = [], []
            with open(_data_file(), encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    coords.append((float(r["lat"]), float(r["lon"])))
                    rows.append((r["name"], r["admin1"], r["admin2"], r["cc"]))
            c = np.array(coords)
            _table = (cKDTree(_xyz(c[:, 0], c[:, 1])), rows)
    return _table


def nearest(lat: float, lon: float) -> dict:
    """The nearest named place: {name, region, district, country, cc, km, label, source}."""
    tree, rows = _load()
    chord, i = tree.query(_xyz(lat, lon))
    km = 2 * EARTH_KM * math.asin(min(1.0, float(chord) / 2))
    name, admin1, admin2, cc = rows[int(i)]
    country = NAMES.get(cc, cc)
    if km > FAR_KM:  # out at sea or in the wilds: the nearest town would mislead
        name = ""
    parts = [p for p in dict.fromkeys([name, admin1, country]) if p]
    label = ", ".join(parts)
    return {"name": name, "region": admin1, "district": admin2, "country": country, "cc": cc, "km": round(km, 1),
            "label": f"near {label}" if NEAR_KM < km <= FAR_KM else label, "source": "offline"}


def suggestions(targets: list, assets: list, limit: int = 6) -> list[dict]:
    """Places of other photos and clips with GPS (e.g. the rest of the folder), for photos without GPS: one entry per
    place name, the file closest in time first. Each: the place fields + {lat, lon, file, files, minutes}; `minutes`
    is None when either capture time is unreliable (a file date)."""
    ids = {a.id for a in targets}
    times = [a.time_utc for a in targets if a.time_utc and (a.time_confidence or 0) >= 0.5]
    groups: dict[str, dict] = {}
    for a in assets:
        if a.id in ids or not a.gps:
            continue
        p = nearest(a.gps.lat, a.gps.lon)
        trusted = a.time_utc and (a.time_confidence or 0) >= 0.5
        mins = min((abs((a.time_utc - t).total_seconds()) / 60 for t in times), default=None) if trusted else None
        g = groups.setdefault(p["label"], {**p, "files": 0, "minutes": None, "lat": a.gps.lat, "lon": a.gps.lon,
                                            "file": a.path})
        g["files"] += 1
        if mins is not None and (g["minutes"] is None or mins < g["minutes"]):
            g.update(minutes=round(mins), lat=a.gps.lat, lon=a.gps.lon, file=a.path)
    order = sorted(groups.values(), key=lambda g: (g["minutes"] is None, g["minutes"] or 0, -g["files"]))
    return [g | {"source": "folder"} for g in order[:limit]]
