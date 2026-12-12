# Offline AI models

The app looks here (or in `PHOTO_ARCHIVE_MODELS_DIR`) for ONNX models. They are
not in git. Produce them with `packaging/models/export_ddcolor.py` from the
official DDColor weights (Apache-2.0):

| File | Source weights | Shown in the app as |
| --- | --- | --- |
| `ddcolor_artistic.onnx` | huggingface.co/piddnad/ddcolor_artistic | Natural (default) |
| `ddcolor_modelscope.onnx` | huggingface.co/piddnad/ddcolor_modelscope | Vivid |

A feature whose model file is missing is hidden in the app.

SHA-256 of the exports used for v1 (torch 2.15.0, onnx 1.23.2, onnxsim, opset 17):

- `ddcolor_artistic.onnx`  5f37a71630c28973612db8ffa4a1165b82e13eabaaa533377020a9d4b4243bfe
- `ddcolor_modelscope.onnx` 990ca9a497b98af2e1efc235feefcc5762dbe40ff9a0227e8249696d07f94b73
