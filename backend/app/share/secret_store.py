"""Keeps the Cloudflare token on this computer only, locked to this Windows
user with DPAPI (the same protection Windows uses for saved passwords).

It lives in the app's data folder, not in the archive, so it never goes into
a backup or travels with the archive to another computer. There, the person
pastes the token again."""

from __future__ import annotations

import base64
import ctypes
import os
import sys
from pathlib import Path

from ..paths import user_data_dir

ENTROPY = b"FamilyPhotoArchive/share-token/1"


TOKEN = "share-token"


def secret_path(name: str = TOKEN) -> Path:
    return user_data_dir() / f"{name}.bin"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _Blob:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(_blob(data)), None, ctypes.byref(_blob(ENTROPY)), None, None, 0x1, ctypes.byref(out))  # UI_FORBIDDEN
    if not ok:
        raise OSError("Windows couldn't unlock the saved Cloudflare token.")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _protect(data: bytes) -> bytes:
    if sys.platform == "win32":
        return b"dpapi:" + _dpapi(data, True)
    return b"plain:" + base64.b64encode(data)  # development on other systems only


def _unprotect(data: bytes) -> bytes:
    if data.startswith(b"dpapi:"):
        return _dpapi(data[6:], False)
    if data.startswith(b"plain:"):
        return base64.b64decode(data[6:])
    raise OSError("The saved Cloudflare token isn't readable.")


def save(token: str, name: str = TOKEN) -> None:
    path = secret_path(name)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(_protect(token.strip().encode()))
    os.replace(tmp, path)


def load(name: str = TOKEN) -> str | None:
    try:
        return _unprotect(secret_path(name).read_bytes()).decode()
    except FileNotFoundError:
        return None
    except OSError:
        return None


def forget(name: str = TOKEN) -> None:
    secret_path(name).unlink(missing_ok=True)
