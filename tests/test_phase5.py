"""Phase 5: speech-safe cuts, beat snapping, J/L-cuts, ducking, click-free mix, loudness, end to end."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np
import pytest

from ssshots.core.config import AudioParams, load_style
from ssshots.core.ffmpeg import ffmpeg, ffprobe_json
from ssshots.core.schema import AudioItem, EditPlan, PlanMeta, Transition, VideoItem
from ssshots.core.tools import require_tool
from ssshots.renderers import audio_mix as am
from ssshots.streams import montage_audio as ma

AP = AudioParams()
FPS = 30


@pytest.fixture(scope="session")
def click_track(tmp_path_factory) -> Path:
    """120 bpm, 40 s: a sustained A-minor chord with a decaying 880 Hz click every 0.5 s (beats at k * 0.5 s).
    Music-like crest factor: pure clicks are too peaky to reach -14 LUFS under a -1 dBTP ceiling."""
    p = tmp_path_factory.mktemp("music") / "click120.wav"
    voice = "0.12*sin(2*PI*220*t)+0.1*sin(2*PI*261.6*t)+0.1*sin(2*PI*329.6*t)+0.35*sin(2*PI*880*t)*exp(-30*mod(t,0.5))"
    ffmpeg(["-f", "lavfi", "-i", f"aevalsrc='{voice}|{voice}':s=44100:d=40", "-c:a", "pcm_s16le", p])
    return p


# --- 5.1 speech-safe cuts ---------------------------------------------------------------
def test_safe_span():
    speech = [(2.0, 3.0)]
    assert ma.safe_span(1.0, 4.0, 0.5, 5.0, speech, 0.1, 0.4) == (1.0, 4.0)  # already clear
    a, b = ma.safe_span(2.95, 4.95, 2.0, 5.5, speech, 0.1, 0.4)  # starts mid-sentence: slide right
    assert a >= 3.1 - 1e-9 and b - a == pytest.approx(2.0) and b <= 5.5
    assert ma.safe_span(2.5, 4.5, 2.0, 5.0, speech, 0.1, 0.4) is None  # would need 0.6 s: refuse
    assert ma.safe_span(1.0, 2.5, 0.0, 2.6, [], 0.1, 0.4) == (1.0, 2.5)  # no speech: untouched


# --- 5.4 beat snapping -----------------------------------------------------------------------
def test_snap_photos_to_beats():
    shots = [ma.Shot("photo", d, 0) for d in (2.7, 3.1, 2.2, 2.9)]
    stats = ma.snap_to_beats(shots, np.arange(0, 30, 0.5), np.arange(0, 30, 2.0), AP)
    cuts = np.cumsum([s.dur for s in shots])[:-1]
    assert stats["snapped"] == 3 and np.allclose(cuts % 0.5, 0, atol=1e-6)


def test_snap_respects_clip_window_and_speech():
    beats, ap = np.arange(0, 30, 0.5), AudioParams(beat_snap_s=0.4)
    at_window_end = ma.Shot("clip", 2.3, 0, t0=10.0, t1=12.3, win1=12.3)  # nearest beat 2.5 needs footage past the window
    ma.snap_to_beats([at_window_end, ma.Shot("photo", 3, 0)], beats, [], ap)
    assert at_window_end.dur == pytest.approx(2.0) and at_window_end.t1 == pytest.approx(12.0)  # shortened instead
    speechy = ma.Shot("clip", 2.1, 0, t0=10.0, t1=12.1, win1=20.0, speech=((11.9, 12.2),))  # nearest beat: t1=12.0
    ma.snap_to_beats([speechy, ma.Shot("photo", 3, 0)], beats, [], ap)
    assert speechy.dur == pytest.approx(2.5) and speechy.t1 == pytest.approx(12.5)  # 12.0 is mid-speech: next beat


def test_moment_change_prefers_downbeat():
    shots = [ma.Shot("photo", 3.4, 0), ma.Shot("photo", 3.0, 1)]
    ma.snap_to_beats(shots, np.arange(0, 30, 0.5), np.arange(0, 30, 2.0), AP)
    assert shots[0].dur == pytest.approx(4.0)  # nearest beat is 3.5, but the new moment starts on the bar


# --- 5.2 clip sound: J/L-cuts and fades ------------------------------------------------------------
def _v(i: int, start: int, dur: int, src_in: float = 5.0, kind="clip", tr: Transition | None = None) -> VideoItem:
    return VideoItem(id=f"v{i}", src=f"{i:032x}", kind=kind, start_f=start, dur_f=dur, src_in_s=src_in,
                     transition_in=tr or Transition())


def test_j_and_l_cuts_inside_a_moment():
    video = [_v(0, 0, 90), _v(1, 90, 90), _v(2, 180, 90)]
    sounds = [ma.ClipSound(True, 0.5)] * 3
    a0, a1, a2 = ma.sync_items(video, sounds, [0, 0, 0], AP, FPS, {})
    jl = round(AP.jl_cut_s * FPS)
    assert a1.start_f == 90 - jl and a1.src_in_s == pytest.approx(5.0 - AP.jl_cut_s) and a1.fade_in_f == jl  # J
    assert a0.fade_out_f == jl and a0.start_f + a0.dur_f == 90
    assert a1.dur_f == 90 + jl + jl and a1.fade_out_f == jl and a2.start_f == 180  # then L: a1 runs on
    assert "J-cut" in a1.reason and "L-cut" in a1.reason


def test_dissolve_between_moments_and_minimum_fades():
    x = round(0.4 * FPS)
    video = [_v(0, 0, 90), _v(1, 90 - x, 90 + x, tr=Transition(kind="xfade", dur_f=x))]
    a0, a1 = ma.sync_items(video, [ma.ClipSound(True, 0.5)] * 2, [0, 1], AP, FPS, {})
    assert a0.fade_out_f == x and a1.fade_in_f == x  # sound dissolves with the picture
    assert a0.fade_in_f >= 1  # every item fades in at least min_fade_ms (1 frame at 30 fps)
    dull = ma.sync_items([_v(0, 0, 90)], [ma.ClipSound(True, -0.5)], [0], AP, FPS, {})[0]
    assert dull.gain_db == AP.dull_sync_gain_db


# --- 5.5 ducking envelope ------------------------------------------------------------------------
def test_music_envelope_mixed():
    video = [_v(0, 0, 90, kind="photo"), _v(1, 90, 150, src_in=10.0)]
    sounds = [ma.ClipSound(False), ma.ClipSound(True, interest=0.0, speech=((11.0, 12.0),))]
    sync = ma.sync_items(video, sounds, [0, 0], AP, FPS, {})
    env = ma.music_envelope(video, sync, sounds, AP, FPS, 240, "mixed")
    gain = am.envelope_gain(env, 240 * 1600, FPS, 48000)  # 1600 samples per frame at 48 kHz

    def db_at(frame: float) -> float:
        return 20 * np.log10(gain[int(frame * 1600)])

    assert db_at(40) == pytest.approx(0, abs=0.01)  # over the photo: full music
    assert db_at(100) == pytest.approx(AP.music_gain_mixed_db, abs=0.01)  # under clip sound
    speech_f = 90 + 1.0 * FPS  # speech starts 1 s into the clip
    assert db_at(speech_f + 5) == pytest.approx(AP.music_gain_mixed_db + AP.duck_speech_db, abs=0.01)
    attack_f = AP.duck_attack_ms / 1000 * FPS
    assert db_at(speech_f - attack_f - 1) == pytest.approx(AP.music_gain_mixed_db, abs=0.01)  # dip starts early ...
    assert db_at(speech_f - 1) < AP.music_gain_mixed_db - 3  # ... and is mostly done when speech begins
    assert ma.music_envelope(video, sync, sounds, AP, FPS, 240, "music") == [(0, 0.0), (240, 0.0)]


# --- 5.6 mixer --------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def tones(tmp_path_factory):
    d = tmp_path_factory.mktemp("tones")
    sr, t = 48000, np.arange(48000 * 4) / 48000
    paths = {}
    for name, f, ph in (("a", 220, 0.0), ("b", 1000, 1.3)):
        x = (0.5 * np.sin(2 * np.pi * f * t + ph)).astype(np.float32)
        p = d / f"{name}.wav"
        am.write_wav(p, np.stack([x, x], 1), sr)
        paths[name] = p
    return paths


def _plan(items: list[AudioItem], dur_f: int) -> EditPlan:
    return EditPlan(meta=PlanMeta(stream="t", input_dir="x", style_hash="h", fps=FPS, width=64, height=36),
                    video_track=[VideoItem(id="v", src="x", kind="photo", start_f=0, dur_f=dur_f)], audio_tracks=items)


def _max_jump(x: np.ndarray, around: int, w: int = 200) -> float:
    seg = x[around - w: around + w, 0]
    return float(np.abs(np.diff(seg)).max())


def test_hard_cut_without_fades_clicks_but_min_fades_do_not(tones):
    def items(fade: int):
        return [AudioItem(id="a", role="music", src=str(tones["a"]), start_f=0, dur_f=30, fade_out_f=fade),
                AudioItem(id="b", role="music", src=str(tones["b"]), start_f=30, dur_f=30, fade_in_f=fade)]

    cut = 48000  # sample at frame 30
    raw = am.mix(_plan(items(0), 60), lambda it: Path(it.src))
    smooth = am.mix(_plan(items(1), 60), lambda it: Path(it.src))
    steady_state = 2 * np.pi * 1000 / 48000 * 0.5  # biggest natural sample step of the 1 kHz tone
    assert _max_jump(raw, cut) > 3 * steady_state  # the hard cut is a discontinuity (a click)
    assert _max_jump(smooth, cut) <= steady_state * 1.05  # 1-frame equal-power fades remove it


def test_equal_power_crossfade_keeps_level(tones):
    n = 4800
    fi, fo = am.fade_curve(n, True), am.fade_curve(n, False)
    assert np.allclose(fi**2 + fo**2, 1.0, atol=1e-6)


def _measure(path: Path) -> dict:
    proc = subprocess.run([str(require_tool("ffmpeg")), "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a",
                           "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True)
    text = proc.stderr.split("Summary:")[-1]
    return {"I": float(re.search(r"I:\s+(-?[\d.]+) LUFS", text).group(1)),
            "TP": float(re.search(r"Peak:\s+(-?[\d.]+) dBFS", text).group(1))}


# --- end to end ------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def mixed_montage(analyzed, click_track, tmp_path_factory):
    from ssshots.renderers.render_plan import render_plan
    from ssshots.streams.smart_montage import plan_smart_montage

    from ssshots.core.overrides import Overrides

    ws, _, by = analyzed
    style = load_style(overrides={"target_duration_s": 15, "montage.near_duplicate": 1.01,
                                  "music": str(click_track), "audio_mode": "mixed"})
    pin = Overrides(pin=[by["steady.mp4"].id[:12]])  # the only test clip with sound (a dull tone, so pinned)
    plan = plan_smart_montage(ws, style, pin)
    out = tmp_path_factory.mktemp("mm") / "m.mp4"
    render_plan(ws, plan, out, height=180)
    return plan, out


def test_mixed_montage_has_clip_sound_and_music(mixed_montage, analyzed):
    plan, _ = mixed_montage
    assert analyzed[2]["steady.mp4"].id in {v.src for v in plan.video_track}  # the pin was honoured
    roles = [a.role for a in plan.audio_tracks]
    assert roles.count("music") == 1 and "sync" in roles
    music = plan.audio_tracks[-1]
    # every click is identical, so any beat may serve as "downbeat"; the music must start exactly on one
    assert abs(music.src_in_s - round(music.src_in_s / 0.5) * 0.5) <= 0.03
    assert min(g for _, g in music.gain_env) <= AP.music_gain_mixed_db  # ducks under clip sound


def test_cuts_land_on_beats(mixed_montage):
    plan, _ = mixed_montage
    fps = plan.meta.fps
    cuts = [(v.start_f + v.transition_in.dur_f) / fps for v in plan.video_track[1:]]
    off = [abs(c - round(c / 0.5) * 0.5) * fps for c in cuts]
    snapped = int(plan.meta.params["beat_snapped_cuts"])
    assert snapped >= len(cuts) - 1  # nearly every cut can reach a beat within the limits
    assert sorted(off)[:snapped] and max(sorted(off)[:snapped]) <= 1.0  # snapped cuts: within one frame


def test_final_sound_is_normalised_and_in_sync(mixed_montage):
    plan, out = mixed_montage
    streams = {s["codec_type"]: s for s in ffprobe_json(out)["streams"]}
    assert float(streams["audio"]["duration"]) == pytest.approx(plan.duration_f / plan.meta.fps, abs=1 / 30)
    assert float(streams["video"]["duration"]) == pytest.approx(plan.duration_f / plan.meta.fps, abs=1 / 30)
    m = _measure(out)
    assert m["I"] == pytest.approx(AP.target_lufs, abs=1.0)
    assert m["TP"] <= AP.true_peak_db + 0.1


def test_beats_are_on_the_hits(click_track, tmp_path):
    """Regression: librosa's beats trailed the attack by ~1 video frame and drifted with a 117 bpm estimate."""
    from ssshots.analyzers.music import analyze_music
    from ssshots.core.cache import AnalyzerCache

    m = analyze_music(click_track, AnalyzerCache(tmp_path))
    b = np.asarray(m["beats"])
    assert m["tempo_bpm"] == pytest.approx(120, abs=1)
    assert np.abs(b - np.round(b / 0.5) * 0.5).max() <= 0.010  # within 10 ms of every click


def test_speech_is_never_turned_down_and_last_sound_fades_with_the_music():
    """Real clips: talking was tagged as 'dull' ambience (-6 dB), and the montage's last sound stopped on 1 frame."""
    video = [_v(0, 0, 90, src_in=5.0), _v(1, 90, 90, src_in=5.0)]
    talk = ma.ClipSound(True, interest=-0.2, speech=((5.5, 6.5),))   # dull by the tagger, but someone speaks
    wind = ma.ClipSound(True, interest=-0.2)
    a0, a1 = ma.sync_items(video, [talk, wind], [0, 1], AP, FPS, {})
    assert a0.gain_db == 0.0 and "speech" in a0.reason
    assert a1.gain_db == AP.dull_sync_gain_db
    assert a1.fade_out_f == round(AP.music_fade_out_s * FPS)  # the final sound fades out with the music
