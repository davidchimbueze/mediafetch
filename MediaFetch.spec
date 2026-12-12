# -*- mode: python ; coding: utf-8 -*-
import os
import re
import sys
from PyInstaller.utils.hooks import collect_all

# Read single-source-of-truth APP_VERSION from core/config.py without side effects
_spec_dir = os.path.abspath(SPECPATH)
with open(os.path.join(_spec_dir, 'core', 'config.py'), 'r', encoding='utf-8') as _f:
    _ver_match = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', _f.read(), re.MULTILINE)
APP_VERSION = os.environ.get('MEDIAFETCH_VERSION') or (_ver_match.group(1) if _ver_match else '3.0.0')

_nums = [int(n) for n in re.findall(r'\d+', APP_VERSION)]
_ver_tuple = tuple((_nums + [0, 0, 0, 0])[:4])
_file_ver_str = '.'.join(str(n) for n in _ver_tuple)

win_version_info = None
if sys.platform == 'win32':
    from PyInstaller.utils.win32.versioninfo import (
        VSVersionInfo,
        FixedFileInfo,
        StringFileInfo,
        StringTable,
        StringStruct,
        VarFileInfo,
        VarStruct,
    )

    win_version_info = VSVersionInfo(
        ffi=FixedFileInfo(
            filevers=_ver_tuple,
            prodvers=_ver_tuple,
            mask=0x3F,
            flags=0x0,
            OS=0x40004,
            fileType=0x1,
            subtype=0x0,
            date=(0, 0),
        ),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        '040904B0',
                        [
                            StringStruct('CompanyName', 'MediaFetch'),
                            StringStruct('FileDescription', 'MediaFetch'),
                            StringStruct('FileVersion', _file_ver_str),
                            StringStruct('InternalName', 'MediaFetch'),
                            StringStruct('LegalCopyright', 'Copyright (c) 2026 Chimbueze David Okoroji'),
                            StringStruct('OriginalFilename', 'MediaFetch.exe'),
                            StringStruct('ProductName', 'MediaFetch'),
                            StringStruct('ProductVersion', APP_VERSION),
                        ],
                    )
                ]
            ),
            VarFileInfo([VarStruct('Translation', [1033, 1200])]),
        ],
    )

datas = [
    ('app_icon.ico', '.'),
    ('app_icon.png', '.'),
    ('brand_banner.png', '.'),
]
binaries = []
hiddenimports = [
    'darkdetect',
    'mutagen.mp3',
    'mutagen.id3',
    'mutagen.mp4',
    'mutagen.flac',
    'mutagen.wave',
    'PIL._tkinter_finder',
    'desktop.app',
    'core.engine',
    'core.queue',
    'core.config',
    'core.models',
    'core.updater',
]

# Comprehensive collection of core packages
for pkg in ['customtkinter', 'yt_dlp', 'mutagen', 'PIL', 'certifi', 'requests', 'curl_cffi']:
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['torch', 'tensorflow', 'scipy', 'numpy', 'matplotlib', 'pandas', 'IPython', 'jupyter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='MediaFetch',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='app_icon.ico',
    version=win_version_info,
)
