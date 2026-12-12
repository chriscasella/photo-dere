"""Tiny stand-in ONNX models with the same interface as the real ones, for
tests and the UI tour (the real models are hundreds of megabytes)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

MODEL_SIZE = 512


def fake_colorizer(path: Path, ab: tuple[float, float] = (15.0, 35.0)) -> None:
    """DDColor's interface, predicting one colour (a, b) everywhere."""
    import onnx
    from onnx import TensorProto, helper

    n = MODEL_SIZE
    const = np.array(ab, dtype=np.float32).reshape(1, 2, 1, 1)
    nodes = [
        helper.make_node("Slice", ["input", "starts", "ends", "axes"], ["two"]),
        helper.make_node("Mul", ["two", "zero"], ["zeros"]),
        helper.make_node("Add", ["zeros", "ab"], ["output"]),
    ]
    inits = [
        helper.make_tensor("starts", TensorProto.INT64, [1], [0]),
        helper.make_tensor("ends", TensorProto.INT64, [1], [2]),
        helper.make_tensor("axes", TensorProto.INT64, [1], [1]),
        helper.make_tensor("zero", TensorProto.FLOAT, [], [0.0]),
        helper.make_tensor("ab", TensorProto.FLOAT, const.shape, const.ravel().tolist()),
    ]
    graph = helper.make_graph(
        nodes, "fake_ddcolor",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 3, n, n])],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 2, n, n])],
        inits,
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 8
    onnx.save(model, str(path))
