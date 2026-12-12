from __future__ import annotations

import os
import stat
from pathlib import Path

import numpy as np
import pytest
import tifffile
from PIL import Image


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_ARCHIVE_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("PHOTO_ARCHIVE_DEFAULT_ROOT", str(tmp_path / "default-location"))
    # AI packs: never the real folder, never the real graphics card or engine.
    monkeypatch.setenv("PHOTO_ARCHIVE_AI_DIR", str(tmp_path / "ai"))
    monkeypatch.setenv("PHOTO_ARCHIVE_FAKE_GPU", "nvidia:Test Card:12")
    monkeypatch.setenv("PHOTO_ARCHIVE_FAKE_RAM_GB", "64")
    monkeypatch.delenv("PHOTO_ARCHIVE_SD_CLI", raising=False)
    from app.ai import gpu

    gpu.detect.cache_clear()
    gpu.ram_gb.cache_clear()


@pytest.fixture
def archive(tmp_path):
    from app.archive import open_or_create

    return open_or_create(tmp_path / "Family Archive")


@pytest.fixture
def scans(tmp_path) -> Path:
    """A folder of assorted scan formats, including a nested folder,
    a duplicate, a non-image and a corrupt image."""
    root = tmp_path / "scans"
    (root / "Box 1").mkdir(parents=True)
    rng = np.random.default_rng(0)

    def noise(shape, dtype=np.uint8, high=256):
        return rng.integers(0, high, size=shape, dtype=dtype)

    Image.fromarray(noise((300, 400, 3))).save(root / "a.jpg", quality=90)
    Image.fromarray(noise((300, 400, 4)), "RGBA").save(root / "b.png")
    tifffile.imwrite(root / "Box 1" / "grey16.tif", noise((500, 300), np.uint16, 65536))
    tifffile.imwrite(root / "Box 1" / "rgb16.tiff", noise((200, 260, 3), np.uint16, 65536), photometric="rgb")
    Image.fromarray(noise((100, 100), np.uint8), "L").convert("CMYK").save(root / "Box 1" / "cmyk.jpg")

    # EXIF-rotated JPEG (orientation 6 = rotate 90 CW): stored 400x300, displays 300x400.
    img = Image.fromarray(noise((300, 400, 3)))
    exif = img.getexif()
    exif[0x0112] = 6
    img.save(root / "rotated.jpg", exif=exif)

    (root / "copy-of-a.jpg").write_bytes((root / "a.jpg").read_bytes())
    (root / "notes.txt").write_text("not a photo")
    (root / "broken.jpg").write_bytes(b"\xff\xd8\xff\xe0 definitely not a jpeg")
    return root


def is_readonly(path: Path) -> bool:
    return not (os.stat(path).st_mode & stat.S_IWRITE)
