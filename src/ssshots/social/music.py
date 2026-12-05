"""Music for an Instagram post (PLAN_004 I4).

Two ways, chosen per post:
- **Trending in Instagram**: a silent copy of the video (the video stream copied, no re-encode), so a track added in
  the app doesn't clash with anything. (Instagram can also turn a video's own sound down.)
- **Vibe match**: tracks from `music/` matched to the video's pace (tempo and how busy the track is against how
  often the video changes view), baked in: the video stream copied, the track from its first downbeat, faded,
  loudness-normalised to -14 LUFS (Instagram's level). A video with its own sound keeps it, under the music.

Only tracks with a licence row in `music/README.md` can be used; CC BY tracks put their credit line in the caption.
Versions are written to `out/<slug>/instagram/music/` (files made here only).
"""

from __future__ import annotations

import re
from pathlib import Path

from ..core.cache import AnalyzerCache
from ..core.ffmpeg import ffmpeg
from ..core.hashing import content_id

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"}
FEEL = "music_feel"
FEEL_VERSION = 2  # 2: pace from busyness as well as tempo
TARGET_LUFS = -14.0
PACES = {"calm": 80.0, "steady": 100.0, "lively": 124.0}  # a typical tempo for each pace (BPM)


# --- licences -----------------------------------------------------------------------------------------------
def licences(readme: Path) -> dict[str, dict]:
    """music/README.md's table: {file: {title, source, licence, credit}} (credit '' when none is needed)."""
    out: dict[str, dict] = {}
    if not readme.exists():
        return out
    for line in readme.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or not cells[0].startswith("`"):
            continue
        name = cells[0].strip("`")
        credit = cells[4] if len(cells) > 4 and cells[4] not in ("", "-", "—", "none", "None") else ""
        out[name] = {"title": cells[1], "source": cells[2], "licence": cells[3], "credit": credit}
    return out


def needs_credit(lic: dict) -> bool:
    return bool(lic.get("credit")) or bool(re.search(r"\bBY\b", lic.get("licence", "")))


# --- what a track feels like ----------------------------------------------------------------------------------
def feel(path: Path, cache: AnalyzerCache) -> dict:
    """{bpm, duration_s, start_s (first downbeat), busy (sound onsets per second), pace} for a track, cached."""
    from ..analyzers.music import analyze_music

    cid = content_id(path)
    hit = cache.get(cid, FEEL, FEEL_VERSION)
    if hit is not None:
        return hit
    beats = analyze_music(path, cache)
    import librosa

    y, sr = librosa.load(str(path), sr=22050, mono=True, duration=120.0)
    onsets = librosa.onset.onset_detect(y=y, sr=sr, units="time")
    busy = len(onsets) / max(len(y) / sr, 1.0)
    bpm = float(beats["tempo_bpm"])
    first = next((d for d in beats["downbeats"] if d < 15.0), 0.0)
    res = {"bpm": round(bpm, 1), "duration_s": beats["duration_s"], "start_s": round(float(first), 3), "busy": round(busy, 2),
           "pace": pace_of_track(bpm, busy)}
    cache.put(cid, FEEL, FEEL_VERSION, None, res)
    return res


def pace_of_track(bpm: float, busy: float) -> str:
    """Tempo alone misleads: a sparse 120 BPM track feels calm, a strummed 96 BPM one steady. Checked on incompetech
    tracks against their own feel tags: Screen Saver (120 BPM, 2.7 onsets/s, "Calming") calm; Carefree (96, 5.2) and
    Newer Wave (110, 5.4) steady; Laserpack (128, 6.2, "Driving") lively."""
    if busy < 3.0 or (bpm < 90 and busy < 4.0):
        return "calm"
    if bpm >= 135 or (busy > 5.8 and bpm >= 105):
        return "lively"
    return "steady"


def pace_of_video(plan: dict, seconds: float) -> tuple[str, float]:
    """(pace, view changes per minute): tours count their stops, montages their shots."""
    from .carousel import stops

    meta = plan.get("meta", {})
    n = 0
    for it in plan.get("video_track", []):
        if it.get("camera") and it.get("kind") == "photo":
            n += max(1, len(stops(it, 10**9, 10**9, meta.get("width", 16), meta.get("height", 9))))
        else:
            n += 1
    per_min = n / max(seconds / 60.0, 1e-6)
    return ("calm" if per_min < 10 else "lively" if per_min > 24 else "steady"), round(per_min, 1)


