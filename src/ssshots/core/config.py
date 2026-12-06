"""Style configuration: `config/default_style.yaml`, merged with a user style file and CLI overrides."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .cache import params_hash

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_STYLE = PROJECT_ROOT / "config" / "default_style.yaml"

RESOLUTIONS = {"540p": 540, "1080p": 1080, "4k": 2160}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QualityParams(_Strict):
    """Thresholds for Phase 2 quality filtering (tuned at gate G1)."""

    # photos
    auto_upright: bool = True  # stand up photos stored sideways without an orientation tag (detected; you can undo)
    min_photo_px: int = 1_000_000
    photo_sharpness_min: float = 60.0  # p90 tile Laplacian variance on the 1024 px proxy
    photo_clip_max: float = 0.35  # max fraction of clipped (near-white or near-black) pixels
    dup_phash_max_distance: int = 6
    dup_phash_strict_distance: int = 3  # used when capture times are unreliable
    dup_max_seconds: float = 10.0
    # videos
    jitter_max: float = 0.008  # shake left after stabilisation, RMS, fraction of frame diagonal
    jitter_sigma_s: float = 0.15  # time scale of shake: faster wobble than this counts as shake
    sway_sigma_s: float = 0.5  # time scale of sway (following people, wandering): lowers steadiness, never rejects
    sway_max: float = 0.04  # sway that halves a window's steadiness score
    stabilize_max_crop: float = 0.12  # share of width and height the stabiliser may crop away (0.12 = zoom 1.14x); 0 = off
    min_tracking: float = 0.5  # below this share of trackable frames, steadiness is unknown: scored neutral (0.5)
    sharpness_rel_min: float = 0.45  # vs clip median
    video_sharpness_min: float = 25.0  # absolute floor, Laplacian variance on the 960 px proxy
    dark_luma_max: float = 22.0
    edge_density_min: float = 0.004
    pocket_min_s: float = 1.0
    shot_cut_threshold: float = 0.4  # HSV histogram Bhattacharyya distance
    min_shot_s: float = 0.5
    cut_max_camera_speed: float = 0.3  # colour change during faster camera motion is a pan, not a cut (diag/s)
    trim_min_s: float = 0.3
    trim_max_s: float = 1.2
    trim_settle_s: float = 0.4
    window_min_s: float = 1.5
    window_max_s: float = 5.0
    window_step_s: float = 0.5


class TourParams(_Strict):
    n_details: int = Field(3, ge=2, le=5)
    max_photos: int = Field(1, ge=1, le=10)  # photos per tour (joined with crossfades)
    min_native_ratio: float = 0.8  # source px per output px, after the effective-resolution factor
    effective_retention: float = 0.8  # detail energy kept by a down/up-scale to count as "no real detail"
    min_zoom: float = 1.4  # a detail must be at least this much tighter than the full view
    max_iou: float = 0.25
    max_overlap_small: float = 0.4  # intersection / smaller box: stops a detail nesting inside another
    min_center_dist: float = 0.12
    detector_bonus: float = 0.4  # added to the score of boxes Florence-2 found an object in
    subject_bonus: float = 1.0
    director_bonus: float = 1.5  # added to details the AI director proposed (its first pick most)  # instead, for living subjects (people, animals): usually the point of the photo
    subject_labels: list[str] = ["person", "man", "woman", "boy", "girl", "child", "human face", "people", "dog",
                                 "cat", "bird", "animal", "cow", "horse", "monkey", "goat", "elephant", "penguin"]  # fraction of the image diagonal between detail centres
    dwell_s: float = 2.5
    drift: float = 0.06  # push-in during a dwell (fraction of view width)
    reveal_s: float = 3.5  # minimum; the speed limits may lengthen it
    end_hold_s: float = 1.2
    move_rate: float = 0.45  # van Wijk-Nuij path units per second before speed limiting
    max_pan_speed: float = 0.15  # view widths per second (the value the approved first tours used)
    max_zoom_rate: float = 0.5  # |d ln(view width)| per second
    rho: float = 1.2  # van Wijk-Nuij zoom-out amount (1.42 = paper default; lower = flatter)
    reveal_mode: Literal["crop", "blurfill", "auto"] = "blurfill"  # the whole photo; auto: only if a crop would hide too much
    auto_crop_min_area: float = 0.75  # auto mode crops only if the output-aspect crop keeps this much of the photo
    establishing_s: float = 0.0
    crossfade_s: float = 0.8
    use_florence: bool = True  # Florence-2 object boxes as extra detail candidates
    weights: dict[str, float] = {"detail": 0.35, "interest": 0.35, "aesthetic": 0.2, "saliency": 0.1}


class MontageParams(_Strict):
    max_photo_ratio: float = 0.35
    photo_duration_s: float = 3.0
    photo_drift: float = 0.04
    mmr_lambda: float = 0.7
    moment_gap_min: float = 20.0
    moment_gps_m: float = 500.0
    max_windows_per_clip: int = 2
    near_duplicate: float = 0.95  # CLIP cosine at/above which two shots count as the same picture
    crossfade_s: float = 0.4  # dissolve at moment changes (cuts inside a moment)


class AudioParams(_Strict):
    target_lufs: float = -14.0
    true_peak_db: float = -1.0
    loudness_range: float = 11.0
    min_fade_ms: int = 30  # every audio item fades in/out at least this long: no clicks at cuts
    jl_cut_s: float = 0.5  # sound leads (J) or trails (L) the picture across cuts inside a moment
    beat_snap_s: float = 0.25  # max shift of a clip cut to land on a beat
    photo_beat_snap_s: float = 0.6  # photos have no source limits, so they can stretch further
    photo_downbeat_snap_s: float = 1.3  # ... up to ~half a bar to start a new moment on a downbeat
    music_gain_mixed_db: float = -8.0  # music level under clip sound in "mixed" mode
    duck_speech_db: float = -10.0  # extra music reduction while someone speaks
    duck_ambience_db: float = -6.0  # extra music reduction under interesting ambient sound
    ambience_interest_min: float = 0.1  # audio-tag score above which clip sound counts as "featured"
    dull_sync_gain_db: float = -6.0  # clip sound without interest (wind, handling noise) sits lower
    duck_attack_ms: int = 150
    duck_release_ms: int = 400
    music_fade_in_s: float = 0.5
    music_fade_out_s: float = 2.5
    speech_guard_s: float = 0.1  # a cut must be this far outside any speech segment
    speech_shift_s: float = 0.4  # how far a clip may slide inside its window to avoid cutting speech


# video formats: width:height. The resolution names the SHORT side (1080p: 1920x1080, 1080x1920, 1080x1350 ...)
ASPECTS = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:5": 4 / 5, "4:3": 4 / 3, "3:2": 3 / 2, "21:9": 21 / 9}
Aspect = Literal["16:9", "9:16", "1:1", "4:5", "4:3", "3:2", "21:9"]


class StyleConfig(_Strict):
    aspect: Aspect = "16:9"
    resolution: Literal["540p", "1080p", "4k"] = "1080p"
    fps: int = 30
    target_duration_s: float = 75.0
    pacing: Literal["calm", "medium", "energetic"] = "medium"
    audio_mode: Literal["sync", "music", "mixed"] = "mixed"
    framing: Literal["blurfill", "smartcrop", "letterbox"] = "blurfill"
    music: Path | None = None
    trip_timezone: str | None = None  # IANA name, used when EXIF has no offset
    seed: int = 0
    quality: QualityParams = QualityParams()
    tour: TourParams = TourParams()
    montage: MontageParams = MontageParams()
    audio: AudioParams = AudioParams()

    def output_size(self, resolution: str | None = None) -> tuple[int, int]:
        """(width, height), both even."""
        short = RESOLUTIONS[resolution or self.resolution]
        r = ASPECTS[self.aspect]
        if r >= 1:
            return int(round(short * r / 2)) * 2, short
        return short, int(round(short / r / 2)) * 2

    def hash(self) -> str:
        return params_hash(self)


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in extra.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _set_dotted(d: dict[str, Any], dotted: str, value: Any) -> None:
    keys = dotted.split(".")
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    d[keys[-1]] = value


def load_style(path: Path | None = None, overrides: dict[str, Any] | None = None) -> StyleConfig:
    """Default style <- user style file <- dotted CLI overrides such as {'tour.n_details': 4}."""
    data: dict[str, Any] = {}
    if DEFAULT_STYLE.exists():
        data = yaml.safe_load(DEFAULT_STYLE.read_text(encoding="utf-8")) or {}
    if path is not None:
        data = _deep_merge(data, yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {})
    for key, value in (overrides or {}).items():
        _set_dotted(data, key, value)
    return StyleConfig.model_validate(data)
