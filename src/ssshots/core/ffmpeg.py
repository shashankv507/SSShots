"""FFmpeg / FFprobe wrapper.

- Filter graphs always go through a file (`-/filter_complex <path>`, the FFmpeg >= 7 form; the old
  `-filter_complex_script` was removed in FFmpeg 9), avoiding the 32K Windows command-line limit.
- Colour tags: end every SDR video chain with `BT709_SETPARAMS` (output flags no longer apply).
- Encoder arguments come from `.cache/capabilities.json` so NVENC is used when the driver allows,
  and libx264 otherwise.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from .cancel import check as check_cancel
from .tools import require_tool, run

# FFmpeg 9 ignores output-side -color_trc/-color_primaries; colour tags must be set on the frames.
# Append this as the last filter of every video chain that is encoded to SDR output.
BT709_SETPARAMS = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"


class FFmpegError(RuntimeError):
    def __init__(self, args: list[str], returncode: int, stderr: str):
        tail = "\n".join(stderr.strip().splitlines()[-12:])
        super().__init__(f"ffmpeg exited {returncode}\n{tail}")
        self.args_list = args
        self.returncode = returncode
        self.stderr = stderr


def ffmpeg(args: list[str | Path], *, filter_graph: str | None = None, timeout: float | None = None,
           overwrite: bool = True, cwd: Path | None = None) -> str:
    """Run ffmpeg. If `filter_graph` is given it is written to a temp file and passed with
    `-/filter_complex`; place outputs/maps in `args` as usual. Returns stderr (progress/log)."""
    base: list[str | Path] = [require_tool("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error"]
    if overwrite:
        base.append("-y")
    script: Path | None = None
    try:
        full = list(args)
        if filter_graph is not None:
            fd, name = tempfile.mkstemp(suffix=".ffgraph", text=True)
            script = Path(name)
            with open(fd, "w", encoding="utf-8") as f:
                f.write(filter_graph)
            # insert after the last input so it applies to the whole graph
            last_input = max((i for i, a in enumerate(full) if a == "-i"), default=-2) + 2
            full[last_input:last_input] = ["-/filter_complex", script]
        proc = run(base + full, timeout=timeout, cwd=cwd)
        if proc.returncode != 0:
            raise FFmpegError([str(a) for a in base + full], proc.returncode, proc.stderr)
        return proc.stderr
    finally:
        if script is not None:
            script.unlink(missing_ok=True)


def ffprobe_json(path: Path, *, frames: bool = False, read_intervals: str | None = None,
                 timeout: float = 60) -> dict[str, Any]:
    args: list[str | Path] = [require_tool("ffprobe"), "-v", "error", "-print_format", "json",
                              "-show_format", "-show_streams"]
    if frames:
        args += ["-select_streams", "v:0", "-show_entries", "frame=pts_time,duration_time"]
        if read_intervals:
            args += ["-read_intervals", read_intervals]
    args.append(path)
    proc = run(args, timeout=timeout)
    if proc.returncode != 0:
        raise FFmpegError([str(a) for a in args], proc.returncode, proc.stderr)
    return json.loads(proc.stdout or "{}")


@lru_cache(maxsize=4)
def _capabilities(cache_dir: str) -> dict[str, Any]:
    path = Path(cache_dir) / "capabilities.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    from .capabilities import probe

    caps = probe()
    caps.save(path)
    return json.loads(path.read_text(encoding="utf-8"))


def video_encoder(cache_dir: Path) -> str:
    enc = _capabilities(str(cache_dir)).get("video_encoder")
    if not enc:
        raise RuntimeError("no working H.264 encoder; run `ssshots doctor`")
    return enc


def encoder_args(cache_dir: Path, *, quality: int = 19, intermediate: bool = False) -> list[str]:
    """H.264 output args. `quality` is NVENC CQ / x264 CRF (lower is better).
    `intermediate=True` uses short GOPs for frame-accurate re-cutting during assembly."""
    enc = video_encoder(cache_dir)
    if enc == "h264_nvenc":
        args = ["-c:v", "h264_nvenc", "-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", str(quality), "-b:v", "0"]
    else:
        args = ["-c:v", "libx264", "-preset", "fast" if intermediate else "medium", "-crf", str(quality)]
    if intermediate:
        args += ["-g", "15"]
    return args + ["-pix_fmt", "yuv420p"]


class FrameWriter:
    """Stream raw BGR frames into an H.264 file.

    RGB->YUV uses the BT.709 matrix explicitly (swscale defaults to BT.601 for RGB input, which
    would shift every colour), and frames are tagged bt709 for players.
    """

    def __init__(self, out: Path, width: int, height: int, fps: int, cache_dir: Path, *,
                 quality: int = 16, intermediate: bool = True):
        self.out = out
        self.frame_bytes = width * height * 3
        out.parent.mkdir(parents=True, exist_ok=True)
        self._log = tempfile.TemporaryFile()
        args = [str(require_tool("ffmpeg")), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
                "-an", "-vf", f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,{BT709_SETPARAMS}",
                *encoder_args(cache_dir, quality=quality, intermediate=intermediate), str(out)]
        self._args = args
        self._proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._log)
        self.frames = 0

    def write(self, frame) -> None:
        if frame.nbytes != self.frame_bytes:
            raise ValueError(f"frame has {frame.nbytes} bytes, expected {self.frame_bytes}")
        check_cancel()  # a cancelled job stops here; __exit__ then kills the encoder
        assert self._proc.stdin is not None
        self._proc.stdin.write(memoryview(frame).cast("B") if frame.flags.c_contiguous else frame.tobytes())
        self.frames += 1

    def close(self) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.close()
        code = self._proc.wait()
        self._log.seek(0)
        err = self._log.read().decode("utf-8", "replace")
        self._log.close()
        if code != 0:
            raise FFmpegError(self._args, code, err)

    def abort(self) -> None:
        self._proc.kill()
        self._proc.wait()
        self._log.close()

    def __enter__(self) -> FrameWriter:
        return self

    def __exit__(self, exc_type, *exc: object) -> None:
        if exc_type is None:
            self.close()
        else:
            self.abort()
