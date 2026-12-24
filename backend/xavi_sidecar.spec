# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-dir spec for bundling the Xavi Python sidecar on Windows.

Build:
    backend\\.venv\\Scripts\\pip install pyinstaller
    backend\\.venv\\Scripts\\pyinstaller backend/xavi_sidecar.spec --distpath dist-sidecar
"""

block_cipher = None

a = Analysis(
    ['server.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=[
        'uvicorn.logging',
        'uvicorn.loops.auto',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan.on',
        'pyaudiowpatch',
        'faster_whisper',
        'ctranslate2',
        'onnxruntime',
        'soxr',
        'pypdf',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'pytest'],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='xavi-sidecar',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name='xavi-sidecar',
)
