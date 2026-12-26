# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
ICON = ROOT / "windows" / "minerhub.ico"

hiddenimports = [
    "cryptography",
    "cryptography.hazmat.primitives.ciphers.aead",
    "eth_account",
    "eth_keys",
    "eth_utils",
    "rlp",
    "pynvml",
    "pyqtgraph",
    "yaml",
    "minerhub.changelog",
    "minerhub.dependencies",
    "minerhub.dendra_logs",
    "minerhub.dendra_tx",
    "minerhub.session",
    "minerhub.updater",
    "minerhub.vault_helper",
]

a = Analysis(
    [str(ROOT / "minerhub" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "assets"), "assets"), (str(ROOT / "LICENSE"), ".")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PyInstaller", "pytest", "tkinter"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

icon = str(ICON) if sys.platform == "win32" else None

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MinerHub",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=icon,
)

vault_exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MinerHubVault",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    icon=icon,
)

coll = COLLECT(
    exe,
    vault_exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MinerHub",
)
