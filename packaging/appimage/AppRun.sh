#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
# Entry point of the AppImage (replaces the AppRun.sh quick-sharun generates, which starts a
# bundled program named by argv[0] or by the first argument). This one always starts zeile;
# every argument is a file, so it goes behind `--`.
set -e
# shellcheck source=/dev/null
. "$APPDIR/AppRun.setup"
exec "$APPDIR/bin/zeile" -- "$@"
