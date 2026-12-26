# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for portable ICS-first builds."""

from PyInstaller.utils.hooks import collect_data_files


application_name = "gcal-analyser"
application_data = collect_data_files("gcal_analyser")
timezone_data = collect_data_files("tzdata")

analysis = Analysis(
    ["src/gcal_analyser/cli.py"],
    pathex=["src"],
    binaries=[],
    datas=[
        *application_data,
        *timezone_data,
        ("config.toml", "."),
    ],
    hiddenimports=[
        "google.auth.transport.requests",
        "google.oauth2.credentials",
        "google_auth_oauthlib.flow",
        "googleapiclient.discovery",
        "tkinter.filedialog",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name=application_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
