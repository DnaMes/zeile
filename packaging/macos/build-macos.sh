#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
# Build the macOS packages on a Mac (nothing is cross-compiled):
#   dist/zeile-<version>-macos-<arch>.dmg   zeile.app and an Applications link
#   dist/zeile-<version>-macos-<arch>.zip   the same zeile.app, zipped with ditto
# Unsigned and not notarised: the app is only ad-hoc signed (arm64 refuses to run
# anything unsigned). See packaging/macos/README.md for the Gatekeeper workaround.
#   packaging/macos/build-macos.sh VERSION ARCH     (ARCH: arm64 or x86_64)
set -euo pipefail

readonly VERSION="${1:?usage: build-macos.sh VERSION ARCH}"
readonly ARCH="${2:?usage: build-macos.sh VERSION ARCH}"
cd "$(dirname "$0")/../.."

readonly PYTHON="${PYTHON:-python3}"
readonly APP="dist/pyi/zeile.app"
readonly BASE="dist/zeile-${VERSION}-macos-${ARCH}"

"$PYTHON" -m PyInstaller --noconfirm --clean --distpath dist/pyi \
    --workpath build/pyinstaller packaging/desktop/zeile.spec

codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

rm -f "${BASE}.zip" "${BASE}.dmg"
# ditto keeps symlinks, permissions and the code signature intact; zip(1) does not.
ditto -c -k --sequesterRsrc --keepParent "$APP" "${BASE}.zip"

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
ditto "$APP" "$stage/zeile.app"
cp LICENSE PRIVACY.md "$stage/"
ln -s /Applications "$stage/Applications"
hdiutil create -volname "zeile ${VERSION}" -srcfolder "$stage" -ov -format UDZO "${BASE}.dmg"

ls -l dist/*.zip dist/*.dmg
