"""Finding bundled models and running them with ONNX Runtime.

The graphics card is used through DirectML when it works (any DirectX 12 GPU,
including integrated ones); otherwise, or if the card misbehaves, the model
runs on the processor. A failure on the GPU is retried once on the CPU and the
GPU is then avoided for the rest of the session."""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .. import config, paths

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelInfo:
    key: str
    task: str
    file: str
    title: str
    description: str
    name: str        # recorded with each version it produces
    version: str
    license: str
    source: str


# The first installed model of a task is the default. On real family scans the
# modelscope weights give believable greens, skies and skin tones, while the
# artistic weights often leave old photos looking barely tinted (sepia-like).
MODELS: dict[str, ModelInfo] = {m.key: m for m in [
    ModelInfo(
        key="ddcolor_modelscope", task="colorize", file="ddcolor_modelscope.onnx",
        title="Natural", description="Believable everyday colors: skin, grass, sky, clothing. Best for most photos.",
        name="DDColor (modelscope)", version="1.0", license="Apache-2.0",
        source="https://huggingface.co/piddnad/ddcolor_modelscope",
    ),
    ModelInfo(
        key="ddcolor_artistic", task="colorize", file="ddcolor_artistic.onnx",
        title="Soft", description="Faint, muted color. Try it if Natural looks too strong.",
        name="DDColor (artistic)", version="1.0", license="Apache-2.0",
        source="https://huggingface.co/piddnad/ddcolor_artistic",
    ),
]}


def default_model(task: str) -> str | None:
    found = available(task)
    return found[0].key if found else None


class ModelUnavailable(RuntimeError):
    pass


def models_dir() -> Path:
    override = os.environ.get("PHOTO_ARCHIVE_MODELS_DIR")
    return Path(override) if override else paths.resource_dir() / "models"


def model_path(key: str) -> Path:
    if key not in MODELS:
        raise ModelUnavailable(f"Unknown model {key!r}")
    return models_dir() / MODELS[key].file


def available(task: str) -> list[ModelInfo]:
    return [m for m in MODELS.values() if m.task == task and model_path(m.key).is_file()]


# --- Sessions -----------------------------------------------------------------

_lock = threading.Lock()
_session: tuple[str, str, Any] | None = None   # (model key, device, session): one model in memory at a time
_gpu_failed = False
_last_seconds: dict[tuple[str, str], float] = {}


def _wants_gpu() -> bool:
    if _gpu_failed:
        return False
    if config.load().get("ai_device", "auto") == "cpu":
        return False
    import onnxruntime as ort
    return "DmlExecutionProvider" in ort.get_available_providers()


def _physical_cores() -> int:
    n = os.cpu_count() or 2
    return max(1, n // 2) if n >= 4 else n  # leave hyper-threads for the UI


def _create(path: Path, device: str) -> Any:
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.log_severity_level = 3
    if device == "gpu":
        # Required by the DirectML provider.
        opts.enable_mem_pattern = False
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    else:
        opts.intra_op_num_threads = _physical_cores()
        # Without the arena, peak memory for the large models drops by about
        # 1 GB (measured: 2.8 GB -> 1.9 GB), which matters on 8 GB computers.
        opts.enable_cpu_mem_arena = False
        opts.enable_mem_pattern = False
        providers = ["CPUExecutionProvider"]
    return ort.InferenceSession(str(path), sess_options=opts, providers=providers)


def _get_session(key: str, device: str) -> Any:
    global _session
    if _session and _session[0] == key and _session[1] == device:
        return _session[2]
    path = model_path(key)
    if not path.is_file():
        raise ModelUnavailable(f"The {MODELS[key].title} model isn't installed.")
    _session = None  # release the previous model before loading the next
    sess = _create(path, device)
    _session = (key, device, sess)
    return sess


def run(key: str, inputs: np.ndarray) -> np.ndarray:
    """Run a single-input, single-output model, on the GPU if possible."""
    global _gpu_failed, _session
    with _lock:
        device = "gpu" if _wants_gpu() else "cpu"
        start = time.monotonic()
        try:
            sess = _get_session(key, device)
            name = sess.get_inputs()[0].name
            out = sess.run(None, {name: inputs})[0]
        except ModelUnavailable:
            raise
        except Exception:
            if device != "gpu":
                raise
            log.exception("The graphics card failed to run %s; using the processor instead", key)
            _gpu_failed = True
            _session = None
            device = "cpu"
            start = time.monotonic()
            sess = _get_session(key, device)
            out = sess.run(None, {sess.get_inputs()[0].name: inputs})[0]
        _last_seconds[(key, device)] = time.monotonic() - start
        return out


def expected_seconds(key: str) -> float | None:
    """How long the model took last time on the device it will use next."""
    device = "gpu" if _wants_gpu() else "cpu"
    return _last_seconds.get((key, device))


def device_label() -> str:
    try:
        return "graphics card" if _wants_gpu() else "processor"
    except Exception:
        return "processor"


def release() -> None:
    global _session
    with _lock:
        _session = None
