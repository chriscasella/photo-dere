"""What graphics card this computer has, for choosing an AI engine and
telling people roughly how long the big AI tools will take."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)

NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW


@dataclass(frozen=True)
class Gpu:
    vendor: str          # "nvidia", "amd", "intel" or "none"
    name: str
    vram_gb: float | None  # known reliably for NVIDIA only

    def as_dict(self) -> dict:
        return asdict(self)


def _run(cmd: list[str], timeout: float = 8) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
        return out.stdout if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _nvidia() -> Gpu | None:
    exe = shutil.which("nvidia-smi") or str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe")
    if not Path(exe).is_file():
        return None
    out = _run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    best: Gpu | None = None
    for line in out.splitlines():
        name, _, mem = line.partition(",")
        try:
            gpu = Gpu("nvidia", name.strip(), round(float(mem) / 1024, 1))
        except ValueError:
            continue
        if best is None or (gpu.vram_gb or 0) > (best.vram_gb or 0):
            best = gpu
    return best


def _other() -> Gpu:
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                "(Get-CimInstance Win32_VideoController).Name"])
    names = [n.strip() for n in out.splitlines() if n.strip()]
    for vendor, words in (("amd", ("amd", "radeon")), ("intel", ("intel", "arc"))):
        for n in names:
            if any(w in n.lower() for w in words):
                return Gpu(vendor, n, None)
    return Gpu("none", names[0] if names else "", None)


@lru_cache(maxsize=1)
def detect() -> Gpu:
    fake = os.environ.get("PHOTO_ARCHIVE_FAKE_GPU")  # tests: "nvidia:Test Card:12"
    if fake:
        vendor, name, vram = (fake.split(":") + ["", ""])[:3]
        return Gpu(vendor, name, float(vram) if vram else None)
    try:
        return _nvidia() or _other()
    except Exception:
        log.exception("Couldn't identify the graphics card")
        return Gpu("none", "", None)


@lru_cache(maxsize=1)
def ram_gb() -> float:
    fake = os.environ.get("PHOTO_ARCHIVE_FAKE_RAM_GB")
    if fake:
        return float(fake)
    if os.name != "nt":
        return float(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")) / 2**30
    import ctypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0.0
    return round(status.ullTotalPhys / 2**30, 1)


def engine_variant(gpu: Gpu) -> str:
    """Which build of the AI engine suits this computer."""
    if gpu.vendor == "nvidia":
        return "cuda"
    if gpu.vendor in ("amd", "intel"):
        return "vulkan"
    return "cpu"


def estimate_seconds(gpu: Gpu) -> int:
    """A first guess at one photo with the restoration pack, until it has
    actually run once on this computer. Measured: RTX 3080 12 GB, 55 s."""
    if gpu.vendor == "nvidia":
        vram = gpu.vram_gb or 0
        return 60 if vram >= 12 else 120 if vram >= 8 else 300
    if gpu.vendor in ("amd", "intel"):
        return 300
    return 1800
