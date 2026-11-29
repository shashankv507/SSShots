"""`ssshots doctor`: verify the machine can run every pipeline stage."""

from __future__ import annotations

import importlib
import io
import platform
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from rich.console import Console
from rich.table import Table

from .core.capabilities import OPTIONAL_FILTERS, probe
from .core.tools import find_tool, run

OK, WARN, FAIL = "OK", "WARN", "FAIL"
_STYLE = {OK: "green", WARN: "yellow", FAIL: "red"}


@dataclass
class Check:
    name: str
    status: str
    detail: str
    fix: str = ""


def _tool_checks() -> list[Check]:
    specs = [
        ("ffmpeg", ["-hide_banner", "-version"], True, "winget install Gyan.FFmpeg"),
        ("ffprobe", ["-hide_banner", "-version"], True, "winget install Gyan.FFmpeg"),
        ("exiftool", ["-ver"], True, "winget install OliverBetz.ExifTool"),
        ("yt-dlp", ["--version"], False, "winget install yt-dlp.yt-dlp (optional: music download)"),
    ]
    checks = []
    for name, args, required, fix in specs:
        path = find_tool(name)
        if path is None:
            checks.append(Check(name, FAIL if required else WARN, "not found", fix))
            continue
        out = run([path, *args]).stdout.strip().splitlines()
        checks.append(Check(name, OK, (out[0] if out else str(path))[:70]))
    return checks


def _python_checks() -> list[Check]:
    checks = []
    v = sys.version_info
    is_312 = (v.major, v.minor) == (3, 12)
    checks.append(Check("python", OK if is_312 else WARN, platform.python_version(),
                        "" if is_312 else "use the uv .venv (Python 3.12)"))
    for mod in ("numpy", "cv2", "PIL", "imagehash", "xxhash", "scipy", "pydantic", "yaml", "jinja2"):
        try:
            m = importlib.import_module(mod)
            checks.append(Check(f"py:{mod}", OK, str(getattr(m, "__version__", "installed"))))
        except ImportError as e:
            checks.append(Check(f"py:{mod}", FAIL, str(e)[:70], "uv sync"))
    try:
        import pillow_heif
        from PIL import Image

        pillow_heif.register_heif_opener()
        buf = io.BytesIO()
        Image.new("RGB", (64, 48), (200, 100, 50)).save(buf, format="HEIF")
        buf.seek(0)
        img = Image.open(buf)
        img.load()
        checks.append(Check("heic decode", OK, f"pillow-heif {pillow_heif.__version__}, round-trip {img.size}"))
    except Exception as e:  # noqa: BLE001
        checks.append(Check("heic decode", FAIL, str(e)[:70], "uv sync (pillow-heif)"))
    return checks


def _gpu_checks() -> list[Check]:
    checks = []
    smi = find_tool("nvidia-smi")
    if smi:
        out = run([smi, "--query-gpu=name,driver_version,memory.total,memory.free",
                   "--format=csv,noheader,nounits"]).stdout.strip()
        if out:
            name, driver, total, free = [s.strip() for s in out.split(",")]
            checks.append(Check("gpu", OK, f"{name}, driver {driver}, {free}/{total} MiB free"))
    else:
        checks.append(Check("gpu", WARN, "nvidia-smi not found", "install NVIDIA driver"))
    try:
        import torch

        if torch.cuda.is_available():
            checks.append(Check("torch cuda", OK, f"torch {torch.__version__}, CUDA {torch.version.cuda}"))
        else:
            checks.append(Check("torch cuda", WARN, f"torch {torch.__version__} without CUDA",
                                "uv sync --extra ml (CUDA wheel index)"))
    except ImportError:
        checks.append(Check("torch cuda", WARN, "torch not installed (needed from Phase 3)", "uv sync --extra ml"))
    return checks


def _ffmpeg_checks(cache_dir: Path) -> list[Check]:
    if not find_tool("ffmpeg"):
        return []
    caps = probe()
    caps.save(cache_dir / "capabilities.json")
    checks = []
    for enc in ("h264_nvenc", "hevc_nvenc", "libx264"):
        is_nvenc = "nvenc" in enc
        if enc in caps.encoders_working:
            checks.append(Check(f"enc:{enc}", OK, "test encode passed"))
        elif enc in caps.encoder_errors:
            fix = "update NVIDIA driver; CPU libx264 is used meanwhile" if is_nvenc else ""
            checks.append(Check(f"enc:{enc}", WARN if is_nvenc else FAIL, caps.encoder_errors[enc][:70], fix))
        else:
            checks.append(Check(f"enc:{enc}", WARN if is_nvenc else FAIL, "not in this build"))
    for flt, present in caps.filters.items():
        sev = WARN if flt in OPTIONAL_FILTERS else FAIL
        checks.append(Check(f"filter:{flt}", OK if present else sev, "present" if present else "missing",
                            "" if present else "install the Gyan *full* build"))
    checks.append(Check("hdr->sdr tonemap", OK if caps.hdr_tonemap_ok else FAIL,
                        "HLG test frame converted" if caps.hdr_tonemap_ok else "tonemap chain failed"))
    checks.append(Check("render encoder", OK if caps.video_encoder else FAIL,
                        f"pipeline will use {caps.video_encoder}" if caps.video_encoder
                        else "no working H.264 encoder"))
    return checks


def _system_checks(project_dir: Path) -> list[Check]:
    checks = []
    free_gb = shutil.disk_usage(project_dir).free / 1e9
    checks.append(Check("disk free", OK if free_gb > 50 else WARN, f"{free_gb:.0f} GB",
                        "" if free_gb > 50 else "proxies/masters need ~15% of input size"))
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
                enabled = winreg.QueryValueEx(k, "LongPathsEnabled")[0] == 1
        except OSError:
            enabled = False
        checks.append(Check("long paths", OK if enabled else WARN, "enabled" if enabled else "disabled",
                            "" if enabled else "optional: enable LongPathsEnabled (admin)"))
    return checks


def collect_checks(project_dir: Path) -> list[Check]:
    """All checks (also used by the UI's status panel). Saves .cache/capabilities.json as a side effect."""
    return (_tool_checks() + _python_checks() + _gpu_checks()
            + _ffmpeg_checks(project_dir / ".cache") + _system_checks(project_dir))


def run_doctor(project_dir: Path, console: Console | None = None) -> int:
    console = console or Console()
    checks = collect_checks(project_dir)

    table = Table(title="ssshots doctor")
    for col in ("check", "status", "detail"):
        table.add_column(col)
    table.add_column("fix", style="dim")
    for c in checks:
        table.add_row(c.name, f"[{_STYLE[c.status]}]{c.status}[/]", c.detail, c.fix)
    console.print(table)

    fails = sum(c.status == FAIL for c in checks)
    warns = sum(c.status == WARN for c in checks)
    console.print(f"[bold]{len(checks) - fails - warns} ok, {warns} warnings, {fails} failures[/]")
    return 1 if fails else 0
