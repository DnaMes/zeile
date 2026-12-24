#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Render Mermaid diagram source to static SVG via the mmdc CLI.

Pre-rendering to SVG at markdown-render time means the document WebView never
runs mermaid.js itself, so there is no live JS renderer to keep working once
enable-javascript-markup=False blocks document script. mmdc (mermaid-cli)
pulls a headless Chromium via Puppeteer at install time (~300 MB), so this
stays opt-in behind --enable-mermaid rather than a base dependency.
"""

from __future__ import annotations

import gettext
import hashlib
import html
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
from collections import OrderedDict
from pathlib import Path

# Same domain as zeile.py; local fallback avoids importing zeile (circular).
_translation = gettext.translation(
    "zeile", localedir=Path(__file__).resolve().parent / "locale", fallback=True
)
_ = _translation.gettext

# Disables mermaid's foreignObject/htmlLabels rendering path for the diagram
# types that expose the option, so mmdc emits plain SVG <text>/<tspan> labels
# instead of <foreignObject><div xmlns="...">...</div></foreignObject>.
#
# 2026-09-11, empirically verified for the first time (mmdc 11.17.0 /
# mermaid 11.17.2): this config is IGNORED for flowchart node labels —
# neither the config file nor a %%{init}%% directive nor
# defaultRenderer:"native" keeps labels out of foreignObject. It likely
# worked on older mermaid and may work again, so it stays. The actual walls
# are document-level anyway (enable-javascript-markup=False blocks <script>
# and on*= handlers document-wide, CSP default-src 'none', decide-policy);
# _strip_script_vectors() below adds a belt-and-suspenders pass over the
# SVG mmdc hands back, because that output reaches the page un-sanitized
# (injected after nh3's pass, see markdown_ext's nonce mechanism).
_MERMAID_CONFIG = json.dumps(
    {
        "flowchart": {"htmlLabels": False},
        "class": {"htmlLabels": False},
        "state": {"htmlLabels": False},
    }
)

# A <script> element (with any content up to its closing tag) or an on*=
# event-handler attribute anywhere in mmdc's SVG output is a mermaid-level
# sanitizer regression and gets stripped here. Bounded by design: this runs
# over the diagram SVG mmdc produced for us, not over arbitrary user input.
_SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?</script\s*>", re.DOTALL | re.IGNORECASE)
_ON_ATTR_RE = re.compile(r'\s+on[a-zA-Z]+\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)')

RENDER_TIMEOUT_SEC = 30.0
MAX_SVG_CHARS = 1_000_000
# A document may hold any number of fences and each render can take seconds, so a
# hostile or merely huge file must not queue hundreds of mmdc runs on the UI thread.
MAX_DIAGRAMS_PER_DOCUMENT = 20


def _strip_script_vectors(svg: str) -> str:
    svg = _SCRIPT_RE.sub("", svg)
    return _ON_ATTR_RE.sub("", svg)


# Least recently used first. A hit is the SVG string; a remembered failure is the
# (kind, detail) of its MermaidRenderError, so a broken or timing-out diagram is
# not retried on every debounced reload.
_CACHE_MAX = 64
_cache: OrderedDict[str, str | tuple[str, str]] = OrderedDict()


def _remember(key: str, value: str | tuple[str, str]) -> None:
    _cache[key] = value
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)


# Puppeteer (inside mmdc) searches upward from its working directory for executable
# configuration (.puppeteerrc.cjs, puppeteer.config.js, package.json). Every
# searched name is listed in puppeteer's getConfiguration.ts; the search stops at
# the first directory that holds one, so a config of our own in the working
# directory ends it before it can reach a shared parent such as /tmp.
_PUPPETEER_CONFIG_NAME = ".puppeteerrc.json"
_KILL_WAIT_SEC = 5.0

# What mmdc and the browser it starts need from the environment. Anything that
# loads code (NODE_OPTIONS, NODE_PATH, LD_PRELOAD, npm_config_*) is not passed on.
_ENV_NAMES = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LANGUAGE",
        "TMPDIR",
        "TZ",
        "LD_LIBRARY_PATH",
        "DBUS_SESSION_BUS_ADDRESS",
    }
)
_ENV_PREFIXES = ("LC_", "XDG_", "PUPPETEER_", "FONTCONFIG_")


def _mmdc_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k in _ENV_NAMES or k.startswith(_ENV_PREFIXES)
    }
    if "PATH" in env:
        # mmdc runs in another directory: a relative PATH entry (also the one that
        # finds node through mmdc's shebang) would otherwise point somewhere else.
        entries = env["PATH"].split(os.pathsep)
        env["PATH"] = os.pathsep.join(os.path.abspath(e) for e in entries)
    return env


def _private_base() -> Path | None:
    """A directory only this user can enter, to hold the per-run working directories.

    $XDG_RUNTIME_DIR first (already private, cleared at logout), then
    $XDG_CACHE_HOME/zeile/mmdc. None if neither works; the caller then falls back
    to the system temp directory, where the config file written next to mmdc's
    input still ends Puppeteer's search.
    """
    runtime = os.environ.get("XDG_RUNTIME_DIR") or ""
    cache = os.environ.get("XDG_CACHE_HOME") or ""
    candidates = []
    if os.path.isabs(runtime):
        candidates.append(Path(runtime) / "zeile-mmdc")
    cache_home = Path(cache) if os.path.isabs(cache) else Path.home() / ".cache"
    candidates.append(cache_home / "zeile" / "mmdc")
    for base in candidates:
        try:
            base.mkdir(mode=0o700, parents=True, exist_ok=True)
            if hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"):
                # One descriptor for check and chmod: a symlink swapped in between
                # (lstat, then chmod by path) would have its target changed (#58).
                fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    info = os.fstat(fd)
                    if hasattr(os, "getuid") and info.st_uid != os.getuid():
                        continue
                    os.fchmod(fd, 0o700)
                finally:
                    os.close(fd)
            else:  # Windows: no symlink-following chmod to worry about
                info = base.lstat()
                if not stat.S_ISDIR(info.st_mode):
                    continue
                base.chmod(0o700)
        except OSError:
            continue
        return base
    return None


def _children_by_parent() -> dict[int, list[int]]:
    """pid -> child pids for every process, read from /proc (empty without it)."""
    children: dict[int, list[int]] = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return children
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as fh:
                stat = fh.read()
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(ppid, []).append(int(name))
    return children


def _descendants(root: int) -> set[int]:
    children = _children_by_parent()
    found: set[int] = set()
    todo = [root]
    while todo:
        for child in children.get(todo.pop(), []):
            if child not in found:
                found.add(child)
                todo.append(child)
    return found


def _kill_tree(proc: subprocess.Popen) -> None:
    """SIGKILL mmdc, its process group and every descendant, whatever session.

    Puppeteer starts Chromium detached (its own session), so the group kill alone
    misses it. The tree is frozen with SIGSTOP and re-collected until it stops
    growing, so nothing can fork away while it is being listed; a stopped
    process still dies from SIGKILL. Without /proc (macOS, Windows) only the
    group, or the process itself, is killed.
    """
    tree: set[int] = set()
    for _ in range(5):
        found = _descendants(proc.pid) - tree
        if not found:
            break
        tree |= found
        for pid in found:
            try:
                os.kill(pid, signal.SIGSTOP)
            except (OSError, AttributeError):
                pass
    for pid in tree:
        try:
            os.kill(pid, signal.SIGKILL)
        except (OSError, AttributeError):
            pass
    try:
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, signal.SIGKILL)
        else:  # Windows has no process groups here
            proc.kill()
    except OSError:  # already gone (ProcessLookupError) or not ours: never mask the timeout
        pass


def _run_mmdc(argv: list[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess:
    """Run mmdc in `cwd` with a minimal environment; on timeout kill the whole tree.

    mmdc starts a headless Chromium through Puppeteer. Killing only the mmdc
    process on a timeout would leave the browser (and its pipes) running.
    """
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=_mmdc_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=_KILL_WAIT_SEC)
        except subprocess.TimeoutExpired:  # something still holds the pipes: let go
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()
        raise subprocess.TimeoutExpired(argv, timeout, stderr=exc.stderr) from None
    except BaseException:  # the render was aborted: do not leave the browser running
        _kill_tree(proc)
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)


class MermaidRenderError(RuntimeError):
    """User-visible mmdc failure; ``kind`` selects the translated title."""

    def __init__(self, kind: str, detail: str = "") -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(kind)


class MermaidUnavailable(MermaidRenderError):
    """Raised when a diagram needs rendering but mmdc is not on PATH."""

    def __init__(self) -> None:
        super().__init__("missing")


def _mmdc_path() -> str | None:
    """mmdc as an absolute path: the render runs in another directory, where a
    relative PATH entry would no longer lead to it."""
    found = shutil.which("mmdc")
    return os.path.abspath(found) if found else None


def available() -> bool:
    return _mmdc_path() is not None


def error_html(kind: str, *, detail: str = "", source: str = "") -> str:
    """Build a mermaid-error div; title is translated, detail/source escaped."""
    titles = {
        "missing": _(
            "Mermaid diagram: --enable-mermaid is set but 'mmdc' "
            "(mermaid-cli) was not found on PATH."
        ),
        "timeout": _("Mermaid render timed out."),
        "empty": _("Mermaid render produced empty output."),
        "oversized": _("Mermaid render produced oversized output."),
        "failed": _("Mermaid render failed:"),
        "limit": _("Mermaid diagram not rendered: a document renders at most %d diagrams.")
        % MAX_DIAGRAMS_PER_DOCUMENT,
        "oserror": _("Mermaid render failed:"),
    }
    title = titles.get(kind, _("Mermaid render failed:"))
    parts = [f"<div class='mermaid-error'>{html.escape(title)}"]
    if detail:
        parts.append(f"<pre>{html.escape(detail)}</pre>")
    if source:
        parts.append(f"<pre>{html.escape(source)}</pre>")
    parts.append("</div>")
    return "".join(parts)


def _decode(data: bytes | str | None) -> str:
    """mmdc output as text; invalid UTF-8 becomes U+FFFD instead of raising."""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data or ""


def render_svg(source: str, *, dark: bool, timeout: float = RENDER_TIMEOUT_SEC) -> str:
    """Render Mermaid diagram source to an SVG string.

    Cached by (source, theme) so an unchanged diagram isn't re-shelled-out to
    on every debounced reload. Raises MermaidRenderError (or MermaidUnavailable)
    on any mmdc failure; never leaves an uncaught subprocess/OS error. A failed
    render is remembered like a successful one (a missing mmdc is not: installing
    it fixes that without a restart).
    """
    key = hashlib.sha256(f"{dark}\0{source}".encode()).hexdigest()
    cached = _cache.get(key)
    if cached is not None:
        _cache.move_to_end(key)
        if isinstance(cached, tuple):
            raise MermaidRenderError(*cached)
        return cached

    exe = _mmdc_path()
    if exe is None:
        raise MermaidUnavailable()

    try:
        base = _private_base()
        with tempfile.TemporaryDirectory(prefix="zeile-mermaid-", dir=base) as tmp_name:
            tmp = Path(tmp_name)
            (tmp / _PUPPETEER_CONFIG_NAME).write_text("{}", encoding="utf-8")
            in_path = tmp / "diagram.mmd"
            out_path = tmp / "diagram.svg"
            config_path = tmp / "config.json"
            in_path.write_text(source, encoding="utf-8")
            config_path.write_text(_MERMAID_CONFIG, encoding="utf-8")
            try:
                result = _run_mmdc(
                    [
                        exe,
                        "-i",
                        str(in_path),
                        "-o",
                        str(out_path),
                        "-c",
                        str(config_path),
                        "-b",
                        "transparent",
                        "-t",
                        "dark" if dark else "default",
                    ],
                    tmp,
                    timeout,
                )
            except subprocess.TimeoutExpired as exc:
                raise MermaidRenderError("timeout", _decode(exc.stderr)) from None
            except FileNotFoundError:
                raise MermaidUnavailable() from None

            if result.returncode != 0:
                detail = (
                    _decode(result.stderr)
                    or _decode(result.stdout)
                    or f"exit {result.returncode}"
                )
                raise MermaidRenderError("failed", detail)

            if not out_path.is_file():
                raise MermaidRenderError("empty")
            if (
                out_path.stat().st_size > MAX_SVG_CHARS
            ):  # bytes >= chars: judge before reading
                raise MermaidRenderError("oversized")
            svg = out_path.read_text(encoding="utf-8", errors="replace")
            if not svg.strip():
                raise MermaidRenderError("empty")
            if len(svg) > MAX_SVG_CHARS:
                raise MermaidRenderError("oversized")
            svg = _strip_script_vectors(svg)
    except MermaidRenderError as exc:
        _remember(key, (exc.kind, exc.detail))
        raise
    except OSError as exc:
        raise MermaidRenderError("oserror", str(exc)) from None

    _remember(key, svg)
    return svg
