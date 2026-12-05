"""Instagram post kit for one export (PLAN_004 I1): does the video suit Instagram, where was it, a caption and up to
five hashtags, a cover, and the user's draft (kept in `out/<slug>/instagram/`, never in overrides.yaml).

Limits checked 2026-12-05 (`.claude/skills/instagram-post/reference.md`): Reels 9:16, 3 s-15 min, H.264/HEVC +
AAC, 23-60 fps, 300 MB through the API; the app allows 5 hashtags and 2200 characters.
"""

from __future__ import annotations

import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.config import ASPECTS
from ..core.ffmpeg import ffmpeg, ffprobe_json
from ..core.io import read_json, write_json

MAX_TAGS = 5
MAX_CAPTION = 2200
HOOK_CHARS = 125  # shown before "more"
MIN_S, MAX_S, RECOMMEND_MAX_S = 3.0, 900.0, 180.0
API_MAX_MB = 300.0
MIN_FPS, MAX_FPS = 23.0, 60.0
STYLE_TAGS = ["#photowalk", "#travelphotography"]
TAG_RE = re.compile(r"#[^\W_][\w]{0,99}")  # letters/digits/underscore, not starting with "_"
EXPORT_ID = re.compile(r"\d{8}-\d{6}")


# --- the video -----------------------------------------------------------------------------------------------
def probe(video: Path) -> dict:
    j = ffprobe_json(video)
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), None)
    num, _, den = str(v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    return {"width": int(v.get("width", 0)), "height": int(v.get("height", 0)), "fps": round(fps, 2),
            "vcodec": v.get("codec_name", ""), "acodec": a.get("codec_name", "") if a else "",
            "seconds": round(float(j.get("format", {}).get("duration", 0) or 0), 2),
            "mb": round(video.stat().st_size / 1e6, 1)}


def shape(w: int, h: int) -> str:
    """The format's name ("9:16", "16:9", ...) when the video is within 2% of one, else "w:h"."""
    if not w or not h:
        return "?"
    r = w / h
    name, ratio = min(ASPECTS.items(), key=lambda kv: abs(kv[1] - r))
    return name if abs(ratio - r) / ratio < 0.02 else f"{w}:{h}"


def checks(info: dict) -> dict:
    """Plain-language checks against Instagram's limits. Each item: {state: ok|warn|bad, text}.
    verdict: reel (9:16), feed (4:5 or 1:1: fills the feed, bars in Reels) or wide (make a 9:16 version)."""
    items: list[dict[str, str]] = []
    add = lambda state, text: items.append({"state": state, "text": text})  # noqa: E731
    s = shape(info["width"], info["height"])
    if s == "9:16":
        verdict = "reel"
        add("ok", "9:16: fills the screen as a Reel")
    elif s in ("4:5", "1:1"):
        verdict = "feed"
        add("warn", f"{s}: fills the feed; in the Reels tab it shows with bars. A 9:16 version suits Reels best")
    else:
        verdict = "wide"
        add("bad", f"{s}: Instagram posts videos as Reels, where this shows small with wide bars. Make a 9:16 version")
    sec = info["seconds"]
    if sec < MIN_S:
        add("bad", f"{sec:g} s: Reels must be at least 3 seconds")
    elif sec > MAX_S:
        add("bad", f"{sec / 60:.1f} min: Reels can be at most 15 minutes")
    elif sec > RECOMMEND_MAX_S:
        add("warn", f"{sec / 60:.1f} min: over 3 minutes, Instagram doesn't show it to people who don't follow you")
    else:
        add("ok", f"{sec:g} s long")
    if min(info["width"], info["height"]) < 1080:
        add("warn", f"{info['width']}x{info['height']}: looks soft on phones; export at 1080p")
    else:
        add("ok", f"{info['width']}x{info['height']}")
    if not MIN_FPS - 0.5 <= info["fps"] <= MAX_FPS + 0.5:
        add("bad", f"{info['fps']:g} fps: Instagram takes 23 to 60")
    if not info["acodec"]:
        add("ok", "No sound: add a track in Instagram (trending or your pick)")
    if info["vcodec"] not in ("h264", "hevc") or info["acodec"] not in ("aac", ""):
        add("warn", f"{info['vcodec'] or '?'} / {info['acodec'] or 'no sound'}: Instagram expects H.264 with AAC sound")
    if info["mb"] > API_MAX_MB:
        add("warn", f"{info['mb']:g} MB: fine from the phone; too big to publish from SSShots (300 MB)")
    else:
        add("ok", f"{info['mb']:g} MB")
    return {"shape": s, "verdict": verdict, "items": items}


# --- words -------------------------------------------------------------------------------------------------
def tag(text: str) -> str:
    """'Tamil Nadu' -> '#TamilNadu' (letters and digits of any script; spaces and punctuation dropped)."""
    words = re.findall(r"[^\W_]+", text)
    return "#" + "".join(w if not w.islower() else w.capitalize() for w in words) if words else ""


def hashtags(place: dict | None) -> list[str]:
    """Up to five: the place (town, region, country), then photowalk and travel photography."""
    cand = [tag(place.get(k, "")) for k in ("name", "region", "country")] if place else []
    out: list[str] = []
    for t in [*cand, *STYLE_TAGS]:
        if t and t.lower() not in (o.lower() for o in out):
            out.append(t)
    return out[:MAX_TAGS]


def month_of(asset) -> str:
    """'December 2026' when the capture time is trustworthy (EXIF, not a file date), else ''."""
    if not asset or not asset.time_utc or (asset.time_confidence or 0) < 0.5:
        return ""
    return asset.time_utc.strftime("%B %Y")


def caption(story: str, place_label: str, when: str) -> str:
    where = " · ".join(p for p in (place_label, when) if p)
    return "\n\n".join(p for p in (story.strip(), f"📍 {where}" if place_label else where) if p)


def post_text(caption_text: str, tags: list[str]) -> str:
    """What gets pasted into Instagram: the caption, then the hashtags."""
    return "\n\n".join(p for p in (caption_text.strip(), " ".join(tags)) if p)


# --- drafts --------------------------------------------------------------------------------------------------
def draft_path(out_dir: Path, stream: str, export_id: str) -> Path:
    return out_dir / "instagram" / f"{stream}_{export_id}.json"


def ai_path(out_dir: Path, stream: str, export_id: str) -> Path:
    """The AI's caption options for the export (written by the post_words job)."""
    return out_dir / "instagram" / f"{stream}_{export_id}.ai.json"


def carousel_dir(out_dir: Path, stream: str, export_id: str) -> Path:
    return out_dir / "instagram" / "carousel" / f"{stream}_{export_id}"


def load_draft(out_dir: Path, stream: str, export_id: str) -> dict | None:
    p = draft_path(out_dir, stream, export_id)
    return read_json(p) if p.exists() else None


def clean_draft(body: dict, seconds: float) -> dict:
    """Validate a draft from the page. Raises ValueError with a message for the user."""
    text = str(body.get("caption", ""))
    if len(text) > MAX_CAPTION:
        raise ValueError(f"The caption is {len(text)} characters; Instagram allows {MAX_CAPTION}")
    tags = body.get("hashtags", [])
    if not isinstance(tags, list):
        raise ValueError("hashtags: a list")
    tags = [t if str(t).startswith("#") else f"#{t}" for t in (str(t).strip() for t in tags) if t]
    if len(tags) > MAX_TAGS:
        raise ValueError(f"Instagram allows {MAX_TAGS} hashtags per post")
    bad = [t for t in tags if not TAG_RE.fullmatch(t)]
    if bad:
        raise ValueError(f"Not a hashtag: {', '.join(bad)} (letters, digits and _ only, no spaces)")
    place = body.get("place")
    if place is not None:
        if not isinstance(place, dict) or not isinstance(place.get("label", ""), str) or len(place.get("label", "")) > 200:
            raise ValueError("place: {label, ...}")
        place = {k: place[k] for k in ("label", "name", "region", "country", "cc", "source", "km", "lat", "lon", "file", "minutes") if k in place}
        for k in ("lat", "lon"):
            if k in place and not (isinstance(place[k], (int, float)) and abs(place[k]) <= (90 if k == "lat" else 180)):
                raise ValueError(f"place.{k}: a coordinate")
    try:
        cover_t = min(max(float(body.get("cover_t", 0)), 0.0), max(seconds, 0.0))
    except (TypeError, ValueError) as e:
        raise ValueError("cover_t: seconds") from e
    video = str(body.get("video") or "")
    if video and not re.fullmatch(r"instagram/music/[\w.-]+\.mp4", video):
        raise ValueError("video: one of this post's music versions")
    return {"caption": text, "hashtags": tags, "place": place, "cover_t": round(cover_t, 2), "video": video,
            "saved": datetime.now().isoformat(timespec="seconds")}


def save_draft(out_dir: Path, stream: str, export_id: str, draft: dict) -> None:
    p = draft_path(out_dir, stream, export_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json(p, draft)


# --- cover ---------------------------------------------------------------------------------------------------
def cover_jpeg(video: Path, t: float, seconds: float) -> bytes:
    """One frame of the video at `t` seconds, as a JPEG at the video's size."""
    t = min(max(t, 0.0), max(seconds - 0.05, 0.0))
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "cover.jpg"
        ffmpeg(["-ss", f"{t:.3f}", "-i", video, "-frames:v", "1", "-q:v", "2", out])
        return out.read_bytes()


# --- the kit -------------------------------------------------------------------------------------------------
def kit(ws, export: dict, index, overrides) -> dict[str, Any]:
    """Everything the post page shows for one export (see module doc)."""
    from collections import Counter

    from .places import nearest, suggestions

    plan = read_json(export["plan"]) if export.get("plan") else None
    srcs = list(dict.fromkeys(i["src"] for i in plan["video_track"])) if plan else []
    by = index.by_id() if index else {}
    assets = [by[s] for s in srcs if s in by]
    tour = export["stream"] == "detail_tour"
    info = probe(export["video"])
    places = [nearest(a.gps.lat, a.gps.lon) | {"lat": a.gps.lat, "lon": a.gps.lon, "source": "gps"} for a in assets if a.gps]
    place = places[0] if tour and places else (
        max(places, key=lambda p: Counter(q["label"] for q in places)[p["label"]]) if places else None)
    dated = next((a for a in assets if month_of(a)), None)
    when = month_of(dated)
    story = ""
    if tour and assets:
        spec = overrides.tour_for(assets[0])
        story = spec.story if spec else ""
    tags = hashtags(place)
    names = [Path(a.path).stem for a in assets]
    return {
        "stream": export["stream"], "id": export["id"], "title": "Detail tour" if tour else "Montage",
        "file": str(export["video"].relative_to(ws.out_dir)).replace("\\", "/"),
        "download": "_".join(["DetailTour" if tour else "Montage", *(names[:1] if tour else []), export["id"]]) + ".mp4",
        "photos": [a.id for a in assets if a.kind == "image"], "info": info, "check": checks(info),
        "place": place, "when": when, "gps": bool(places),
        # no GPS: the places of the folder's other photos and clips, for the user to pick (never filled in by itself)
        "nearby": [] if places or not index else suggestions(assets, index.assets),
        "suggested": {"caption": caption(story, place["label"] if place else "", when), "hashtags": tags},
        "limits": {"tags": MAX_TAGS, "caption": MAX_CAPTION, "hook": HOOK_CHARS},
        "draft": load_draft(ws.out_dir, export["stream"], export["id"]),
        "ai": _read(ai_path(ws.out_dir, export["stream"], export["id"])),
        "carousel": _read(carousel_dir(ws.out_dir, export["stream"], export["id"]) / "slides.json"),
        "versions": _read(ws.out_dir / "instagram" / "music" / f"{export['stream']}_{export['id']}.json") or [],
    }


def _read(p: Path):
    return read_json(p) if p.exists() else None
