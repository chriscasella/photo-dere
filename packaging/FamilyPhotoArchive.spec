# PyInstaller spec: one-folder, windowed build of the desktop app.
# Build with scripts/build.ps1 (which builds the UI first).
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent
BACKEND = ROOT / "backend"

datas = [
    (str(ROOT / "frontend" / "dist"), "frontend/dist"),
    (str(BACKEND / "app" / "migrations"), "app/migrations"),
    (str(BACKEND / "app" / "geodata"), "app/geodata"),
    # The family website: its pages, look and script, and the Worker that guards it.
    (str(BACKEND / "app" / "share" / "site"), "app/share/site"),
    (str(BACKEND / "app" / "share" / "worker.js"), "app/share"),
    (str(BACKEND / "app" / "share" / "d1_schema.sql"), "app/share"),
]
# Offline AI models (see models/README.md). Missing ones just hide the feature.
for model in sorted((ROOT / "models").glob("*.onnx")):
    datas.append((str(model), "models"))

binaries = collect_dynamic_libs("onnxruntime")  # includes DirectML.dll

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("app")
    + ["imagecodecs._imcd", "imagecodecs._zlib", "imagecodecs._deflate", "imagecodecs._jpeg8"]
)

a = Analysis(
    [str(BACKEND / "desktop.py")],
    pathex=[str(BACKEND)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest", "playwright", "IPython", "matplotlib", "onnx", "sympy"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FamilyPhotoArchive",
    icon=str(ROOT / "packaging" / "assets" / "app.ico"),
    console=False,
    disable_windowed_traceback=False,
    version=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="FamilyPhotoArchive",
)
