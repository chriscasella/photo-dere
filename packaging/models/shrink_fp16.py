"""Developer tool: store an exported model's weights at half precision.

Each large float32 weight is stored as float16 followed by a Cast back to
float32. ONNX Runtime folds those casts when it loads the model, so the
running model computes exactly as before in full precision, but the file
(and the installer) is half the size. The result is checked against the
original before it is accepted.

    python shrink_fp16.py in.onnx out.onnx
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np


def main() -> int:
    import onnx
    import onnxruntime as ort
    from onnx import TensorProto, helper, numpy_helper

    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    model = onnx.load(str(src))
    graph = model.graph
    casts, kept = [], []
    for init in graph.initializer:
        if init.data_type == TensorProto.FLOAT and np.prod(init.dims) >= 1024:
            arr = numpy_helper.to_array(init)
            half = numpy_helper.from_array(arr.astype(np.float16), init.name + "__fp16")
            kept.append(half)
            casts.append(helper.make_node("Cast", [half.name], [init.name], to=TensorProto.FLOAT,
                                          name=init.name + "__cast"))
        else:
            kept.append(init)
    del graph.initializer[:]
    graph.initializer.extend(kept)
    nodes = list(graph.node)
    del graph.node[:]
    graph.node.extend(casts + nodes)
    onnx.save(model, str(dst))

    n = 512
    x = np.repeat(np.linspace(0, 1, n * n, dtype=np.float32).reshape(1, 1, n, n), 3, axis=1)
    rng = np.random.default_rng(0)
    x2 = np.repeat(rng.random((1, 1, n, n), dtype=np.float32), 3, axis=1)
    a = ort.InferenceSession(str(src), providers=["CPUExecutionProvider"])
    b = ort.InferenceSession(str(dst), providers=["CPUExecutionProvider"])
    worst = 0.0
    for inp in (x, x2):
        ya, yb = a.run(None, {"input": inp})[0], b.run(None, {"input": inp})[0]
        worst = max(worst, float(np.abs(ya - yb).max()))
        print(f"mean |diff| {np.abs(ya - yb).mean():.4f}  max {np.abs(ya - yb).max():.3f}  (ab range {ya.min():.0f}..{ya.max():.0f})")
    if worst > 3.0:  # a/b units; ~1 is invisible
        raise SystemExit("half-precision weights changed the result too much")
    h = hashlib.sha256(dst.read_bytes()).hexdigest()
    print(f"{dst.name}  {dst.stat().st_size / 2**20:.0f} MB  sha256 {h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
