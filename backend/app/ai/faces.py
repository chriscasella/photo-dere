"""Finding faces in photos and telling who is who, offline.

Two models from InsightFace's buffalo_l set, installed as the Faces pack:

* det_10g (SCRFD) finds each face and five points on it: the eyes, the nose
  and the corners of the mouth.
* w600k_r50 (ArcFace) turns a face, lined up by those five points, into 512
  numbers. Two photos of the same person give similar numbers (a high cosine
  similarity) even years apart, in black and white, or at an angle.

Nothing here decides who someone is on its own: matches are only ever
suggestions until a person confirms them."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

log = logging.getLogger(__name__)

DET_FILE = "det_10g.onnx"
REC_FILE = "w600k_r50.onnx"
MODEL_NAME = "InsightFace buffalo_l"

DET_SIDE = 1024        # the long side of the picture the finder sees
DET_THRESHOLD = 0.6    # how sure the finder must be that it's a face
NMS_THRESHOLD = 0.4
MIN_FACE = 22          # faces smaller than this (in DET_SIDE pixels) are too blurry to recognize
REC_SIZE = 112

# Where the five points sit on a lined-up 112×112 face (ArcFace's template).
_TEMPLATE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                      [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float32)


@dataclass
class Face:
    box: tuple[float, float, float, float]   # x, y, w, h as fractions of the picture
    score: float                             # the finder's confidence
    landmarks: np.ndarray                    # (5, 2) in fractions of the picture
    embedding: np.ndarray                    # (512,) float32, length 1


class FacesUnavailable(RuntimeError):
    pass


def model_dir() -> Path:
    from . import packs
    return packs.ai_dir() / "models"


def installed() -> bool:
    from . import packs
    return packs.installed_variant(packs.FACES.key) is not None


# --- Model sessions ------------------------------------------------------------

_lock = threading.Lock()
_sessions: dict[str, Any] = {}


def _session(name: str) -> Any:
    sess = _sessions.get(name)
    if sess is None:
        path = model_dir() / name
        if not path.is_file():
            raise FacesUnavailable("The Faces pack isn't installed.")
        from .runtime import _create
        # The processor is fast enough here (a fraction of a second a photo) and
        # it avoids tying up the graphics card's memory while other AI tools run.
        sess = _create(path, "cpu")
        _sessions[name] = sess
    return sess


def release() -> None:
    with _lock:
        _sessions.clear()


# --- Finding faces --------------------------------------------------------------


def _nms(boxes: np.ndarray, scores: np.ndarray, threshold: float) -> list[int]:
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1 + 1) * (y2 - y1 + 1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size:
        i = int(order[0])
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0.0, xx2 - xx1 + 1) * np.maximum(0.0, yy2 - yy1 + 1)
        overlap = inter / (areas[i] + areas[order[1:]] - inter)
        order = order[1:][overlap <= threshold]
    return keep


def detect(img: Image.Image) -> list[tuple[np.ndarray, float, np.ndarray]]:
    """Faces in an RGB picture: (box x1,y1,x2,y2, score, 5 points), in its pixels."""
    w, h = img.size
    scale = DET_SIDE / max(w, h)
    sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
    pw, ph = -(-sw // 32) * 32, -(-sh // 32) * 32   # the model needs multiples of 32
    canvas = np.zeros((ph, pw, 3), dtype=np.float32)
    canvas[:sh, :sw] = np.asarray(img.resize((sw, sh), Image.Resampling.BILINEAR), dtype=np.float32)
    blob = ((canvas - 127.5) / 128.0).transpose(2, 0, 1)[None]

    sess = _session(DET_FILE)
    outs = sess.run(None, {sess.get_inputs()[0].name: np.ascontiguousarray(blob)})
    boxes, scores, points = [], [], []
    for i, stride in enumerate((8, 16, 32)):
        score = outs[i].reshape(-1)
        dist = outs[i + 3].reshape(-1, 4) * stride
        kps = outs[i + 6].reshape(-1, 10) * stride
        gh, gw = ph // stride, pw // stride
        cy, cx = np.mgrid[:gh, :gw]
        centers = np.repeat(np.stack([cx, cy], axis=-1).reshape(-1, 2) * stride, 2, axis=0).astype(np.float32)
        hit = score >= DET_THRESHOLD
        if not hit.any():
            continue
        c, d, k = centers[hit], dist[hit], kps[hit]
        boxes.append(np.stack([c[:, 0] - d[:, 0], c[:, 1] - d[:, 1], c[:, 0] + d[:, 2], c[:, 1] + d[:, 3]], axis=1))
        points.append(np.stack([c[:, 0:1] + k[:, 0::2], c[:, 1:2] + k[:, 1::2]], axis=-1))
        scores.append(score[hit])
    if not boxes:
        return []
    b, s, p = np.concatenate(boxes), np.concatenate(scores), np.concatenate(points)
    found = []
    for i in _nms(b, s, NMS_THRESHOLD):
        x1, y1, x2, y2 = b[i]
        if min(x2 - x1, y2 - y1) < MIN_FACE:
            continue
        found.append((b[i] / scale, float(s[i]), p[i] / scale))
    return found


# --- Recognizing them ---------------------------------------------------------


def _similarity(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """The rotation, scale and shift that best moves points src onto dst (Umeyama)."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    s0, d0 = src - mu_s, dst - mu_d
    cov = d0.T @ s0 / len(src)
    u, sig, vt = np.linalg.svd(cov)
    sign = np.ones(2)
    if np.linalg.det(cov) < 0:
        sign[1] = -1
    r = u @ np.diag(sign) @ vt
    scale = (sig * sign).sum() / s0.var(0).sum()
    m = np.eye(3)
    m[:2, :2] = scale * r
    m[:2, 2] = mu_d - scale * r @ mu_s
    return m


