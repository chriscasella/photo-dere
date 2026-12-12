"""XMP sidecar files: the archive's metadata, outside the database.

Each original gets <sha256>.xmp next to it in the vault. Standard fields
(Dublin Core, Photoshop, IPTC) are readable by Lightroom, digiKam, ExifTool
and friends; the fpa: namespace keeps what standards can't express (fuzzy
date text and range, provenance). The original image file is never touched."""

from __future__ import annotations

import logging
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .archive import Archive
from .fuzzydate import parse as parse_date

log = logging.getLogger(__name__)

NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "dc": "http://purl.org/dc/elements/1.1/",
    "xmp": "http://ns.adobe.com/xap/1.0/",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/",
    "Iptc4xmpCore": "http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/",
    "Iptc4xmpExt": "http://iptc.org/std/Iptc4xmpExt/2008-02-29/",
    "exif": "http://ns.adobe.com/exif/1.0/",
    "fpa": "http://ns.family-photo-archive.app/1.0/",
}
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

for _prefix, _uri in NS.items():
    ET.register_namespace(_prefix, _uri)


def _q(name: str) -> str:
    prefix, local = name.split(":")
    return f"{{{NS[prefix]}}}{local}"


def _simple(parent: ET.Element, name: str, value: Any) -> None:
    if value not in (None, ""):
        ET.SubElement(parent, _q(name)).text = str(value)


def _lang_alt(parent: ET.Element, name: str, value: str) -> None:
    if value:
        alt = ET.SubElement(ET.SubElement(parent, _q(name)), _q("rdf:Alt"))
        li = ET.SubElement(alt, _q("rdf:li"))
        li.set(XML_LANG, "x-default")
        li.text = value


def _bag(parent: ET.Element, name: str, values: list[str]) -> None:
    if values:
        bag = ET.SubElement(ET.SubElement(parent, _q(name)), _q("rdf:Bag"))
        for v in values:
            ET.SubElement(bag, _q("rdf:li")).text = v


def gps_coordinate(value: float, positive: str, negative: str) -> str:
    """XMP GPS form: degrees,minutes with decimals and N/S/E/W, e.g. "41,28.6155N"."""
    ref = positive if value >= 0 else negative
    value = abs(value)
    degrees = int(value)
    return f"{degrees},{(value - degrees) * 60:.4f}{ref}"


def build_xmp(
    photo: dict[str, Any], people: list[str], tags: list[str], extra: dict[str, Any] | None = None
) -> bytes:
    root = ET.Element(_q("x:xmpmeta"))
    root.set(_q("x:xmptk"), f"Family Photo Archive {__version__}")
    rdf = ET.SubElement(root, _q("rdf:RDF"))
    d = ET.SubElement(rdf, _q("rdf:Description"))
    d.set(_q("rdf:about"), "")

    fd = parse_date(photo.get("fuzzy_date_display") or "")

    _lang_alt(d, "dc:title", photo.get("title") or "")
    _lang_alt(d, "dc:description", photo.get("description") or "")
    _bag(d, "dc:subject", tags)
    _simple(d, "photoshop:DateCreated", fd.xmp_date())
    _simple(d, "Iptc4xmpCore:Location", photo.get("location"))
    _bag(d, "Iptc4xmpExt:PersonInImage", people)
    if photo.get("place_lat") is not None and photo.get("place_lon") is not None:
        _simple(d, "exif:GPSLatitude", gps_coordinate(photo["place_lat"], "N", "S"))
        _simple(d, "exif:GPSLongitude", gps_coordinate(photo["place_lon"], "E", "W"))
        _simple(d, "fpa:PlacePrecision", photo.get("place_precision"))
    _simple(d, "xmp:MetadataDate", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    _simple(d, "xmp:CreatorTool", f"Family Photo Archive {__version__}")

    _simple(d, "fpa:DateText", fd.display)
    _simple(d, "fpa:DateStart", fd.start.isoformat() if fd.start else None)
    _simple(d, "fpa:DateEnd", fd.end.isoformat() if fd.end else None)
    _simple(d, "fpa:DatePrecision", fd.precision if fd.start else None)
    _simple(d, "fpa:DateSource", photo.get("date_source"))
    _simple(d, "fpa:NeedsInfo", "True" if photo.get("needs_info") else None)
    _simple(d, "fpa:OriginalFilename", photo.get("original_filename"))
    _simple(d, "fpa:SourceFolder", photo.get("source_folder"))
    _simple(d, "fpa:SHA256", photo.get("sha256"))
    for key, value in (extra or {}).items():
        _simple(d, f"fpa:{key}", value)

    ET.indent(root, space=" ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def sidecar_path(archive: Archive, original_rel: str) -> Path:
    return archive.path(original_rel).with_suffix(".xmp")


def write_sidecar(archive: Archive, photo: dict[str, Any], people: list[str], tags: list[str]) -> None:
    dest = sidecar_path(archive, photo["original_path"])
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(build_xmp(photo, people, tags))
    os.replace(tmp, dest)


def derivative_extra(deriv: dict[str, Any], photo: dict[str, Any]) -> dict[str, Any]:
    return {
        "DerivedFromSHA256": photo.get("sha256"),
        "Operation": deriv.get("operation_type"),
        "AIGenerated": "True" if deriv.get("is_ai_generated") else "False",
        "AIModel": deriv.get("model_name"),
        "EditParameters": deriv.get("parameters_json"),
    }


def embed_in_derivative(archive: Archive, deriv: dict[str, Any], photo: dict[str, Any],
                        people: list[str], tags: list[str]) -> None:
    from . import jpegmeta

    path = archive.path(deriv["file_path"])
    if path.suffix.lower() not in (".jpg", ".jpeg"):
        return
    extra = derivative_extra(deriv, photo)
    packet = build_xmp(photo, people, tags, extra)
    if len(packet) > 60_000:  # JPEG segment limit; the full story stays in the sidecar
        packet = build_xmp({**photo, "description": ""}, people, tags, extra)
    jpegmeta.write_xmp(path, packet)


def write_sidecars(archive: Archive, photo_ids: list[int]) -> int:
    """Write the metadata outside the database for the given photos: the
    original's sidecar, and the copy embedded in each edited version.
    Returns how many files failed (each is logged)."""
    from .metadata import photo_lists  # avoid import cycle

    failures = 0
    with archive.db() as conn:
        for pid in photo_ids:
            row = conn.execute("SELECT * FROM photos WHERE id = ?", (pid,)).fetchone()
            if row is None:
                continue
            photo = dict(row)
            people, tags = photo_lists(conn, pid)
            try:
                write_sidecar(archive, photo, people, tags)
            except OSError:
                failures += 1
                log.exception("Could not write XMP sidecar for photo %s", pid)
            derivs = conn.execute(
                "SELECT * FROM derivatives WHERE photo_id = ? AND trashed_at IS NULL", (pid,)
            ).fetchall()
            for deriv in derivs:
                try:
                    embed_in_derivative(archive, dict(deriv), photo, people, tags)
                except (OSError, ValueError):
                    failures += 1
                    log.exception("Could not embed metadata in derivative %s", deriv["id"])
    return failures
