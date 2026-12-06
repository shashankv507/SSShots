"""Generate small synthetic media that exercise each ingest edge case.

Videos are crops of one photo-like texture, so camera motion is known exactly:
static (steady), linear 60 px/s (smooth pan) or random per-frame offsets (shake).
Nothing here is committed; tests build it into a temp folder once per session.
Run directly to inspect: `uv run python tests/fixtures/make.py out/fixtures`.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from ssshots.core.ffmpeg import ffmpeg

DUR = "4"
X264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]


def textured_image(w: int, h: int, seed: int) -> Image.Image:
    """Photo-like content: smooth seeded gradients plus many sharp shapes, lines and text."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    fx, fy, cx, cy = rng.uniform(40, 160), rng.uniform(40, 160), rng.uniform(0, w), rng.uniform(0, h)
    base = 120 + 50 * np.sin(x / fx + rng.uniform(0, 6)) * np.cos(y / fy) + 30 * np.sin(np.hypot(x - cx, y - cy) / 60)
    rgb = np.stack([base, np.roll(base, int(rng.integers(5, 50)), axis=1), 255 - base], -1)
    im = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)
    for _ in range(int(w * h / 6000)):
        x0, y0 = int(rng.integers(0, w)), int(rng.integers(0, h))
        s = int(rng.integers(6, max(8, min(w, h) // 12)))
        col = tuple(int(c) for c in rng.integers(0, 256, 3))
        kind = rng.integers(0, 4)
        if kind == 0:
            d.rectangle([x0, y0, x0 + s, y0 + int(s * rng.uniform(0.3, 1.5))], outline=col, width=2)
        elif kind == 1:
            d.ellipse([x0, y0, x0 + s, y0 + s], fill=col)
        elif kind == 2:
            d.line([x0, y0, x0 + int(rng.integers(-s, s)), y0 + int(rng.integers(-s, s))], fill=col, width=2)
        else:
            d.text((x0, y0), "SSShots"[: int(rng.integers(2, 8))], fill=col)
    grain = rng.normal(0, 3, (h, w, 1))
    return Image.fromarray(np.clip(np.asarray(im, np.float32) + grain, 0, 255).astype(np.uint8))


def _loop(tex: Path, fps: int = 30) -> list[str | Path]:
    return ["-loop", "1", "-framerate", str(fps), "-t", DUR, "-i", tex]


def _graph(crop: str, post: str = "", fps: int = 30) -> list[str]:
    """Crop the texture (camera), overlay a moving yellow square (subject), then `post` filters."""
    graph = (f"[0:v]{crop}[bg];color=c=yellow:s=90x90:r={fps}:d={DUR}[box];"
             f"[bg][box]overlay=x='300+120*t':y=300:shortest=1{',' + post if post else ''}[v]")
    return ["-filter_complex", graph, "-map", "[v]"]


def videos(tex: Path) -> dict[str, list[str | Path]]:
    tone = ["-f", "lavfi", "-i", f"sine=f=440:d={DUR}"]
    still = "crop=1280:720:400:200"
    grain = "noise=alls=3:allf=t"
    return {
        "steady.mp4": [*_loop(tex), *tone, *_graph(still, grain), "-map", "1:a", *X264, "-c:a", "aac",
                       "-shortest", "-metadata", "creation_time=2024-05-01T05:00:00Z"],
        "smooth_pan.mp4": [*_loop(tex), *_graph("crop=1280:720:x='200+60*t':y=200"), *X264],
        # +-160 / +-100 px of random shake: twice the stabiliser's crop margin (12%: 77 / 43 px), so it stays shaky
        # (at +-80 / +-50 px it is stabilised and kept)
        "shaky.mp4": [*_loop(tex), "-vf", "crop=1280:720:x='400+160*(random(0)-0.5)*2':y='200+100*(random(1)-0.5)*2'",
                      *X264],
        "blurry.mp4": [*_loop(tex), *_graph(still, f"{grain},gblur=sigma=8"), *X264],
        "portrait.mp4": [*_loop(tex), *_graph("crop=720:1280:600:20"), *X264],
        "vfr.mkv": [*_loop(tex, 60), *_graph(still, f"{grain},select='not(mod(n\\,3))+lt(random(0)\\,0.35)'", 60),
                    "-fps_mode", "vfr", *X264],
        "hlg_hdr.mov": [*_loop(tex), *_graph(still, f"{grain},format=yuv420p10le,"
                                              "setparams=color_primaries=bt2020:color_trc=arib-std-b67:"
                                              "colorspace=bt2020nc"),
                        "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error",
                        "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1"],
        "dark_pocket.mp4": ["-f", "lavfi", "-i", f"color=c=0x0a0a0a:s=1280x720:r=30:d={DUR}",
                            "-f", "lavfi", "-i", f"anoisesrc=d={DUR}:a=0.05", "-vf", "noise=alls=6:allf=t",
                            *X264, "-c:a", "aac", "-shortest"],
        "two_shots.mp4": ["-loop", "1", "-framerate", "30", "-t", "6", "-i", tex, "-filter_complex",
                          "[0:v]split[a][b];[a]crop=1280:720:400:200,trim=0:3,setpts=PTS-STARTPTS[a1];"
                          "[b]crop=1280:720:800:600,hue=h=140:s=1.6,trim=0:3,setpts=PTS-STARTPTS[b1];"
                          "[a1][b1]concat=n=2:v=1[v]", "-map", "[v]", *X264],
    }


def make_images(out: Path) -> None:
    import pillow_heif

    pillow_heif.register_heif_opener()
    textured_image(4000, 3000, seed=1).save(out / "detail_12mp.jpg", quality=92)
    base = textured_image(1600, 1200, seed=2)
    rng = np.random.default_rng(10)
    for i in range(3):  # near-identical burst: tiny shift + sensor noise
        arr = np.roll(np.asarray(base).astype(np.int16), i * 2, axis=1) + rng.integers(-3, 4, (1200, 1600, 3))
        Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(out / f"burst_{i + 1}.jpg", quality=90)
    textured_image(1600, 1200, seed=3).filter(ImageFilter.GaussianBlur(6)).save(out / "blurry_photo.jpg", quality=90)
    exif = Image.Exif()
    exif[0x0112] = 6  # stored landscape, displayed portrait (rotate 90 CW)
    exif_ifd = exif.get_ifd(0x8769)
    exif_ifd[0x9003] = "2024:05:01 10:20:30"  # DateTimeOriginal (local)
    exif_ifd[0x9011] = "+05:30"  # OffsetTimeOriginal
    textured_image(1600, 1200, seed=4).save(out / "rotated_exif.jpg", quality=90, exif=exif)
    textured_image(1600, 1200, seed=5).save(out / "phone.heic", quality=85)
    textured_image(640, 480, seed=6).save(out / "tiny.png")


def _atomic_ffmpeg(args: list, target: Path) -> None:
    """Write to a temp name and rename on success, so a failed run never leaves a broken file."""
    tmp = target.parent / f".part{target.suffix}"
    try:
        ffmpeg([*args, tmp])
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def make_all(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    tex = out.parent / f"{out.name}_texture.png"  # outside the media folder so scans don't see it
    if not tex.exists():
        textured_image(2200, 1500, seed=0).save(tex)
    for name, args in videos(tex).items():
        target = out / name
        if not target.exists():
            _atomic_ffmpeg(args, target)
    rotated = out / "rotated_meta.mp4"  # phone-style: landscape pixels + display-matrix rotation
    if not rotated.exists():
        _atomic_ffmpeg(["-display_rotation", "90", "-i", out / "steady.mp4", "-c", "copy"], rotated)
    if not (out / "detail_12mp.jpg").exists():
        make_images(out)
    (out / "notes.txt").write_text("not media; must be ignored by scan\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    print(make_all(Path(sys.argv[1] if len(sys.argv) > 1 else "out/fixtures")))