def align(img: Image.Image, points: np.ndarray) -> Image.Image:
    """The face lined up the way the recognizer was trained: 112×112, eyes level."""
    m = _similarity(points.astype(np.float64), _TEMPLATE.astype(np.float64))
    inv = np.linalg.inv(m)  # PIL wants output -> input
    return img.transform((REC_SIZE, REC_SIZE), Image.Transform.AFFINE,
                         data=tuple(inv[:2].reshape(-1)), resample=Image.Resampling.BILINEAR)


def embed(faces: list[Image.Image]) -> np.ndarray:
    if not faces:
        return np.zeros((0, 512), dtype=np.float32)
    batch = np.stack([np.asarray(f, dtype=np.float32) for f in faces])
    batch = ((batch - 127.5) / 127.5).transpose(0, 3, 1, 2)
    sess = _session(REC_FILE)
    out = sess.run(None, {sess.get_inputs()[0].name: np.ascontiguousarray(batch)})[0].astype(np.float32)
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-6)


def find_faces(img: Image.Image) -> list[Face]:
    """Every recognizable face in a picture, largest first."""
    img = img.convert("RGB")  # black and white scans become three equal channels
    w, h = img.size
    with _lock:
        found = detect(img)
        vectors = embed([align(img, pts) for _, _, pts in found])
    faces = []
    for (box, score, pts), vec in zip(found, vectors):
        x1, y1, x2, y2 = (float(v) for v in box)
        x1, y1, x2, y2 = max(0.0, x1), max(0.0, y1), min(float(w), x2), min(float(h), y2)
        faces.append(Face((x1 / w, y1 / h, (x2 - x1) / w, (y2 - y1) / h), score,
                          (pts / np.array([w, h], dtype=np.float32)).astype(np.float32), vec))
    faces.sort(key=lambda f: f.box[2] * f.box[3], reverse=True)
    return faces


def crop(img: Image.Image, box: tuple[float, float, float, float], size: int = 192) -> Image.Image:
    """A square picture of one face with some room around it, for showing."""
    w, h = img.size
    x, y, bw, bh = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    side = max(bw, bh) * 1.6
    cx, cy = x + bw / 2, y + bh / 2
    left, top = cx - side / 2, cy - side / 2
    out = img.convert("RGB").crop((round(left), round(top), round(left + side), round(top + side)))
    return out.resize((size, size), Image.Resampling.LANCZOS)
