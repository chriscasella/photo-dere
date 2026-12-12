"""Locations of app resources and per-user app data (never the archive itself)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Family Photo Archive"
APP_DIR_NAME = "FamilyPhotoArchive"

_CLOUD_SYNC_MARKERS = ("onedrive", "dropbox", "google drive", "icloud")


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Root holding bundled resources (frontend build, tools, models)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parents[2]  # repo root in development


def frontend_dist() -> Path:
    return resource_dir() / "frontend" / "dist"


def migrations_dir() -> Path:
    return Path(__file__).resolve().parent / "migrations"


def geodata_dir() -> Path:
    """Offline map shapes and place names (built by scripts/build_geodata.py)."""
    return Path(__file__).resolve().parent / "geodata"


def user_data_dir() -> Path:
    """Per-user app settings and logs (%APPDATA%\\FamilyPhotoArchive)."""
    override = os.environ.get("PHOTO_ARCHIVE_DATA_DIR")
    if override:
        path = Path(override)
    else:
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _known_folder(guid: str) -> Path | None:
    """Resolve a Windows known folder (honours redirection). None if unavailable."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        import uuid

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        u = uuid.UUID(guid)
        g = GUID(u.time_low, u.time_mid, u.time_hi_version,
                 (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))
        out = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32
        if shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) != 0:
            return None
        try:
            return Path(out.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except Exception:
        return None


FOLDERID_PICTURES = "33E28130-4E1E-4676-835A-98395C3BC3BB"


def looks_cloud_synced(path: str | Path) -> bool:
    lowered = str(path).lower()
    return any(marker in lowered for marker in _CLOUD_SYNC_MARKERS)


def default_archive_root() -> Path:
    """Suggested archive location: Pictures\\Family Archive, unless Pictures is
    cloud-synced (OneDrive offloading would break a local vault), in which case
    the user's home folder is used. PHOTO_ARCHIVE_DEFAULT_ROOT overrides it
    (tests and UI tours use this so they can never touch a real location)."""
    override = os.environ.get("PHOTO_ARCHIVE_DEFAULT_ROOT")
    if override:
        return Path(override)
    pictures = _known_folder(FOLDERID_PICTURES) or Path.home() / "Pictures"
    if looks_cloud_synced(pictures):
        return Path.home() / "Family Archive"
    return pictures / "Family Archive"
