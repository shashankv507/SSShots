"""Single-pass montage sound mix (plan 5.6).

Every AudioItem is decoded from its source with FFmpeg (accurate seek, 48 kHz stereo float), then
gain, fades and the gain envelope are applied sample-accurately in numpy and the items are summed
onto one timeline. The mix is loudness-normalised with FFmpeg's two-pass `loudnorm` (EBU R128)
and muxed with the already-encoded video (video stream copied).

Fades are equal-power (sin/cos) so crossfades between unrelated sounds keep their loudness, and
every item has a minimum fade so no cut can click.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

from ..core.ffmpeg import FFmpegError, ffmpeg
from ..core.schema import AudioItem, EditPlan
from ..core.tools import require_tool

SR = 48000


def decode(path: Path, start_s: float, dur_s: float, sr: int = SR) -> np.ndarray:
    """(n, 2) float32 samples of [start_s, start_s + dur_s); zero-padded past the end of the source."""
    n = int(round(dur_s * sr))
    args = [str(require_tool("ffmpeg")), "-v", "error", "-nostdin", "-ss", f"{max(0.0, start_s):.6f}",
            "-t", f"{dur_s + 0.1:.6f}", "-i", str(path), "-map", "0:a:0", "-ac", "2", "-ar", str(sr),
            "-f", "f32le", "-"]
    proc = subprocess.run(args, capture_output=True)
    if proc.returncode != 0:
        raise FFmpegError(args, proc.returncode, proc.stderr.decode("utf-8", "replace"))
    x = np.frombuffer(proc.stdout, dtype=np.float32).reshape(-1, 2)[:n]
    if len(x) < n:
        x = np.vstack([x, np.zeros((n - len(x), 2), np.float32)])
    return x.copy()


def fade_curve(n: int, fade_in: bool) -> np.ndarray:
    """Equal-power quarter-sine ramp of n samples."""
    t = (np.arange(n) + 0.5) / max(1, n)
    return np.sin(t * np.pi / 2) if fade_in else np.cos(t * np.pi / 2)


def envelope_gain(points: list[tuple[int, float]], n: int, fps: int, sr: int = SR) -> np.ndarray:
    """Per-sample linear gain from (frame, dB) breakpoints, interpolated in dB."""
    if not points:
        return np.ones(n, np.float32)
    f = np.array([p[0] for p in points], dtype=float) * sr / fps
    db = np.array([p[1] for p in points], dtype=float)
    return (10 ** (np.interp(np.arange(n), f, db) / 20)).astype(np.float32)


def render_item(item: AudioItem, source: Path, fps: int, sr: int = SR) -> np.ndarray:
    n = int(round(item.dur_f / fps * sr))
    x = decode(source, item.src_in_s, n / sr, sr)
    x *= np.float32(10 ** (item.gain_db / 20))
    fi = min(n, int(round(item.fade_in_f / fps * sr)))
    fo = min(n, int(round(item.fade_out_f / fps * sr)))
    if fi:
        x[:fi] *= fade_curve(fi, True)[:, None]
    if fo:
        x[n - fo:] *= fade_curve(fo, False)[:, None]
    if item.gain_env:  # envelope frames are on the montage timeline
        pts = [(f - item.start_f, g) for f, g in item.gain_env]
        x *= envelope_gain(pts, n, fps, sr)[:, None]
    return x


def mix(plan: EditPlan, resolve, sr: int = SR) -> np.ndarray:
    """Sum all audio items onto the plan timeline. `resolve(item) -> Path` gives each item's source."""
    fps = plan.meta.fps
    total = int(round(plan.duration_f / fps * sr))
    out = np.zeros((total, 2), np.float32)
    for item in plan.audio_tracks:
        x = render_item(item, resolve(item), fps, sr)
        at = int(round(item.start_f / fps * sr))
        lo, hi = max(0, at), min(total, at + len(x))
        if hi > lo:
            out[lo:hi] += x[lo - at: hi - at]
    return out


def write_wav(path: Path, x: np.ndarray, sr: int = SR) -> None:
    pcm = (np.clip(x, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def measure_loudness(path: Path, target: float, tp: float, lra: float) -> dict | None:
    """First loudnorm pass: measured input loudness (None if silent)."""
    args = [str(require_tool("ffmpeg")), "-hide_banner", "-nostdin", "-nostats", "-i", str(path), "-af",
            f"loudnorm=I={target}:TP={tp}:LRA={lra}:print_format=json", "-f", "null", "-"]
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr)
    if proc.returncode != 0 or not m:
        raise FFmpegError(args, proc.returncode, proc.stderr)
    data = json.loads(m.group(0))
    return None if data["input_i"] in ("-inf", "inf") else data


def mux_normalised(video: Path, mix_wav: Path, out: Path, target: float, tp: float, lra: float) -> dict | None:
    measured = measure_loudness(mix_wav, target, tp, lra)
    if measured is None:  # silent mix: keep the plain mux
        af = "anull"
    else:
        af = (f"loudnorm=I={target}:TP={tp}:LRA={lra}:measured_I={measured['input_i']}:"
              f"measured_TP={measured['input_tp']}:measured_LRA={measured['input_lra']}:"
              f"measured_thresh={measured['input_thresh']}:offset={measured['target_offset']}:linear=true,"
              # linear loudnorm cannot limit peaks; a brick-wall limiter at -1.5 dBFS keeps true peak <= -1 dBTP
              f"alimiter=limit={10 ** ((tp - 0.5) / 20):.4f}:level=false:attack=1:release=50")
    tmp = out.with_name(out.stem + ".mux" + out.suffix)
    ffmpeg(["-i", video, "-i", mix_wav, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", af,
            "-ar", str(SR), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", tmp])
    tmp.replace(out)
    return measured


def add_sound(plan: EditPlan, video: Path, out: Path, resolve) -> dict | None:
    """Mix the plan's audio items and mux them, loudness-normalised, with `video` into `out`."""
    p = plan.meta.params
    with tempfile.TemporaryDirectory(prefix="mix_") as d:
        wav = Path(d) / "mix.wav"
        write_wav(wav, mix(plan, resolve))
        return mux_normalised(video, wav, out, float(p.get("target_lufs", -14.0)),
                              float(p.get("true_peak_db", -1.0)), float(p.get("loudness_range", 11.0)))
