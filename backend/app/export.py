"""Export photos as ordinary full-size JPEGs that any computer, phone or photo
website can open, with the family's details embedded:

* XMP (title, story, people, keywords, place, fuzzy date): read by Lightroom,
  digiKam, Apple Photos, Google Photos and most photo software;
* the Windows-specific EXIF fields (Title, Comments, Tags) that File
  Explorer shows, plus "Date taken" when the date is known to the year.

File names are readable: "1952-06 Lake house - Grandma and Joe.jpg".
AI-made versions are never passed off as photographs: their names end with
"(AI colorized)", and their comments and XMP say so.

JPEG sources are not re-compressed: the image data is copied byte-for-byte
and only the metadata blocks are replaced."""

from __future__ import annotations

import io
import logging
import os
import re
from pathlib import Path
from typing import Any

from PIL import Image

from . import imaging, jpegmeta, versions, xmp
from .archive import Archive
from .fuzzydate import parse as parse_date
from .jobs import JobContext, handler
from .metadata import photo_lists

log = logging.getLogger(__name__)

AI_SUFFIX = {"colorize": "AI colorized", "restore": "AI restored", "cleanup": "AI cleaned up", "upscale": "AI enlarged"}
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
MAX_NAME = 120

# EXIF tags
IMAGE_DESCRIPTION, ARTIST, ORIENTATION, EXIF_IFD, DATE_TAKEN = 0x010E, 0x013B, 0x0112, 0x8769, 0x9003
XP_TITLE, XP_COMMENT, XP_KEYWORDS, XP_SUBJECT = 0x9C9B, 0x9C9C, 0x9C9E, 0x9C9F


def date_prefix(date_text: str | None) -> str:
    fd = parse_date(date_text or "")
    if fd.start is None or fd.end is None:
        return ""
    s, e = fd.start, fd.end
    if fd.circa:  # "circa 1948" is stored as 1946-1950; name it by the year given
        return f"c{(s.year + e.year) // 2}"
    if fd.precision == "day":
        text = s.isoformat()
    elif fd.precision == "month":
        text = f"{s.year}-{s.month:02d}"
    elif fd.precision in ("season", "year"):
        text = str(s.year)
    elif fd.precision == "decade":
        text = f"{s.year // 10 * 10}s"
    else:
        text = str(s.year) if s.year == e.year else f"{s.year}-{e.year}"
    return text


def _people_part(people: list[str]) -> str:
    if not people:
        return ""
    if len(people) == 1:
        return people[0]
    if len(people) <= 3:
        return ", ".join(people[:-1]) + " and " + people[-1]
    return f"{people[0]}, {people[1]} and others"


def clean_name(text: str) -> str:
    text = _INVALID.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip().rstrip(". ")
    return text


def file_stem(photo: dict[str, Any], people: list[str], ai_operation: str | None) -> str:
    title = photo.get("title") or Path(photo.get("original_filename") or "photo").stem
    parts = [p for p in (date_prefix(photo.get("fuzzy_date_display")), clean_name(title)) if p]
    stem = " ".join(parts)
    who = clean_name(_people_part(people))
    if who and who.lower() not in stem.lower():
        stem = f"{stem} - {who}"
    stem = clean_name(stem)[:MAX_NAME].rstrip(" .-,") or "Photo"
    if stem.lower() in _RESERVED:
        stem = f"{stem} photo"
    if ai_operation:
        stem += f" ({AI_SUFFIX.get(ai_operation, 'AI')})"
    return stem


def unique_path(folder: Path, stem: str, ext: str = ".jpg") -> Path:
    candidate = folder / f"{stem}{ext}"
    n = 2
    while candidate.exists():
        candidate = folder / f"{stem} ({n}){ext}"
        n += 1
    return candidate


