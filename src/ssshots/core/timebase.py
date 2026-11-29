"""Time handling.

Conventions:
- Plan timeline positions are integer frames at the plan fps (exact, no float drift).
- Source in/out points are seconds on the *source* presentation timeline (origin = the first
  video PTS of the source file), stored as floats rounded to microseconds. Frames are not used
  for source times because many phone clips are variable frame rate.
- Proxies keep the source origin; `ProxyMap` records the offset and proxy fps explicitly.
"""

from __future__ import annotations

from fractions import Fraction

from pydantic import BaseModel, Field


def parse_rate(rate: str | int | float | Fraction) -> Fraction:
    """Parse '30000/1001', '30', 29.97 or a Fraction. Returns 0 for '0/0' (unknown)."""
    if isinstance(rate, Fraction):
        return rate
    if isinstance(rate, (int, float)):
        return Fraction(rate).limit_denominator(1001)
    s = rate.strip()
    if "/" in s:
        num, den = s.split("/", 1)
        return Fraction(0) if int(den) == 0 else Fraction(int(num), int(den))
    return Fraction(s).limit_denominator(1001)


def round_s(t: float) -> float:
    return round(t, 6)


def sec_to_frame(t: float, fps: Fraction | int) -> int:
    """Nearest frame index at `fps` for time `t` (seconds)."""
    return int(round(Fraction(t).limit_denominator(10**6) * Fraction(fps)))


def frame_to_sec(frame: int, fps: Fraction | int) -> float:
    return float(Fraction(frame) / Fraction(fps))


def frames_for_duration(duration_s: float, fps: Fraction | int) -> int:
    return max(1, sec_to_frame(duration_s, fps))


class ProxyMap(BaseModel):
    """Maps between proxy-file time and source time.

    `source_origin_s` is the source's first video PTS in seconds (often 0, but not always for
    phone/MKV files). Proxy time 0 corresponds to source time `source_origin_s`.
    """

    source_origin_s: float = 0.0
    proxy_fps: str = Field("15", description="CFR rate of the analysis proxy, as a rational string")

    @property
    def fps(self) -> Fraction:
        return parse_rate(self.proxy_fps)

    def proxy_to_source(self, t_proxy: float) -> float:
        return round_s(t_proxy + self.source_origin_s)

    def source_to_proxy(self, t_source: float) -> float:
        return round_s(t_source - self.source_origin_s)

    def proxy_frame_to_source(self, frame: int) -> float:
        return self.proxy_to_source(frame_to_sec(frame, self.fps))

    def source_to_proxy_frame(self, t_source: float) -> int:
        return sec_to_frame(self.source_to_proxy(t_source), self.fps)
