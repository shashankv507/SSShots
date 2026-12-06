"""Image decoding: HEIC support, EXIF orientation, and colour management to sRGB."""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageCms, ImageOps

Image.MAX_IMAGE_PIXELS = 300_000_000  # 50 MP+ camera files are legitimate input


@lru_cache(maxsize=1)
def register_heif() -> None:
    import pillow_heif

    pillow_heif.register_heif_opener()


@lru_cache(maxsize=1)
def _srgb() -> ImageCms.ImageCmsProfile:
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))


def to_srgb(im: Image.Image) -> Image.Image:
    """Convert using the embedded ICC profile (e.g. iPhone Display P3) when present."""
    icc = im.info.get("icc_profile")
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGB")
    if icc:
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            im = ImageCms.profileToProfile(im.convert("RGB"), src, _srgb(), outputMode="RGB")
        except (ImageCms.PyCMSError, OSError):
            pass  # broken profile: fall back to treating pixels as sRGB
    return im.convert("RGB")


def open_display_rgb(path: Path, max_side: int | None = None, turn: int = 0) -> Image.Image:
    """Decode to display orientation, sRGB, RGB; downscale (Lanczos) so the long side <= max_side.
    `turn`: a further clockwise turn (0/90/180/270) for a photo stored sideways without an orientation tag."""
    register_heif()
    with Image.open(path) as im:
        if max_side and im.format == "JPEG":
            im.draft("RGB", (max_side, max_side))  # DCT-domain downscale: much faster for big JPEGs
        im.load()
        icc = im.info.get("icc_profile")
        im = ImageOps.exif_transpose(im)
        if icc:
            im.info["icc_profile"] = icc
        im = to_srgb(im)
    if turn % 360:
        im = im.rotate(-(turn % 360), expand=True)  # PIL turns anticlockwise
    if max_side and max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return im
