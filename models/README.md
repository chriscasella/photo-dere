# Offline AI models

The app looks here (or in `PHOTO_ARCHIVE_MODELS_DIR`) for ONNX models. They are
not in git. Produce them with `packaging/models/export_ddcolor.py` from the
official DDColor weights (Apache-2.0):

| File | Source weights | Shown in the app as |
| --- | --- | --- |
| `ddcolor_modelscope.onnx` | huggingface.co/piddnad/ddcolor_modelscope | Natural |
| `ddcolor_artistic.onnx` | huggingface.co/piddnad/ddcolor_artistic | Vivid |
| `ddcolor_paper_tiny.onnx` | huggingface.co/piddnad/ddcolor_paper_tiny | Quick |

A feature whose model file is missing is hidden in the app.
