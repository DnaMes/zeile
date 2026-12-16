#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
# Build dist/zeile-<version>-x86_64.AppImage inside a Debian 13 container, as root. Use the image
# pinned by digest in .github/workflows/build-appimage.yml (env BASE_IMAGE):
#   docker run --rm -v "$PWD:/src" -w /src "debian:13@sha256:<digest>" packaging/appimage/build-appimage.sh
#
# Reproducible: apt reads a dated snapshot.debian.org mirror (DEBIAN_SNAPSHOT below), so two builds of
# one commit install the same package versions. To bump it, change DEBIAN_SNAPSHOT (and, if the image
# is older than the snapshot, BASE_IMAGE in the workflow: `docker buildx imagetools inspect debian:13`),
# build, then run packaging/appimage/smoke-appimage.sh on fedora:43 and ubuntu:24.04 as the workflow does.
# The package list and every bundled package's copyright file end up in share/doc/ inside the AppImage.
#
# The AppImage is portable: it bundles glibc and its loader, Python, PyGObject, GTK4,
# WebKitGTK 6.0 (with its helper processes and bubblewrap, so the WebKit sandbox stays on),
# the typelibs and the Python dependencies, all taken from the Debian 13 packages that
# packaging/debian/build-deb.sh depends on. The bundling is done by quick-sharun
# (https://github.com/pkgforge-dev/Anylinux-AppImages, MIT), pinned below by commit and
# sha256; quick-sharun itself downloads sharun, appimagetool, onelf and cross-libc-dlopen
# (all MIT) and verifies each against a sha256 compiled into the pinned script.
# It rewrites the hard-coded /usr paths inside libwebkitgtk, bwrap and python so the
# helpers are found inside the AppDir (WEBKIT_EXEC_PATH no longer exists since 2.52).
# Two parts of quick-sharun are replaced here: its bwrap wrapper (it drops WebKit's seccomp
# filter) by packaging/appimage/bwrap-wrapper.sh, and its AppRun.sh (it runs a bundled program
# named by the first argument) by one that always starts zeile.
set -euo pipefail

# Bumping the pin is a deliberate act: re-run the smoke test on two distributions first.
readonly QS_COMMIT=cdc69885fa843758679b7412dafcff854cd4d9a3
readonly QS_SHA256=ba66e4c3b7c31525a5c1aee65db2527f55dd0fc6cb1b99ff86ae0e6329a571c9
readonly QS_URL="https://raw.githubusercontent.com/pkgforge-dev/Anylinux-AppImages/$QS_COMMIT/useful-tools/quick-sharun.sh"

# The one place the snapshot is chosen: any snapshot.debian.org timestamp (it resolves to the nearest
# earlier snapshot of each archive), at or after the date of the pinned base image.
readonly DEBIAN_SNAPSHOT=20261215T000000Z

if [[ "$(uname -m)" != x86_64 ]]; then
    printf 'only x86_64 is built (got %s)\n' "$(uname -m)" >&2
    exit 2
fi
cd "$(dirname "$0")/../.."
SRC="$PWD"
readonly SRC
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)"
readonly VERSION

export DEBIAN_FRONTEND=noninteractive
cat > /etc/apt/sources.list.d/debian.sources <<SOURCES
Types: deb
URIs: http://snapshot.debian.org/archive/debian/$DEBIAN_SNAPSHOT/
Suites: trixie trixie-updates
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp

Types: deb
URIs: http://snapshot.debian.org/archive/debian-security/$DEBIAN_SNAPSHOT/
Suites: trixie-security
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp
SOURCES
# Snapshot Release files are old by design.
printf '%s\n' 'Acquire::Check-Valid-Until "false";' 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/99snapshot
apt-get update -qq
apt-get install -y -qq --no-install-recommends ca-certificates wget gettext file binutils patchelf \
    python3 python3-gi gir1.2-gtk-4.0 gir1.2-webkit-6.0 python3-markdown python3-pygments \
    python3-pymdownx python3-nh3 bubblewrap xdg-dbus-proxy glib-networking \
    gsettings-desktop-schemas librsvg2-common adwaita-icon-theme dbus-daemon dbus-x11 \
    desktop-file-utils >/dev/null

WORK="$(mktemp -d)"
readonly WORK
wget -qO "$WORK/quick-sharun" "$QS_URL"
echo "$QS_SHA256  $WORK/quick-sharun" | sha256sum -c - >/dev/null
chmod +x "$WORK/quick-sharun"

# Install zeile into the container's /usr, the layout quick-sharun deploys from. The launcher
# stage.sh writes names /usr/bin/python3; inside the AppImage it must use the bundled one.
packaging/stage.sh / /usr
cat > /usr/bin/zeile <<'LAUNCHER'
#!/bin/sh
exec "$APPDIR/bin/python3" "$APPDIR/share/zeile/zeile.py" "$@"
LAUNCHER
chmod 755 /usr/bin/zeile
sed -i 's|^Exec=.*|Exec=zeile %f|' /usr/share/applications/zeile.desktop

# quick-sharun copies lib/python3*/ whole. Debian keeps the standard library in /usr/lib/python3.N
# and the third-party packages in /usr/lib/python3/dist-packages, so build the one tree it expects.
# python3.N/dist-packages is a site directory the bundled interpreter searches by itself.
LIBDIR=/usr/lib/x86_64-linux-gnu
readonly LIBDIR
PYDIR="$(echo /usr/lib/python3.[0-9]*)"
readonly PYDIR
test -d "$PYDIR"
cp -a "$PYDIR" "$LIBDIR/${PYDIR##*/}"
install -d "$LIBDIR/${PYDIR##*/}/dist-packages"
# The dist-info directories carry the entry points (markdown extensions by short name, pygments plugins).
for pkg in gi markdown nh3 pygments pymdownx; do
    cp -a "/usr/lib/python3/dist-packages/$pkg" "$LIBDIR/${PYDIR##*/}/dist-packages/"
