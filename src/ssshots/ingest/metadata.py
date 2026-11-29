"""Metadata extraction (plan 2.1 / 2.2).

- One batched `exiftool` call for every asset missing metadata (times, device, GPS, orientation).
- `ffprobe` per video (streams, rotation, HDR, origin, VFR via packet timestamps).
- PIL header read per image (display size after EXIF orientation).

Time policy, in order of trust:
  photos: EXIF DateTimeOriginal + OffsetTimeOriginal (1.0) > + trip_timezone (0.8) > no offset (0.4)
  videos: QuickTime CreationDate with offset (1.0) > QuickTime CreateDate, UTC (0.9) >
          container creation_time, UTC (0.8)
  fallback: file mtime (0.1)
Per-device clock offsets are corrected later (Phase 4) using visual matches.
"""

from __future__ import annotations

import json
import re
import statistics
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..core.ffmpeg import ffprobe_json
from ..core.schema import GPS, Asset, MediaKind
from ..core.timebase import ProxyMap, parse_rate, round_s
from ..core.tools import require_tool, run

ANALYZER = "metadata"
VERSION = 2  # 2: Samsung/Android device ids; Android video start = end time - duration

EXIF_TAGS = [
    "DateTimeOriginal", "OffsetTimeOriginal", "OffsetTime", "SubSecTimeOriginal", "CreateDate", "CreationDate",
    "Make", "Model", "SerialNumber", "InternalSerialNumber", "AndroidMake", "AndroidModel", "AndroidManufacturer",
    "GPSLatitude", "GPSLongitude", "GPSAltitude", "Orientation",
    "SamsungModel", "Author", "AndroidVersion", "AndroidTimeZone",  # Samsung/Android phones
]

_DT_RE = re.compile(
    r"^(?P<y>\d{4})[:-](?P<mo>\d{2})[:-](?P<d>\d{2})[ T](?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"
    r"(?P<frac>\.\d+)?\s*(?P<tz>Z|[+-]\d{2}:?\d{2})?$"
)


def parse_exif_datetime(value: Any, offset: str | None = None) -> datetime | None:
    """Parse '2024:05:01 10:20:30[.123][+05:30|Z]'. Returns aware dt if an offset is known, else naive."""
    if not isinstance(value, str):
        return None
    m = _DT_RE.match(value.strip())
    if not m or m["y"] == "0000":
        return None
    dt = datetime(int(m["y"]), int(m["mo"]), int(m["d"]), int(m["h"]), int(m["mi"]), int(m["s"]),
                  int(float(m["frac"]) * 1e6) if m["frac"] else 0)
    tz = m["tz"] or offset
    if tz:
        tz = tz.strip()
        if tz == "Z":
            return dt.replace(tzinfo=timezone.utc)
        tm = re.match(r"^([+-])(\d{2}):?(\d{2})$", tz)
        if tm:
            sign = 1 if tm[1] == "+" else -1
            return dt.replace(tzinfo=timezone(sign * timedelta(hours=int(tm[2]), minutes=int(tm[3]))))
    return dt


def exiftool_batch(paths: list[Path]) -> dict[str, dict[str, Any]]:
    """Return {normcase(resolved path): {group:tag: value}} for all paths in one exiftool run."""
    if not paths:
        return {}
    with tempfile.NamedTemporaryFile("w", suffix=".args", delete=False, encoding="utf-8") as f:
        f.write("\n".join(str(p) for p in paths))
        argfile = Path(f.name)
    try:
        args: list[str | Path] = [require_tool("exiftool"), "-json", "-n", "-G0", "-charset", "filename=utf8",
                                  "-api", "LargeFileSupport=1", *[f"-{t}" for t in EXIF_TAGS], "-@", argfile]
        proc = run(args, timeout=600)
        records = json.loads(proc.stdout or "[]")
    finally:
        argfile.unlink(missing_ok=True)
    out = {}
    for rec in records:
        src = rec.pop("SourceFile", None)
        if src:
            out[_key(Path(src))] = rec
    return out


def _key(p: Path) -> str:
    import os

    return os.path.normcase(str(p.resolve()))


def _first(rec: dict[str, Any], *names: str) -> Any:
    """First non-empty value for a tag name across exiftool groups (EXIF:, QuickTime:, XMP:, ...)."""
    for name in names:
        for k, v in rec.items():
            if k.split(":", 1)[-1] == name and v not in (None, "", 0, "0000:00:00 00:00:00"):
                return v
    return None


