"""Phase 2: metadata, proxies, quality verdicts, contact sheet, evaluation loop."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from ssshots.analyzers.photo_quality import evaluate_photos
from ssshots.core.config import QualityParams, load_style
from ssshots.core.ffmpeg import ffprobe_json
from ssshots.core.io import read_json
from ssshots.core.schema import Asset, MediaKind
from ssshots.core.workspace import Workspace
from ssshots.eval import quality as ev
from ssshots.ingest import proxies
from ssshots.ingest.analyze import analyze
from ssshots.ingest.metadata import parse_exif_datetime
from ssshots.report.contact_sheet import write_contact_sheet

EXPECTED = {
    "steady.mp4": ("keep", None),
    "smooth_pan.mp4": ("keep", None),  # an intentional pan is not shake
    "portrait.mp4": ("keep", None),
    "vfr.mkv": ("keep", None),
    "hlg_hdr.mov": ("keep", None),
    "rotated_meta.mp4": ("keep", None),
    "two_shots.mp4": ("keep", None),
    "shaky.mp4": ("reject", "too_shaky"),
    "blurry.mp4": ("reject", "blurry"),
    "dark_pocket.mp4": ("reject", "pocket"),
    "detail_12mp.jpg": ("keep", None),
    "phone.heic": ("keep", None),
    "rotated_exif.jpg": ("keep", None),
    "burst_1.jpg": ("keep", None),
    "burst_2.jpg": ("reject", "duplicate_of"),
    "burst_3.jpg": ("reject", "duplicate_of"),
    "blurry_photo.jpg": ("reject", "blurry"),
    "tiny.png": ("reject", "low_resolution"),
}


def _windows(ws: Workspace, asset: Asset) -> dict:
    return read_json(ws.index_dir / "windows" / f"{asset.id}.json")


# metadata -------------------------------------------------------------------
@pytest.mark.parametrize("raw, offset, expected", [
    ("2024:05:01 10:20:30", "+05:30", datetime(2024, 5, 1, 4, 50, 30, tzinfo=timezone.utc)),
    ("2024:05:01 10:20:30.25+02:00", None, datetime(2024, 5, 1, 8, 20, 30, 250000, tzinfo=timezone.utc)),
    ("2024-05-01T10:20:30Z", None, datetime(2024, 5, 1, 10, 20, 30, tzinfo=timezone.utc)),
])
def test_parse_exif_datetime_aware(raw, offset, expected):
    assert parse_exif_datetime(raw, offset).astimezone(timezone.utc) == expected


def test_parse_exif_datetime_naive_and_invalid():
    assert parse_exif_datetime("2024:05:01 10:20:30").tzinfo is None
    assert parse_exif_datetime("0000:00:00 00:00:00") is None
    assert parse_exif_datetime(12345) is None


def test_metadata(analyzed):
    _, _, by = analyzed
    assert by["hlg_hdr.mov"].hdr == "hlg" and by["hlg_hdr.mov"].bit_depth == 10
    assert by["steady.mp4"].hdr == "sdr" and by["steady.mp4"].has_audio
    assert [p for p, a in by.items() if a.is_vfr] == ["vfr.mkv"]
    assert (by["portrait.mp4"].width, by["portrait.mp4"].height) == (720, 1280)
    rot = by["rotated_meta.mp4"]
    assert rot.rotation == 90 and (rot.width, rot.height) == (720, 1280)
    ex = by["rotated_exif.jpg"]
    assert (ex.width, ex.height, ex.rotation) == (1200, 1600, 90)
    assert ex.time_source == "exif+offset" and ex.time_utc == datetime(2024, 5, 1, 4, 50, 30, tzinfo=timezone.utc)
    st = by["steady.mp4"]
    assert st.time_source.startswith("quicktime") and st.time_utc == datetime(2024, 5, 1, 5, 0, tzinfo=timezone.utc)
    assert (by["phone.heic"].width, by["phone.heic"].height) == (1600, 1200)


# proxies --------------------------------------------------------------------
def test_video_proxies_are_normalized(analyzed):
    ws, _, by = analyzed
    cache = ws.cache()
    for name, dims in [("steady.mp4", (960, 540)), ("rotated_meta.mp4", (540, 960)), ("hlg_hdr.mov", (960, 540)),
                       ("vfr.mkv", (960, 540))]:
        s = ffprobe_json(proxies.video_proxy_path(cache, by[name].id))["streams"][0]
        assert (s["width"], s["height"]) == dims, name
        assert s["avg_frame_rate"] == "15/1" and s["pix_fmt"] == "yuv420p", name
        assert (s["color_transfer"], s["color_primaries"]) == ("bt709", "bt709"), name  # HDR tonemapped to SDR
        assert abs(int(s["nb_frames"]) - 60) <= 1, name  # 4 s at 15 fps: timeline preserved
    assert proxies.audio_proxy_path(cache, by["steady.mp4"].id).exists()
    assert not proxies.audio_proxy_path(cache, by["shaky.mp4"].id).exists()  # no audio track


def test_photo_proxies_display_oriented(analyzed):
    from PIL import Image

    ws, _, by = analyzed
    with Image.open(proxies.photo_proxy_path(ws.cache(), by["rotated_exif.jpg"].id)) as im:
        assert im.size == (768, 1024)


# verdicts -------------------------------------------------------------------
@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_verdicts(analyzed, name):
    _, _, by = analyzed
    a = by[name]
    verdict, reason = EXPECTED[name]
    assert a.verdict == verdict, (name, a.reasons)
    if reason:
        assert reason in {r.split(":")[0] for r in a.reasons}, (name, a.reasons)


def test_duplicates_point_to_kept_burst_member(analyzed):
    _, _, by = analyzed
    keeper = by["burst_1.jpg"].id
    assert by["burst_2.jpg"].reasons == [f"duplicate_of:{keeper}"]


def test_shot_detection_and_pan_speed(analyzed):
    ws, _, by = analyzed
    shots = _windows(ws, by["two_shots.mp4"])["shots"]
    assert len(shots) == 2 and shots[1][0] == pytest.approx(3.0, abs=0.15)
    assert len(_windows(ws, by["shaky.mp4"])["shots"]) == 1  # shake is not a scene cut

    pan = _windows(ws, by["smooth_pan.mp4"])["windows"][0]["scores"]
    true_speed = 60 / math.hypot(1280, 720)  # 60 px/s in frame diagonals per second
    assert pan["pan_speed"] == pytest.approx(true_speed, rel=0.15)
    assert pan["jitter"] < QualityParams().jitter_max / 4


def test_trims(analyzed):
    ws, _, by = analyzed
    q = QualityParams()
    assert _windows(ws, by["steady.mp4"])["trim"] == pytest.approx([q.trim_min_s] * 2, abs=0.07)
    assert _windows(ws, by["shaky.mp4"])["trim"] == pytest.approx([q.trim_max_s] * 2, abs=0.07)


def test_audio_features(analyzed):
    ws, _, by = analyzed
    a = read_json(ws.index_dir / "audio" / f"{by['steady.mp4'].id}.json")
    assert a["env_hz"] == 10 and abs(len(a["rms_db"]) - 40) <= 1
    # ffmpeg's sine source has amplitude 1/8: RMS = 0.125 / sqrt(2) -> -21.07 dBFS
    assert a["loudness_db"] == pytest.approx(20 * math.log10(0.125 / math.sqrt(2)), abs=0.3)
    assert a["speech"] in (None, [])  # a pure tone is not speech


def test_photo_burst_needs_close_times():
    t0 = datetime(2024, 5, 1, 10, tzinfo=timezone.utc)

    def photo(i: int, dt: float) -> Asset:
        return Asset(id=f"{i:032x}", path=f"p{i}.jpg", kind=MediaKind.image, size=1, ext=".jpg", width=4000,
                     height=3000, time_utc=t0 + timedelta(seconds=dt), time_confidence=1.0)

    photos = [photo(1, 0), photo(2, 4), photo(3, 600)]
    metrics = {p.id: {"sharp_p90": 100 + i, "sharp_med": 90, "clip_low": 0, "clip_high": 0,
                      "phash": "827d807f827d00ff"} for i, p in enumerate(photos)}
    v = evaluate_photos(photos, metrics, QualityParams())
    assert v[photos[0].id].reasons == [f"duplicate_of:{photos[1].id}"]  # sharper twin kept
    assert v[photos[1].id].verdict == "keep"
    assert v[photos[2].id].verdict == "keep"  # same look, 10 minutes later: not a burst


# caching / re-runs ----------------------------------------------------------
def test_rerun_uses_cache(analyzed):
    ws, _, _ = analyzed
    r = analyze(ws, load_style(), write=False)
    assert all(v == 0 for v in r.computed.values()), r.computed


def test_threshold_change_needs_no_recompute(analyzed):
    ws, _, by = analyzed
    r = analyze(ws, load_style(overrides={"quality.jitter_max": 0.05}), write=False)
    assert all(v == 0 for v in r.computed.values())
    assert {a.path: a.verdict for a in r.index.assets}["shaky.mp4"] == "keep"
    assert read_json(ws.assets_path)  # write=False left the real index alone:
    assert {a["path"]: a["verdict"] for a in read_json(ws.assets_path)["assets"]}["shaky.mp4"] == "reject"


# report + evaluation --------------------------------------------------------
def test_contact_sheet(analyzed):
    ws, _, _ = analyzed
    html = write_contact_sheet(ws).read_text(encoding="utf-8")
    for name in EXPECTED:
        assert name in html
    assert "too shaky" in html and "duplicate of burst_1.jpg" in html and "data:image/jpeg;base64," in html


def test_eval_loop(analyzed, tmp_path):
    ws, result, _ = analyzed
    labels_path, added = ev.init_labels(result.index, tmp_path / "labels.yaml")
    assert added == len(EXPECTED)
    labels = ev.load_labels(labels_path)
    assert ev.evaluate(result.index, labels).agreement == 1.0
    assert ev.init_labels(result.index, labels_path)[1] == 0  # idempotent: nothing new to add

    labels["shaky.mp4"] = "keep"  # a human who tolerates this shake
    labels["blurry.mp4"] = "reject:too_shaky"  # right verdict, wrong reason
    rep = ev.evaluate(result.index, labels)
    assert rep.false_rejects == 1 and rep.reason_agree == rep.reason_checked - 1
    assert {d[0] for d in rep.disagreements} == {"shaky.mp4", "blurry.mp4"}

    key, values = ev.parse_sweep("quality.jitter_max=0.008:0.05:0.021")
    assert key == "quality.jitter_max" and values == [0.008, 0.029, 0.05]
    results = ev.sweep(ws, load_style(), labels, key, values)
    assert results[0][1].false_rejects == 1 and results[-1][1].false_rejects == 0


# --- hardening (independent review, 2026-11-29) --------------------------------------------------
def _motion(dx: np.ndarray, ok: float = 1.0) -> np.ndarray:
    from ssshots.analyzers.video_quality import COLS, C as COL

    m = np.zeros((len(dx), len(COLS)), np.float32)
    m[:, COL["dx"]] = dx
    m[:, COL["motion_ok"]] = ok
    m[:, COL["sharp"]] = 300.0
    m[:, COL["luma"]] = 120.0
    m[:, COL["edges"]] = 0.05
    return m


@pytest.mark.parametrize("speed", [0.04, 0.1, 0.2, 0.5])
def test_smooth_pan_has_no_jitter_at_shot_edges(speed):
    """Regression: position smoothing with edge padding made a smooth 0.1-0.2 diag/s pan read 2.5-5x over
    the shake limit in its first and last half second (over-trimming, false too_shaky)."""
    from ssshots.analyzers.video_quality import motion_tracks

    j = motion_tracks(_motion(np.full(90, speed / 15)), 15, QualityParams().jitter_sigma_s)["jitter"]
    assert j.max() < QualityParams().jitter_max / 10


def test_shake_is_measured_the_same_with_or_without_a_pan():
    from ssshots.analyzers.video_quality import motion_tracks

    o = (np.random.default_rng(1).random(90) - 0.5) * 0.024
    shake = np.diff(np.r_[0, o])
    still = motion_tracks(_motion(shake), 15, 0.5)["jitter"]
    panning = motion_tracks(_motion(shake + 0.2 / 15), 15, 0.5)["jitter"]
    assert np.allclose(still, panning, atol=1e-9) and np.sqrt((still**2).mean()) > 0.005


def test_untrackable_footage_is_not_scored_perfectly_steady():
    from ssshots.analyzers.video_quality import evaluate_video
    from ssshots.core.timebase import ProxyMap

    q = QualityParams()
    tracked = evaluate_video("a" * 32, _motion(np.zeros(90), ok=1.0), ProxyMap(proxy_fps="15"), q)
    untracked = evaluate_video("a" * 32, _motion(np.zeros(90), ok=0.0), ProxyMap(proxy_fps="15"), q)
    assert tracked["windows"][0]["scores"]["steady"] == 1.0
    w = untracked["windows"][0]
    assert w["scores"]["steady"] == 0.5 and w["scores"]["low_tracking"] == 1.0 and w["verdict"] == "keep"
    assert untracked["summary"]["low_tracking_windows"] == len(untracked["windows"])


# --- first real phone footage (Samsung Galaxy S25 Ultra, 2026-11-29) ----------------------------------
def test_android_video_time_is_start_not_end(tmp_path):
    """Android writes the container time when recording stops; the start is that minus the duration."""
    from ssshots.ingest.metadata import _device_id, resolve_time

    rec = {"Keys:AndroidVersion": "17", "Keys:AndroidTimeZone": "+0530", "QuickTime:CreateDate": "2026:11:28 01:37:35",
           "Samsung:SamsungModel": "SM-S938B", "UserData:Author": "Galaxy S25 Ultra"}
    named = tmp_path / "20261128_070712.mp4"
    named.write_bytes(b"")
    t, src, conf = resolve_time(MediaKind.video, rec, None, named, None, 20.7)
    assert t == datetime(2026, 11, 28, 1, 37, 12, tzinfo=timezone.utc) and src.startswith("filename_start") and conf == 1.0
    other = tmp_path / "clip.mp4"
    other.write_bytes(b"")
    t2, src2, _ = resolve_time(MediaKind.video, rec, None, other, None, 20.7)
    assert t2 == datetime(2026, 11, 28, 1, 37, 14, 300000, tzinfo=timezone.utc) and "android end time" in src2
    iphone = {"QuickTime:CreateDate": "2026:11:28 01:37:35"}  # not Android: unchanged
    assert resolve_time(MediaKind.video, iphone, None, other, None, 20.7)[0] == datetime(2026, 11, 28, 1, 37, 35,
                                                                                         tzinfo=timezone.utc)
    assert _device_id(rec) == "samsung-sm-s938b"


def test_whip_pan_is_not_a_shot_cut():
    """A real clip panned fast onto the sky; the colour change was read as two cuts."""
    from ssshots.analyzers.video_quality import C as COL, evaluate_video
    from ssshots.core.timebase import ProxyMap

    still = _motion(np.zeros(120))
    still[60, COL["scene"]] = 0.8  # a real cut: camera still on both sides
    whip = _motion(np.full(120, 0.8 / 15))  # 0.8 diagonals/s pan
    whip[60, COL["scene"]] = 0.8
    pm, q = ProxyMap(proxy_fps="15"), QualityParams()
    assert len(evaluate_video("a" * 32, still, pm, q)["shots"]) == 2
    assert len(evaluate_video("a" * 32, whip, pm, q)["shots"]) == 1
