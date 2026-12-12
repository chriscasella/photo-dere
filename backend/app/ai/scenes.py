"""Telling whether two photos were taken in the same place, offline.

DINOv2 (small, with registers) from Meta, installed as the Places pack, turns a
whole photo into a list of numbers. Two photos of the same house, yard, room or
beach give similar numbers (a high cosine similarity), even years apart.

It is a hint, not proof: on test photos of historic houses, two photos it rated
above 0.75 were of the same house about 80% of the time; staircases and
porches of different houses can look alike. So it's only ever used for
suggestions that a person confirms, and together with stronger hints such as
a photo coming from the same folder."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

MODEL_FILE = "dinov2-with-registers-small.onnx"
MODEL_NAME = "DINOv2 small (with registers)"
SIZE = 224
REGISTERS = 4   # the model's extra tokens after the first; they aren't parts of the picture
DIMS = 768      # the overall token and the average of the picture's parts, side by side
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class ScenesUnavailable(RuntimeError):
    pass


def model_path() -> Path:
    from . import packs
    return packs.ai_dir() / "models" / MODEL_FILE


def installed() -> bool:
    from . import packs
    return packs.installed_variant(packs.PLACES.key) is not None


_lock = threading.Lock()
_session: Any = None


def _get_session() -> Any:
    global _session
    if _session is None:
        path = model_path()
        if not path.is_file():
            raise ScenesUnavailable("The Places pack isn't installed.")
        from .runtime import _create
        _session = _create(path, "cpu")
    return _session


def release() -> None:
    global _session
    with _lock:
        _session = None


def prepare(img: Image.Image) -> np.ndarray:
    """The middle square of the photo at 224 pixels, without the edges, where
    scanned prints often have a border."""
    img = img.convert("RGB")
    w, h = img.size
    m = int(min(w, h) * 0.03)
    if m:
        img = img.crop((m, m, w - m, h - m))
        w, h = img.size
    s = SIZE / min(w, h)
    img = img.resize((max(SIZE, round(w * s)), max(SIZE, round(h * s))), Image.Resampling.BICUBIC)
    w, h = img.size
    left, top = (w - SIZE) // 2, (h - SIZE) // 2
    img = img.crop((left, top, left + SIZE, top + SIZE))
    a = (np.asarray(img, dtype=np.float32) / 255.0 - _MEAN) / _STD
    return a.transpose(2, 0, 1)[None]


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def pool(hidden: np.ndarray) -> np.ndarray:
    """(tokens, 384) -> 768 numbers of length 1: the overall token and the
    average of the picture's parts, each counting half."""
    cls = _unit(hidden[0])
    parts = _unit(hidden[1 + REGISTERS:].mean(axis=0))
    return (np.concatenate([cls, parts]) / np.sqrt(2.0)).astype(np.float32)


def embed(img: Image.Image) -> np.ndarray:
    with _lock:
        sess = _get_session()
        name = sess.get_inputs()[0].name
        out = sess.run(None, {name: prepare(img)})[0]
    return pool(out[0])
