"""Music analysis for beat-synced montages (plan 5.4). Cached by the track's content id.

Beats from librosa's tracker; downbeats by choosing the bar phase (every 4th beat, assuming 4/4)
whose beats carry the most onset energy. The track is decoded with FFmpeg first (much faster than
librosa's own MP3 path) into the cache.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np

from ..core.cache import AnalyzerCache
from ..core.ffmpeg import ffmpeg, ffprobe_json
from ..core.hashing import content_id

ANALYZER = "music_beats"
VERSION = 3  # 2: beats moved onto onsets; 3: onsets from a 5.8 ms-resolution novelty curve
SR = 22050


def analyze_music(path: Path, cache: AnalyzerCache) -> dict:
    cid = content_id(path)
    hit = cache.get(cid, ANALYZER, VERSION)
    if hit is not None:
        return hit
    import librosa

    wav = cache.media_path(cid, f"music_{SR}.wav")
    if not wav.exists():
        ffmpeg(["-i", path, "-vn", "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", wav])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        y, sr = librosa.load(str(wav), sr=SR, mono=True)
        onset = librosa.onset.onset_strength(y=y, sr=sr)
        tempo, beat_frames = librosa.beat.beat_track(onset_envelope=onset, sr=sr)
    beats = librosa.frames_to_time(beat_frames, sr=sr)
    # The tracker's beats sit on a coarse (23 ms) onset envelope and can drift if its tempo estimate is a
    # little off. Move each beat onto the nearest onset of a fine (128-sample, 5.8 ms) novelty curve when one
    # is within 70 ms, so cuts land with the hit itself.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fine = librosa.onset.onset_strength(y=y, sr=sr, hop_length=128)
        attacks = librosa.onset.onset_detect(onset_envelope=fine, sr=sr, hop_length=128, units="time")
    if len(attacks):
        nearest = attacks[np.clip(np.searchsorted(attacks, beats), 1, len(attacks) - 1) - 1]
        after = attacks[np.clip(np.searchsorted(attacks, beats), 0, len(attacks) - 1)]
        pick = np.where(np.abs(after - beats) < np.abs(nearest - beats), after, nearest)
        beats = np.unique(np.round(np.where(np.abs(pick - beats) <= 0.07, pick, beats), 4))
    strength = onset[np.clip(beat_frames, 0, len(onset) - 1)] if len(beat_frames) else np.zeros(0)
    phase = int(np.argmax([strength[k::4].sum() for k in range(4)])) if len(beats) >= 8 else 0
    duration = float(ffprobe_json(path)["format"]["duration"])
    result = {
        "content_id": cid,
        "duration_s": round(duration, 3),
        "tempo_bpm": round(60.0 / float(np.median(np.diff(beats))), 2) if len(beats) > 2
        else round(float(np.atleast_1d(tempo)[0]), 2),
        "beats": [round(float(b), 4) for b in beats],
        "downbeats": [round(float(b), 4) for b in beats[phase::4]],
    }
    cache.put(cid, ANALYZER, VERSION, None, result)
    return result
