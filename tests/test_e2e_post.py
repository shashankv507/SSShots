"""End to end (PLAN_004): one photo -> a 9:16 photowalk detail tour -> a track picked for the video's pace from licensed
music -> the tour re-timed so the camera arrives at and leaves every detail on a beat -> an Instagram-ready video with
the music mixed in at -14 LUFS, listed in the post kit with the track's credit.

Real pipeline: analysis, the AI frame finder (GPU when free), the renderer, the beat tracker. Only the music is
synthetic: three click tracks of known tempo (calm 76, steady 100, lively 128 BPM) with licence rows.
"""

from __future__ import annotations

import shutil

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ssshots import ops
from ssshots.analyzers.music import analyze_music
from ssshots.core.config import load_style
from ssshots.core.ffmpeg import ffmpeg
from ssshots.core.io import read_json
from ssshots.core.workspace import Workspace
from ssshots.ingest.analyze import analyze
from ssshots.social import music, post
from ssshots.ui.server import create_app

TRACKS = {"calm": 76, "steady": 100, "lively": 128}
HATS = {"calm": 0, "steady": 2, "lively": 4}  # hi-hats per beat


def _click_track(path, bpm: int, hats: int, seconds: int = 90) -> None:
    """A kick on every beat (louder on the first of four), `hats` hi-hats per beat (0: none) and a soft pad: an easy,
    honest beat to track, as busy as real music of that pace."""
    beat = 60 / bpm
    kick = f"(if(eq(mod(floor(t/{beat}),4),0),1,0.55))*sin(2*PI*70*t)*exp(-28*mod(t,{beat}))"
    hat = f"+0.25*sin(2*PI*6500*t)*exp(-160*mod(t,{beat / hats}))" if hats else ""
    pad = "0.08*sin(2*PI*220*t)+0.05*sin(2*PI*277*t)"
    ffmpeg(["-f", "lavfi", "-i", f"aevalsrc=exprs='{kick}{hat}+{pad}':s=44100:d={seconds}", "-c:a", "libmp3lame", "-b:a", "160k", path])


@pytest.fixture(scope="module")
def one_photo(media_dir, tmp_path_factory):
    """A project made of a single photo, analysed, with three licensed tracks in its music folder."""
    root = tmp_path_factory.mktemp("e2e")
    trip = root / "walk"
    trip.mkdir()
    shutil.copy2(media_dir / "detail_12mp.jpg", trip / "walk.jpg")
    ws = Workspace(root / "project", trip)
    ws.project_dir.mkdir(parents=True, exist_ok=True)
    analyze(ws, load_style())
    mdir = ws.project_dir / "music"
    mdir.mkdir()
    rows = []
    for pace, bpm in TRACKS.items():
        _click_track(mdir / f"{pace}.mp3", bpm, HATS[pace])
        rows.append(f'| `{pace}.mp3` | "{pace.title()} Beat" by Test | local | CC BY 4.0 | "{pace.title()} Beat" Test, CC BY 4.0 |')
    (mdir / "README.md").write_text("| File | Title / artist | Source | Licence | Required credit |\n|---|---|---|---|---|\n"
                                    + "\n".join(rows) + "\n", encoding="utf-8")
    return ws


def test_photo_to_synced_instagram_video(one_photo):
    ws = one_photo
    index = read_json(ws.assets_path)
    photo = index["assets"][0]

    # 1. a 9:16 photowalk tour of the photo, frames chosen automatically, exported
    style = load_style(None, {"aspect": "9:16"})
    ops.plan(ws, "detail_tour", style, photos=[photo["id"][:12]], sets={"aspect": "9:16"})
    ops.render(ws, "detail_tour")
    (e,) = [e for e in ops.exports(ws) if e["stream"] == "detail_tour"]
    info = post.probe(e["video"])
    assert post.checks(info)["verdict"] == "reel" and info["acodec"] == ""        # Reel-shaped, silent so far

    # 2. the post kit picks the track for the video's pace and syncs the tour to it
    plan = read_json(e["plan"])
    pace, per_min = music.pace_of_video(plan, info["seconds"])
    r = ops.post_sync(ws, "detail_tour", e["id"])
    v = r.value
    feels = {t: music.feel(ws.project_dir / "music" / f"{t}.mp3", ws.cache())["pace"] for t in TRACKS}
    assert feels == {t: t for t in TRACKS}                                       # each test track reads as its pace
    assert v["track"] == f"{pace}.mp3", (pace, per_min, v["track"])              # the track that fits the speed
    assert v["kind"] == "synced" and v["credit"].startswith(f'"{pace.title()} Beat"') and v["file"].endswith(f"{pace}_synced.mp4")

    # 3. the camera arrives at and leaves every detail on a beat
    synced = read_json(ws.out_dir / v["file"].replace(".mp4", "_plan.json"))
    fps = synced["meta"]["fps"]
    beats = np.asarray(analyze_music(ws.project_dir / "music" / v["track"], ws.cache())["beats"])
    start = synced["audio_tracks"][0]["src_in_s"]
    from ssshots.social.sync import anchors

    from ssshots.social.carousel import stops

    moments = anchors(synced)[1:]  # (frame 0 is the start, not a move)
    rests = stops(synced["video_track"][0], photo["width"], photo["height"], 1080, 1920)
    assert len(rests) >= 3 and len(moments) >= 2 * len(rests)                    # every frame's arrival and departure count
    off = [float(np.min(np.abs((beats - start) * fps - f))) for f in moments]
    assert sum(o <= 1.0 for o in off) >= 0.8 * len(off), (moments, off)         # (one frame = 33 ms at 30 fps)
    rep = v["sync"]
    assert rep["max_shift_ms"] <= 0.5 * 60_000 / TRACKS[pace] + 40               # nothing moved more than half a beat
    assert abs(rep["seconds_after"] - rep["seconds_before"]) <= 0.15 * rep["seconds_before"]

    # 4. the finished video: the tour with the music in it, at Instagram's loudness
    out = ws.out_dir / v["file"]
    made = post.probe(out)
    assert made["acodec"] == "aac" and made["vcodec"] == "h264" and (made["width"], made["height"]) == (1080, 1920)
    assert made["seconds"] == pytest.approx(rep["seconds_after"], abs=0.15)
    assert abs(music.loudness(out) - music.TARGET_LUFS) < 1.5
    assert post.checks(made)["verdict"] == "reel"

    # 5. the post kit offers it, and the copied caption will carry the credit
    c = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    k = c.get(f"/api/{ws.out_dir.name}/post/detail_tour/{e['id']}").json()
    assert [x["kind"] for x in k["versions"]] == ["synced"] and k["versions"][0]["file"] == v["file"]
    assert c.put(f"/api/{ws.out_dir.name}/post/detail_tour/{e['id']}", json={"video": v["file"]}).json()["video"] == v["file"]
    assert e["video"].exists() and post.probe(e["video"])["acodec"] == ""        # the export itself is untouched
