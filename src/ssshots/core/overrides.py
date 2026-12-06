"""Human-owned edits, kept separate from the generated (disposable) plan.

Example `overrides.yaml`:

    ban: ["*IMG_0042*", "3fa9c1"]          # path globs or asset-id prefixes (>= 6 chars)
    pin: ["3fa9c1@12.5-16.0", "b77e02"]     # force-include a clip window, or a whole photo
    roi:
      9d02ee: [[1200, 800, 2400, 1475]]     # exact detail boxes for a photo
    duration:
      tour-0: 4.0                           # seconds, by plan item id
    order: ["b77e02", "3fa9c1"]            # optional explicit ordering of asset ids
    rotate:
      ab40cd: 270                           # turn a photo clockwise to stand it upright (0 undoes an automatic turn)

Planners apply overrides last and record `reason: override:<kind>`.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .schema import Asset, Box, _check_box

_PIN_RE = re.compile(r"^(?P<id>[0-9a-f]{6,32})(?:@(?P<t0>\d+(?:\.\d+)?)-(?P<t1>\d+(?:\.\d+)?))?$")
_ID_RE = re.compile(r"^[0-9a-f]{6,32}$")


class Pin(BaseModel):
    id_prefix: str
    t0: float | None = None
    t1: float | None = None


def _match_id(prefix: str, asset_id: str) -> bool:
    return asset_id.startswith(prefix)


class TourFrame(BaseModel):
    """A frame the user chose for a Detail Tour (source display pixels)."""

    model_config = ConfigDict(extra="forbid")
    box: Box
    dwell_s: float | None = Field(None, ge=0)  # 0: pass through without resting; None: the style's tour.dwell_s
    label: str = ""
    keep_soft: bool = False  # the user accepted this frame although it is below the sharpness budget
    arrive: Literal["push", "hold", "pull"] | None = None  # what the camera does here; None: the tour's setting
    note: str = ""  # why this frame is here (from the AI director), shown in the editor

    @field_validator("box", mode="before")
    @classmethod
    def _round(cls, v):
        return _round_box(v)

    @field_validator("box")
    @classmethod
    def _box_ok(cls, v: Box) -> Box:
        return _check_box(v)


def _round_box(v):
    """Accept fractional pixel coordinates (e.g. a suggested fix box): round to whole pixels."""
    if isinstance(v, (list, tuple)):
        return [round(float(x)) for x in v]
    return v


class TourSpec(BaseModel):
    """Per-photo Tour Studio choices (PLAN_002 UI-2).

    mode:  auto    the AI chooses every detail (user frames ignored)
           assist  the user's frames, plus AI details for any free slots (default)
           manual  exactly the user's frames
    order: keep    the user's frame order (AI additions follow, path-ordered)
           auto    the shortest camera path through all frames
    ai_frames:     how many AI frames to suggest (assist: added to yours; auto: all of them); None = tour.n_details
    speed:         camera speed factor for moves (2 = twice as fast, so a shorter video)
    dwell_s:       seconds the camera rests at each frame (0: passes through); None = tour.dwell_s (a frame may set its own)
    arrive:        at each frame: push (slow push-in), hold (still), pull (slow pull-back); a frame may override
    moves:         swoop (zoom out while travelling, then back in) | glide (straight move) | cut (a
                   short dissolve, no travel: nothing gives away where the frames are)
    surround:      frames may have any shape; around one that doesn't match the video: photo | blur | colour
    """

    model_config = ConfigDict(extra="forbid")
    mode: Literal["auto", "assist", "manual"] = "assist"
    order: Literal["keep", "auto"] = "keep"
    frames: list[TourFrame] = []
    dismissed: list[Box] = []  # AI suggestions the user rejected: never chosen again for this photo
    ai_frames: int | None = Field(None, ge=0)  # no cap: the photo's room for good frames is the limit
    ai_close: bool = False  # let suggestions sit closer together / overlap more (more of them fit)
    speed: float = Field(1.0, ge=0.25, le=10.0)
    dwell_s: float | None = Field(None, ge=0, le=30)
    arrive: Literal["push", "hold", "pull"] = "push"
    moves: Literal["swoop", "glide", "cut"] = "swoop"
    reveal_s: float | None = Field(None, gt=0, le=30)  # seconds of the final zoom-out; None = tour.reveal_s
    # frames of any shape: what fills the video around a frame whose shape differs from the video's
    surround: Literal["photo", "blur", "colour"] = "photo"  # photo: the photo around it (blur only past its edges)
    surround_colour: str = Field("#000000", pattern=r"^#[0-9a-fA-F]{6}$")
    # the final view: the whole photo padded with blur or surround_colour, or cropped to fill the video. None: the
    # style's tour.reveal_mode (whole photo), padded like `surround`
    reveal: Literal["blur", "colour", "crop"] | None = None
    director: str | None = None  # AI director model whose proposals for this photo join the suggestions
    story: str = ""  # the director's story for the current frame order (shown so you can judge it)
    story_model: str | None = None
    brief: str = ""  # what this photo's video should do, on top of the chosen direction

    @field_validator("dismissed", mode="before")
    @classmethod
    def _round_dismissed(cls, v):
        return [_round_box(b) for b in v] if isinstance(v, list) else v

    @field_validator("dismissed")
    @classmethod
    def _dismissed_ok(cls, v: list[Box]) -> list[Box]:
        for b in v:
            _check_box(b)
        return v


class Overrides(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ban: list[str] = []
    pin: list[str] = []
    roi: dict[str, list[Box]] = {}  # legacy: read as manual tour frames
    duration: dict[str, float] = {}
    order: list[str] = []
    tour: dict[str, TourSpec] = {}
    rotate: dict[str, int] = {}  # photo id prefix -> clockwise turn (0/90/180/270); wins over upright detection

    @field_validator("rotate")
    @classmethod
    def _rotate_ok(cls, v: dict[str, int]) -> dict[str, int]:
        for key, turn in v.items():
            if not _ID_RE.match(key):
                raise ValueError(f"rotate key '{key}' must be an asset-id prefix (>= 6 hex chars)")
            if turn not in (0, 90, 180, 270):
                raise ValueError(f"rotate '{key}': {turn} is not one of 0, 90, 180, 270")
        return v

    def turn_for(self, asset: Asset) -> int | None:
        """The user's turn for this photo, or None when they haven't set one."""
        for prefix, turn in self.rotate.items():
            if _match_id(prefix, asset.id):
                return turn
        return None

    @field_validator("tour")
    @classmethod
    def _tour_keys(cls, v: dict[str, TourSpec]) -> dict[str, TourSpec]:
        for key in v:
            if not _ID_RE.match(key):
                raise ValueError(f"tour key '{key}' must be an asset-id prefix (>= 6 hex chars)")
        return v

    def tour_for(self, asset: Asset) -> TourSpec | None:
        """The photo's Tour Studio spec; legacy `roi:` boxes become a manual spec."""
        for prefix, spec in self.tour.items():
            if _match_id(prefix, asset.id):
                return spec
        boxes = self.rois_for(asset)
        if boxes:
            return TourSpec(mode="manual", order="auto", frames=[TourFrame(box=b) for b in boxes])
        return None

    @field_validator("pin")
    @classmethod
    def _pins_parse(cls, v: list[str]) -> list[str]:
        for s in v:
            m = _PIN_RE.match(s)
            if not m:
                raise ValueError(f"bad pin '{s}': use '<id-prefix>' or '<id-prefix>@<t0>-<t1>'")
            if m["t0"] and float(m["t1"]) <= float(m["t0"]):
                raise ValueError(f"bad pin '{s}': t1 must be > t0")
        return v

    @field_validator("roi")
    @classmethod
    def _rois_ok(cls, v: dict[str, list[Box]]) -> dict[str, list[Box]]:
        for key, boxes in v.items():
            if not _ID_RE.match(key):
                raise ValueError(f"roi key '{key}' must be an asset-id prefix (>= 6 hex chars)")
            for b in boxes:
                _check_box(b)
        return v

    @field_validator("duration")
    @classmethod
    def _durations_positive(cls, v: dict[str, float]) -> dict[str, float]:
        bad = [k for k, d in v.items() if d <= 0]
        if bad:
            raise ValueError(f"durations must be > 0: {bad}")
        return v

    # Queries ---------------------------------------------------------------
    def is_banned(self, asset: Asset) -> str | None:
        """Return the matching ban rule, or None."""
        for rule in self.ban:
            if _ID_RE.match(rule) and _match_id(rule, asset.id):
                return rule
            if fnmatch.fnmatch(asset.path.replace("\\", "/").lower(), rule.replace("\\", "/").lower()):
                return rule
        return None

    def pins(self) -> list[Pin]:
        out = []
        for s in self.pin:
            m = _PIN_RE.match(s)
            assert m  # validated
            out.append(Pin(id_prefix=m["id"], t0=float(m["t0"]) if m["t0"] else None,
                           t1=float(m["t1"]) if m["t1"] else None))
        return out

    def pins_for(self, asset: Asset) -> list[Pin]:
        return [p for p in self.pins() if _match_id(p.id_prefix, asset.id)]

    def rois_for(self, asset: Asset) -> list[Box] | None:
        for prefix, boxes in self.roi.items():
            if _match_id(prefix, asset.id):
                return boxes
        return None


def load_overrides(path: Path | None) -> Overrides:
    """Parse with YAML's BaseLoader (every scalar stays a string) so unquoted id prefixes such as
    `012345` or `1e5a00` are not turned into numbers; pydantic coerces box/duration values."""
    if path is None or not Path(path).exists():
        return Overrides()
    data = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=yaml.BaseLoader) or {}
    return Overrides.model_validate(data)
