"""Basic audio features on the 16 kHz mono proxy (plan 2.11), CPU only.

- RMS loudness envelope at 10 Hz (dBFS)
- transient peaks: envelope jumps > 12 dB above the local 1 s median
- speech segments from Silero VAD (if the `ml` extra is installed)

Times are source seconds (the WAV's origin is the audio stream origin, added back here).
"""

from __future__ import annotations

import logging
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter

log = logging.getLogger(__name__)

ANALYZER = "audio_basic"
VERSION = 1
SR = 16000
HOP = SR // 10


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return data.astype(np.float32) / 32768.0


@lru_cache(maxsize=1)
def _vad_model():
    try:
        from silero_vad import load_silero_vad
    except ImportError:
        return None
    import warnings

    with warnings.catch_warnings():  # silero ships a TorchScript model; torch warns jit is deprecated
        warnings.simplefilter("ignore", FutureWarning)
        return load_silero_vad()


def speech_segments(audio: np.ndarray) -> list[list[float]] | None:
    model = _vad_model()
    if model is None:
        return None
    import torch
    from silero_vad import get_speech_timestamps

    ts = get_speech_timestamps(torch.from_numpy(audio), model, sampling_rate=SR, return_seconds=True)
    return [[round(float(t["start"]), 3), round(float(t["end"]), 3)] for t in ts]


def audio_metrics(wav: Path, origin_s: float) -> dict:
    audio = read_wav(wav)
    n = len(audio) // HOP
    frames = audio[: n * HOP].reshape(n, HOP) if n else np.zeros((0, HOP), np.float32)
    rms_db = 20 * np.log10(np.sqrt(np.mean(frames**2, axis=1)) + 1e-6) if n else np.zeros(0)
    peaks: list[float] = []
    if n >= 3:
        baseline = median_filter(rms_db, size=11, mode="nearest")
        for i in np.flatnonzero((rms_db - baseline) > 12.0):
            t = round(origin_s + i / 10.0, 2)
            if not peaks or t - peaks[-1] > 0.3:
                peaks.append(t)
    speech = speech_segments(audio)
    if speech is not None:
        speech = [[round(a + origin_s, 3), round(b + origin_s, 3)] for a, b in speech]
    return {
        "origin_s": origin_s,
        "env_hz": 10,
        "rms_db": [round(float(x), 1) for x in rms_db],
        "peaks": peaks,
        "speech": speech,
        "loudness_db": round(float(np.percentile(rms_db, 90)), 1) if n else None,
    }
