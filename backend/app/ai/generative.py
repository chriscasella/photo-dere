"""The big AI photo tools: restore, clean up, enhance and colorize with an
image-editing model run by stable-diffusion.cpp.

These models repaint the whole picture. That is what lets them repair
damage, but it also means faces can drift from the real people. So:
- Colorize defaults to "faithful": only the model's colors are kept, laid
  over the real photo's own detail, at full resolution.
- Every result is a new version, marked as AI, not shown in the album until
  someone chooses it. The original scan is never touched.

The model can be the downloadable Photo Restoration pack or a model of the
user's own (any image-editing model stable-diffusion.cpp can run).
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from .. import config, paths
from ..jobs import JobCancelled, JobContext, handler
from . import colorize as ddcolor
from . import packs

log = logging.getLogger(__name__)

NO_WINDOW = 0x08000000
BELOW_NORMAL = 0x00004000
TARGET_PIXELS = 768 * 1088  # about 0.84 megapixels: the model's sweet spot for speed and quality

KEEP = ("Keep every person's face, expression, pose, hair and clothing exactly the same. "
        "Do not add, remove or move anything. Keep the framing identical.")


@dataclass(frozen=True)
class Task:
    key: str
    title: str
    label: str          # name of the version it makes
    operation: str      # derivatives.operation_type
    prompt: str
    running: str        # job panel message


TASKS: dict[str, Task] = {t.key: t for t in [
    Task("colorize", "Add Color", "Colorized", "colorize",
         "Colorize this black and white photograph with realistic, natural colors as if it were "
         f"taken on modern color film. {KEEP}", "Adding color"),
    Task("restore", "Restore", "Restored", "restore",
         "Restore this old damaged photograph. Remove all scratches, dust, spots, creases and tears, "
         f"fix the fading and contrast, and recover sharp detail. Keep its original colors or tones. {KEEP}",
         "Restoring the photo"),
    Task("restore_color", "Restore and Add Color", "Restored & Colorized", "restore",
         "Restore this old damaged photograph and colorize it. Remove all scratches, dust, spots, creases "
         f"and tears, fix the fading, recover sharp detail, and add realistic, natural colors. {KEEP}",
         "Restoring and adding color"),
    Task("enhance", "Enhance", "Enhanced", "restore",
         "Enhance this photograph: make it sharper and clearer, reduce blur, noise and film grain, and "
         f"improve the lighting, while keeping it looking natural and true to the original. {KEEP}",
         "Enhancing the photo"),
    Task("cleanup", "Clean Up Dust & Scratches", "Cleaned Up", "cleanup",
         "Remove only the dust specks, spots and scratches from this photograph. Change nothing else at all.",
         "Cleaning up dust and scratches"),
]}

COLORIZE_MODES = ("faithful", "repaint")

# "Ask AI": a change described in the person's own words.
CUSTOM = "custom"
CUSTOM_TITLE = "Ask AI"
MAX_PROMPT = 500
CUSTOM_KEEP = ("Change only what is asked. Keep everything else in the photograph exactly the same, "
               "including every person's face and expression and the framing.")


def clean_prompt(text: str) -> str:
    """One tidy line of the person's request, or "" if there's nothing to do."""
    return " ".join(str(text or "").split())[:MAX_PROMPT]


def custom_prompt(request: str) -> str:
    return f"{request.rstrip(' .')}. {CUSTOM_KEEP}"


def prompt_label(request: str, limit: int = 34) -> str:
    """A short name for the version, from the request: "Make the eyes brown"."""
    text = request.strip().rstrip(".")
    text = text[:1].upper() + text[1:]
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return f"{cut}…"


class GenerativeError(Exception):
    pass


# --- Models (profiles) ------------------------------------------------------------


@dataclass
class Profile:
    id: str
    name: str
    diffusion_model: str
    vae: str
    llm: str = ""
    llm_vision: str = ""
    lora: str = ""
    model_args: str = ""
    steps: int = 8
    cfg_scale: float = 1.0
    flow_shift: float | None = 3.0
    sampling_method: str = "euler"
    offload: bool = True
    custom: bool = False
    extra: list[str] = field(default_factory=list)

    def files(self) -> list[str]:
        return [p for p in (self.diffusion_model, self.vae, self.llm, self.llm_vision, self.lora) if p]

    def missing(self) -> list[str]:
        return [p for p in self.files() if not Path(p).is_file()]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


PACK_PROFILE_ID = "restoration"


def pack_profile() -> Profile | None:
    variant = packs.installed_variant(packs.RESTORATION.key)
    if variant is None:
        return None
    m = packs.ai_dir() / "models"
    return Profile(
        id=PACK_PROFILE_ID,
        name=f"Qwen-Image-Edit 2511 ({variant.title})",
        diffusion_model=str(m / variant.diffusion.name),
        vae=str(m / variant.vae.name),
        llm=str(m / variant.llm.name),
        llm_vision=str(m / variant.vision.name),
        lora=str(m / variant.lora.name),
        model_args="qwen_image_zero_cond_t=true",
    )


_CUSTOM_FIELDS = {"name", "diffusion_model", "vae", "llm", "llm_vision", "lora", "model_args",
                  "steps", "cfg_scale", "flow_shift", "sampling_method", "offload"}
SAMPLERS = ("euler", "euler_a", "heun", "dpm2", "dpm++2s_a", "dpm++2m", "dpm++2mv2", "ipndm", "ipndm_v", "lcm")


def custom_profiles() -> list[Profile]:
    out = []
    for raw in config.load().get("ai_custom_models", []):
        try:
            out.append(Profile(**{k: v for k, v in raw.items() if k in _CUSTOM_FIELDS | {"id"}}, custom=True))
        except TypeError:
            log.warning("Ignoring a malformed custom AI model entry")
    return out


def validate_custom(raw: dict[str, Any]) -> Profile:
    data = {k: raw[k] for k in _CUSTOM_FIELDS if k in raw and raw[k] not in (None, "")}
    name = str(data.get("name", "")).strip()
    if not name:
        raise GenerativeError("Give the model a name.")
    for key in ("diffusion_model", "vae"):
        if not data.get(key):
            raise GenerativeError("Choose the model file and its VAE file.")
    for key in ("diffusion_model", "vae", "llm", "llm_vision", "lora"):
        if data.get(key):
            p = Path(str(data[key]).strip().strip('"'))
            if not p.is_absolute() or not p.is_file():
                raise GenerativeError(f"Couldn't find the file: {data[key]}")
            data[key] = str(p)
    try:
        steps = int(data.get("steps", 20))
        cfg = float(data.get("cfg_scale", 2.5))
        shift = data.get("flow_shift")
        shift = None if shift in (None, "") else float(shift)
    except (TypeError, ValueError):
        raise GenerativeError("Steps, guidance and flow shift must be numbers.") from None
    if not 1 <= steps <= 150 or not 0 <= cfg <= 30:
        raise GenerativeError("Steps must be 1–150 and guidance 0–30.")
    sampler = str(data.get("sampling_method", "euler"))
    if sampler not in SAMPLERS:
        raise GenerativeError(f"Unknown sampling method: {sampler}")
    args = str(data.get("model_args", "")).strip()
    if args and not re.fullmatch(r"[A-Za-z0-9_]+=[A-Za-z0-9_.\-]+(,[A-Za-z0-9_]+=[A-Za-z0-9_.\-]+)*", args):
        raise GenerativeError("Model arguments must look like key=value, separated by commas.")
    return Profile(id=str(raw.get("id") or f"custom-{uuid.uuid4().hex[:8]}"), name=name[:80],
                   diffusion_model=data["diffusion_model"], vae=data["vae"], llm=data.get("llm", ""),
                   llm_vision=data.get("llm_vision", ""), lora=data.get("lora", ""), model_args=args,
                   steps=steps, cfg_scale=cfg, flow_shift=shift, sampling_method=sampler,
                   offload=bool(data.get("offload", True)), custom=True)


def save_custom(profile: Profile) -> None:
    cfg = config.load()
    models = [m for m in cfg.get("ai_custom_models", []) if m.get("id") != profile.id]
    d = profile.as_dict()
    d.pop("custom", None)
    d.pop("extra", None)
    models.append(d)
    config.update(ai_custom_models=models)


def delete_custom(profile_id: str) -> None:
    cfg = config.load()
    config.update(ai_custom_models=[m for m in cfg.get("ai_custom_models", []) if m.get("id") != profile_id])
    if cfg.get("ai_active") == profile_id:
        config.update(ai_active=None)


def profiles() -> list[Profile]:
    pack = pack_profile()
    return ([pack] if pack else []) + custom_profiles()


def active_profile() -> Profile | None:
    all_ = profiles()
    chosen = config.load().get("ai_active")
    return next((p for p in all_ if p.id == chosen), None) or (all_[0] if all_ else None)


def engine_ready() -> bool:
    return _engine_command() is not None


def available() -> bool:
    p = active_profile()
    return p is not None and not p.missing() and engine_ready()


def settings() -> dict[str, Any]:
    cfg = config.load()
    mode = cfg.get("ai_colorize_mode")
    return {
        "colorize_mode": mode if mode in COLORIZE_MODES else "faithful",
        "prompts": {k: v for k, v in (cfg.get("ai_prompts") or {}).items() if k in TASKS},
    }


def prompt_for(task: Task) -> str:
    return settings()["prompts"].get(task.key) or task.prompt


def expected_seconds(profile: Profile) -> float | None:
    return (config.load().get("ai_seconds") or {}).get(profile.id)


def _record_seconds(profile: Profile, seconds: float) -> None:
    cfg = config.load()
    times = dict(cfg.get("ai_seconds") or {})
    times[profile.id] = round(seconds, 1)
    config.update(ai_seconds=times)


# --- Running the engine ---------------------------------------------------------------


def _engine_command() -> list[str] | None:
    override = os.environ.get("PHOTO_ARCHIVE_SD_CLI")  # tests: a JSON list, e.g. ["python", "fake_sd.py"]
    if override:
        return json.loads(override)
    exe = packs.engine_exe()
    return [str(exe)] if exe else None


def work_size(width: int, height: int) -> tuple[int, int]:
    """Size to run the model at: about TARGET_PIXELS, same shape, multiples of 16."""
    aspect = max(0.25, min(4.0, width / height))
    h = (TARGET_PIXELS / aspect) ** 0.5
    w = h * aspect
    return max(256, int(round(w / 16)) * 16), max(256, int(round(h / 16)) * 16)


_STEP = re.compile(rb"\|\s*(\d+)/(\d+)\s*-")


def build_command(profile: Profile, src: Path, out: Path, prompt: str, size: tuple[int, int]) -> list[str]:
    cmd = list(_engine_command() or [])
    cmd += ["--diffusion-model", profile.diffusion_model, "--vae", profile.vae]
    if profile.llm:
        cmd += ["--llm", profile.llm]
    if profile.llm_vision:
        cmd += ["--llm_vision", profile.llm_vision]
    if profile.model_args:
        cmd += ["--model-args", profile.model_args]
    if profile.lora:
        lora = Path(profile.lora)
        cmd += ["--lora-model-dir", str(lora.parent)]
        prompt = f"{prompt} <lora:{lora.stem}:1>"
    cmd += ["-r", str(src), "-p", prompt, "--steps", str(profile.steps), "--cfg-scale", str(profile.cfg_scale),
            "--sampling-method", profile.sampling_method, "--seed", "42",
            "-W", str(size[0]), "-H", str(size[1]), "-o", str(out)]
    if profile.flow_shift is not None:
        cmd += ["--flow-shift", str(profile.flow_shift)]
    if profile.offload:
        cmd += ["--offload-to-cpu"]
    return cmd + list(profile.extra)


def run_engine(profile: Profile, img: Image.Image, prompt: str,
               progress: Callable[[float, str | None], None], cancelled: Callable[[], bool]) -> Image.Image:
    """Run one edit. Returns the model's picture at work size."""
    if _engine_command() is None:
        raise GenerativeError("The AI engine isn't installed. Open Settings to install the Photo Restoration pack.")
    missing = profile.missing()
    if missing:
        raise GenerativeError(f"The AI model file is missing: {missing[0]}")
    size = work_size(*img.size)
    log_path = paths.user_data_dir() / "logs" / "ai-last-run.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fpa-ai-") as tmp:
        src, out = Path(tmp) / "input.png", Path(tmp) / "output.png"
        img.convert("RGB").resize(size, Image.Resampling.LANCZOS).save(src)
        cmd = build_command(profile, src, out, prompt, size)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                creationflags=(NO_WINDOW | BELOW_NORMAL) if os.name == "nt" else 0)
        tail: list[bytes] = []
        state = {"phase": "loading"}

        def reader() -> None:
            buf = b""
            assert proc.stdout is not None
            with open(log_path, "wb") as logf:
                while chunk := proc.stdout.read1(4096):
                    logf.write(chunk)
                    buf += chunk
                    *lines, buf = re.split(rb"[\r\n]", buf)
                    for line in lines:
                        _parse(line)
                _parse(buf)

        def _parse(line: bytes) -> None:
            if not line.strip():
                return
            tail.append(line)
            del tail[:-40]
            if b"sampling started" in line:
                state["phase"] = "sampling"
                progress(0.3, None)
            elif state["phase"] == "sampling" and (m := _STEP.search(line)):
                i, n = int(m.group(1)), int(m.group(2))
                if n:
                    progress(0.3 + 0.6 * i / n, None)
            elif b"vae_decode" in line or b"decode_first_stage" in line:
                progress(0.93, None)

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        while True:
            try:
                proc.wait(timeout=1)
                break
            except subprocess.TimeoutExpired:
                if cancelled():
                    proc.kill()
                    proc.wait()
                    t.join(5)
                    raise JobCancelled()
        t.join(10)
        text = b"\n".join(tail).decode("utf-8", "replace")
        if proc.returncode != 0 or not out.is_file():
            log.error("AI engine failed (exit %s):\n%s", proc.returncode, text)
            low = text.lower()
            if "out of memory" in low or "cudamalloc" in low or "failed to allocate" in low:
                raise GenerativeError("The computer ran out of memory for this AI tool. Close other programs, "
                                      "or choose the Compact pack in Settings.")
            raise GenerativeError("The AI tool stopped unexpectedly. Details were saved in the app's log.")
        with Image.open(out) as result:
            return result.convert("RGB")


