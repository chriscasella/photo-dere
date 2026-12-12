"""Replace the XMP block inside a JPEG without re-encoding the image.

JPEG files are a sequence of marker segments; XMP lives in an APP1 segment
that starts with the Adobe XMP namespace. We drop any existing XMP segment
and insert the new one after the leading APPn segments. Image data is
copied byte-for-byte."""

from __future__ import annotations

import os
from pathlib import Path

XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"
MAX_SEGMENT = 65533  # 2-byte length field includes itself
SOI, SOS = b"\xff\xd8", 0xDA


class NotAJpeg(ValueError):
    pass


def _segments(data: bytes):
    """Yield (marker, start, end) for header segments up to (excluding) SOS."""
    if not data.startswith(SOI):
        raise NotAJpeg("Not a JPEG file")
    i = 2
    while i < len(data):
        if data[i] != 0xFF:
            raise NotAJpeg("Corrupt JPEG header")
        while data[i] == 0xFF:  # fill bytes
            i += 1
        marker = data[i]
        i += 1
        if marker == SOS:
            yield marker, i - 2, None
            return
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:  # markers without length
            yield marker, i - 2, i
            continue
        length = int.from_bytes(data[i : i + 2], "big")
        yield marker, i - 2, i + length
        i += length
    raise NotAJpeg("JPEG has no image data")


def xmp_segment(xmp: bytes) -> bytes:
    payload = XMP_HEADER + xmp
    if len(payload) + 2 > MAX_SEGMENT:
        raise ValueError("XMP too large for a single JPEG segment")
    return b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload


def with_xmp(data: bytes, xmp: bytes) -> bytes:
    out = bytearray(SOI)
    inserted = False
    new_segment = xmp_segment(xmp)
    for marker, start, end in _segments(data):
        is_app = 0xE0 <= marker <= 0xEF
        if not inserted and not is_app:
            out += new_segment
            inserted = True
        if end is None:  # SOS: copy everything from here on unchanged
            out += data[start:]
            break
        if marker == 0xE1 and data[start + 4 : start + 4 + len(XMP_HEADER)] == XMP_HEADER:
            continue  # old XMP
        out += data[start:end]
    return bytes(out)


def write_xmp(path: Path, xmp: bytes) -> None:
    data = path.read_bytes()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(with_xmp(data, xmp))
    os.replace(tmp, path)


def read_xmp(path: Path) -> bytes | None:
    data = path.read_bytes()
    for marker, start, end in _segments(data):
        if end is None:
            return None
        if marker == 0xE1 and data[start + 4 : start + 4 + len(XMP_HEADER)] == XMP_HEADER:
            return data[start + 4 + len(XMP_HEADER) : end]
    return None


EXIF_HEADER = b"Exif\x00\x00"


def with_exif(data: bytes, exif: bytes) -> bytes:
    """Replace the EXIF block (`exif` starts with b'Exif\\0\\0', as Pillow's
    Exif.tobytes() gives it). Placed right after any JFIF/APP0 header, where
    readers expect it. Image data is copied byte-for-byte."""
    if not exif.startswith(EXIF_HEADER):
        raise ValueError("EXIF payload must start with the Exif header")
    if len(exif) + 2 > MAX_SEGMENT:
        raise ValueError("EXIF too large for a single JPEG segment")
    segment = b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif
    out = bytearray(SOI)
    inserted = False
    for marker, start, end in _segments(data):
        if not inserted and marker != 0xE0:
            out += segment
            inserted = True
        if end is None:
            out += data[start:]
            break
        if marker == 0xE1 and data[start + 4 : start + 4 + len(EXIF_HEADER)] == EXIF_HEADER:
            continue  # old EXIF
        out += data[start:end]
    return bytes(out)
