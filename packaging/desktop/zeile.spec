# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
# PyInstaller spec for the Windows and macOS builds (one-dir; a macOS .app on top).
#   pyinstaller --noconfirm --distpath dist --workpath build/pyinstaller packaging/desktop/zeile.spec
# Run it on the platform it builds for; nothing is cross-compiled.
import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parents[1]  # noqa: F821 - provided by PyInstaller
VERSION = re.search(
    r'^version\s*=\s*"([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M
).group(1)
ICON_PNG = ROOT / "icons" / "hicolor" / "512x512" / "apps" / "zeile.png"
ICON_ICO = ROOT / "packaging" / "windows" / "zeile.ico"

from PyInstaller.utils.hooks import collect_submodules, copy_metadata  # noqa: E402

# python-markdown loads "extra", "toc", "pymdownx.tasklist" ... by name (entry points and
# dotted imports), and Pygments loads lexers by name: none of that is visible to PyInstaller.
hiddenimports = [
    *collect_submodules("markdown"),
    *collect_submodules("pymdownx"),
    *collect_submodules("pygments"),
]
metadata = [*copy_metadata("markdown"), *copy_metadata("pymdown-extensions"), *copy_metadata("pywebview")]
if sys.platform == "win32":
    hiddenimports += [
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        "clr_loader",
        "pythonnet",
    ]
elif sys.platform == "darwin":
    hiddenimports += [
        "webview.platforms.cocoa",
        "PyObjCTools.AppHelper",
        "objc",
        "AppKit",
        "Foundation",
        "WebKit",
        "Quartz",
        "Security",
        "UniformTypeIdentifiers",
    ]

a = Analysis(  # noqa: F821
    [str(ROOT / "zeile_desktop.py")],
    pathex=[str(ROOT)],
    datas=[
        # documents.read_asset, launch_asset_path and i18n all resolve these next to
        # their own module, which in a frozen app is the bundle's data root.
        (str(ROOT / "assets"), "assets"),
        (str(ROOT / "locale"), "locale"),
        (str(ICON_PNG), "icons/hicolor/512x512/apps"),
        *metadata,
    ],
    hiddenimports=hiddenimports,
    excludes=["gi", "tkinter", "unittest", "pydoc_data", "test"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="zeile",
    console=False,
    # the .ico carries the small sizes as drawn; for macOS Pillow converts the PNG to .icns
    icon=str(ICON_ICO if sys.platform == "win32" else ICON_PNG),
    # Finder hands a double-clicked file over as an Apple Event, not as argv.
    argv_emulation=(sys.platform == "darwin"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="zeile")  # noqa: F821

if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll,
        name="zeile.app",
        icon=str(ICON_PNG),
        bundle_identifier="com.erdlabs.zeile",
        version=VERSION,
        info_plist={
            "CFBundleName": "zeile",
            "CFBundleDisplayName": "zeile",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.productivity",
            "NSHumanReadableCopyright": "Copyright (C) 2026 André Semek (erdlabs), GPL-3.0-or-later",
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "Markdown document",
                    "CFBundleTypeRole": "Viewer",
                    "LSHandlerRank": "Alternate",
                    "LSItemContentTypes": ["net.daringfireball.markdown"],
                    "CFBundleTypeExtensions": ["md", "markdown"],
                }
            ],
        },
    )
