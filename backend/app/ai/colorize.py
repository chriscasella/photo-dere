"""AI colorization with DDColor.

The model only sees a 512×512 grey copy and predicts color (the a/b channels
of CIE Lab). That color is enlarged and laid over the full-resolution
photo's own lightness, so every bit of detail in the scan is kept: the AI
adds color, never invents texture. Sepia and other toned prints are
treated as grey: only their lightness is used."""

from __future__ import annotations

from typing import Callable

import numpy as np
from PIL import Image

from ..jobs import JobContext, handler
from . import runtime

MODEL_SIZE = 512
STRIP_ROWS = 512  # full-resolution work is done in strips to bound memory

# sRGB (D65) <-> CIE Lab, with the same constants OpenCV uses, which is what
# DDColor was trained with.
_M = np.array([[0.412453, 0.357580, 0.180423],
               [0.212671, 0.715160, 0.072169],
               [0.019334, 0.119193, 0.950227]], dtype=np.float32)
_M_INV = np.linalg.inv(_M).astype(np.float32)
_WHITE = np.array([0.950456, 1.0, 1.088754], dtype=np.float32)


def _to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


def _f(t: np.ndarray) -> np.ndarray:
    return np.where(t > 0.008856, np.cbrt(t), 7.787 * t + 16.0 / 116.0)


def _f_inv(t: np.ndarray) -> np.ndarray:
    return np.where(t > 0.206893, t ** 3, (t - 16.0 / 116.0) / 7.787)


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """float RGB in 0..1, shape (..., 3) -> Lab with L 0..100."""
    xyz = _to_linear(rgb.astype(np.float32)) @ _M.T / _WHITE
    y = xyz[..., 1]
    fx, fy, fz = _f(xyz[..., 0]), _f(y), _f(xyz[..., 2])
    L = np.where(y > 0.008856, 116.0 * np.cbrt(y) - 16.0, 903.3 * y)
    return np.stack([L, 500.0 * (fx - fy), 200.0 * (fy - fz)], axis=-1).astype(np.float32)


def lightness(rgb: np.ndarray) -> np.ndarray:
    """Just the L channel (cheaper than a full conversion)."""
    y = _to_linear(rgb.astype(np.float32)) @ _M[1]
    return np.where(y > 0.008856, 116.0 * np.cbrt(y) - 16.0, 903.3 * y).astype(np.float32)


def lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    fy = (L + 16.0) / 116.0
    y = np.where(L > 7.9996, fy ** 3, L / 903.3)
    fy = np.where(L > 7.9996, fy, 7.787 * y + 16.0 / 116.0)
    xyz = np.stack([_f_inv(fy + a / 500.0), y, _f_inv(fy - b / 200.0)], axis=-1) * _WHITE
    return _to_srgb(xyz @ _M_INV.T).astype(np.float32)


def model_input(img: Image.Image) -> np.ndarray:
    """The grey 512×512 tensor DDColor expects: (1, 3, 512, 512) in 0..1."""
    small = np.asarray(img.convert("RGB").resize((MODEL_SIZE, MODEL_SIZE), Image.Resampling.BILINEAR),
                       dtype=np.float32) / 255.0
    L = lightness(small)
    grey = lab_to_rgb(np.stack([L, np.zeros_like(L), np.zeros_like(L)], axis=-1))
    return np.ascontiguousarray(grey.transpose(2, 0, 1)[None])


def apply_color(img: Image.Image, ab: np.ndarray, strength: float = 1.0) -> Image.Image:
    """Lay predicted color (2, h, w) over the photo's own full-size lightness."""
    w, h = img.size
    channels = [np.asarray(Image.fromarray(np.ascontiguousarray(ab[i], dtype=np.float32), mode="F")
                           .resize((w, h), Image.Resampling.BICUBIC)) * float(strength)
                for i in range(2)]
    src = np.asarray(img.convert("RGB"))
    out = np.empty((h, w, 3), dtype=np.uint8)
    for top in range(0, h, STRIP_ROWS):
        rows = slice(top, min(h, top + STRIP_ROWS))
        L = lightness(src[rows].astype(np.float32) / 255.0)
        lab = np.stack([L, channels[0][rows], channels[1][rows]], axis=-1)
        out[rows] = np.round(lab_to_rgb(lab) * 255.0).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def colorize(img: Image.Image, run_model: Callable[[np.ndarray], np.ndarray],
             strength: float = 1.0) -> Image.Image:
    ab = run_model(model_input(img))
    ab = np.asarray(ab, dtype=np.float32).reshape(2, MODEL_SIZE, MODEL_SIZE)
    return apply_color(img, ab, strength)


def _more_colorize_jobs_waiting(archive) -> bool:
    with archive.db() as conn:
        return conn.execute(
            "SELECT 1 FROM jobs WHERE type = 'colorize' AND status = 'queued' LIMIT 1"
        ).fetchone() is not None


def clamp_strength(value: object) -> float:
    try:
        s = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1.0
    return min(1.5, max(0.25, s)) if np.isfinite(s) else 1.0


@handler("colorize")
def run_colorize(ctx: JobContext) -> dict:
    from .. import versions

    archive = ctx.archive
    photo_id = int(ctx.params["photo_id"])
    base = int(ctx.params.get("base", versions.ORIGINAL))
    key = str(ctx.params.get("model") or runtime.default_model("colorize") or "")
    strength = clamp_strength(ctx.params.get("strength", 1.0))
    info = runtime.MODELS.get(key)
    if info is None or info.task != "colorize":
        raise runtime.ModelUnavailable(f"Unknown colorization model {key!r}")

    ctx.progress(0.05, "Opening the full-size photo…", force=True)
    photo, img = versions.load_version(archive, photo_id, base)

    ctx.raise_if_cancelled()
    eta = runtime.expected_seconds(key)
    hint = f" (about {max(1, round(eta))} seconds)" if eta else ""
    ctx.progress(0.15, f"Adding color on the {runtime.device_label()}{hint}…", force=True)
    try:
        out = colorize(img, lambda x: runtime.run(key, x), strength)
    finally:
        del img
        if not _more_colorize_jobs_waiting(archive):
            runtime.release()  # don't keep ~1 GB of model in memory while browsing

    ctx.raise_if_cancelled()
    ctx.progress(0.8, "Saving the new version…", force=True)
    deriv_id = versions.save_derivative(
        archive, photo, base, out, "colorize", {"model": key, "strength": strength},
        model_name=info.name, model_version=info.version,
        show=False,  # AI colors are a guess: the family decides whether it goes in the album
    )
    ctx.progress(1.0, "Saved", force=True)
    return {"photo_id": photo_id, "version_id": deriv_id}
