#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
# Installed as bin/bwrap inside the AppImage; WebKit starts its web process through it.
#
# WebKit runs `bwrap --args FD -- HELPER ARGS...`; every sandbox option, the --seccomp filter
# included, travels through FD. The sandbox starts from an empty /tmp and does not see the
# AppImage mount, so the helper could not be started inside it. This wrapper adds only what
# the bundle needs, after the options in FD, and hands everything else to the real bubblewrap
# unchanged: FD stays open, so WebKit's seccomp filter still reaches bubblewrap. (The wrapper
# that quick-sharun ships drops --seccomp and mounts the host's whole /tmp instead.)
# It refuses any other invocation rather than guess.
set -eu

if [ "$#" -lt 4 ] || [ "$1" != --args ] || [ "$3" != -- ]; then
    printf 'bwrap wrapper: unexpected arguments, refusing to start without the sandbox\n' >&2
    exit 1
fi
fd=$2
helper=$4
shift 4

# WebKit's compiled-in helper paths were rewritten to /tmp/<name> symlinks into the AppDir
# (bin/01-path-mapping-hardcoded.hook). Inside the sandbox's own /tmp, bind the directories there
# (WebKit has already made some of them mount points for its helper directory).
hook="$APPDIR/bin/01-path-mapping-hardcoded.hook"
tmp_bin="$(sed -n 's/^_tmp_bin=//p' "$hook")"
tmp_lib="$(sed -n 's/^_tmp_lib=//p' "$hook")"
tmp_share="$(sed -n 's/^_tmp_share=//p' "$hook")"

# The helpers are sharun launchers; start the copy in bin/, as sharun's own wrapper does.
base="${helper##*/}"
[ ! -x "$APPDIR/bin/$base" ] || helper="$APPDIR/bin/$base"

exec "$APPDIR/bin/bwrap-real" --args "$fd" \
    --ro-bind "$APPDIR/bin" "/tmp/$tmp_bin" \
    --ro-bind "$APPDIR/lib" "/tmp/$tmp_lib" \
    --ro-bind "$APPDIR/share" "/tmp/$tmp_share" \
    --ro-bind "$APPDIR" "$APPDIR" \
    --setenv APPDIR "$APPDIR" \
    --setenv SHARUN_DIR "$APPDIR" \
    -- "$helper" "$@"