def _xp(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\x00\x00"


def build_exif(base: Image.Exif, photo: dict[str, Any], people: list[str], tags: list[str],
               ai_note: str | None, upright: bool) -> bytes:
    exif = base
    if upright:
        exif.pop(ORIENTATION, None)
    for tag in (IMAGE_DESCRIPTION, XP_TITLE, XP_COMMENT, XP_KEYWORDS, XP_SUBJECT):
        exif.pop(tag, None)
    title = photo.get("title") or ""
    story = photo.get("description") or ""
    comment = "\n\n".join(x for x in (story, ai_note) if x)
    if title:
        exif[XP_TITLE] = _xp(title)
        if title.isascii():
            exif[IMAGE_DESCRIPTION] = title
    if comment:
        exif[XP_COMMENT] = _xp(comment)
    keywords = list(dict.fromkeys([*people, *tags]))
    if keywords:
        exif[XP_KEYWORDS] = _xp(";".join(keywords))
    if photo.get("location"):
        exif[XP_SUBJECT] = _xp(photo["location"])
    fd = parse_date(photo.get("fuzzy_date_display") or "")
    ifd = exif.get_ifd(EXIF_IFD)
    ifd.pop(DATE_TAKEN, None)
    # "Date taken" only when we know at least the year; a decade guess would
    # pin the photo to a made-up year in every photo app.
    if fd.start and fd.precision in ("day", "month", "season", "year"):
        ifd[DATE_TAKEN] = fd.start.strftime("%Y:%m:%d 00:00:00")
    return exif.tobytes()


def export_one(archive: Archive, photo_id: int, version_choice: str, folder: Path) -> Path:
    with archive.db() as conn:
        row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        if row is None:
            raise versions.VersionNotFound(photo_id)
        photo = dict(row)
        people, tags = photo_lists(conn, photo_id)
        version_id = versions.primary_version(row) if version_choice == "shown" else versions.ORIGINAL
        deriv = dict(versions.get_derivative(conn, photo_id, version_id)) if version_id else None
        src = versions.source_file(archive, conn, row, version_id)

    ai_op = deriv["operation_type"] if deriv and deriv["is_ai_generated"] else None
    ai_note = None
    if ai_op:
        ai_note = (f"This picture was {AI_SUFFIX.get(ai_op, 'made by AI').removeprefix('AI ')} by a computer "
                   f"({deriv['model_name']}). Its colours and details are a guess, not the original photograph.")
    extra = xmp.derivative_extra(deriv, photo) if deriv else {"DerivedFromSHA256": photo["sha256"], "Operation": "original"}
    packet = xmp.build_xmp(photo, people, tags, extra)
    if len(packet) > 60_000:
        packet = xmp.build_xmp({**photo, "description": ""}, people, tags, extra)

    dest = unique_path(folder, file_stem(photo, people, ai_op))
    tmp = dest.with_name(dest.name + ".partial")
    try:
        data = src.read_bytes() if src.suffix.lower() in (".jpg", ".jpeg") else None
        if data is not None:
            try:
                with Image.open(io.BytesIO(data)) as im:
                    base_exif = im.getexif()
                out = jpegmeta.with_exif(jpegmeta.with_xmp(data, packet),
                                         build_exif(base_exif, photo, people, tags, ai_note, upright=False))
                tmp.write_bytes(out)
            except (jpegmeta.NotAJpeg, ValueError, OSError):
                data = None  # unusual JPEG: fall back to re-encoding
        if data is None:
            img, _ = imaging.load_rgb(src)
            exif_bytes = build_exif(Image.Exif(), photo, people, tags, ai_note, upright=True)
            img.save(tmp, format="JPEG", quality=95, subsampling=0, optimize=True, exif=exif_bytes, xmp=packet)
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return dest


@handler("export")
def run_export(ctx: JobContext) -> dict:
    archive = ctx.archive
    ids = [int(i) for i in ctx.params["photo_ids"]]
    folder = Path(ctx.params["folder"])
    choice = "original" if ctx.params.get("version") == "original" else "shown"
    folder.mkdir(parents=True, exist_ok=True)
    exported, failures = 0, []
    for i, pid in enumerate(ids, 1):
        ctx.raise_if_cancelled()
        ctx.progress((i - 1) / max(1, len(ids)), f"Exporting photo {i:,} of {len(ids):,}…")
        try:
            export_one(archive, pid, choice, folder)
            exported += 1
        except Exception as e:
            log.exception("Export of photo %s failed", pid)
            failures.append({"photo_id": pid, "error": str(e)})
            if isinstance(e, OSError) and getattr(e, "winerror", None) in (39, 112):
                break  # destination full: no point continuing
    ctx.progress(1.0, "Export complete", force=True)
    return {"exported": exported, "failed": len(failures), "failures": failures[:50], "folder": str(folder)}
