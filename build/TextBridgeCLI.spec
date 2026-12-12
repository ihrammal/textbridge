# -*- mode: python ; coding: utf-8 -*-
r"""PyInstaller spec for the TextBridge Pro console command.

The GUI and the command line share one Python package but not one executable: TextBridge.exe is a
windowed program, so a console command needs its own binary. This one-file build produces
``textbridge-cli.exe``; build.ps1 copies it next to TextBridge.exe and adds the ``textbridge.cmd``
wrapper so both share the same installed folder and the same Alpha profile and licence.

wxPython is deliberately excluded. The command line imports only services, licensing and i18n.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve().parent  # repository root, which contains TextBridgeCLI.py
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
    [str(ROOT / "TextBridgeCLI.py")],
    pathex=[str(ROOT / "python")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tests", "pytest", "unittest", "wx", "textbridge.ui", "textbridge.a11y",
              "textbridge.appearance"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="textbridge-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
