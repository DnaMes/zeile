#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
# The AppImage's environment, installed as AppRun.setup and sourced by AppRun.sh. The smoke
# test sources it too, so it runs the bundled interpreter in the same environment.
# Needs APPDIR (set by sharun's AppRun) and APPIMAGE_UID.
export PATH="$APPDIR/bin:$PATH"
export APPDIR
if [ -f "$APPDIR/AppRun.lib" ]; then
    # shellcheck source=/dev/null
    . "$APPDIR/AppRun.lib"
    for hook in "$APPDIR"/bin/*.hook; do
        [ -e "$hook" ] || continue
        # shellcheck source=/dev/null
        . "$hook"
    done
fi
