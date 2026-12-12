"""Stands in for stable-diffusion.cpp's sd-cli in tests.

Reads the -r image, writes -o: the picture nudged by (SHIFT_Y, SHIFT_X)
pixels and tinted, like a model that recolors and slightly moves things.
Prints progress the way sd-cli does (carriage returns, step counter).
FAKE_SD_MODE=oom fails like an out-of-memory crash; =slow takes its time.
"""

import os
import sys
import time

import numpy as np
from PIL import Image

SHIFT_Y, SHIFT_X = 6, -4


def arg(name: str) -> str:
    i = sys.argv.index(name)
    return sys.argv[i + 1]


def main() -> int:
    mode = os.environ.get("FAKE_SD_MODE", "")
    log = os.environ.get("FAKE_SD_ARGS_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write("\x1f".join(sys.argv[1:]) + "\n")
    print("[I] loading tensors completed", flush=True)
    if mode == "oom":
        print("[E] CUDA error: out of memory", flush=True)
        return 1
    print("[I] sampling started: method=euler, steps=8", flush=True)
    steps = int(arg("--steps"))
    for i in range(1, steps + 1):
        sys.stdout.write(f"\r  |=====>     | {i}/{steps} -  0.10s/it")
        sys.stdout.flush()
        time.sleep(2 if mode == "slow" else 0.01)
    print("\n[I] vae_decode completed", flush=True)
    src = np.asarray(Image.open(arg("-r")).convert("RGB"), np.float32)
    w, h = int(arg("-W")), int(arg("-H"))
    assert (src.shape[1], src.shape[0]) == (w, h), "input should already be at work size"
    out = np.roll(src, (SHIFT_Y, SHIFT_X), axis=(0, 1))
    out = out * np.array([1.0, 0.85, 0.6])  # warm tint: the "color"
    Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)).save(arg("-o"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
