#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
# Run the AppImage on a distribution that has no GTK and no WebKit, headless under cage:
# the viewer stays up, and the rendered page holds heading, code block and table.
# The WebKit sandbox is left ON; the container must allow bubblewrap (user namespaces):
#   docker run --rm --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
#     --security-opt systempaths=unconfined -v "$PWD:/src:ro" fedora:43 \
#     /src/packaging/appimage/smoke-appimage.sh /src/dist/zeile-VERSION-x86_64.AppImage
set -euo pipefail

APPIMAGE="$(readlink -f "${1:?usage: smoke-appimage.sh path/to/zeile.AppImage}")"
readonly APPIMAGE
SMOKE_RENDER="$(dirname "$(readlink -f "$0")")/../smoke_render.py"
readonly SMOKE_RENDER
test -f "$SMOKE_RENDER"

# A font is installed on purpose: GTK on a host with no font at all computes zero-sized text
# (GtkImage baselines of -2147483648) and aborts in about half of the starts ("Unable to create
# shared memory pool"). Every desktop has one; the container does not.
if command -v dnf >/dev/null 2>&1; then
    dnf install -y -q cage xorg-x11-server-Xwayland util-linux dejavu-sans-fonts ${SMOKE_STRACE:+strace} >/dev/null
elif command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends cage fonts-dejavu-core ${SMOKE_STRACE:+strace} >/dev/null
else
    printf 'unsupported distro\n' >&2
    exit 2
fi

# The point of the test: nothing the AppImage needs may come from this system.
if ldconfig -p | grep -E 'libgtk-4|libwebkitgtk-6|libjavascriptcoregtk-6' >&2; then
    printf 'smoke FAILED: GTK4 or WebKitGTK is installed here, the test proves nothing\n' >&2
    exit 1
fi
if command -v python3 >/dev/null 2>&1 && python3 -c "import gi; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk" 2>/dev/null; then
    printf 'smoke FAILED: the system Python can import GTK4\n' >&2
    exit 1
fi

# A viewer is not run as root; the bubblewrap sandbox needs an unprivileged user namespace.
readonly USER_ID=1000
as_user() { setpriv --reuid="$USER_ID" --regid="$USER_ID" --clear-groups "$@"; }
# WebKit and GTK want a D-Bus machine id, which a container image does not have.
[[ -s /etc/machine-id ]] || tr -d '-' < /proc/sys/kernel/random/uuid > /etc/machine-id
HOME="$(mktemp -d)"
export HOME
XDG_RUNTIME_DIR="$(mktemp -d)"
export XDG_RUNTIME_DIR
chmod 700 "$XDG_RUNTIME_DIR"
export WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 WLR_RENDERER=pixman
unset WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS
# shellcheck disable=SC2016  # backticks are markdown, not command substitution
printf '# Smoke\n\n```python\nprint(1)\n```\n' > "$HOME/smoke.md"

# A container has no FUSE; --appimage-extract-and-run is the documented fallback.
EXTRACT="$HOME/extract"
mkdir "$EXTRACT"
(cd "$EXTRACT" && "$APPIMAGE" --appimage-extract >/dev/null)
APPDIR="$EXTRACT/squashfs-root"
readonly APPDIR
chown -R "$USER_ID:$USER_ID" "$HOME" "$XDG_RUNTIME_DIR"
chmod -R a+rX "$APPIMAGE" "$APPDIR" 2>/dev/null || true

# Watches for the sandbox: WebKit starts its web process through bubblewrap, which puts it in a
# user namespace of its own with no_new_privs. A web process in our own namespace means the
# sandbox did not run. The seccomp mode is only recorded: the bwrap wrapper in the AppImage
# removes WebKit's filter (see the README).
watch_sandbox() {
    local own dir pid
    own="$(readlink /proc/self/ns/user)"
    while sleep 0.2; do
        for dir in /proc/[0-9]*; do
            [[ "$(cat "$dir/comm" 2>/dev/null)" == WebKitWebProces ]] || continue
            pid="${dir#/proc/}"
            if [[ "$(readlink "/proc/$pid/ns/user" 2>/dev/null)" != "$own" ]] &&
                grep -q '^NoNewPrivs:[[:space:]]*1' "/proc/$pid/status" 2>/dev/null; then
                grep -E '^(Seccomp|NoNewPrivs):' "/proc/$pid/status" | tr '\n\t' '  ' > "$HOME/sandbox-seen"
                return
            fi
        done
    done
}

printf '== the AppImage itself starts and stays up\n'
status=0
as_user env APPIMAGE_EXTRACT_AND_RUN=1 timeout 30 cage -d -- "$APPIMAGE" "$HOME/smoke.md" \
    > "$HOME/run.log" 2>&1 || status=$?
# 124 = still running when the timeout hit, i.e. the viewer stayed up.
if [[ "$status" -ne 124 ]] || grep -q Traceback "$HOME/run.log"; then
    cat "$HOME/run.log" >&2
    printf 'smoke FAILED: viewer (exit %s)\n' "$status" >&2
    exit 1
fi
grep -q '"intro_seen": "true"' "$HOME/.config/zeile/settings.json"

printf '== the rendered page, WebKit sandbox on\n'
watch_sandbox &
watcher=$!
status=0
# SMOKE_STRACE=1 names the process that dies and with which signal (debugging aid).
TRACE=()
[[ -z "${SMOKE_STRACE:-}" ]] ||
    TRACE=(strace -f -qq -e trace=execve -e "signal=SIGSEGV,SIGABRT,SIGBUS,SIGILL,SIGTRAP" -o "$HOME/trace.log")
as_user env ZEILE_APP_DIR="$APPDIR/share/zeile" "${TRACE[@]}" timeout 90 cage -d -- \
    "$APPDIR/AppRun" python3 "$SMOKE_RENDER" > "$HOME/render.log" 2>&1 || status=$?
kill "$watcher" 2>/dev/null || true
if [[ "$status" -ne 0 ]] || ! grep -q 'render OK' "$HOME/render.log"; then
    cat "$HOME/render.log" >&2
    [[ ! -s "$HOME/trace.log" ]] || { grep -B1 -E '^[0-9]+ +--- SIG' "$HOME/trace.log" || true; } | tail -30 >&2
    printf 'smoke FAILED: render check (exit %s)\n' "$status" >&2
    exit 1
fi
if [[ ! -s "$HOME/sandbox-seen" ]]; then
    printf 'smoke FAILED: the page rendered but no sandboxed web process was seen\n' >&2
    exit 1
fi
printf 'smoke OK: render OK, sandboxed web process (%s) on %s\n' \
    "$(cat "$HOME/sandbox-seen")" "$(grep -m1 ^PRETTY_NAME= /etc/os-release)"
