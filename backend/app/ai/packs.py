"""Optional AI packs: big models fetched only when someone asks for them.

Nothing here touches the network unless a person chooses a pack on the
Settings page and confirms. Every file comes from a fixed address and is
checked against its published SHA-256 before it is used, so a damaged or
tampered download is never run. A pack can also be installed from a folder
(say, a USB stick with the files on it) with the same checks.

Layout of the AI folder:
    engine/<variant>/sd-cli.exe   stable-diffusion.cpp for this computer
    models/<file>                 model weights
    installed.json                what has been verified and installed
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import config, paths
from . import gpu as gpu_mod

log = logging.getLogger(__name__)

USER_AGENT = "FamilyPhotoArchive/0.1"
ALLOWED_HOSTS = ("https://huggingface.co/", "https://github.com/")
CHUNK = 1 << 20


@dataclass(frozen=True)
class PackFile:
    name: str
    url: str
    sha256: str
    size: int
    unzip_to: str | None = None   # zips are unpacked here (relative to the AI folder), then deleted

    @property
    def dest(self) -> str:
        return f"downloads/{self.name}" if self.unzip_to else f"models/{self.name}"


def _hf(repo: str, path: str, sha: str, size: int) -> PackFile:
    return PackFile(path.rsplit("/", 1)[-1], f"https://huggingface.co/{repo}/resolve/main/{path}", sha, size)


_SD = "https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1226-8dfbec8/"
ENGINE_VERSION = "master-1226-8dfbec8"
ENGINES: dict[str, list[PackFile]] = {
    "cuda": [
        PackFile("sd-master-8dfbec8-bin-win-cuda12-x64.zip", _SD + "sd-master-8dfbec8-bin-win-cuda12-x64.zip",
                 "60d7f3be0ecf7d7c38c59cb97b091315e94ddb6ae464af77c76b367225c84b2e", 441768465, "engine/cuda"),
        PackFile("cudart-sd-bin-win-cu12-x64.zip", _SD + "cudart-sd-bin-win-cu12-x64.zip",
                 "fe20366827d357c00797eebb58244dddab7fd9a348d70090c3871004c320f38d", 563452046, "engine/cuda"),
    ],
    "vulkan": [
        PackFile("sd-master-8dfbec8-bin-win-vulkan-x64.zip", _SD + "sd-master-8dfbec8-bin-win-vulkan-x64.zip",
                 "38932aa5a44f4bd5a5fe13f0193ee32e3e95e2bf90b7f817dbba83a19d73796a", 32653990, "engine/vulkan"),
    ],
    "cpu": [
        PackFile("sd-master-8dfbec8-bin-win-cpu-x64.zip", _SD + "sd-master-8dfbec8-bin-win-cpu-x64.zip",
                 "10b2fd96f97f7206dc4d42d6ce77a9861f96f1513c3141d258418ac63caf4c04", 20621722, "engine/cpu"),
    ],
}

_VAE = _hf("Comfy-Org/Qwen-Image_ComfyUI", "split_files/vae/qwen_image_vae.safetensors",
           "a70580f0213e67967ee9c95f05bb400e8fb08307e017a924bf3441223e023d1f", 253806246)
_VISION = _hf("mradermacher/Qwen2.5-VL-7B-Instruct-GGUF", "Qwen2.5-VL-7B-Instruct.mmproj-f16.gguf",
              "2f9b49529bf463c165223e21f10320655a74da61bb64bf7b9fa8b3892cc46926", 1354162912)
_LIGHTNING = _hf("lightx2v/Qwen-Image-Edit-2511-Lightning", "Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors",
                 "a9e81a58a78f260f67b337a6f615e8fa4cd3bc79847c77b7d61a581b789b1ba8", 849608296)


@dataclass(frozen=True)
class PackVariant:
    key: str
    title: str
    description: str
    diffusion: PackFile | None = None   # only the restoration pack's variants have these five
    llm: PackFile | None = None
    vision: PackFile = _VISION
    vae: PackFile = _VAE
    lora: PackFile = _LIGHTNING
    min_ram_gb: float = 0
    only: tuple[PackFile, ...] = ()     # other packs list their files here instead

    @property
    def files(self) -> list[PackFile]:
        if self.only:
            return list(self.only)
        return [f for f in (self.diffusion, self.llm, self.vision, self.vae, self.lora) if f is not None]


@dataclass(frozen=True)
class Pack:
    key: str
    title: str
    description: str
    license: str
    sources: list[str]
    variants: list[PackVariant] = field(default_factory=list)
    needs_engine: bool = True   # runs through stable-diffusion.cpp (or, if False, ONNX Runtime)


RESTORATION = Pack(
    key="restoration",
    title="Photo Restoration",
    description=("Restore, clean up, enhance and colorize photos with a large AI model "
                 "(Qwen-Image-Edit 2511). The results look much better than the built-in "
                 "colorizer, but it needs a lot of disk space and works best with a graphics card."),
    license="Apache-2.0 (models), MIT (stable-diffusion.cpp engine)",
    sources=["huggingface.co (Qwen, unsloth, mradermacher, lightx2v, Comfy-Org)",
             "github.com/leejet/stable-diffusion.cpp"],
    variants=[
        PackVariant(
            "standard", "Standard", "Best quality. Needs 32 GB of memory or more.",
            _hf("unsloth/Qwen-Image-Edit-2511-GGUF", "qwen-image-edit-2511-Q4_K_M.gguf",
                "07951f61941a81e236cbd4a9b6f250d49626b3ba518f260135bf2e01a87cf1c8", 12842830432),
            _hf("mradermacher/Qwen2.5-VL-7B-Instruct-GGUF", "Qwen2.5-VL-7B-Instruct.Q8_0.gguf",
                "577bfb3e41f93f00414e594c56a38bbe91207b3b636ab7faf343e34a20aa73ca", 8098524160),
            min_ram_gb=31,
        ),
        PackVariant(
            "compact", "Compact", "Smaller and lighter, for computers with 16 GB of memory. Slightly less detail.",
            _hf("unsloth/Qwen-Image-Edit-2511-GGUF", "qwen-image-edit-2511-Q3_K_M.gguf",
                "5631fd3a407880e1fb541dc47696628633c898565136c128d5a2741d4b84e9e9", 9920805472),
            _hf("mradermacher/Qwen2.5-VL-7B-Instruct-GGUF", "Qwen2.5-VL-7B-Instruct.Q4_K_M.gguf",
                "0f00a930ba3108b6861ddadf74d8ebbd82e257c63eba728e62c3e8970f5eed94", 4683072512),
        ),
    ],
)
FACES = Pack(
    key="faces",
    title="Faces",
    description=("Finds the faces in your photos and spots the same person in other photos, so you can "
                 "name someone once and then confirm the other photos they're in. It works fine without "
                 "a graphics card."),
    license="InsightFace buffalo_l: non-commercial research use (fine for a family archive)",
    sources=["huggingface.co/public-data/insightface (InsightFace buffalo_l)"],
    variants=[PackVariant(
        "standard", "Standard", "Finds faces and recognizes people.",
        only=(
            _hf("public-data/insightface", "models/buffalo_l/det_10g.onnx",
                "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91", 16923827),
            _hf("public-data/insightface", "models/buffalo_l/w600k_r50.onnx",
                "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43", 174383860),
        ),
    )],
    needs_engine=False,
)
PLACES = Pack(
    key="places",
    title="Places",
    description=("Spots photos that look like they were taken in the same place, such as the same house, "
                 "yard or beach, so a place you've named can be suggested for other photos. Photos from "
                 "the same folder or the same day are suggested even without it."),
    license="DINOv2: Apache-2.0 (Meta)",
    sources=["huggingface.co/onnx-community/dinov2-with-registers-small (DINOv2)"],
    variants=[PackVariant(
        "standard", "Standard", "Recognizes places that look alike.",
        only=(PackFile("dinov2-with-registers-small.onnx",
                       "https://huggingface.co/onnx-community/dinov2-with-registers-small/resolve/main/onnx/model.onnx",
                       "815e440d222e60294bb5b165491c4760e7f08dc7ecd2488a5450e93d50887efe", 88522426),),
    )],
    needs_engine=False,
)
PACKS = {RESTORATION.key: RESTORATION, FACES.key: FACES, PLACES.key: PLACES}

# Called (with the pack's key) after a pack finishes installing.
on_installed: list[Callable[[str], None]] = []


class PackError(Exception):
    pass


# --- Where things live --------------------------------------------------------


def default_ai_dir() -> Path:
    """Beside the archive (not inside it, so backups don't copy 20 GB of models)."""
    from ..state import state

    if state.archive is not None:
        return state.archive.root.parent / "Family Photo Archive AI"
    return paths.user_data_dir() / "ai"


def ai_dir() -> Path:
    override = os.environ.get("PHOTO_ARCHIVE_AI_DIR")
    if override:
        return Path(override)
    chosen = config.load().get("ai_dir")
    return Path(chosen) if chosen else default_ai_dir()


def set_ai_dir(path: Path) -> None:
    if installed().get("packs"):
        raise PackError("Remove the installed AI packs before choosing a different folder for them.")
    path.mkdir(parents=True, exist_ok=True)
    config.update(ai_dir=str(path))


def _manifest_path() -> Path:
    return ai_dir() / "installed.json"


def installed() -> dict[str, Any]:
    try:
        data = json.loads(_manifest_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_manifest(data: dict[str, Any]) -> None:
    path = _manifest_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def engine_exe(variant: str | None = None) -> Path | None:
    engines = installed().get("engines", {})
    for v in [variant] if variant else list(engines):
        if v in engines:
            exe = ai_dir() / "engine" / v / "sd-cli.exe"
            if exe.is_file():
                return exe
    return None


def installed_variant(pack_key: str) -> PackVariant | None:
    info = installed().get("packs", {}).get(pack_key)
    pack = PACKS.get(pack_key)
    if not info or not pack:
        return None
    variant = next((v for v in pack.variants if v.key == info.get("variant")), None)
    if variant is None or (pack.needs_engine and engine_exe() is None):
        return None
    if all((ai_dir() / f.dest).is_file() for f in variant.files):
        return variant
    return None


def recommended_variant(pack: Pack) -> PackVariant:
    ram = gpu_mod.ram_gb()
    for v in pack.variants:
        if ram >= v.min_ram_gb:
            return v
    return pack.variants[-1]


def _free_bytes(path: Path) -> int:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return 0


ENGINE_ONLY = "engine"


def _engine_files() -> list[PackFile]:
    return list(ENGINES[gpu_mod.engine_variant(gpu_mod.detect())])


def _plan(pack: Pack, variant: PackVariant) -> list[PackFile]:
    files = list(variant.files)
    if pack.needs_engine and gpu_mod.engine_variant(gpu_mod.detect()) not in installed().get("engines", {}):
        files = _engine_files() + files
    return [f for f in files if not (ai_dir() / f.dest).is_file() or f.unzip_to]


def status() -> dict[str, Any]:
    g = gpu_mod.detect()
    root = ai_dir()
    packs = []
    for pack in PACKS.values():
        inst = installed_variant(pack.key)
        rec = recommended_variant(pack)
        packs.append({
            "key": pack.key,
            "title": pack.title,
            "description": pack.description,
            "license": pack.license,
            "sources": pack.sources,
            "needs_engine": pack.needs_engine,
            "installed": inst.key if inst else None,
            "recommended": rec.key,
            "variants": [{
                "key": v.key,
                "title": v.title,
                "description": v.description,
                "download_bytes": sum(f.size for f in _plan(pack, v)),
                "disk_bytes": sum(f.size for f in v.files),
            } for v in pack.variants],
        })
    return {
        "ai_dir": str(root),
        "free_bytes": _free_bytes(root),
        "gpu": g.as_dict(),
        "ram_gb": gpu_mod.ram_gb(),
        "engine": gpu_mod.engine_variant(g),
        "estimate_seconds": gpu_mod.estimate_seconds(g),
        "engine_bytes": 0 if engine_exe(gpu_mod.engine_variant(g)) else sum(f.size for f in _engine_files()),
        "packs": packs,
        "task": task.snapshot(),
    }


# --- Downloading and installing -------------------------------------------------


def _check_url(url: str) -> None:
    if not url.startswith(ALLOWED_HOSTS):
        raise PackError(f"Refusing to download from an unexpected address: {url}")


def _hash_file(path: Path, h: Any, on_bytes: Callable[[int], None], cancelled: Callable[[], bool]) -> None:
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            if cancelled():
                raise _Cancelled()
            h.update(chunk)
            on_bytes(len(chunk))


class _Cancelled(Exception):
    pass


def _fetch(f: PackFile, dest: Path, on_bytes: Callable[[int], None], cancelled: Callable[[], bool]) -> None:
    """Download one file into place, resuming a partial one, verifying its hash."""
    _check_url(f.url)
    part = dest.with_name(dest.name + ".partial")
    dest.parent.mkdir(parents=True, exist_ok=True)
    attempts = 0
    while True:
        h = hashlib.sha256()
        have = part.stat().st_size if part.exists() else 0
        if have > f.size:
            part.unlink()
            have = 0
        if have:
            _hash_file(part, h, on_bytes, cancelled)
        try:
            if have < f.size:
                req = urllib.request.Request(f.url, headers={"User-Agent": USER_AGENT,
                                                             **({"Range": f"bytes={have}-"} if have else {})})
                with urllib.request.urlopen(req, timeout=60) as resp:
                    if have and resp.status != 206:  # the server ignored the resume request
                        on_bytes(-have)
                        h, have = hashlib.sha256(), 0
                        mode = "wb"
                    else:
                        mode = "ab" if have else "wb"
                    with open(part, mode) as out:
                        while chunk := resp.read(CHUNK):
                            if cancelled():
                                raise _Cancelled()
                            out.write(chunk)
                            h.update(chunk)
                            on_bytes(len(chunk))
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code in (403, 404, 410):
                raise PackError(f"{f.name} is no longer available for download ({e.code}).") from e
            if isinstance(e, OSError) and getattr(e, "winerror", None) in (39, 112):
                raise PackError("The disk is full. Free up some space and try again.") from e
            attempts += 1
            if attempts > 8:
                raise PackError(f"The download of {f.name} kept failing. Check the internet connection "
                                "and try again; it will pick up where it left off.") from e
            log.warning("Download of %s interrupted (%s); retrying", f.name, e)
            on_bytes(-(part.stat().st_size if part.exists() else 0))
            time.sleep(min(30, 2 ** attempts))
            continue
        if h.hexdigest() != f.sha256:
            part.unlink(missing_ok=True)
            raise PackError(f"{f.name} didn't download correctly (its checksum doesn't match). Please try again.")
        os.replace(part, dest)
        return


def _copy_verified(src: Path, f: PackFile, dest: Path, on_bytes: Callable[[int], None],
                   cancelled: Callable[[], bool]) -> None:
    part = dest.with_name(dest.name + ".partial")
    dest.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    with open(src, "rb") as i, open(part, "wb") as o:
        while chunk := i.read(CHUNK):
            if cancelled():
                raise _Cancelled()
            o.write(chunk)
            h.update(chunk)
            on_bytes(len(chunk))
    if h.hexdigest() != f.sha256:
        part.unlink(missing_ok=True)
        raise PackError(f"{src.name} in that folder isn't the right file (its checksum doesn't match).")
    os.replace(part, dest)


def _find_in_folder(folder: Path, f: PackFile) -> Path | None:
    for candidate in [folder / f.name, *folder.glob(f"*/{f.name}"), *folder.glob(f"*/*/{f.name}")]:
        if candidate.is_file() and candidate.stat().st_size == f.size:
            return candidate
    return None


def _unzip(zip_path: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            out = (target / info.filename).resolve()
            if not str(out).startswith(str(root)):
                raise PackError("The engine download contains unexpected paths.")
        z.extractall(target)


class PackTask:
    """One download or folder install at a time, on its own thread, so the
    photo job queue stays free."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._state: dict[str, Any] = {"running": False}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _set(self, **kw: Any) -> None:
        with self._lock:
            self._state.update(kw)

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def cancel(self) -> None:
        self._cancel.set()

    def start(self, pack_key: str, variant_key: str, folder: Path | None = None) -> None:
        """Install a pack's variant, or with pack_key ENGINE_ONLY just the engine
        (for people who bring their own model)."""
        if pack_key == ENGINE_ONLY:
            pack, variant = None, None
            plan = [] if engine_exe(gpu_mod.engine_variant(gpu_mod.detect())) else _engine_files()
            title = "AI engine"
        else:
            pack = PACKS.get(pack_key)
            variant = next((v for v in pack.variants if v.key == variant_key), None) if pack else None
            if variant is None:
                raise PackError("Unknown AI pack.")
            plan = _plan(pack, variant)
            title = pack.title
        if self.running():
            raise PackError("An AI pack is already being installed.")
        total = sum(f.size for f in plan)
        unzipped = sum(f.size * 2 for f in plan if f.unzip_to)
        need = total + unzipped + (1 << 30)
        if _free_bytes(ai_dir()) < need:
            raise PackError(f"There isn't enough free space in {ai_dir()}: it needs about "
                            f"{need / 1e9:.0f} GB. Free up space or choose a different folder.")
        if folder is not None:
            missing = [f.name for f in plan if _find_in_folder(folder, f) is None]
            if missing:
                raise PackError(f"That folder doesn't have all the files. Missing: {', '.join(missing)}")
        self._cancel.clear()
        self._state = {"running": True, "pack": pack_key, "variant": variant_key, "title": title,
                       "source": "folder" if folder else "internet", "done_bytes": 0, "total_bytes": total,
                       "file": "", "error": None, "finished": False, "cancelled": False}
        self._thread = threading.Thread(target=self._run, args=(pack, variant, plan, folder),
                                        name="ai-pack", daemon=True)
        self._thread.start()

    def _run(self, pack: Pack | None, variant: PackVariant | None, plan: list[PackFile], folder: Path | None) -> None:
        root = ai_dir()
        lock = threading.Lock()

        def on_bytes(n: int) -> None:
            with lock:
                self._state["done_bytes"] = max(0, self._state["done_bytes"] + n)

        try:
            for f in plan:
                self._set(file=f.name)
                dest = root / f.dest
                if folder is not None:
                    _copy_verified(_find_in_folder(folder, f), f, dest, on_bytes, self._cancel.is_set)
                else:
                    _fetch(f, dest, on_bytes, self._cancel.is_set)
                if f.unzip_to:
                    self._set(file=f"Unpacking {f.name}")
                    _unzip(dest, root / f.unzip_to)
                    dest.unlink(missing_ok=True)
            data = installed()
            engine = gpu_mod.engine_variant(gpu_mod.detect())
            if any(f.unzip_to for f in plan) or engine in data.get("engines", {}):
                data.setdefault("engines", {})[engine] = ENGINE_VERSION
            if pack is not None and variant is not None:
                data.setdefault("packs", {})[pack.key] = {
                    "variant": variant.key, "files": [f.name for f in variant.files],
                    "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            _save_manifest(data)
            self._set(running=False, finished=True, file="")
            for hook in on_installed:
                try:
                    hook(pack.key if pack else ENGINE_ONLY)
                except Exception:  # noqa: BLE001
                    log.exception("After installing %s", pack.key if pack else ENGINE_ONLY)
        except _Cancelled:
            self._set(running=False, cancelled=True, file="")
        except PackError as e:
            self._set(running=False, error=str(e), file="")
        except Exception as e:  # noqa: BLE001
            log.exception("Installing the AI pack failed")
            self._set(running=False, error=f"Installing failed: {e}", file="")


task = PackTask()


def remove(pack_key: str) -> None:
    if task.running():
        raise PackError("Wait for the current install to finish first.")
    data = installed()
    info = data.get("packs", {}).pop(pack_key, None)
    if info is None:
        return
    still_used = {n for p in data.get("packs", {}).values() for n in p.get("files", [])}
    for name in info.get("files", []):
        if name not in still_used:
            (ai_dir() / "models" / name).unlink(missing_ok=True)
    engine_used = any(PACKS[k].needs_engine for k in data.get("packs", {}) if k in PACKS)
    if not engine_used and not config.load().get("ai_custom_models"):
        shutil.rmtree(ai_dir() / "engine", ignore_errors=True)
        data["engines"] = {}  # still needed if someone uses their own model
    _save_manifest(data)