def _device_id(rec: dict[str, Any]) -> str | None:
    make = _first(rec, "Make", "AndroidMake", "AndroidManufacturer")
    model = _first(rec, "Model", "AndroidModel", "SamsungModel")
    if model is None and _first(rec, "AndroidVersion") is not None:
        model = _first(rec, "Author")  # Samsung writes the marketing name there, e.g. "Galaxy S25 Ultra"
    if make is None and _first(rec, "SamsungModel") is not None:
        make = "samsung"
    if not make and not model:
        return None
    raw = f"{make or ''} {model or ''}".strip().lower()
    if make and model and str(model).lower().startswith(str(make).lower()):
        raw = str(model).lower()
    return re.sub(r"[^a-z0-9]+", "-", raw).strip("-")


def _gps(rec: dict[str, Any]) -> GPS | None:
    lat, lon = _first(rec, "GPSLatitude"), _first(rec, "GPSLongitude")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and (lat, lon) != (0, 0):
        alt = _first(rec, "GPSAltitude")
        return GPS(lat=float(lat), lon=float(lon), alt=float(alt) if isinstance(alt, (int, float)) else None)
    return None


def _to_utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc)


def _is_android(rec: dict[str, Any]) -> bool:
    return any(k.split(":", 1)[-1] in ("AndroidVersion", "AndroidTimeZone", "SamsungModel", "AndroidModel")
               for k in rec)


_FILENAME_TS = re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?!\d)")


def _filename_start(path: Path, rec: dict[str, Any]) -> datetime | None:
    """Local start time from a phone-style name (20261128_070712.mp4), made absolute with the phone's
    recorded time zone (AndroidTimeZone). None if either is missing."""
    m = _FILENAME_TS.search(path.stem)
    tz = _first(rec, "AndroidTimeZone")
    if not m or not isinstance(tz, str):
        return None
    try:
        local = datetime(*(int(g) for g in m.groups()))
    except ValueError:
        return None
    aware = parse_exif_datetime(local.strftime("%Y:%m:%d %H:%M:%S"), tz)
    return _to_utc(aware) if aware is not None and aware.tzinfo is not None else None


def resolve_time(kind: MediaKind, rec: dict[str, Any], probe: dict[str, Any] | None, path: Path,
                 trip_timezone: str | None, duration_s: float | None = None) -> tuple[datetime, str, float]:
    if kind is MediaKind.image:
        dto = _first(rec, "DateTimeOriginal", "CreateDate")
        offset = _first(rec, "OffsetTimeOriginal", "OffsetTime")
        dt = parse_exif_datetime(dto, offset if isinstance(offset, str) else None)
        if dt is not None:
            if dt.tzinfo is not None:
                return _to_utc(dt), "exif+offset", 1.0
            if trip_timezone:
                return _to_utc(dt.replace(tzinfo=ZoneInfo(trip_timezone))), "exif+trip_tz", 0.8
            return dt.replace(tzinfo=timezone.utc), "exif_no_tz", 0.4
    else:
        dt = parse_exif_datetime(rec.get("QuickTime:CreationDate"))
        if dt is not None and dt.tzinfo is not None:
            return _to_utc(dt), "quicktime_creationdate", 1.0
        dt = parse_exif_datetime(rec.get("QuickTime:CreateDate"))
        if dt is not None:
            t = dt.replace(tzinfo=timezone.utc)
            if _is_android(rec) and duration_s:
                # Android writes the container time when recording *stops*: the start is that minus the length.
                # Cross-check with a YYYYMMDD_HHMMSS start time in the file name when there is one.
                start = t - timedelta(seconds=duration_s)
                named = _filename_start(path, rec)
                if named is not None and abs((named - start).total_seconds()) <= 3:
                    return named, "filename_start (android, matches createdate - duration)", 1.0
                return start, "quicktime_createdate_utc - duration (android end time)", 0.9
            return t, "quicktime_createdate_utc", 0.9
        ct = ((probe or {}).get("format", {}).get("tags", {}) or {}).get("creation_time")
        if ct:
            try:
                return _to_utc(datetime.fromisoformat(ct.replace("Z", "+00:00"))), "container_creation_time", 0.8
            except ValueError:
                pass
    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return mtime, "file_mtime", 0.1


# ---------------------------------------------------------------------------
# Videos
# ---------------------------------------------------------------------------

def _rotation(stream: dict[str, Any]) -> int:
    for sd in stream.get("side_data_list", []) or []:
        if "rotation" in sd:
            return int(round(float(sd["rotation"]))) % 360
    rot = (stream.get("tags") or {}).get("rotate")
    return int(rot) % 360 if rot else 0


def _bit_depth(stream: dict[str, Any]) -> int:
    raw = stream.get("bits_per_raw_sample")
    if raw and str(raw).isdigit():
        return int(raw)
    m = re.search(r"p(\d{2})(le|be)?$", stream.get("pix_fmt", ""))
    return int(m[1]) if m else 8


