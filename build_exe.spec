# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec file for building standalone Windows MultiTool.exe (with bundled FFmpeg)."""

from PyInstaller.utils.hooks import collect_all

datas = [
    ("assets", "assets"),
]
binaries = []
hiddenimports = [
    "pymupdf",
    "fitz",
    "docx",
    "yt_dlp",
    "imageio_ffmpeg",
    "certifi",
    "bs4",
    "cv2",
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "tokenizers",
    "huggingface_hub",
    "win32com",
    "win32com.client",
    "pythoncom",
    "pywintypes",
]

for pkg in ("imageio_ffmpeg", "yt_dlp", "certifi", "cv2", "faster_whisper", "ctranslate2", "onnxruntime"):
    pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_bins
    hiddenimports += pkg_hidden

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.Qt3DCore",
        "PySide6.QtQuick",
        "PySide6.QtQml",
        "tkinter",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="MultiTool",
    icon="assets/icon.ico",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)