def score(track: dict, pace: str, seconds: float) -> tuple[float, list[str]]:
    """Lower is better, with the reasons in plain words."""
    target = PACES[pace]
    bpm = track["bpm"]
    gap = min(abs(b - target) for b in (bpm, bpm / 2, bpm * 2)) / target  # half/double time feel the same
    s = gap * 3 + (0 if track["pace"] == pace else 1)
    why = [f"{bpm:.0f} BPM, {track['pace']}"]
    if track["duration_s"] - track["start_s"] < seconds:
        s += 2
        why.append("shorter than the video: it fades out early")
    return round(s, 3), why


def shelf(music_dir: Path, cache: AnalyzerCache, pace: str, seconds: float) -> list[dict]:
    """Every track in music/, the best fits first; tracks without a licence row last (they can't be used)."""
    lic = licences(music_dir / "README.md")
    rows = []
    for p in sorted(music_dir.glob("*")):
        if p.suffix.lower() not in AUDIO_EXTS:
            continue
        row = {"name": p.name, "licence": lic.get(p.name)}
        try:
            row |= feel(p, cache)
            row["score"], row["why"] = score(row, pace, seconds)
        except Exception as e:  # noqa: BLE001 - one unreadable file shouldn't hide the others
            row |= {"error": f"couldn't be read ({type(e).__name__})", "score": 99.0, "why": []}
        if row["licence"]:
            row["credit"] = row["licence"]["credit"] if needs_credit(row["licence"]) else ""
        rows.append(row)
    return sorted(rows, key=lambda r: (r["licence"] is None, "error" in r, r["score"]))


# --- versions ------------------------------------------------------------------------------------------------
def version_path(music_out: Path, stream: str, export_id: str, what: str) -> Path:
    stem = re.sub(r"[^\w.-]+", "_", Path(what).stem)[:60]
    return music_out / f"{stream}_{export_id}__{stem}.mp4"


def silent(video: Path, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(["-i", video, "-map", "0:v:0", "-c:v", "copy", "-an", "-movflags", "+faststart", out])
    return out


def with_music(video: Path, track: Path, out: Path, seconds: float, start_s: float, has_sound: bool) -> Path:
    """The video stream copied; the track from `start_s`, faded in/out, at -14 LUFS; the video's own sound under it."""
    out.parent.mkdir(parents=True, exist_ok=True)
    fade_out = max(0.0, seconds - 2.0)
    music = (f"[1:a]atrim=0:{seconds:.3f},asetpts=PTS-STARTPTS,afade=t=in:d=0.4,afade=t=out:st={fade_out:.3f}:d=2,"
             f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11,aresample=48000[m]")
    graph = f"{music};[0:a]volume=0.35,aresample=48000[v];[m][v]amix=inputs=2:duration=first:normalize=0[a]" if has_sound \
        else f"{music};[m]anull[a]"
    ffmpeg(["-i", video, "-ss", f"{start_s:.3f}", "-i", track, "-map", "0:v:0", "-map", "[a]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-t", f"{seconds:.3f}", "-movflags", "+faststart", out], filter_graph=graph)
    return out


def loudness(path: Path) -> float | None:
    """Integrated loudness (LUFS) of a file's sound, for checks."""
    err = ffmpeg(["-loglevel", "info", "-i", path, "-map", "0:a:0", "-af", "ebur128", "-f", "null", "-"])  # (summary is info)
    m = re.findall(r"I:\s+(-?\d+(?:\.\d+)?) LUFS", err)
    return float(m[-1]) if m else None


def add_version(out_dir: Path, stream: str, export_id: str, v: dict) -> list[dict]:
    """Record a music version of an export (replacing one with the same file); returns them all."""
    import json
    from datetime import datetime

    meta = out_dir / "instagram" / "music" / f"{stream}_{export_id}.json"
    have = json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else []
    v = v | {"made": datetime.now().isoformat(timespec="seconds")}
    versions = [x for x in have if x["file"] != v["file"]] + [v]
    meta.parent.mkdir(parents=True, exist_ok=True)
    meta.write_text(json.dumps(versions, ensure_ascii=False, indent=1), encoding="utf-8")
    return versions
