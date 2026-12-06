"""Stabilised clip segments (PLAN_006): the L1 camera path of `analyzers.stabilize`, applied frame by frame.

Two decodes of the same span, both after the same seek / HDR tonemap / fps chain as an unstabilised segment, so
the frames line up exactly:
  1. small grey frames -> camera motion per frame (the analysis's tracker) -> `stabilize.plan` (crop transforms)
  2. full-size planar YUV -> warped per frame (cv2.warpAffine, all three planes, so no colour conversion) ->
     piped straight into the encoder, which applies the framing and writes the segment.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

from ..analyzers import stabilize
from ..core.cancel import check as check_cancel
from ..core.tools import require_tool

DEFAULT_MAX_CROP = 0.12


def _even(x: float) -> int:
    return max(2, int(round(x)) // 2 * 2)


def _decoder(seek: list, chain: list[str], pix_fmt: str, w: int, h: int, frames: int, log) -> subprocess.Popen:
    cmd = [str(require_tool("ffmpeg")), "-hide_banner", "-nostdin", "-loglevel", "error", *map(str, seek),
           "-map", "0:v:0", "-an", "-vf", ",".join([*chain, f"scale={w}:{h}:flags=area", f"format={pix_fmt}"]),
           "-frames:v", str(frames), "-f", "rawvideo", "-pix_fmt", pix_fmt, "-"]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log, stdin=subprocess.DEVNULL)


def _frames(proc: subprocess.Popen, size: int):
    while True:
        check_cancel()
        buf = proc.stdout.read(size)
        if len(buf) < size:
            return
        yield buf


def _finish(proc: subprocess.Popen, log, what: str) -> None:
    if proc.wait() != 0:
        log.seek(0)
        tail = "\n".join(log.read().decode("utf-8", "replace").strip().splitlines()[-12:])
        raise RuntimeError(f"ffmpeg ({what}) exited {proc.returncode}\n{tail}")


def measure_and_plan(seek: list, chain: list[str], width: int, height: int, fps: int, frames: int,
                     max_crop: float) -> stabilize.Plan:
    """Pass 1: the camera motion of the frames the segment will show, and the stabilised path for them."""
    s = stabilize.MOTION_LONG / max(width, height)
    sw, sh = _even(width * s), _even(height * s)
    rows: list[tuple[float, float, float, float]] = []
    with tempfile.TemporaryFile() as log:
        proc = _decoder(seek, chain, "gray", sw, sh, frames, log)
        prev = None
        try:
            for buf in _frames(proc, sw * sh):
                small = np.frombuffer(buf, np.uint8).reshape(sh, sw)
                dx = dy = da = ds = 0.0
                if prev is not None:
                    dx, dy, da, ds, _ok, _subj = stabilize.estimate_motion(prev, small)
                rows.append((dx, dy, da, ds))
                prev = small
        except BaseException:
            proc.kill()
            raise
        _finish(proc, log, "motion")
    m = np.asarray(rows, dtype=np.float64).reshape(-1, 4)
    return stabilize.plan(m[:, 0], m[:, 1], m[:, 2], m[:, 3], fps, width / height, max_crop=max_crop)


def render_stabilized(seek: list, chain: list[str], width: int, height: int, fps: int, frames: int,
                      plan: stabilize.Plan, encode_args: list, graph: str, cwd: Path) -> None:
    """Pass 2: decode full size, warp each frame by the plan, encode through `graph` (input label [0:v])."""
    w, h = _even(width), _even(height)
    plane = w * h
    warps = [stabilize.pixel_warp(b, plan.crop, w, h) for b in plan.B]
    fd, gpath = tempfile.mkstemp(suffix=".ffgraph", text=True)
    with open(fd, "w", encoding="utf-8") as f:
        f.write(graph)
    enc_cmd = [str(require_tool("ffmpeg")), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "yuv444p", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
               "-/filter_complex", gpath, *map(str, encode_args)]
    try:
        with tempfile.TemporaryFile() as dlog, tempfile.TemporaryFile() as elog:
            dec = _decoder(seek, chain, "yuv444p", w, h, frames, dlog)
            enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=elog, cwd=cwd)
            try:
                for t, buf in enumerate(_frames(dec, 3 * plane)):
                    if t < len(warps):
                        planes = np.frombuffer(buf, np.uint8).reshape(3, h, w)
                        out = np.empty_like(planes)
                        for i in range(3):
                            cv2.warpAffine(planes[i], warps[t], (w, h), dst=out[i],
                                           flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                           borderMode=cv2.BORDER_REPLICATE)
                        buf = out.tobytes()
                    try:
                        enc.stdin.write(buf)
                    except BrokenPipeError:  # the encoder failed: its log says why (below)
                        dec.kill()
                        break
                try:
                    enc.stdin.close()
                except BrokenPipeError:
                    pass
            except BaseException:
                dec.kill()
                enc.kill()
                raise
            _finish(enc, elog, "encode")
            _finish(dec, dlog, "decode")
    finally:
        Path(gpath).unlink(missing_ok=True)

