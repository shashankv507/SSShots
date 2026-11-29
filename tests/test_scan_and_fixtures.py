from __future__ import annotations

import os
import shutil
from pathlib import Path

from PIL import Image

from ssshots.core.ffmpeg import BT709_SETPARAMS, FFmpegError, encoder_args, ffmpeg, ffprobe_json
from ssshots.core.workspace import Workspace
from ssshots.ingest.scanner import scan

EXPECTED_MEDIA = 18  # 10 videos + 8 images in tests/fixtures/make.py


# fixtures sanity: each generated file really has the property it is meant to test ----
def test_fixture_properties(media_dir: Path):
    hlg = ffprobe_json(media_dir / "hlg_hdr.mov")["streams"][0]
    assert hlg["color_transfer"] == "arib-std-b67" and hlg["pix_fmt"] == "yuv420p10le"

    portrait = ffprobe_json(media_dir / "portrait.mp4")["streams"][0]
    assert (portrait["width"], portrait["height"]) == (720, 1280)

    frames = ffprobe_json(media_dir / "vfr.mkv", frames=True)["frames"]
    gaps = {round(float(b["pts_time"]) - float(a["pts_time"]), 3) for a, b in zip(frames, frames[1:])}
    assert len(gaps) > 1, "vfr.mkv should have irregular frame spacing"

    with Image.open(media_dir / "rotated_exif.jpg") as im:
        assert im.getexif().get(0x0112) == 6 and im.size == (1600, 1200)


# ffmpeg wrapper -------------------------------------------------------------
def test_filter_graph_via_file(tmp_path, media_dir):
    out = tmp_path / "o.mp4"
    graph = f"[0:v]scale=320:180,split[a][b];[a][b]hstack,{BT709_SETPARAMS}[v]"
    ffmpeg(["-i", media_dir / "steady.mp4", "-map", "[v]", *encoder_args(tmp_path / "cache"), out],
           filter_graph=graph)
    s = ffprobe_json(out)["streams"][0]
    assert (s["width"], s["height"]) == (640, 180)
    assert (s["color_primaries"], s["color_transfer"], s["color_space"]) == ("bt709",) * 3


def test_ffmpeg_error_is_readable(tmp_path):
    try:
        ffmpeg(["-i", tmp_path / "missing.mp4", tmp_path / "x.mp4"])
    except FFmpegError as e:
        assert "missing.mp4" in str(e)
    else:
        raise AssertionError("expected FFmpegError")


# scan: the Phase 1 acceptance criteria ---------------------------------------
def test_scan_incremental(media_copy: Path, tmp_path: Path):
    ws = Workspace(tmp_path / "project", media_copy)

    r1 = scan(ws)
    assert r1.discovered == EXPECTED_MEDIA and r1.hashed == EXPECTED_MEDIA
    assert len(r1.new) == EXPECTED_MEDIA and ws.assets_path.exists()
    kinds = sorted(a.kind.value for a in r1.index.assets)
    assert kinds.count("video") == 10 and kinds.count("image") == 8

    r2 = scan(ws)  # nothing changed: no bytes read, nothing new
    assert r2.hashed == 0 and r2.new == [] and r2.removed == []
    assert r2.seconds < 5

    shutil.copy(media_copy / "steady.mp4", media_copy / "steady_copy.mp4")  # same content, new path
    (media_copy / "day2").mkdir()
    shutil.copy(media_copy / "burst_1.jpg", media_copy / "day2" / "new.jpg")
    with open(media_copy / "day2" / "new.jpg", "ab") as f:
        f.write(b"\0" * 16)  # different bytes -> genuinely new asset
    r3 = scan(ws)
    assert r3.hashed == 2 and len(r3.new) == 1 and r3.duplicates == 1

    (media_copy / "tiny.png").unlink()
    os.rename(media_copy / "blurry.mp4", media_copy / "day2" / "moved.mp4")
    r4 = scan(ws)
    assert len(r4.removed) == 1 and r4.new == []
    moved = [a for a in r4.index.assets if a.path.endswith("moved.mp4")]
    assert moved and moved[0].id in {a.id for a in r1.index.assets}  # identity survived the move


def test_scan_ignores_hidden_and_non_media(media_copy: Path, tmp_path: Path):
    (media_copy / ".thumbs").mkdir()
    shutil.copy(media_copy / "burst_1.jpg", media_copy / ".thumbs" / "t.jpg")
    r = scan(Workspace(tmp_path / "p", media_copy))
    assert r.discovered == EXPECTED_MEDIA
    assert not any(a.path.endswith((".txt",)) or ".thumbs" in a.path for a in r.index.assets)
