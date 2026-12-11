# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for KVSrecorder (Windows, macOS, Linux).

Build from the repository root:

    pyinstaller packaging/kvsrecorder.spec --noconfirm --clean

Output:
    Windows  dist/KVSrecorder/KVSrecorder.exe   (folder, zipped by CI)
    macOS    dist/KVSrecorder.app               (packaged as .dmg by CI)
"""

import sys
from pathlib import Path

import imageio_ffmpeg

ROOT = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(ROOT))
from kvsrecorder import APP_NAME, __version__  # noqa: E402

# FFmpeg executable shipped by imageio-ffmpeg: declared as a *binary* so it
# keeps its exec bit, gets signed on macOS and lands where
# imageio_ffmpeg.get_ffmpeg_exe() looks for it.
ffmpeg_dir = Path(imageio_ffmpeg.__file__).parent / "binaries"
ffmpeg_bins = [
    (str(p), "imageio_ffmpeg/binaries")
    for p in ffmpeg_dir.glob("ffmpeg*")
    if p.is_file()
]
if not ffmpeg_bins:
    raise SystemExit(
        "imageio-ffmpeg has no bundled ffmpeg binary. "
        "Install it from a binary wheel: pip install --only-binary=:all: imageio-ffmpeg"
    )

datas = [(str(ROOT / "packaging" / "icon.png"), "packaging"),
         (str(ROOT / "LICENSE"), ".")]

if sys.platform == "win32":
    icon = str(ROOT / "packaging" / "icon.ico")
elif sys.platform == "darwin":
    icon = str(ROOT / "packaging" / "icon.icns")
else:
    icon = None

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=ffmpeg_bins,
    datas=datas,
    hiddenimports=["kvsrecorder.selftest"],
    excludes=[
        "tkinter", "IPython", "pytest", "PIL.ImageQt",
        # optional imports of matplotlib/fpdf2 not used by the app
        "scipy", "pandas", "lxml", "cryptography", "numba", "llvmlite", "librosa",
        "sklearn", "sympy", "jinja2",
        "matplotlib.backends.backend_qtagg", "matplotlib.backends.backend_qt",
        "matplotlib.backends.backend_tkagg", "matplotlib.backends.backend_webagg",
        "PyQt6.QtQml", "PyQt6.QtQuick", "PyQt6.QtWebEngineCore", "PyQt6.QtNetwork",
        "PyQt6.QtPdf", "PyQt6.QtSvg", "PyQt6.QtMultimedia",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=icon,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=APP_NAME)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=icon,
        bundle_identifier="io.github.steffriend.kvsrecorder",
        version=__version__,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            # Without this key macOS refuses microphone access.
            "NSMicrophoneUsageDescription":
                "KVSrecorder needs the microphone to record voice samples.",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "NSHumanReadableCopyright": "GNU GPL v3.0",
        },
    )
