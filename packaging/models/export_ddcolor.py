"""Developer tool: export the official DDColor weights to ONNX.

Not shipped and never run by the app. Needs a throwaway environment with
torch (CPU), onnx, onnxsim, onnxruntime and a checkout of the official repo
(https://github.com/piddnad/DDColor, Apache-2.0):

    python export_ddcolor.py --repo path/to/DDColor \
        --weights path/to/ddcolor_modelscope/pytorch_model.bin \
        --size large --out ../../models/ddcolor_modelscope.onnx

The weights come from https://huggingface.co/piddnad/ddcolor_modelscope
(also ddcolor_artistic and ddcolor_paper_tiny). Unlike the upstream script,
weights are loaded strictly, so a mismatched checkpoint fails loudly instead
of exporting a half-initialised network, and the export is checked against
PyTorch before it is accepted.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

import numpy as np


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--weights", required=True, type=Path)
    ap.add_argument("--size", choices=["tiny", "large"], required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--input-size", type=int, default=512)
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args()

    sys.path.insert(0, str(args.repo.resolve()))
    import onnx
    import onnxruntime as ort
    import onnxsim
    import torch
    from basicsr.archs.ddcolor_arch import DDColor

    n = args.input_size
    model = DDColor(
        encoder_name="convnext-t" if args.size == "tiny" else "convnext-l",
        decoder_name="MultiScaleColorDecoder",
        input_size=[n, n],
        num_output_channels=2,
        last_norm="Spectral",
        do_normalize=False,
        num_queries=100,
        num_scales=3,
        dec_layers=9,
    )
    ckpt = torch.load(args.weights, map_location="cpu", weights_only=True)
    state = ckpt["params"] if isinstance(ckpt, dict) and "params" in ckpt else ckpt
    model.load_state_dict(state, strict=True)
    model.eval()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix(".raw.onnx")
    example = torch.rand(1, 3, n, n)
    with torch.inference_mode():
        torch.onnx.export(model, example, str(tmp), opset_version=args.opset,
                          input_names=["input"], output_names=["output"], dynamo=False)

    simplified, ok = onnxsim.simplify(onnx.load(str(tmp)))
    if not ok:
        raise SystemExit("onnxsim could not validate the simplified model")
    onnx.save(simplified, str(args.out))
    tmp.unlink()

    # The export must agree with PyTorch on a realistic grey input.
    g = np.linspace(0, 1, n * n, dtype=np.float32).reshape(1, 1, n, n)
    x = np.repeat(g, 3, axis=1)
    with torch.inference_mode():
        want = model(torch.from_numpy(x)).numpy()
    sess = ort.InferenceSession(str(args.out), providers=["CPUExecutionProvider"])
    got = sess.run(None, {"input": x})[0]
    err = float(np.abs(want - got).max())
    print(f"output {got.shape}, ab range {got.min():.1f}..{got.max():.1f}, max |torch-onnx| = {err:.2e}")
    if err > 1e-2:
        raise SystemExit("ONNX output differs from PyTorch")

    h = hashlib.sha256(args.out.read_bytes()).hexdigest()
    print(f"{args.out.name}  {args.out.stat().st_size / 2**20:.0f} MB  sha256 {h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
