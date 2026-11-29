"""Generate small synthetic media that exercise each ingest edge case.

Nothing here is committed; tests build it into a temp folder once per session (a few seconds).
Run directly to inspect: `uv run python tests/fixtures/make.py out/fixtures`.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

from ssshots.core.ffmpeg import ffmpeg

DUR = "2"
SRC = f"testsrc2=s=1280x720:r=30:d={DUR}"
TONE = f"sine=f=440:d={DUR}"

# name -> (ffmpeg args after inputs, description)
VIDEOS: dict[str, tuple[list[str], str]] = {
    "steady.mp4": (["-f", "lavfi", "-i", SRC, "-f", "lavfi", "-i", TONE,
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"],
                   "steady 720p30 with audio"),
    "shaky.mp4": (["-f", "lavfi", "-i", f"testsrc2=s=1440x810:r=30:d={DUR}",
                   "-vf", "crop=1280:720:x='80+60*(random(0)-0.5)':y='45+40*(random(1)-0.5)'",
                   "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"],
                  "high-frequency random jitter"),
    "blurry.mp4": (["-f", "lavfi", "-i", SRC, "-vf", "gblur=sigma=8",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"],
                   "heavy gaussian blur"),
    "dark_pocket.mp4": (["-f", "lavfi", "-i", f"color=c=0x0a0a0a:s=1280x720:r=30:d={DUR}",
                         "-f", "lavfi", "-i", f"anoisesrc=d={DUR}:a=0.05",
                         "-vf", "noise=alls=6:allf=t", "-c:v", "libx264", "-preset", "ultrafast",
                         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"],
                        "near-black noisy frames + rustle"),
    "portrait.mp4": (["-f", "lavfi", "-i", f"testsrc2=s=720x1280:r=30:d={DUR}",
                      "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"],
                     "9:16 portrait"),
    "vfr.mkv": (["-f", "lavfi", "-i", f"testsrc2=s=1280x720:r=60:d={DUR}",
                 "-vf", r"select='not(mod(n\,3))+lt(random(0)\,0.35)'", "-fps_mode", "vfr",
                 "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"],
                "variable frame rate (irregular frame drops)"),
    "hlg_hdr.mov": (["-f", "lavfi", "-i", SRC, "-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc",
                     "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error",
                     "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1"],
                    "10-bit HLG HDR"),
}


def _detailed_image(w: int, h: int, seed: int = 0) -> Image.Image:
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    base = 127 + 60 * np.sin(x / 37.0) * np.cos(y / 53.0)
    rings = 40 * np.sin(np.hypot(x - w * 0.3, y - h * 0.6) / 9.0)
    noise = rng.normal(0, 6, (h, w))
    lum = np.clip(base + rings + noise, 0, 255)
    rgb = np.stack([lum, np.roll(lum, 7, axis=1), 255 - lum], axis=-1).astype(np.uint8)
    return Image.fromarray(rgb)


def make_images(out: Path) -> None:
    import pillow_heif

    pillow_heif.register_heif_opener()
    big = _detailed_image(4000, 3000, seed=1)
    big.save(out / "detail_12mp.jpg", quality=92)
    base = _detailed_image(1600, 1200, seed=2)
    for i in range(3):  # near-identical burst: tiny shift + noise
        arr = np.asarray(base).astype(np.int16)
        arr = np.roll(arr, i * 2, axis=1) + np.random.default_rng(10 + i).integers(-3, 4, arr.shape)
        Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(out / f"burst_{i + 1}.jpg", quality=90)
    from PIL import ImageFilter

    base.filter(ImageFilter.GaussianBlur(10)).save(out / "blurry_photo.jpg", quality=90)
    # Stored landscape, EXIF Orientation=6 (rotate 90 CW on display) -> displays as portrait.
    exif = Image.Exif()
    exif[0x0112] = 6
    _detailed_image(1600, 1200, seed=3).save(out / "rotated_exif.jpg", quality=90, exif=exif)
    _detailed_image(1600, 1200, seed=4).save(out / "phone.heic", quality=85)
    _detailed_image(640, 480, seed=5).save(out / "tiny.png")


def make_all(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    for name, (args, _desc) in VIDEOS.items():
        target = out / name
        if not target.exists():
            ffmpeg([*args, target])
    if not (out / "detail_12mp.jpg").exists():
        make_images(out)
    (out / "notes.txt").write_text("not media; must be ignored by scan\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    print(make_all(Path(sys.argv[1] if len(sys.argv) > 1 else "out/fixtures")))
