"""Probe what this machine can do, and persist it so the pipeline can choose fallbacks."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .tools import find_tool, run

REQUIRED_FILTERS = ["zscale", "tonemap", "vidstabdetect", "vidstabtransform", "loudnorm",
                    "sidechaincompress", "xfade", "acrossfade", "concat"]
OPTIONAL_FILTERS = ["libplacebo"]
HDR_CHAIN = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
             "tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


@dataclass
class Capabilities:
    ffmpeg_version: str | None = None
    encoders_listed: list[str] = field(default_factory=list)
    encoders_working: list[str] = field(default_factory=list)
    encoder_errors: dict[str, str] = field(default_factory=dict)
    filters: dict[str, bool] = field(default_factory=dict)
    hdr_tonemap_ok: bool = False
    video_encoder: str | None = None  # chosen encoder for renders

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


def _ffmpeg_version() -> str | None:
    if not find_tool("ffmpeg"):
        return None
    first = run(["ffmpeg", "-hide_banner", "-version"]).stdout.splitlines()
    return first[0] if first else None


def _list_names(kind: str) -> set[str]:
    out = run(["ffmpeg", "-hide_banner", f"-{kind}"]).stdout
    names = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch(r"[A-Z.|]{2,6}", parts[0]):
            names.add(parts[1])
    return names


def _test_encoder(name: str) -> str | None:
    """Return None if a tiny real encode works, else a short error reason."""
    proc = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                "-i", "testsrc2=s=640x360:d=0.2", "-c:v", name, "-f", "null", "-"], timeout=60)
    if proc.returncode == 0:
        return None
    err = proc.stderr
    if m := re.search(r"minimum required Nvidia driver for nvenc is ([\d.]+)", err):
        return f"driver too old: needs >= {m.group(1)}"
    lines = [re.sub(r"^\[[^\]]*\]\s*", "", l.strip()) for l in err.splitlines() if l.strip()]
    return (lines or ["unknown error"])[0][:200]


def _test_hdr_tonemap() -> bool:
    proc = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                "-i", "testsrc2=s=640x360:d=0.2",
                "-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc,"
                + HDR_CHAIN,
                "-f", "null", "-"], timeout=60)
    return proc.returncode == 0


def probe() -> Capabilities:
    caps = Capabilities(ffmpeg_version=_ffmpeg_version())
    if caps.ffmpeg_version is None:
        return caps
    encoders = _list_names("encoders")
    caps.encoders_listed = sorted(e for e in encoders if e in {"h264_nvenc", "hevc_nvenc", "av1_nvenc", "libx264", "libx265"})
    for enc in caps.encoders_listed:
        err = _test_encoder(enc)
        if err is None:
            caps.encoders_working.append(enc)
        else:
            caps.encoder_errors[enc] = err
    filters = _list_names("filters")
    caps.filters = {f: f in filters for f in REQUIRED_FILTERS + OPTIONAL_FILTERS}
    caps.hdr_tonemap_ok = _test_hdr_tonemap()
    for preferred in ("h264_nvenc", "libx264"):
        if preferred in caps.encoders_working:
            caps.video_encoder = preferred
            break
    return caps
