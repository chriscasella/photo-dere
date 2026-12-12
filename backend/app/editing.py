"""Basic photo edits, described by parameters and rendered on demand.

The same render() produces the quick on-screen preview (from the cached
2048px preview) and the full-resolution saved version (from the original),
so what you see while editing is what you get.

Pipeline: rotate 90s -> straighten -> light (tone) -> crop.
Tone comes before crop so that "auto fix fading" measures the whole photo
and the crop box doesn't change the colours."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from PIL import Image

MAX_STRAIGHTEN = 15.0


@dataclass(frozen=True)
class EditParams:
    rotate: int = 0  # clockwise quarter turns, in degrees: 0, 90, 180, 270
    straighten: float = 0.0  # degrees clockwise, ±15
    crop: tuple[float, float, float, float] | None = None  # x, y, w, h as 0–1 fractions
    exposure: float = 0.0  # stops, ±2
    brightness: int = 0  # ±100
    contrast: int = 0  # ±100
    auto_levels: bool = False  # stretch each colour channel: undoes fading and colour casts

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "EditParams":
        d = d or {}
        rotate = int(d.get("rotate", 0)) % 360
        if rotate % 90:
            raise ValueError("Rotation must be a multiple of 90 degrees.")
        crop = d.get("crop")
        if crop is not None:
            x, y, w, h = (float(v) for v in crop)
            x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
            w, h = min(max(w, 0.01), 1.0 - x), min(max(h, 0.01), 1.0 - y)
            crop = None if (x, y, w, h) == (0.0, 0.0, 1.0, 1.0) else (round(x, 5), round(y, 5), round(w, 5), round(h, 5))
        return cls(
            rotate=rotate,
            straighten=round(max(-MAX_STRAIGHTEN, min(MAX_STRAIGHTEN, float(d.get("straighten", 0)))), 2),
            crop=crop,
            exposure=round(max(-2.0, min(2.0, float(d.get("exposure", 0)))), 2),
            brightness=int(max(-100, min(100, int(d.get("brightness", 0))))),
            contrast=int(max(-100, min(100, int(d.get("contrast", 0))))),
            auto_levels=bool(d.get("auto_levels", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["crop"] = list(self.crop) if self.crop else None
        return out

    @property
    def is_identity(self) -> bool:
        return self == EditParams()

    @property
    def has_tone(self) -> bool:
        return bool(self.exposure or self.brightness or self.contrast or self.auto_levels)


_QUARTER_TURNS = {
    90: Image.Transpose.ROTATE_270,  # PIL's ROTATE_n is counter-clockwise
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}


def inner_crop_factor(w: int, h: int, degrees: float) -> float:
    """Largest same-aspect rectangle that fits inside a w×h image rotated by
    `degrees`, as a fraction of the original size (so no blank corners)."""
    t = math.radians(abs(degrees))
    c, s = math.cos(t), math.sin(t)
    return min(w / (w * c + h * s), h / (w * s + h * c))


def straighten(img: Image.Image, degrees: float) -> Image.Image:
    if not degrees:
        return img
    w, h = img.size
    rotated = img.rotate(-degrees, resample=Image.Resampling.BICUBIC, expand=False)
    a = inner_crop_factor(w, h, degrees)
    cw, ch = max(1, round(w * a)), max(1, round(h * a))
    left, top = (w - cw) // 2, (h - ch) // 2
    return rotated.crop((left, top, left + cw, top + ch))


def _sample(img: Image.Image, side: int = 1024) -> Image.Image:
    if max(img.size) <= side:
        return img
    scale = side / max(img.size)
    return img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.Resampling.BILINEAR)


def is_toned_monochrome(img: Image.Image) -> bool:
    """True for black-and-white and sepia/cyanotype-toned prints.

    Grey prints have almost no colour. Toned prints have colour, but it's one
    hue everywhere (only its strength follows brightness), whereas even a
    badly faded colour photo still has skies, skin and grass pointing in
    different hue directions."""
    ycc = np.asarray(_sample(img, 512).convert("YCbCr"), dtype=np.float32)
    cb, cr = ycc[..., 1] - 128.0, ycc[..., 2] - 128.0
    chroma = np.hypot(cb, cr)
    if float(np.percentile(chroma, 90)) < 6.0:
        return True  # black and white
    coloured = chroma > 4.0
    if coloured.mean() < 0.05:
        return True
    hue = np.arctan2(cr[coloured], cb[coloured])
    # Circular spread of hue, weighted by colour strength.
    w = chroma[coloured]
    resultant = np.hypot((w * np.cos(hue)).sum(), (w * np.sin(hue)).sum()) / w.sum()
    return float(resultant) > 0.97  # ≈ within ±14° of one hue


def _stretch(hist: np.ndarray, cutoff: float) -> np.ndarray:
    x = np.arange(256, dtype=np.float64)
    cdf = np.cumsum(hist) / max(hist.sum(), 1)
    lo = int(np.searchsorted(cdf, cutoff))
    hi = int(np.searchsorted(cdf, 1 - cutoff))
    if hi - lo < 16:  # nearly flat: leave it alone
        return x / 255.0
    return np.clip((x - lo) / (hi - lo), 0, 1)


def _to_lut(curve: np.ndarray) -> list[int]:
    return np.round(np.clip(curve, 0, 1) * 255).astype(int).tolist()


def fix_fading(img: Image.Image, cutoff: float = 0.005) -> Image.Image:
    """Restore the full tonal range, ignoring the extreme `cutoff` of pixels.

    Colour photos: each channel separately, which also removes the colour
    casts left by faded dyes. Toned monochrome prints (sepia, B&W): only the
    brightness is stretched and the tint is kept exactly; stretching the
    channels would invent false colours or exaggerate the tint."""
    sample = _sample(img)
    if is_toned_monochrome(sample):
        curve = _stretch(np.asarray(sample.convert("L").histogram(), dtype=np.float64), cutoff)
        y, cb, cr = img.convert("YCbCr").split()
        return Image.merge("YCbCr", (y.point(_to_lut(curve)), cb, cr)).convert("RGB")
    hist = np.asarray(sample.histogram(), dtype=np.float64).reshape(3, 256)
    lut: list[int] = []
    for channel in hist:
        lut.extend(_to_lut(_stretch(channel, cutoff)))
    return img.point(lut)


def tone(img: Image.Image, p: EditParams) -> Image.Image:
    if not p.has_tone:
        return img
    if p.auto_levels:
        img = fix_fading(img)
    if not (p.exposure or p.brightness or p.contrast):
        return img
    channels = [np.arange(256) / 255.0] * 3
    gamma = 2 ** (-p.brightness / 100)  # +100 brightens midtones, keeps black & white
    contrast = 1 + p.contrast / 100  # 0 (flat grey) .. 2
    gain = 2 ** p.exposure
    lut: list[int] = []
    for v in channels:
        v = np.clip(v * gain, 0, 1)
        v = v ** gamma
        v = np.clip(0.5 + (v - 0.5) * contrast, 0, 1)
        lut.extend(np.round(v * 255).astype(int).tolist())
    return img.point(lut)


def crop(img: Image.Image, box: tuple[float, float, float, float] | None) -> Image.Image:
    if not box:
        return img
    x, y, w, h = box
    W, H = img.size
    left, top = round(x * W), round(y * H)
    right, bottom = max(left + 1, round((x + w) * W)), max(top + 1, round((y + h) * H))
    return img.crop((left, top, min(right, W), min(bottom, H)))


def render(img: Image.Image, p: EditParams, *, include_crop: bool = True) -> Image.Image:
    """Apply edits to an 8-bit RGB image."""
    if p.rotate:
        img = img.transpose(_QUARTER_TURNS[p.rotate])
    img = straighten(img, p.straighten)
    img = tone(img, p)
    if include_crop:
        img = crop(img, p.crop)
    return img


def detect_skew(img: Image.Image) -> float:
    """Suggest a clockwise straightening angle (degrees) that makes the
    strongest straight lines (print edges, horizons, buildings) level.
    Returns 0 when there's no clear improvement."""
    small = img.convert("L")
    small.thumbnail((700, 700), Image.Resampling.BILINEAR)
    a = np.asarray(small, dtype=np.float32)
    gx = np.abs(np.diff(a, axis=1))[:-1, :]
    gy = np.abs(np.diff(a, axis=0))[:, :-1]
    mag = gx + gy
    threshold = np.percentile(mag, 92)
    edges = Image.fromarray(((mag > threshold) * 255).astype(np.uint8))

    def score(angle: float) -> float:
        r = np.asarray(edges.rotate(-angle, resample=Image.Resampling.BILINEAR), dtype=np.float32)
        # Ignore the border band where rotation brings in empty corners.
        m = int(min(r.shape) * 0.08)
        r = r[m:-m, m:-m]
        return float(np.var(r.sum(axis=1)) + np.var(r.sum(axis=0)))

    coarse = np.arange(-10, 10.001, 0.5)
    scores = [score(t) for t in coarse]
    best = float(coarse[int(np.argmax(scores))])
    fine = np.arange(best - 0.5, best + 0.501, 0.1)
    fine_scores = [score(t) for t in fine]
    best = float(fine[int(np.argmax(fine_scores))])
    if max(fine_scores) < score(0.0) * 1.03:
        return 0.0
    return round(best, 1)