# --- Fitting the result back onto the photo ---------------------------------------------


def find_shift(ref: np.ndarray, moved: np.ndarray) -> tuple[int, int]:
    """(dy, dx) that best moves `moved` onto `ref` (same-size greyscale), by
    phase correlation. The model keeps the framing but can nudge the whole
    picture by a few pixels."""
    h, w = ref.shape
    win = np.outer(np.hanning(h), np.hanning(w)).astype(np.float32)
    a = np.fft.rfft2((ref - ref.mean()) * win)
    b = np.fft.rfft2((moved - moved.mean()) * win)
    r = a * np.conj(b)
    r /= np.abs(r) + 1e-9
    corr = np.fft.irfft2(r, s=(h, w))
    dy, dx = np.unravel_index(int(np.argmax(corr)), corr.shape)
    dy = dy - h if dy > h // 2 else dy
    dx = dx - w if dx > w // 2 else dx
    limit = max(h, w) // 20  # anything bigger isn't a nudge: leave it alone
    return (int(dy), int(dx)) if abs(dy) <= limit and abs(dx) <= limit else (0, 0)


def shift_image(arr: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """Move an image by whole pixels, repeating the edge into the gap."""
    if not dy and not dx:
        return arr
    pad = ((abs(dy), abs(dy)), (abs(dx), abs(dx))) + ((0, 0),) * (arr.ndim - 2)
    p = np.pad(arr, pad, mode="edge")
    h, w = arr.shape[:2]
    y0, x0 = abs(dy) - dy, abs(dx) - dx
    return p[y0:y0 + h, x0:x0 + w]


def fit_to(base: Image.Image, result: Image.Image) -> tuple[np.ndarray, Image.Image]:
    """Line the model's picture up with the base photo. Returns the aligned
    result as float RGB 0..1 at work size, and the base at work size."""
    small = base.convert("RGB").resize(result.size, Image.Resampling.LANCZOS)
    ref = ddcolor.lightness(np.asarray(small, np.float32) / 255)
    res = np.asarray(result, np.float32) / 255
    dy, dx = find_shift(ref, ddcolor.lightness(res))
    return shift_image(res, dy, dx), small


def faithful_color(base: Image.Image, result: Image.Image) -> Image.Image:
    """Keep only the model's colors, on the real photo's own detail, at full size."""
    aligned, _ = fit_to(base, result)
    lab = ddcolor.rgb_to_lab(aligned)
    ab = np.stack([lab[..., 1], lab[..., 2]])
    return ddcolor.apply_color(base, ab, 1.0)


def redrawn(base: Image.Image, result: Image.Image) -> Image.Image:
    """The model's own picture, lined up and in the base photo's exact shape."""
    aligned, _ = fit_to(base, result)
    img = Image.fromarray(np.clip(np.round(aligned * 255), 0, 255).astype(np.uint8), "RGB")
    h = img.height
    w = max(1, round(h * base.width / base.height))
    return img.resize((w, h), Image.Resampling.LANCZOS) if (w, h) != img.size else img


# --- The job ------------------------------------------------------------------------------


@handler("ai_edit")
def run_ai_edit(ctx: JobContext) -> dict:
    from .. import versions

    archive = ctx.archive
    photo_id = int(ctx.params["photo_id"])
    base_id = int(ctx.params.get("base", versions.ORIGINAL))
    if ctx.params.get("task") == CUSTOM:
        request = clean_prompt(ctx.params.get("prompt", ""))
        if not request:
            raise GenerativeError("Say what you'd like the AI to change.")
        task = Task(CUSTOM, CUSTOM_TITLE, prompt_label(request), "restore", custom_prompt(request), "Making your change")
    else:
        task = TASKS.get(str(ctx.params.get("task")))
        request = ""
    if task is None:
        raise GenerativeError("Unknown AI tool.")
    mode = str(ctx.params.get("mode") or "faithful")
    profile = next((p for p in profiles() if p.id == ctx.params.get("profile")), None) or active_profile()
    if profile is None:
        raise GenerativeError("No AI model is set up. Open Settings to add one.")

    ctx.progress(0.03, "Opening the full-size photo…", force=True)
    photo, img = versions.load_version(archive, photo_id, base_id)
    ctx.raise_if_cancelled()

    eta = expected_seconds(profile)
    hint = f" (about {max(1, round(eta / 60))} min)" if eta and eta >= 90 else f" (about {round(eta)} seconds)" if eta else ""
    message = f"{task.running}{hint}…"
    ctx.progress(0.08, f"Loading the AI model{hint}…", force=True)
    start = time.monotonic()
    result = run_engine(profile, img, task.prompt if task.key == CUSTOM else prompt_for(task),
                        lambda f, m=None: ctx.progress(f, m or message), ctx.cancelled)
    _record_seconds(profile, time.monotonic() - start)

    ctx.progress(0.95, "Saving the new version…", force=True)
    faithful = task.key == "colorize" and mode != "repaint"
    out = faithful_color(img, result) if faithful else redrawn(img, result)
    label = task.label if task.key != "colorize" else ("Colorized" if faithful else "Colorized (repainted)")
    deriv_id = versions.save_derivative(
        archive, photo, base_id, out, task.operation,
        {"task": task.key, "model": profile.id, **({"mode": "faithful" if faithful else "repaint"}
                                                  if task.key == "colorize" else {}),
         **({"prompt": request} if request else {})},
        model_name=profile.name, model_version=packs.ENGINE_VERSION, show=False, label=label,
    )
    ctx.progress(1.0, "Saved", force=True)
    return {"photo_id": photo_id, "version_id": deriv_id}
