"""Data contracts: the media index (analysis output) and the edit plan (planner output).

Both carry `schema_version`; bump it on any breaking change. `ssshots schema` exports JSON Schema
to `docs/schema/` for external tools and reviewers.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .timebase import ProxyMap

INDEX_SCHEMA_VERSION = 1
PLAN_SCHEMA_VERSION = 1

IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".heic", ".heif"})
VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv"})


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MediaKind(str, Enum):
    image = "image"
    video = "video"

    @classmethod
    def from_path(cls, path: Path) -> MediaKind | None:
        ext = path.suffix.lower()
        if ext in IMAGE_EXTS:
            return cls.image
        if ext in VIDEO_EXTS:
            return cls.video
        return None


Verdict = Literal["keep", "reject"]


# ---------------------------------------------------------------------------
# Media index
# ---------------------------------------------------------------------------

class GPS(_Model):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    alt: float | None = None


class Asset(_Model):
    """One source file. Fields after `ext` are filled by Phase 2 ingest."""

    id: str = Field(min_length=32, max_length=32)
    path: str
    kind: MediaKind
    size: int = Field(ge=0)
    ext: str
    duplicate_paths: list[str] = []
    # metadata (Phase 2)
    width: int | None = None  # display width, after rotation
    height: int | None = None
    rotation: int = 0
    turn: int = 0  # photos: extra clockwise turn on top of EXIF, to stand the photo upright (0/90/180/270)
    turn_source: Literal["auto", "user"] | None = None  # auto: upright detection; user: overrides.yaml `rotate:`
    turn_confidence: float | None = None  # auto: the detector's score
    duration_s: float | None = None
    fps: str | None = None  # rational string, e.g. "30000/1001"
    is_vfr: bool | None = None
    hdr: Literal["sdr", "hlg", "pq"] | None = None
    bit_depth: int | None = None
    has_audio: bool | None = None
    time_utc: datetime | None = None
    time_source: str | None = None
    time_confidence: float | None = Field(None, ge=0, le=1)
    device_id: str | None = None
    gps: GPS | None = None
    proxy_map: ProxyMap | None = None
    verdict: Verdict = "keep"
    reasons: list[str] = []


class Window(_Model):
    """A candidate sub-segment of a video, in source seconds."""

    asset_id: str
    t0: float = Field(ge=0)
    t1: float
    scores: dict[str, float] = {}
    verdict: Verdict = "keep"
    reasons: list[str] = []

    @model_validator(mode="after")
    def _ordered(self) -> Window:
        if self.t1 <= self.t0:
            raise ValueError(f"window t1 ({self.t1}) must be > t0 ({self.t0})")
        return self


Box = tuple[int, int, int, int]  # x1, y1, x2, y2 in source pixels (display orientation)


def _check_box(b: Box) -> Box:
    x1, y1, x2, y2 = b
    if x1 < 0 or y1 < 0 or x2 <= x1 or y2 <= y1:
        raise ValueError(f"invalid box {b}: need 0 <= x1 < x2 and 0 <= y1 < y2")
    return b


class ROI(_Model):
    asset_id: str
    box: Box
    label: str | None = None
    scores: dict[str, float] = {}
    max_safe_scale: float | None = None
    verdict: Verdict = "keep"
    reasons: list[str] = []

    @field_validator("box")
    @classmethod
    def _box_ok(cls, v: Box) -> Box:
        return _check_box(v)


class MediaIndex(_Model):
    schema_version: int = INDEX_SCHEMA_VERSION
    input_dir: str
    created: datetime
    assets: list[Asset] = []

    def by_id(self) -> dict[str, Asset]:
        return {a.id: a for a in self.assets}


# ---------------------------------------------------------------------------
# Edit plan
# ---------------------------------------------------------------------------

Ease = Literal["linear", "smootherstep", "ease_out_expo", "hold", "vwn"]  # vwn: van Wijk-Nuij pan-zoom path


class CameraKey(_Model):
    """Camera state at timeline frame `f` (relative to the item start).

    `cx, cy` is the view centre and `w` the view width, in source pixels. The view height follows
    from the output aspect. `ease` describes the interpolation *into* this key.
    """

    f: int = Field(ge=0)
    cx: float
    cy: float
    w: float = Field(gt=0)
    ease: Ease = "smootherstep"


class Transition(_Model):
    kind: Literal["cut", "xfade"] = "cut"
    dur_f: int = Field(0, ge=0)


class Matte(_Model):
    """While the camera rests on a frame whose shape differs from the video's, everything outside the frame is
    covered (blurred or a solid colour); it fades in on arrival and out before the camera leaves."""

    f0: int = Field(ge=0, description="item frame where the matte starts fading in")
    f1: int = Field(ge=0, description="item frame where it has faded out")
    fade_f: int = Field(8, ge=1)
    box: tuple[float, float, float, float] = Field(description="the chosen frame, source px")
    style: Literal["blur", "colour"] = "blur"
    colour: str = "#000000"


class Dissolve(_Model):
    """A short dissolve inside a photo item, where the camera jumps to another view."""

    f: int = Field(ge=1, description="first item frame of the new view")
    fade_f: int = Field(ge=1)


class VideoItem(_Model):
    id: str
    src: str = Field(description="asset id")
    kind: Literal["clip", "photo"]
    start_f: int = Field(ge=0, description="timeline position, plan frames")
    dur_f: int = Field(gt=0)
    src_in_s: float = Field(0.0, ge=0, description="source seconds; clips only")
    framing: Literal["fill", "blurfill", "smartcrop", "letterbox"] = "fill"
    camera: list[CameraKey] = []
    mattes: list[Matte] = []  # photos: free-shape frames (see Matte)
    dissolves: list[Dissolve] = []  # photos: cut moves (see Dissolve)
    fill_colour: str | None = None  # photos: colour (not blurred photo) wherever the view goes past the photo
    stabilize: bool = False
    stabilize_crop: float = Field(0.0, ge=0, le=0.3, description="clips: most the stabiliser may crop (share of width "
                                  "and height); 0 with stabilize = the default 0.12")
    transition_in: Transition = Transition()
    reason: str = ""
    scores: dict[str, float] = {}

    @model_validator(mode="after")
    def _camera_in_range(self) -> VideoItem:
        frames = [k.f for k in self.camera]
        if frames != sorted(frames):
            raise ValueError(f"{self.id}: camera keys must be in frame order")
        if frames and frames[-1] > self.dur_f:
            raise ValueError(f"{self.id}: camera key at f={frames[-1]} beyond dur_f={self.dur_f}")
        return self


class AudioItem(_Model):
    id: str
    role: Literal["sync", "music", "sfx", "ambience"]
    src: str = Field(description="asset id or path (music)")
    start_f: int = Field(ge=0)
    dur_f: int = Field(gt=0)
    src_in_s: float = Field(0.0, ge=0)
    gain_db: float = 0.0
    fade_in_f: int = Field(0, ge=0)
    fade_out_f: int = Field(0, ge=0)
    gain_env: list[tuple[int, float]] = Field(default=[], description="(timeline frame, dB) points")
    reason: str = ""


class PlanMeta(_Model):
    stream: str
    input_dir: str
    style_hash: str
    index_version: int = INDEX_SCHEMA_VERSION
    seed: int = 0
    fps: int = Field(gt=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    models: dict[str, str] = Field(default={}, description="model name -> version used for analysis")
    params: dict[str, float | str] = Field(default={}, description="render-relevant planner settings, e.g. camera rho")


class EditPlan(_Model):
    schema_version: int = PLAN_SCHEMA_VERSION
    meta: PlanMeta
    video_track: list[VideoItem] = []
    audio_tracks: list[AudioItem] = []

    @property
    def duration_f(self) -> int:
        return max((i.start_f + i.dur_f for i in self.video_track), default=0)

    @model_validator(mode="after")
    def _unique_ids(self) -> EditPlan:
        ids = [i.id for i in self.video_track] + [a.id for a in self.audio_tracks]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate item ids: {sorted(dupes)}")
        return self


def export_json_schemas(out_dir: Path) -> list[Path]:
    import json

    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, model in {"media_index": MediaIndex, "edit_plan": EditPlan, "window": Window, "roi": ROI}.items():
        p = out_dir / f"{name}.schema.json"
        p.write_text(json.dumps(model.model_json_schema(), indent=2), encoding="utf-8")
        written.append(p)
    return written
