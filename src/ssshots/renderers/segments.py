"""Video clip segments (plan 4.7 / 4.8): cut from the original file into the common intermediate format.

Per clip, one FFmpeg run from the *original* (never the proxy):
  accurate input seek -> HDR tonemap (HLG/PQ) -> CFR at plan fps -> optional stabilisation (L1 camera path,
  `renderers.stabilized`) -> framing (fill / blurfill / smartcrop / letterbox) -> padded to exactly dur_f frames
  -> yuv420p bt709, silent. Autorotation (display matrix) is applied by FFmpeg's decoder.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from ..core.capabilities import HDR_CHAIN
from ..core.ffmpeg import BT709_SETPARAMS, encoder_args, ffmpeg
from ..core.schema import Asset, VideoItem
from . import stabilized


def _even(x: float) -> int:
    return max(2, int(x) // 2 * 2)


def framing_graph(item: VideoItem, asset: Asset, w: int, h: int, src_label: str, out_label: str) -> str:
    """Filter graph fragment from [src_label] (display-oriented, CFR) to [out_label] at w x h."""
    mode = item.framing
    if mode == "blurfill":
        bw, bh = max(2, w // 8), max(2, h // 8)
        return (f"[{src_label}]split[fgsrc][bgsrc];"
                f"[bgsrc]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},gblur=sigma=5,"
                f"scale={w}:{h}:flags=bicubic,eq=brightness=-0.10:saturation=0.9[bg];"
                f"[fgsrc]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2[{out_label}]")
    if mode == "letterbox":
        return (f"[{src_label}]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black[{out_label}]")
    if mode == "smartcrop" and item.camera:
        aspect = w / h
        sw, sh = float(asset.width), float(asset.height)
        cw = min(sw, sh * aspect)
        ch = cw / aspect
        cx, cy = item.camera[0].cx, item.camera[0].cy
        x = min(max(0.0, cx - cw / 2), sw - cw)
        y = min(max(0.0, cy - ch / 2), sh - ch)
        return (f"[{src_label}]crop={_even(cw)}:{_even(ch)}:{int(x)}:{int(y)},"
                f"scale={w}:{h}:flags=lanczos[{out_label}]")
    # fill: same aspect (or close): scale to cover, centre crop
    return (f"[{src_label}]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h}[{out_label}]")


def render_clip(asset: Asset, src: Path, item: VideoItem, w: int, h: int, fps: int, out: Path, cache_dir: Path,
                *, quality: int = 14) -> None:
    dur_s = item.dur_f / fps
    seek = ["-ss", f"{item.src_in_s:.6f}", "-t", f"{dur_s + 1.0:.6f}", "-i", src]
    pre = ["setpts=PTS-STARTPTS"]
    if asset.hdr in ("hlg", "pq"):
        pre.append(HDR_CHAIN)
    pre.append(f"fps={fps}")
    work = Path(tempfile.mkdtemp(prefix="seg_"))
    tail = framing_graph(item, asset, w, h, "src", "framed") +         f";[framed]tpad=stop_mode=clone:stop_duration=2,format=yuv420p,{BT709_SETPARAMS}[v]"
    tmp = out.with_name(out.stem + ".part.mp4")
    out_args = ["-map", "[v]", "-an", "-frames:v", str(item.dur_f),
                *encoder_args(cache_dir, quality=quality, intermediate=True), tmp.resolve()]
    try:
        plan = None
        if item.stabilize and asset.width and asset.height:
            plan = stabilized.measure_and_plan(seek, pre, asset.width, asset.height, fps, item.dur_f,
                                               item.stabilize_crop or stabilized.DEFAULT_MAX_CROP)
        if plan is not None and plan.crop > 0:
            # the zoom softens a little: a light unsharp restores the look
            sharpen = ",unsharp=5:5:0.5" if plan.crop >= 0.04 else ""
            stabilized.render_stabilized(seek, pre, asset.width, asset.height, fps, item.dur_f, plan, out_args,
                                         f"[0:v]setpts=PTS-STARTPTS{sharpen}[src];" + tail, work)
        else:
            ffmpeg([*seek, *out_args], filter_graph=f"[0:v:0]{','.join(pre)}[src];" + tail, cwd=work)
        tmp.replace(out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
