# Offline AI models

The app looks here (or in `PHOTO_ARCHIVE_MODELS_DIR`) for ONNX models. They are
not in git. Produce them with `packaging/models/export_ddcolor.py` from the
official DDColor weights (Apache-2.0), then `packaging/models/shrink_fp16.py`
(stores weights at half precision; ONNX Runtime restores full precision on load,
so speed and memory are unchanged and output differs by at most 1/255 per pixel):

| File | Source weights | Shown in the app as |
| --- | --- | --- |
| `ddcolor_artistic.onnx` | huggingface.co/piddnad/ddcolor_artistic | Natural (default) |
| `ddcolor_modelscope.onnx` | huggingface.co/piddnad/ddcolor_modelscope | Vivid |

A feature whose model file is missing is hidden in the app.

SHA-256 of the shipped files (export: torch 2.15.0, onnx 1.23.2, onnxsim, opset 17; then shrink_fp16):

- `ddcolor_artistic.onnx`  c1105ec6c79fae562631171b4d97bbfd40d2abb3bd7bf3d16948169fca378301
- `ddcolor_modelscope.onnx` 16d728df3c0c7c3a573ce1a4b1447ccf5cd02cf2e6ceb2e217cd95715762f4f4
