"""Image decoding and display-size cache generation.

Scans arrive in many shapes: 8/16-bit greyscale or RGB TIFFs, CMYK, PNGs
with alpha, EXIF-rotated JPEGs. Everything is normalized to 8-bit RGB for
previews; originals are never touched here."""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

# Flatbed scans at 1200 dpi easily exceed Pillow's default bomb guard.
Image.MAX_IMAGE_PIXELS = 1_500_000_000

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".tif", ".tiff", ".png", ".bmp", ".webp"}
TIFF_EXTENSIONS = {".tif", ".tiff"}

PREVIEW_SIZE = 2048
THUMB_SIZE = 512

_EXIF_ORIENTATION = 0x0112


class UnreadableImageError(Exception):
    pass


@dataclass(frozen=True)
class ImageInfo:
    width: int
    height: int


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def _to_uint8(arr: np.ndarray) -> np.ndarray:
    if arr.dtype == np.uint8:
        return arr
    if np.issubdtype(arr.dtype, np.floating):
        peak = float(np.nanmax(arr)) if arr.size else 1.0
        scale = 1.0 if peak <= 1.0 else peak
        return np.clip(np.nan_to_num(arr) * (255.0 / scale), 0, 255).astype(np.uint8)
    peak = int(arr.max()) if arr.size else 0
    if peak <= 255:
        return arr.astype(np.uint8)
    # Some scanners write 12-bit data into 16-bit containers.
    full_scale = 4095 if peak <= 4095 else 65535
    return (arr.astype(np.uint32) * 255 // full_scale).astype(np.uint8)


def _array_to_rgb(arr: np.ndarray) -> Image.Image:
    if arr.ndim == 3 and arr.shape[0] in (3, 4) and arr.shape[-1] not in (3, 4):
        arr = np.moveaxis(arr, 0, -1)  # planar -> interleaved
    arr = _to_uint8(arr)
    if arr.ndim == 2:
        return Image.fromarray(arr, "L").convert("RGB")
    if arr.ndim == 3 and arr.shape[-1] >= 3:
        return Image.fromarray(np.ascontiguousarray(arr[..., :3]), "RGB")
    if arr.ndim == 3 and arr.shape[-1] == 1:
        return Image.fromarray(arr[..., 0], "L").convert("RGB")
    raise UnreadableImageError(f"Unsupported image layout {arr.shape}")


def to_rgb8(im: Image.Image) -> Image.Image:
    mode = im.mode
    if mode.startswith("I;16") or mode in ("I", "F"):
        return _array_to_rgb(np.asarray(im))
    if mode in ("RGBA", "LA", "PA") or (mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if mode != "RGB":
        return im.convert("RGB")
    return im


def _open_with_tifffile(path: Path) -> tuple[Image.Image, ImageInfo]:
    import tifffile

    arr = tifffile.imread(path, key=0)
    img = _array_to_rgb(arr)
    return img, ImageInfo(img.width, img.height)


def load_rgb(path: Path, max_side: int | None = None) -> tuple[Image.Image, ImageInfo]:
    """Decode an image upright as 8-bit RGB. `max_side` lets JPEG decoding
    skip detail we'd throw away. Returned info is the full original size."""
    try:
        with Image.open(path) as im:
            width, height = im.size
            orientation = im.getexif().get(_EXIF_ORIENTATION, 1)
            if orientation in (5, 6, 7, 8):
                width, height = height, width
            if max_side and im.format == "JPEG":
                im.draft("RGB", (max_side, max_side))
            upright = ImageOps.exif_transpose(im)
            upright.load()
            return to_rgb8(upright), ImageInfo(width, height)
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as first_error:
        if path.suffix.lower() in TIFF_EXTENSIONS:
            try:
                return _open_with_tifffile(path)
            except Exception as e:
                raise UnreadableImageError(str(e)) from first_error
        raise UnreadableImageError(str(first_error)) from first_error


def _save_webp(img: Image.Image, dest: Path, quality: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    # A unique temporary name: a background job and an on-screen request may
    # build the same cached image at the same moment.
    tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        img.save(tmp, format="WEBP", quality=quality, method=4)
        try:
            os.replace(tmp, dest)
        except PermissionError:
            if not dest.exists():
                raise
            # The other writer won (Windows won't replace a file being read);
            # its copy is identical, so this one isn't needed.
    finally:
        tmp.unlink(missing_ok=True)


def build_display_cache(original: Path, preview_dest: Path, thumb_dest: Path) -> ImageInfo:
    """Write the ~2048px preview and ~512px thumbnail for an original."""
    img, info = load_rgb(original, max_side=PREVIEW_SIZE)
    preview = img.copy()
    preview.thumbnail((PREVIEW_SIZE, PREVIEW_SIZE), Image.Resampling.LANCZOS, reducing_gap=3.0)
    del img
    _save_webp(preview, preview_dest, quality=85)
    thumb = preview.copy()
    thumb.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
    _save_webp(thumb, thumb_dest, quality=80)
    return info
