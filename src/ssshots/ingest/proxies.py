"""Proxy generation (plan 2.3 / 2.4). All proxies live in the content-addressed cache.

Video analysis proxy: long side 960, CFR 15 fps, SDR bt709 (HDR tonemapped), no audio.
  Frame k of the proxy shows source time `video_origin_s + k / 15`, where source time is measured
  the way `ffmpeg -ss` measures it (from the container start). `Asset.proxy_map` records this.
Audio analysis proxy: 16 kHz mono PCM WAV, starting at the audio stream's own origin.
Photo proxies: 1024 px analysis JPEG and 320 px thumbnail, display-oriented and sRGB. The
  6144 px render master is produced on demand by `ensure_photo_master` (Phase 3).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..core.cache import AnalyzerCache
from ..core.capabilities import HDR_CHAIN
from ..core.ffmpeg import BT709_SETPARAMS, ffmpeg
from ..core.schema import Asset, MediaKind
from .images import open_display_rgb

VERSION = 1
PROXY_FPS = "15"
VIDEO_LONG_SIDE = 960
PHOTO_ANALYSIS_SIDE = 1024
THUMB_SIDE = 320
MASTER_SIDE = 6144


def video_proxy_path(cache: AnalyzerCache, asset_id: str) -> Path:
    return cache.media_path(asset_id, f"proxy_v{VERSION}_{VIDEO_LONG_SIDE}.mp4")


def audio_proxy_path(cache: AnalyzerCache, asset_id: str) -> Path:
    return cache.media_path(asset_id, f"audio_v{VERSION}_16k.wav")


def photo_proxy_path(cache: AnalyzerCache, asset_id: str) -> Path:
    return cache.media_path(asset_id, f"photo_v{VERSION}_{PHOTO_ANALYSIS_SIDE}.jpg")


def thumb_path(cache: AnalyzerCache, asset_id: str) -> Path:
    return cache.media_path(asset_id, f"thumb_v{VERSION}_{THUMB_SIDE}.jpg")


def photo_master_path(cache: AnalyzerCache, asset_id: str) -> Path:
    return cache.media_path(asset_id, f"master_v2_{MASTER_SIDE}.jpg")


def _even_scale(w: int, h: int, long_side: int) -> tuple[int, int]:
    s = min(1.0, long_side / max(w, h))
    return max(2, int(round(w * s / 2)) * 2), max(2, int(round(h * s / 2)) * 2)


def video_filter(asset: Asset, long_side: int, fps: str | None) -> str:
    """Normalize a source video stream: tonemap HDR, scale to display size, CFR, bt709 tags.
    Autorotation is applied by ffmpeg's decoder before this chain."""
    assert asset.width and asset.height
    w, h = _even_scale(asset.width, asset.height, long_side)
    chain = ["setpts=PTS-STARTPTS"]
    if asset.hdr in ("hlg", "pq"):
        chain.append(HDR_CHAIN)
    chain.append(f"scale={w}:{h}:flags=bicubic")
    if fps:
        chain.append(f"fps={fps}")
    chain += ["format=yuv420p", BT709_SETPARAMS]
    return ",".join(chain)


def make_video_proxy(asset: Asset, src: Path, out: Path) -> None:
    if out.exists():
        return
    tmp = out.with_name(out.stem + ".part.mp4")
    ffmpeg(["-i", src, "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", video_filter(asset, VIDEO_LONG_SIDE, PROXY_FPS),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", "15", tmp])
    tmp.replace(out)


def make_audio_proxy(src: Path, out: Path) -> None:
    if out.exists():
        return
    tmp = out.with_name(out.stem + ".part.wav")
    ffmpeg(["-i", src, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", tmp])
    tmp.replace(out)


def make_photo_proxies(src: Path, analysis: Path, thumb: Path, turn: int = 0) -> None:
    if analysis.exists() and thumb.exists():
        return
    im = open_display_rgb(src, max_side=PHOTO_ANALYSIS_SIDE, turn=turn)
    im.save(analysis, quality=92)
    im.thumbnail((THUMB_SIDE, THUMB_SIDE))
    im.save(thumb, quality=85)


def ensure_photo_master(cache: AnalyzerCache, asset: Asset, src: Path) -> Path:
    out = photo_master_path(cache, asset.id)
    if not out.exists():
        im = open_display_rgb(src, max_side=MASTER_SIDE, turn=asset.turn)
        tmp = out.with_name(out.stem + ".part.jpg")
        im.save(tmp, quality=97, subsampling=0)  # visually lossless, ~1/5 the size of PNG
        tmp.replace(out)
    return out


def build_all(assets: list[Asset], input_dir: Path, cache: AnalyzerCache, *,
              video_workers: int = 3, photo_workers: int = 6) -> dict[str, str]:
    """Create any missing proxies. Returns {asset id: error} for assets that failed."""
    errors: dict[str, str] = {}

    def video_job(a: Asset) -> None:
        try:
            make_video_proxy(a, input_dir / a.path, video_proxy_path(cache, a.id))
            if a.has_audio:
                make_audio_proxy(input_dir / a.path, audio_proxy_path(cache, a.id))
        except Exception as e:  # noqa: BLE001
            errors[a.id] = f"proxy_failed: {e}"[:300]

    def photo_job(a: Asset) -> None:
        try:
            make_photo_proxies(input_dir / a.path, photo_proxy_path(cache, a.id), thumb_path(cache, a.id), a.turn)
        except Exception as e:  # noqa: BLE001
            errors[a.id] = f"proxy_failed: {e}"[:300]

    # assets with reasons already set here failed metadata (unreadable etc.): nothing to proxy
    videos = [a for a in assets if a.kind is MediaKind.video and not a.reasons]
    photos = [a for a in assets if a.kind is MediaKind.image and not a.reasons]
    with ThreadPoolExecutor(max_workers=video_workers) as vp, ThreadPoolExecutor(max_workers=photo_workers) as pp:
        list(vp.map(video_job, videos))
        list(pp.map(photo_job, photos))
    return errors
