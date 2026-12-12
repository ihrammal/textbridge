# -*- mode: python ; coding: utf-8 -*-
r"""PyInstaller spec for the TextBridge desktop application.

The frozen program contains only the Python application and its Python dependencies. The large
OCR assets stay outside the program folder, exactly as paths.py expects:

    TextBridge.exe
    _internal\                 PyInstaller runtime and Python packages
    help\                      accessible HTML help, including the Arabic folder
    sounds\                    optional interface sounds
    pdf\                       bundled Poppler (PDF rendering and text)
    image\                     optional bundled ImageMagick (deskew)
    paddle\                    optional bundled Paddle OCR runtime and models
    fonts\licenses\            notices and fonts

build.ps1 assembles that layout in artifacts\build\payload and the Inno Setup script installs it.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve().parent  # the repository root, which contains python/ and TextBridge.pyw
PACKAGE = ROOT / "python" / "textbridge"

datas = [(str(PACKAGE / "resources"), "textbridge/resources")]
for package in ("reportlab", "bidi"):
    try:
        datas += collect_data_files(package)
    except Exception:
        pass

hiddenimports = []
try:
    import importlib.util

    if importlib.util.find_spec("prism") is not None:
        hiddenimports.append("prism")
except Exception:
    pass

a = Analysis(
    [str(ROOT / "TextBridge.pyw")],
    pathex=[str(ROOT / "python")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tests", "pytest", "unittest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TextBridge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TextBridge",
)