def _is_vfr(path: Path) -> bool:
    """VFR if packet spacing over the first ~20 s varies by more than 25% of its median."""
    proc = run([require_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+20",
                "-show_entries", "packet=pts_time", "-of", "csv=p=0", path], timeout=120)
    pts = sorted(float(x) for x in proc.stdout.split() if x.replace(".", "", 1).replace("-", "", 1).isdigit())
    if len(pts) < 10:
        return False
    deltas = [b - a for a, b in zip(pts, pts[1:]) if b > a]
    med = statistics.median(deltas)
    spread = sorted(deltas)[int(len(deltas) * 0.95)] - sorted(deltas)[int(len(deltas) * 0.05)]
    return med > 0 and spread / med > 0.25


def probe_video(path: Path) -> dict[str, Any]:
    probe = ffprobe_json(path)
    streams = probe.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    if v is None:
        return {"error": "no_video_stream", "probe": probe}
    fmt = probe.get("format", {})
    rot = _rotation(v)
    w, h = int(v["width"]), int(v["height"])
    if rot in (90, 270):
        w, h = h, w
    trc = v.get("color_transfer", "")
    hdr = "hlg" if trc == "arib-std-b67" else "pq" if trc == "smpte2084" else "sdr"
    duration = float(v.get("duration") or fmt.get("duration") or 0)
    fmt_start = float(fmt.get("start_time") or 0)
    v_start = float(v.get("start_time") or fmt_start)
    rate = parse_rate(v.get("avg_frame_rate") or "0/0") or parse_rate(v.get("r_frame_rate") or "0/0")
    return {
        "width": w, "height": h, "rotation": rot, "duration_s": round_s(duration),
        "fps": f"{rate.numerator}/{rate.denominator}" if rate else None,
        "is_vfr": _is_vfr(path), "hdr": hdr, "bit_depth": _bit_depth(v),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
        "video_origin_s": round_s(v_start - fmt_start),
        "audio_origin_s": round_s(next((float(s.get("start_time") or fmt_start) for s in streams
                                        if s.get("codec_type") == "audio"), fmt_start) - fmt_start),
        "probe": {"format": {"tags": fmt.get("tags", {})}},
    }


def probe_image(path: Path) -> dict[str, Any]:
    from PIL import Image

    from .images import register_heif

    register_heif()
    with Image.open(path) as im:
        w, h = im.size
        orientation = im.getexif().get(0x0112, 1)
    if orientation in (5, 6, 7, 8):
        w, h = h, w
    return {"width": w, "height": h, "rotation": {3: 180, 6: 90, 8: 270}.get(orientation, 0),
            "bit_depth": 8, "hdr": "sdr"}


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def extract(assets: list[Asset], input_dir: Path, trip_timezone: str | None, *, workers: int = 6) -> dict[str, dict]:
    """Return {asset id: metadata dict} for the given assets."""
    paths = {a.id: input_dir / a.path for a in assets}
    exif = exiftool_batch(list(paths.values()))

    def one(a: Asset) -> tuple[str, dict]:
        p = paths[a.id]
        try:
            info = probe_video(p) if a.kind is MediaKind.video else probe_image(p)
        except Exception as e:  # noqa: BLE001 - corrupt file: record, don't crash the run
            return a.id, {"error": f"unreadable: {type(e).__name__}: {e}"[:300]}
        if "error" in info:
            return a.id, info
        rec = exif.get(_key(p), {})
        t, src, conf = resolve_time(a.kind, rec, info.get("probe"), p, trip_timezone, info.get("duration_s"))
        info.pop("probe", None)
        gps = _gps(rec)
        info.update(time_utc=t.isoformat(), time_source=src, time_confidence=conf, device_id=_device_id(rec),
                    gps=gps.model_dump() if gps else None)
        return a.id, info

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(pool.map(one, assets))


def apply(asset: Asset, meta: dict[str, Any], proxy_fps: str) -> Asset:
    """Copy metadata fields onto the asset (returns a new Asset)."""
    if "error" in meta:
        return asset.model_copy(update={"verdict": "reject", "reasons": [meta["error"].split(":")[0]]})
    fields = {k: meta.get(k) for k in ("width", "height", "rotation", "duration_s", "fps", "is_vfr", "hdr",
                                         "bit_depth", "has_audio", "time_source", "time_confidence", "device_id")
              if k in meta}
    fields["time_utc"] = datetime.fromisoformat(meta["time_utc"]) if meta.get("time_utc") else None
    fields["gps"] = GPS(**meta["gps"]) if meta.get("gps") else None
    if asset.kind is MediaKind.video:
        fields["proxy_map"] = ProxyMap(source_origin_s=meta.get("video_origin_s", 0.0), proxy_fps=proxy_fps)
    return asset.model_copy(update=fields)