done
cp -a /usr/lib/python3/dist-packages/{PyGObject,markdown,nh3,pygments,pymdown_extensions}-*.dist-info \
    "$LIBDIR/${PYDIR##*/}/dist-packages/"
# the extension modules' own libraries must be deployed too
mapfile -t PY_EXT < <(find "$LIBDIR/${PYDIR##*/}/dist-packages" -name '*.so*' -type f)

mkdir -p "$WORK/AppDir" "$SRC/dist"
cd "$WORK"
export APPDIR="$WORK/AppDir"
export OUTPATH="$SRC/dist" OUTNAME="zeile-$VERSION-x86_64.AppImage"
export DESKTOP=/usr/share/applications/zeile.desktop
export ICON=/usr/share/icons/hicolor/512x512/apps/zeile.png
export MAIN_BIN=zeile DEPLOY_PYTHON=1 DEPLOY_GTK=1
# No tracing run (it needs a display); the modules zeile loads are passed explicitly instead.
export STRACE_MODE=0
# Software rendering only: GTK draws with cairo and no Mesa driver is deployed or loaded from the
# host. A markdown viewer needs no GPU, and loading the host's Mesa (zink, llvmpipe) through the
# bundled glibc crashed the window intermittently on Ubuntu 24.04.
export ALWAYS_SOFTWARE=1 USE_HOST_DRIVERS=1
"$WORK/quick-sharun" \
    /usr/bin/zeile \
    "$LIBDIR"/libgtk-4.so* \
    "$LIBDIR"/libwebkitgtk-6.0.so* \
    "$LIBDIR"/libjavascriptcoregtk-6.0.so* \
    "$LIBDIR"/libgirepository-1.0.so* \
    "${PY_EXT[@]}" \
    /usr/share/zeile \
    /usr/share/icons/Adwaita

# quick-sharun answers Debian's /usr/lib/x86_64-linux-gnu paths with a symlink lib/x86_64-linux-gnu -> .
# WebKit makes that directory a mount point in its bubblewrap sandbox, and bubblewrap refuses to mount
# onto a symlink ("Can't mount on symlink destination"). So the helper directory becomes real and
# everything else is reached through a link inside the directory.
ARCHLIB="$APPDIR/lib/x86_64-linux-gnu"
readonly ARCHLIB
rm "$ARCHLIB"
mkdir "$ARCHLIB"
mv "$APPDIR/lib/webkitgtk-6.0" "$ARCHLIB/webkitgtk-6.0"
ln -s x86_64-linux-gnu/webkitgtk-6.0 "$APPDIR/lib/webkitgtk-6.0"
for entry in "$APPDIR"/lib/*; do
    name="${entry##*/}"
    [[ "$name" == x86_64-linux-gnu || "$name" == webkitgtk-6.0 ]] && continue
    ln -s "../$name" "$ARCHLIB/$name"
done
test -x "$ARCHLIB/webkitgtk-6.0/WebKitWebProcess"

# WebKit draws on the CPU too, so its web process never initialises EGL.
printf '%s\n' 'WEBKIT_DISABLE_DMABUF_RENDERER=1' 'WEBKIT_DISABLE_COMPOSITING_MODE=1' >> "$APPDIR/.env"

# quick-sharun's bwrap wrapper strips WebKit's --seccomp filter. Keep the real bubblewrap as
# bwrap-real (a sharun launcher) behind our own wrapper, which leaves the filter alone.
mv "$APPDIR/shared/bin/bwrap" "$APPDIR/shared/bin/bwrap-real"
ln -f "$APPDIR/sharun" "$APPDIR/bin/bwrap-real"
rm "$APPDIR/bin/bwrap"
install -m 755 "$SRC/packaging/appimage/bwrap-wrapper.sh" "$APPDIR/bin/bwrap"

# Entry point: always zeile, never a bundled program picked by argv[0] or the first argument.
install -m 755 "$SRC/packaging/appimage/AppRun.sh" "$APPDIR/AppRun.sh"
install -m 644 "$SRC/packaging/appimage/AppRun.setup.sh" "$APPDIR/AppRun.setup"

# Not needed: a second browser shell inside the bundle.
rm -f "$APPDIR/bin/MiniBrowser" "$ARCHLIB/webkitgtk-6.0/MiniBrowser"

# Licence and provenance of what was bundled. The libraries come from the Debian packages installed in
# this container, so every one of them (a superset of the bundled ones, build tools included) ships its
# copyright file, plus the list of exact versions and the snapshot they came from.
install -Dm 644 "$SRC/LICENSE" "$APPDIR/share/doc/zeile/LICENSE"
{
    echo "# Debian 13 packages of the build container, snapshot.debian.org $DEBIAN_SNAPSHOT"
    dpkg-query -W -f '${Package} ${Version}\n' | sort
} > "$APPDIR/share/doc/zeile/debian-packages.txt"
while read -r pkg; do
    if [[ -f "/usr/share/doc/$pkg/copyright" ]]; then
        install -Dm 644 "/usr/share/doc/$pkg/copyright" "$APPDIR/share/doc/$pkg/copyright"
    else
        echo "warning: no copyright file for $pkg" >&2
    fi
done < <(dpkg-query -W -f '${Package}\n')
test -s "$APPDIR/share/doc/libwebkitgtk-6.0-4/copyright"

"$WORK/quick-sharun" --make-appimage
ls -l "$SRC/dist/$OUTNAME"
