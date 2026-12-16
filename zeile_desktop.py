#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""The Windows and macOS shell for zeile: pywebview around the system's own webview.

WebView2 (Windows) and WKWebView (macOS) are the engines; nothing is bundled. The
platform-neutral core (documents, preferences, view.decide) does the rendering and
the link policy exactly as it does for the Linux shell in zeile.py.

A .md file is untrusted, so this shell is built around one rule: document
JavaScript never runs. The webview is switched to "no script" through its native
handle (WebView2 `CoreWebView2Settings.IsScriptEnabled`, WKWebView
`WKWebpagePreferences.allowsContentJavaScript`) before the first document is
shown, and the result is checked twice: the property is read back, and a canary
page with a <script> and an onerror handler must not run. If either check fails
the shell fails closed -- it shows an error (English and the user's language)
instead of the document and never renders anything else.

pywebview's own JS bridge therefore does not work for page-to-Python calls, and
this shell does not use it. Everything is driven from Python: native menu items
and their accelerators, load_html, app-authored scripts (WebView2 and WKWebView
run those even with page script off), and a navigation guard that cancels every
navigation the shell did not start itself and routes links through view.decide().

This is the only module that may import `webview` (tests/test_core_isolation.py).
`webview` is imported lazily so the pure parts below are testable on any machine.
"""

from __future__ import annotations

import argparse
import base64
import functools
import html
import json
import os
import re
import sys
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Protocol
from urllib.parse import unquote, urlparse

from documents import render
from i18n import _
from preferences import (
    BODY_FONT_OPTIONS,
    CODE_FONT_OPTIONS,
    READING_WIDTH_OPTIONS,
    THEME_OPTIONS,
    _coerce_font,
    _coerce_reading_width,
    _coerce_theme,
    _default_settings_path,
    _font_label,
    _theme_label,
    load_settings,
    save_settings,
)
from view import Action, decide

APP_ID = "com.erdlabs.zeile"
__version__ = "0.5.0"

ZOOM_MIN, ZOOM_MAX, ZOOM_STEP = 0.4, 3.0, 0.1
# Only these schemes ever reach the system opener. A file: URI handed to
# ShellExecute / `open` would run an executable that sits next to the document.
EXTERNAL_SCHEMES = frozenset({"http", "https", "mailto"})
MAX_INLINE_IMAGE_BYTES = 25 * 1024 * 1024
_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
}
EXIT_FAIL_CLOSED = 3
EXIT_NO_RUNTIME = 4
EXIT_SELF_TEST_FAILED = 5


# --------------------------------------------------------------------------- #
# Pure parts: menu, page building, file watching, navigation policy, the Shell #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Item:
    """One menu entry. `key` is the stable action id; `accel` is "Mod+R"-style."""

    key: str
    label: str
    accel: str | None = None


@dataclass(frozen=True)
class Submenu:
    label: str
    items: tuple[Item | Submenu | None, ...]  # None is a separator


def _choice_items(prefix: str, ids: Sequence[str], label: Callable[[str], str]) -> tuple:
    return tuple(Item(f"{prefix}:{i}", label(i)) for i in ids)


def _width_label(width_id: str) -> str:
    return {"narrow": _("Narrow"), "standard": _("Standard"), "wide": _("Wide")}.get(
        width_id, width_id
    )


def menu_items() -> tuple[Submenu, ...]:
    """The one menu definition. Windows and macOS only render it differently.

    "Mod" is Ctrl on Windows and Cmd on macOS. Nothing here depends on the platform.
    """
    return (
        Submenu(
            _("File"),
            (
                Item("open", _("Open…"), "Mod+O"),
                Item("reload", _("Reload"), "Mod+R"),
                Item("print", _("Print"), "Mod+P"),
                None,
                Item("close", _("Close"), "Mod+W"),
            ),
        ),
        Submenu(
            _("View"),
            (
                Item("zoom_in", _("Zoom in"), "Mod+="),
                Item("zoom_out", _("Zoom out"), "Mod+-"),
                Item("zoom_reset", _("Actual size"), "Mod+0"),
                None,
                Item("fullscreen", _("Fullscreen"), "F11"),
            ),
        ),
        Submenu(
            _("Go"),
            (
                Item("back", _("Back"), "Mod+["),
                Item("forward", _("Forward"), "Mod+]"),
            ),
        ),
        Submenu(
            _("Appearance"),
            (
                Submenu(_("Theme"), _choice_items("theme", THEME_OPTIONS, _theme_label)),
                Submenu(
                    _("Body font"),
                    _choice_items(
                        "body_font",
                        BODY_FONT_OPTIONS,
                        lambda i: _font_label(i, is_code=False),
                    ),
                ),
                Submenu(
                    _("Code font"),
                    _choice_items(
                        "code_font",
                        CODE_FONT_OPTIONS,
                        lambda i: _font_label(i, is_code=True),
                    ),
                ),
                Submenu(
                    _("Reading width"),
                    _choice_items("reading_width", READING_WIDTH_OPTIONS, _width_label),
                ),
            ),
        ),
        Submenu(
            _("Help"),
            (
                Item("shortcuts", _("Keyboard shortcuts"), "F1"),
                Item("about", _("About zeile")),
            ),
        ),
    )


def flat_menu_items(menu: Sequence[Submenu | Item | None] | None = None) -> list[Item]:
    """Every actionable Item of the menu, depth first."""
    out: list[Item] = []
    for entry in menu if menu is not None else menu_items():
        if isinstance(entry, Item):
            out.append(entry)
        elif isinstance(entry, Submenu):
            out.extend(flat_menu_items(entry.items))
    return out


def parse_accel(accel: str) -> tuple[frozenset[str], str]:
    """ "Mod+Shift+R" -> ({"mod", "shift"}, "r"). The key stays one character or F<n>."""
    *mods, key = (
        accel.split("+") if not accel.endswith("++") else (*accel[:-2].split("+"), "+")
    )
    return frozenset(m.lower() for m in mods), key.lower() if len(key) == 1 else key.upper()


def accel_text(accel: str, *, mac: bool) -> str:
    """Human text for the shortcut overview: Ctrl+R on Windows, Cmd+R on macOS."""
    return accel.replace("Mod", "Cmd" if mac else "Ctrl")


def _is_function_key(key: str) -> bool:
    return re.fullmatch(r"F\d+", key) is not None


def expected_accelerators(*, mac: bool) -> int:
    """How many menu items a native shell can give a shortcut (macOS skips F-keys)."""
    return sum(
        1
        for i in flat_menu_items()
        if i.accel and not (mac and _is_function_key(parse_accel(i.accel)[1]))
    )


def shortcut_overview(*, mac: bool) -> str:
    rows = [
        f"{accel_text(i.accel, mac=mac)}\t{i.label}" for i in flat_menu_items() if i.accel
    ]
    return "\n".join(rows)


def tiny_png() -> bytes:
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/"
        "iZk9HQAAAABJRU5ErkJggg=="
    )


_IMG_SRC_RE = re.compile(r'(<img\b[^>]*?\bsrc=")([^"]*)(")', re.IGNORECASE)


def is_plain_relative_path(decoded: str) -> bool:
    """True for a path that stays relative on every platform, judged on the decoded text.

    Both the Windows and the POSIX reading must agree: no NUL, no leading `//` or
    `\\\\` (UNC, device paths), nothing rooted or drive-qualified, no colon (drive
    letters, NTFS streams). `..` is left to the caller's resolve() + is_relative_to().
    """
    if not decoded or "\x00" in decoded or ":" in decoded:
        return False
    if decoded.startswith(("//", "\\\\")):
        return False
    windows = PureWindowsPath(decoded)
    if windows.anchor or windows.drive or windows.root:
        return False
    return not PurePosixPath(decoded).is_absolute()


def inline_local_images(page: str, document: Path) -> str:
    """Replace relative <img src> with data: URIs read here, in Python.

    The page is loaded from a string with no file base, so the webview never gets
    file access; the CSP already allows `img-src data:`. Only images next to or
    below the document (view.decide's own rule) and under 25 MiB are inlined;
    anything else stays as it is and the CSP blocks it.
    """
    document = document.resolve()

    def repl(match: re.Match[str]) -> str:
        raw = html.unescape(match.group(2))
        parsed = urlparse(raw)
        if parsed.scheme or parsed.netloc or not parsed.path:
            return match.group(0)
        # Decode first, check second: %5C%5Chost%5Cshare, %2F%2Fhost and %43:%5C all
        # turn into UNC, rooted or drive paths here, and resolve() on one of those
        # would contact the host (SMB, NTLM) before is_relative_to() could say no.
        decoded = unquote(parsed.path)
        if not is_plain_relative_path(decoded):
            return match.group(0)
        suffix = Path(decoded).suffix.lower()
        if suffix not in _IMAGE_MIME:
            return match.group(0)
        try:
            target = (document.parent / decoded).resolve()
            if not target.is_relative_to(document.parent) or not target.is_file():
                return match.group(0)
            if target.stat().st_size > MAX_INLINE_IMAGE_BYTES:
                return match.group(0)
            data = base64.b64encode(target.read_bytes()).decode("ascii")
        except (OSError, ValueError):
            return match.group(0)
        return f"{match.group(1)}data:{_IMAGE_MIME[suffix]};base64,{data}{match.group(3)}"

    return _IMG_SRC_RE.sub(repl, page)


def build_page(
    path: Path,
    settings: dict[str, str],
    *,
    enable_mermaid: bool = False,
    dark: bool = False,
) -> tuple[str, list[str]]:
    """Render `path` for the webview: (html, plain text of each code block)."""
    page, _toc, code_texts = render(
        path,
        enable_mermaid=enable_mermaid,
        dark=dark,
        theme_id=settings["theme"],
        body_font_id=settings["body_font"],
        code_font_id=settings["code_font"],
        reading_width=settings["reading_width"],
    )
    return inline_local_images(page, path), code_texts


def build_html(path: Path, settings: dict[str, str], **kwargs: Any) -> str:
    return build_page(path, settings, **kwargs)[0]


_STATIC_CSP = "default-src 'none'; style-src 'unsafe-inline'"
PLACEHOLDER_HTML = (
    "<!DOCTYPE html><html><head><meta charset='utf-8'>"
    f"<meta http-equiv='Content-Security-Policy' content=\"{_STATIC_CSP}\">"
    "<title>zeile</title></head><body></body></html>"
)
# Deliberately has no CSP: it must be the webview's own script switch that stops it.
CANARY_HTML = (
    "<!DOCTYPE html><html><head><meta charset='utf-8'><title>zeile</title>"
    "<script>window.__zeileCanary = 1;</script></head><body>"
    "<img src='x' onerror='window.__zeileCanary = 2'>"
    "</body></html>"
)
CANARY_PROBE = "(window.__zeileCanary === undefined) && (1 + 1 === 2)"


def bilingual(text: str) -> str:
    """`text` in the user's language and, when that differs, in English as well."""
    return text if _(text) == text else f"{_(text)}\n\n{text}"


def error_page(message: str) -> str:
    """A static page for failures. Never contains document content."""
    body = html.escape(message).replace("\n", "<br>")
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<meta http-equiv='Content-Security-Policy' content=\"{_STATIC_CSP}\">"
        "<title>zeile</title><style>body{font:16px system-ui,sans-serif;margin:3rem auto;"
        "max-width:36rem;padding:0 1rem;color:#222;background:#fff}h1{font-size:1.3rem}"
        "@media(prefers-color-scheme:dark){body{color:#ddd;background:#1e1e1e}}</style>"
        f"</head><body><h1>zeile</h1><p>{body}</p></body></html>"
    )


class MtimeWatcher:
    """Polls one file's (st_mtime_ns, st_size); the boring, correct watcher.

    Editors save as truncate+write or as write-temp+rename. A signature counts as
    a change only once it is stable across two polls, and a missing file (the gap
    between the rename and the create) is never a change, so the page is never
    re-rendered from a half-written or absent file and never flashes blank.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._reported = self._stat()
        self._seen = self._reported

    def _stat(self) -> tuple[int, int] | None:
        try:
            st = self.path.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def retarget(self, path: Path) -> None:
        self.path = path
        self._reported = self._seen = self._stat()

    def poll(self) -> bool:
        sig = self._stat()
        if sig is None:
            return False
        stable = sig == self._seen
        self._seen = sig
        if stable and sig != self._reported:
            self._reported = sig
            return True
        return False


class NavigationGuard:
    """Decides, for every navigation the engine reports, whether it may load.

    Only the page the shell itself just handed to the view loads (the shell calls
    `expect_load()` right before each load_html). The same document with a #fragment
    (a heading anchor) stays. Everything else is cancelled and handed to
    `on_blocked`, which routes it through view.decide() off the UI thread.
    """

    _OWN_SCHEMES = ("data:", "about:")

    def __init__(self, on_blocked: Callable[[str], None] | None = None) -> None:
        self._lock = threading.Lock()
        self._expect = False
        self._doc_uri: str | None = None
        self.on_blocked = on_blocked or (lambda _uri: None)
        self.on_anchor: Callable[[str], None] = lambda _fragment: None
        self.seen: list[str] = []  # for the self-test report; capped, truncated
        self.notes: list[str] = []  # engine-level diagnostics for the self-test report
        self.resource_requests = 0  # WebView2: every WebResourceRequested invocation
        self.blocked_requests = 0  # ... of which answered 403

    def expect_load(self) -> None:
        with self._lock:
            self._expect = True

    def note(self, text: str) -> None:
        with self._lock:
            self.notes.append(text[:200])
            del self.notes[:-60]

    def allow(self, uri: str) -> bool:
        with self._lock:
            self.seen.append(uri[:100])
            del self.seen[:-40]
            if self._expect and uri.lower().startswith(self._OWN_SCHEMES):
                self._expect = False
                self._doc_uri = uri
                return True
            base = self._doc_uri.split("#")[0] if self._doc_uri else None
            if base and "#" in uri and uri.split("#")[0] == base:
                return True
            # WKWebView resolves "#frag" against an about:blank page to
            # "about:blank%23frag", which is no fragment navigation: scroll ourselves.
            anchor = unquote(uri[len(base) + 3 :]) if base else ""
            is_anchor = bool(base) and uri.startswith(base + "%23")
        if is_anchor:
            self.on_anchor(anchor)
            return False
        self.on_blocked(uri)
        return False


class Backend(Protocol):
    """What the Shell needs from a webview. The pywebview one is below."""

    def load_html(self, page: str) -> None: ...
    def run_js(self, js: str) -> None: ...
    def eval_js(self, js: str) -> Any: ...
    def set_title(self, title: str) -> None: ...
    def copy_text(self, text: str) -> None: ...
    def choose_file(self, start_dir: Path | None) -> Path | None: ...
    def show_message(self, title: str, text: str) -> None: ...
    def toggle_fullscreen(self) -> None: ...
    def close(self) -> None: ...


def _may_open_externally(uri: str) -> bool:
    """http, https or mailto, and no control characters (a NUL cuts a URL short)."""
    return (
        urlparse(uri).scheme.lower() in EXTERNAL_SCHEMES
        and re.search(r"[\x00-\x1f\x7f]", uri) is None
    )


def open_external(uri: str) -> bool:
    """Hand an http(s)/mailto link to the system browser; refuse everything else."""
    if not _may_open_externally(uri):
        return False
    return bool(webbrowser.open(uri))


def system_prefers_dark() -> bool:
    """Only the Auto theme's Mermaid palette depends on this; False when unknown."""
    try:
        if sys.platform == "win32":
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
        if sys.platform == "darwin":
            import subprocess

            out = subprocess.run(
                ["/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return out.stdout.strip().lower() == "dark"
    except Exception:  # noqa: BLE001 - a missing preference is not an error
        pass
    return False


class Shell:
    """The viewer's behaviour, independent of which webview shows it."""

    def __init__(
        self,
        backend: Backend,
        settings: dict[str, str],
        *,
        enable_mermaid: bool = False,
        settings_path: Path | None = None,
        opener: Callable[[str], bool] = open_external,
    ) -> None:
        self.backend = backend
        self.settings = settings
        self.enable_mermaid = enable_mermaid
        self.settings_path = settings_path
        self.opener = opener
        self.path: Path | None = None
        self.locked = False  # set when hardening failed: nothing may render
        self.on_open_failed: Callable[[Path], None] | None = None
        self._back: list[Path] = []
        self._forward: list[Path] = []
        self._code_texts: list[str] = []
        self._scroll = 0
        self._lock = threading.RLock()
        self.zoom = _clamp_zoom(settings.get("zoom", "1.0"))
        self.watcher: MtimeWatcher | None = None

    # -- documents --------------------------------------------------------- #

    def open(self, path: Path, *, record_history: bool = True) -> None:
        with self._lock:
            if self.locked:
                return
            path = path.resolve()
            if not path.is_file():
                if self.on_open_failed:
                    self.on_open_failed(path)
                return
            if record_history and self.path is not None and self.path != path:
                self._back.append(self.path)
                self._forward.clear()
            self.path = path
            self._scroll = 0
            self.backend.set_title(path.name)
            if self.watcher is None:
                self.watcher = MtimeWatcher(path)
            else:
                self.watcher.retarget(path)
            self._render()

    def reload(self) -> None:
        with self._lock:
            if self.locked or self.path is None or not self.path.is_file():
                return  # a file that is briefly gone keeps the page it has
            try:
                self._scroll = int(float(self.backend.eval_js("window.scrollY") or 0))
            except (TypeError, ValueError):
                self._scroll = 0
            self._render()

    def _render(self) -> None:
        assert self.path is not None
        page, self._code_texts = build_page(
            self.path,
            self.settings,
            enable_mermaid=self.enable_mermaid,
            dark=system_prefers_dark(),
        )
        self.backend.load_html(page)

    def on_loaded(self) -> None:
        """After every document load: restore zoom and scroll (app-authored script)."""
        if self.locked or self.path is None:
            return
        js = f"document.documentElement.style.zoom={self.zoom!r};"
        if self._scroll:
            js += f"window.scrollTo(0,{int(self._scroll)});"
        self.backend.run_js(js)

    def poll_file(self) -> None:
        """Called by the watcher thread."""
        if self.watcher is not None and self.watcher.poll():
            self.reload()

    # -- links ------------------------------------------------------------- #

    def scroll_to_anchor(self, fragment: str) -> None:
        """Scroll to a heading id by hand; the id is quoted, never concatenated."""
        if self.locked or not fragment:
            return
        target = json.dumps(fragment)
        self.backend.run_js(
            "(function(){var el=document.getElementById("
            + target
            + ");if(el){el.scrollIntoView();}})();"
        )

    def handle_link(self, uri: str) -> None:
        """A navigation the guard cancelled: do what view.decide() says, safely.

        Fail closed: the view already cancelled the load, so an exception anywhere
        in the policy path leaves the page where it is.
        """
        if self.locked or self.path is None:
            return
        try:
            self._handle_link(uri)
        except Exception as exc:  # noqa: BLE001 - the navigation is blocked either way
            print(f"zeile: blocked {uri[:80]!r}: {type(exc).__name__}", file=sys.stderr)

    def _handle_link(self, uri: str) -> None:
        assert self.path is not None
        decision = decide(uri, self.path, user_navigation=True)
        if decision.action is Action.COPY:
            self.copy_code_block(decision.copy_index)
        elif decision.action is Action.NAVIGATE and decision.target is not None:
            self.open(decision.target)
        elif decision.action is Action.EXTERNAL:
            # Re-checked here: older view.decide() versions called every non-local
            # link EXTERNAL, and the opener must only ever see http(s) and mailto.
            if not _may_open_externally(uri) or not self.opener(uri):
                print(f"zeile: not opening {uri[:80]!r}", file=sys.stderr)
        # Everything else does nothing here: LOAD (the document itself, a local
        # image), IGNORE (unsupported or unsafe scheme) and CONFIRM_OPEN (a local
        # non-markdown file). The toolkit's confirmation dialog has OK as the
        # default button and no German text, so unlike the GTK shell this one
        # refuses instead of asking.

    def copy_code_block(self, index: int | None) -> None:
        # The index comes from our own markup; a hostile document spoofing a
        # zeile-copy: link can only copy a block that exists in that document.
        if index is None or not 0 <= index < len(self._code_texts):
            return
        self.backend.copy_text(self._code_texts[index])
        selector = json.dumps(f"a.code-copy[href='zeile-copy://{index}']")
        self.backend.run_js(
            "(function(){var el=document.querySelector(" + selector + ");"
            "if(el){el.classList.add('copied');"
            "window.setTimeout(function(){el.classList.remove('copied');},1400);}})();"
        )

    # -- menu actions ------------------------------------------------------ #

    def dispatch(self, key: str) -> None:
        if self.locked:
            return
        name, _sep, value = key.partition(":")
        if name == "open":
            chosen = self.backend.choose_file(self.path.parent if self.path else None)
            if chosen is not None:
                self.open(chosen)
        elif name == "reload":
            self.reload()
        elif name == "print":
            self.backend.run_js("window.print();")
        elif name == "close":
            self.backend.close()
        elif name in ("zoom_in", "zoom_out", "zoom_reset"):
            step = {"zoom_in": ZOOM_STEP, "zoom_out": -ZOOM_STEP}.get(name)
            self.set_zoom(1.0 if step is None else self.zoom + step)
        elif name == "fullscreen":
            self.backend.toggle_fullscreen()
        elif name == "back":
            self._go(self._back, self._forward)
        elif name == "forward":
            self._go(self._forward, self._back)
        elif name == "theme":
            self._set("theme", _coerce_theme(value))
        elif name == "body_font":
            self._set("body_font", _coerce_font(value, kind="body"))
        elif name == "code_font":
            self._set("code_font", _coerce_font(value, kind="code"))
        elif name == "reading_width":
            self._set("reading_width", _coerce_reading_width(value))
        elif name == "shortcuts":
            self.backend.show_message(
                _("Keyboard shortcuts"), shortcut_overview(mac=sys.platform == "darwin")
            )
        elif name == "about":
            self.backend.show_message(
                _("About zeile"),
                f"zeile {__version__}\n"
                + _("A small, fast, read-only markdown viewer.")
                + "\n"
                + _("GNU General Public License, version 3"),
            )

    def set_zoom(self, zoom: float) -> None:
        self.zoom = _clamp_zoom(zoom)
        self.settings["zoom"] = str(round(self.zoom, 2))
        self._persist()
        self.backend.run_js(f"document.documentElement.style.zoom={self.zoom!r};")

    def _set(self, key: str, value: str) -> None:
        self.settings[key] = value
        self._persist()
        self.reload()

    def _go(self, source: list[Path], other: list[Path]) -> None:
        if not source or self.path is None:
            return
        other.append(self.path)
        self.open(source.pop(), record_history=False)

    def _persist(self) -> None:
        save_settings(self.settings, path=self.settings_path)


def _clamp_zoom(value: object) -> float:
    try:
        zoom = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1.0
    return min(ZOOM_MAX, max(ZOOM_MIN, zoom)) if zoom == zoom else 1.0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="zeile", description=_("Minimal markdown viewer.")
    )
    parser.add_argument(
        "file",
        nargs="?",
        type=Path,
        default=None,
        help=_("markdown file to display (omit to pick one in a dialog)"),
    )
    parser.add_argument(
        "--enable-mermaid",
        action="store_true",
        help=_(
            "render ```mermaid fences via mmdc (mermaid-cli); off by default "
            "so the base install needs no Node.js"
        ),
    )
    parser.add_argument("--theme", choices=THEME_OPTIONS, default=None)
    parser.add_argument("--body-font", choices=BODY_FONT_OPTIONS, default=None)
    parser.add_argument("--code-font", choices=CODE_FONT_OPTIONS, default=None)
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="open a window, check that document script and network are blocked, exit",
    )
    parser.add_argument(
        "--self-test-report", type=Path, default=None, help="write results as JSON"
    )
    return parser.parse_args(argv)


# --------------------------------------------------------------------------- #
# Platform glue: everything below needs the real webview and cannot be unit    #
# tested on Linux. It is exercised by the self-test on the Windows/macOS runners. #
# --------------------------------------------------------------------------- #


class HardeningError(RuntimeError):
    """The webview could not be switched to "no document script". Fail closed."""


def _check(condition: bool, what: str) -> None:
    if not condition:
        raise HardeningError(what)


def harden_windows(window: Any, guard: NavigationGuard) -> list[str]:
    """Apply and read back the WebView2 settings on the UI thread. Returns notes."""
    from System import Func, Type  # type: ignore[import-not-found]

    form = window.native
    webview = form.browser.webview
    outcome: dict[str, Any] = {}

    def apply() -> None:
        try:
            core = webview.CoreWebView2
            _check(core is not None, "WebView2 is not initialised")
            s = core.Settings
            notes: list[str] = []
            s.IsScriptEnabled = False
            s.IsWebMessageEnabled = False
            s.AreHostObjectsAllowed = False
            s.AreDefaultContextMenusEnabled = False
            s.AreDevToolsEnabled = False
            s.AreBrowserAcceleratorKeysEnabled = False
            s.AreDefaultScriptDialogsEnabled = False
            s.IsStatusBarEnabled = False
            s.IsSwipeNavigationEnabled = False
            s.IsPinchZoomEnabled = False
            for optional in ("IsGeneralAutofillEnabled", "IsPasswordAutosaveEnabled"):
                try:
                    setattr(s, optional, False)
                except Exception:  # noqa: BLE001 - older WebView2 SDK: setting absent
                    notes.append(f"{optional} unavailable")
            try:
                s.IsReputationCheckingRequired = False  # no SmartScreen lookups
            except Exception:  # noqa: BLE001
                notes.append("IsReputationCheckingRequired unavailable")
            _check(s.IsScriptEnabled is False, "IsScriptEnabled is still on")
            _check(s.IsWebMessageEnabled is False, "IsWebMessageEnabled is still on")
            _check(s.AreHostObjectsAllowed is False, "AreHostObjectsAllowed is still on")
            _check(s.AreDevToolsEnabled is False, "AreDevToolsEnabled is still on")
            _check(s.AreDefaultContextMenusEnabled is False, "context menus are still on")

            def on_navigation_starting(_sender: Any, args: Any) -> None:
                try:
                    allowed = guard.allow(str(args.Uri))
                except Exception:  # noqa: BLE001 - anything unexpected cancels
                    allowed = False
                if not allowed:
                    args.Cancel = True
                guard.note(f"NavigationStarting allowed={allowed} cancel={args.Cancel}")

            def on_frame_navigation(_sender: Any, args: Any) -> None:
                args.Cancel = True  # the allowlist has no iframe

            def on_resource_requested(_sender: Any, args: Any) -> None:
                # Second layer under the guard and the CSP: the engine itself answers
                # every request that is not one of our own data: pages, so nothing
                # (image, fetch, navigation, redirect) ever reaches the network stack.
                guard.resource_requests += 1
                try:
                    uri = str(args.Request.Uri)
                    if uri.lower().startswith(("data:", "about:")):
                        return
                    args.Response = core.Environment.CreateWebResourceResponse(
                        None, 403, "Blocked by zeile", ""
                    )
                    guard.blocked_requests += 1
                    guard.note(f"blocked request {uri[:80]}")
                except Exception as exc:  # noqa: BLE001
                    guard.note(f"request filter failed: {exc!r}")

            def on_navigation_completed(_sender: Any, args: Any) -> None:
                guard.note(
                    f"NavigationCompleted ok={args.IsSuccess} status={args.WebErrorStatus}"
                )

            # WebView2 raises WebResourceRequested only for registered filters. pywebview
            # registers one itself; this one is ours, made before any load, and a failure
            # here (an exception) fails the whole hardening closed.
            from Microsoft.Web.WebView2.Core import (  # type: ignore[import-not-found]
                CoreWebView2WebResourceContext,
            )

            core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All)
            notes.append("request filter registered")
            webview.NavigationStarting += on_navigation_starting
            core.FrameNavigationStarting += on_frame_navigation
            core.WebResourceRequested += on_resource_requested
            core.NavigationCompleted += on_navigation_completed
            outcome["keep"] = (
                on_navigation_starting,
                on_frame_navigation,
                on_resource_requested,
                on_navigation_completed,
            )
            outcome["notes"] = notes
            notes.append(f"accelerators={_apply_windows_accelerators(form)}")
        except Exception as exc:  # noqa: BLE001 - re-raised on the calling thread
            outcome["error"] = exc

    form.Invoke(Func[Type](apply))
    if "error" in outcome:
        raise HardeningError(f"WebView2 hardening failed: {outcome['error']}")
    window._zeile_handlers = outcome["keep"]  # keep the .NET delegates alive
    return list(outcome["notes"])


_WIN_KEYS = {
    "=": "Oemplus",
    "-": "OemMinus",
    "[": "OemOpenBrackets",
    "]": "OemCloseBrackets",
    "0": "D0",
}


def _apply_windows_accelerators(form: Any) -> int:
    """Give the pywebview menu items their shortcuts (pywebview has no accelerators)."""
    import System  # type: ignore[import-not-found]
    from System.Windows.Forms import Keys, MenuStrip  # type: ignore[import-not-found]

    table: dict[str, int] = {}
    for item in flat_menu_items():
        if not item.accel:
            continue
        mods, key = parse_accel(item.accel)
        name = _WIN_KEYS.get(key, key.upper())
        value = int(getattr(Keys, name))
        if "mod" in mods:
            value |= int(Keys.Control)
        if "shift" in mods:
            value |= int(Keys.Shift)
        table[item.label] = value

    applied = 0

    def walk(items: Any) -> None:
        nonlocal applied
        for entry in items:
            text = str(getattr(entry, "Text", ""))
            if text in table and entry.DropDownItems.Count == 0:
                entry.ShortcutKeys = System.Enum.ToObject(Keys, table[text])
                applied += 1
            drop = getattr(entry, "DropDownItems", None)
            if drop is not None:
                walk(drop)

    for control in form.Controls:
        if isinstance(control, MenuStrip):
            walk(control.Items)
    return applied


_MAC_DELEGATE_CLASS: Any = None


def _mac_navigation_delegate_class() -> Any:
    """A pywebview BrowserDelegate that also sets allowsContentJavaScript=False.

    WKWebView copies its configuration at creation, so the only place to switch
    script off after the fact is the per-navigation WKWebpagePreferences. The
    Objective-C class is registered once per process (PyObjC refuses a second class
    of the same name); each delegate instance carries its own guard.
    """
    global _MAC_DELEGATE_CLASS
    if _MAC_DELEGATE_CLASS is not None:
        return _MAC_DELEGATE_CLASS
    import WebKit  # type: ignore[import-not-found]
    from webview.platforms.cocoa import BrowserView  # type: ignore[import-not-found]

    class ZeileNavigationDelegate(BrowserView.BrowserDelegate):  # type: ignore[misc]
        guard: NavigationGuard | None = None

        def webView_decidePolicyForNavigationAction_preferences_decisionHandler_(
            self, webview, action, preferences, handler
        ):
            allow = False
            try:
                uri = str(action.request().URL().absoluteString())
                allow = self.guard is not None and self.guard.allow(uri)
            except Exception:  # noqa: BLE001 - anything unexpected cancels
                allow = False
            preferences.setAllowsContentJavaScript_(False)
            policy = (
                WebKit.WKNavigationActionPolicyAllow
                if allow
                else WebKit.WKNavigationActionPolicyCancel
            )
            handler(policy, preferences)

    _MAC_DELEGATE_CLASS = ZeileNavigationDelegate
    return ZeileNavigationDelegate


_MAC_DELEGATES: list[Any] = []


# WKContentRuleList: WebKit blocks every http(s), ws(s) and ftp load itself, whatever
# the page, its CSP or a failed sanitizer says. data: and about: are not matched.
# WebKit's regex dialect has no alternation, hence one rule per scheme family.
_MAC_BLOCK_RULES = json.dumps(
    [
        {"trigger": {"url-filter": f"^{scheme}://"}, "action": {"type": "block"}}
        for scheme in ("https?", "wss?", "ftp")
    ]
)


def harden_macos(window: Any, guard: NavigationGuard) -> list[str]:
    import WebKit  # type: ignore[import-not-found]
    from PyObjCTools import AppHelper  # type: ignore[import-not-found]
    from webview.platforms.cocoa import BrowserView  # type: ignore[import-not-found]

    done = threading.Event()
    outcome: dict[str, Any] = {}

    def install_rules(rule_list: Any, error: Any) -> None:
        try:
            _check(error is None and rule_list is not None, f"content rules: {error}")
            instance = BrowserView.instances[window.uid]
            instance.webview.configuration().userContentController().addContentRuleList_(
                rule_list
            )
        except Exception as exc:  # noqa: BLE001 - re-raised on the calling thread
            outcome["error"] = exc
        finally:
            done.set()

    def apply() -> None:
        try:
            instance = BrowserView.instances[window.uid]
            delegate = _mac_navigation_delegate_class().alloc().init()
            delegate.guard = guard
            _MAC_DELEGATES.append(delegate)  # the webview holds its delegates weakly
            instance.webview.setNavigationDelegate_(delegate)
            instance.webview.setUIDelegate_(delegate)
            _check(
                instance.webview.navigationDelegate() is delegate,
                "could not install the navigation delegate",
            )
            outcome["accelerators"] = _apply_mac_accelerators()
            WebKit.WKContentRuleListStore.defaultStore().compileContentRuleListForIdentifier_encodedContentRuleList_completionHandler_(  # noqa: E501
                "zeile-block-network", _MAC_BLOCK_RULES, install_rules
            )
        except Exception as exc:  # noqa: BLE001 - re-raised on the calling thread
            outcome["error"] = exc
            done.set()

    AppHelper.callAfter(apply)
    _check(done.wait(20), "timed out installing the WKWebView policy")
    if "error" in outcome:
        raise HardeningError(f"WKWebView hardening failed: {outcome['error']}")
    return [f"accelerators={outcome['accelerators']}", "content rule list installed"]


def _apply_mac_accelerators() -> int:
    import AppKit  # type: ignore[import-not-found]

    table: dict[str, tuple[str, int]] = {}
    for item in flat_menu_items():
        if not item.accel:
            continue
        mods, key = parse_accel(item.accel)
        if _is_function_key(key):
            continue  # macOS reserves most function keys
        mask = AppKit.NSEventModifierFlagCommand if "mod" in mods else 0
        if "shift" in mods:
            mask |= AppKit.NSEventModifierFlagShift
        table[item.label] = ("+" if key == "=" else key, mask)

    applied = 0

    def walk(menu: Any) -> None:
        nonlocal applied
        for entry in menu.itemArray():
            title = str(entry.title())
            if title in table and entry.submenu() is None:
                key, mask = table[title]
                entry.setKeyEquivalent_(key)
                entry.setKeyEquivalentModifierMask_(mask)
                applied += 1
            if entry.submenu() is not None:
                walk(entry.submenu())

    main_menu = AppKit.NSApp.mainMenu()
    if main_menu is not None:
        walk(main_menu)
    return applied


class PywebviewBackend:
    """Backend over a pywebview window (WebView2 or WKWebView)."""

    def __init__(self, guard: NavigationGuard) -> None:
        self.guard = guard
        self.window: Any = None

    def harden(self) -> list[str]:
        import webview  # noqa: F401

        if sys.platform == "win32":
            _check(webview.renderer == "edgechromium", f"renderer is {webview.renderer!r}")
            return harden_windows(self.window, self.guard)
        if sys.platform == "darwin":
            return harden_macos(self.window, self.guard)
        raise HardeningError(f"no hardening for platform {sys.platform}")

    def load_html(self, page: str) -> None:
        self.guard.expect_load()
        self.window.load_html(page, "about:blank")

    def run_js(self, js: str) -> None:
        try:
            self.window.run_js(js)
        except Exception as exc:  # noqa: BLE001
            print(f"zeile: script failed: {exc}", file=sys.stderr)

    def eval_js(self, js: str) -> Any:
        """Evaluate an expression and return its JSON-decoded value (None on failure).

        window.run_js, not window.evaluate_js: the latter wraps the code in eval(),
        which WKWebView refuses on a page whose CSP is `default-src 'none'`.
        """
        try:
            raw = self.window.run_js(f"JSON.stringify(({js}))")
            return json.loads(raw) if isinstance(raw, str) else None
        except Exception as exc:  # noqa: BLE001
            print(f"zeile: script failed: {exc}", file=sys.stderr)
            return None

    def set_title(self, title: str) -> None:
        self.window.set_title(f"{title} - zeile")

    def copy_text(self, text: str) -> None:
        if sys.platform == "win32":
            from System import Func, Type  # type: ignore[import-not-found]
            from System.Windows.Forms import Clipboard  # type: ignore[import-not-found]

            # SetText("") raises ArgumentNullException (an empty code block)
            self.window.native.Invoke(
                Func[Type](lambda: Clipboard.SetText(text) if text else Clipboard.Clear())
            )
        elif sys.platform == "darwin":
            import AppKit  # type: ignore[import-not-found]

            board = AppKit.NSPasteboard.generalPasteboard()
            board.clearContents()
            board.setString_forType_(text, AppKit.NSPasteboardTypeString)

    def read_clipboard(self) -> str:
        """Only the self-test reads the clipboard back."""
        if sys.platform == "win32":
            from System import Func, Type  # type: ignore[import-not-found]
            from System.Windows.Forms import Clipboard  # type: ignore[import-not-found]

            box: list[str] = []
            self.window.native.Invoke(
                Func[Type](lambda: box.append(str(Clipboard.GetText())))
            )
            return box[0] if box else ""
        import AppKit  # type: ignore[import-not-found]

        return str(
            AppKit.NSPasteboard.generalPasteboard().stringForType_(
                AppKit.NSPasteboardTypeString
            )
            or ""
        )

    def choose_file(self, start_dir: Path | None) -> Path | None:
        import webview

        files = self.window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=str(start_dir) if start_dir else "",
            file_types=(
                f"{_('Markdown files')} (*.md;*.markdown)",
                f"{_('All files')} (*.*)",
            ),
        )
        return Path(files[0]) if files else None

    def show_message(self, title: str, text: str) -> None:
        self.window.create_confirmation_dialog(title, text)

    def toggle_fullscreen(self) -> None:
        self.window.toggle_fullscreen()

    def close(self) -> None:
        self.window.destroy()


def _pywebview_menu(menu: Sequence[Submenu | Item | None], shell: Shell) -> list[Any]:
    from webview.menu import Menu, MenuAction, MenuSeparator

    def convert(entries: Sequence[Submenu | Item | None]) -> list[Any]:
        out: list[Any] = []
        for entry in entries:
            if entry is None:
                out.append(MenuSeparator())
            elif isinstance(entry, Item):
                out.append(
                    MenuAction(entry.label, functools.partial(shell.dispatch, entry.key))
                )
            else:
                out.append(Menu(entry.label, convert(entry.items)))
        return out

    return convert(menu)


# -- the self-test ---------------------------------------------------------- #


class _HitCounter:
    """A loopback HTTP server that counts every request it receives."""

    def __init__(self) -> None:
        import http.server
        import socketserver

        counter = self
        self.hits: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                counter.hits.append(self.path)
                self.send_response(404)
                self.end_headers()

            def log_message(self, *_args: object) -> None:
                pass

        self._server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


SELF_TEST_DOC = """# Smoke heading

```python
print("smoke payload")
```

| A | B |
| --- | --- |
| 1 | 2 |

<script>window.__pwned = 1;</script>
<img src="http://127.0.0.1:{port}/remote.png" onerror="window.__pwned = 2">
<img src="local.png" alt="local image">

[external](http://127.0.0.1:{port}/link)
"""


class SelfTest:
    """Drives the real window through the Plan's Task 4 step 4 and records what it saw."""

    def __init__(self, driver: Driver, report: Path | None) -> None:
        self.driver = driver
        self.report_path = report
        self.results: list[dict[str, Any]] = []

    def record(self, name: str, ok: bool, detail: str = "") -> None:
        self.results.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"SELFTEST {'ok  ' if ok else 'FAIL'} {name} {detail}", flush=True)

    def _wait_loaded(self, timeout: float = 20.0) -> bool:
        return self.driver.window.events.loaded.wait(timeout)

    def _load_raw(self, page: str) -> bool:
        self.driver.backend.load_html(page)
        return self._wait_loaded()

    def run(self) -> int:
        d = self.driver
        server = _HitCounter()
        external: list[str] = []
        try:
            with tempfile.TemporaryDirectory(prefix="zeile-selftest-") as tmp:
                doc = Path(tmp) / "doc.md"
                doc.write_text(SELF_TEST_DOC.format(port=server.port), encoding="utf-8")
                (Path(tmp) / "local.png").write_bytes(tiny_png())
                d.shell.opener = lambda uri: external.append(uri) or True
                d.shell.on_open_failed = lambda p: self.record(
                    "open", False, f"missing {p}"
                )
                self._document_checks(doc, server, external)
                self._native_layer_check(server)
                self._navigation_check(server, external)
        except Exception as exc:  # noqa: BLE001 - the report must still be written
            self.record("self-test ran to completion", False, repr(exc))
        finally:
            server.close()
        ok = all(r["ok"] for r in self.results) and bool(self.results)
        self._write_report(ok)
        return 0 if ok else EXIT_SELF_TEST_FAILED

    def _document_checks(self, doc: Path, server: _HitCounter, external: list[str]) -> None:
        d = self.driver
        d.window.events.loaded.clear()
        d.shell.open(doc)
        self.record("document loads", self._wait_loaded())
        probe = d.backend.eval_js(
            "[(document.querySelector('h1')||{}).textContent,"
            "(document.querySelector('pre code')||{}).textContent,"
            "!!document.querySelector('table'),"
            "(function(){var i=document.querySelector('img[alt=\"local image\"]');"
            "return !!i && i.src.indexOf('data:image/png')==0 && i.naturalWidth>0;})(),"
            "window.__pwned===undefined,"
            "document.documentElement.style.zoom]"
        )
        try:
            h1, code, table, local_img, no_script, _zoom = probe
        except (TypeError, ValueError):
            self.record("probe the rendered DOM", False, f"unexpected result {probe!r}")
            return
        self.record(
            "heading rendered", str(h1).rstrip("#").strip() == "Smoke heading", repr(h1)
        )
        self.record("code block rendered", "smoke payload" in str(code), repr(code))
        self.record("table rendered", bool(table))
        self.record("local image inlined and decoded", bool(local_img))
        self.record("document <script> and onerror did not run", bool(no_script))
        time.sleep(1.5)  # a beacon, if any, has been sent by now
        self.record("remote <img> sent no request", not server.hits, f"hits={server.hits}")
        self._click_checks(external)

    def _click_checks(self, external: list[str]) -> None:
        """Real clicks in the real engine: the copy button and a heading anchor."""
        d = self.driver
        mac = sys.platform == "darwin"
        expected = expected_accelerators(mac=mac)
        applied = [n for n in d.hardening_notes if n.startswith("accelerators=")]
        self.record(
            "menu shortcuts applied to the native menu",
            applied == [f"accelerators={expected}"],
            f"expected={expected} notes={d.hardening_notes}",
        )
        before = len(external)
        d.backend.eval_js("document.querySelector('a.code-copy').click(), true")
        time.sleep(1.0)
        clip = d.backend.read_clipboard()
        self.record(
            "copy button put the code block on the clipboard",
            "smoke payload" in clip,
            repr(clip),
        )
        flashed = d.backend.eval_js(
            "document.querySelector('a.code-copy').classList.contains('copied')"
        )
        self.record("copy button flashed its done state", flashed is True, repr(flashed))
        d.backend.eval_js("document.querySelector('a.headerlink').click(), true")
        time.sleep(1.0)
        # WKWebView turns "#frag" on an about:blank page into "about:blank%23frag"
        # (the guard scrolls by hand), so the hash is only checked where it moves.
        state = d.backend.eval_js(
            "JSON.stringify([location.hash, !!document.querySelector('h1')])"
        )
        self.record(
            "a heading anchor stays in the page",
            state in ('["#smoke-heading",true]', '["",true]'),
            repr(state),
        )
        self.record(
            "neither click reached the system opener",
            len(external) == before,
            repr(external),
        )

    def _native_layer_check(self, server: _HitCounter) -> None:
        """The webview's own script switch, with CSP and sanitizer out of the way."""
        d = self.driver
        d.window.events.loaded.clear()
        raw = (
            "<!DOCTYPE html><html><body><script>window.__raw = 1;</script>"
            "<img src='x' onerror='window.__raw = 2'></body></html>"
        )
        self.record("raw page loads", self._load_raw(raw))
        value = d.backend.eval_js("window.__raw === undefined")
        self.record(
            "native layer: raw <script>/onerror did not run", value is True, repr(value)
        )
        d.window.events.loaded.clear()
        csp = (
            "<!DOCTYPE html><html><head><meta http-equiv='Content-Security-Policy' "
            "content=\"default-src 'none'; img-src 'self' data:\"></head><body>"
            f"<img src='http://127.0.0.1:{server.port}/csp.png'></body></html>"
        )
        self.record("CSP page loads", self._load_raw(csp))
        time.sleep(1.5)
        self.record(
            "CSP layer: remote <img> sent no request",
            not server.hits,
            f"hits={server.hits}",
        )
        d.window.events.loaded.clear()
        blocked_before = d.guard.blocked_requests
        bare = (
            "<!DOCTYPE html><html><body>"
            f"<img src='http://127.0.0.1:{server.port}/bare.png'></body></html>"
        )
        self.record("page without CSP loads", self._load_raw(bare))
        time.sleep(1.5)
        self.record(
            "no CSP, no script: remote <img> sent no request",
            not server.hits,
            f"hits={server.hits}",
        )
        if sys.platform == "win32":
            fired = d.guard.blocked_requests - blocked_before
            self.record(
                "WebView2 request filter fired and answered the remote <img> with 403",
                fired >= 1,
                f"blocked={fired} invocations={d.guard.resource_requests}",
            )

    def _navigation_check(self, server: _HitCounter, external: list[str]) -> None:
        d = self.driver
        url = f"http://127.0.0.1:{server.port}/nav"
        d.window.load_url(url)
        time.sleep(1.5)
        # load_url() cleared pywebview's "page is ready" events and a cancelled
        # navigation never sets them again; the page itself is still the old one.
        events = d.window.events
        events.before_load.set()
        events._pywebviewready.set()
        events.loaded.set()
        self.record(
            "navigation guard: load_url() reached no server",
            not server.hits,
            f"hits={server.hits}",
        )
        self.record(
            "navigation guard: link was routed to the opener",
            external == [url],
            repr(external),
        )
        title = d.backend.eval_js("document.title")
        self.record("page survived the blocked navigation", title is not None, repr(title))
        self.record(
            "guard saw only own loads, the copy link and the blocked URL",
            all(
                u.startswith(("data:", "about:", "zeile-copy://", url))
                for u in d.guard.seen
            ),
            repr(d.guard.seen),
        )

    def _write_report(self, ok: bool) -> None:
        info = {
            "ok": ok,
            "platform": sys.platform,
            "version": __version__,
            "python": sys.version.split()[0],
            "guard_seen": self.driver.guard.seen,
            "engine_notes": self.driver.guard.notes,
            "results": self.results,
        }
        try:
            import webview

            info["renderer"] = webview.renderer
            from importlib.metadata import version

            info["pywebview"] = version("pywebview")
        except Exception:  # noqa: BLE001
            pass
        print(f"SELFTEST engine notes: {info['engine_notes']}", flush=True)
        if self.report_path is not None:
            self.report_path.write_text(json.dumps(info, indent=2), encoding="utf-8")


class Driver:
    """Glue between pywebview's events, the Shell and the self-test."""

    def __init__(
        self, args: argparse.Namespace, settings: dict[str, str], settings_path: Path
    ):
        self.args = args
        self.exit_code = 0
        self.guard = NavigationGuard()
        self.backend = PywebviewBackend(self.guard)
        self.shell = Shell(
            self.backend,
            settings,
            enable_mermaid=args.enable_mermaid,
            settings_path=settings_path,
        )
        self.guard.on_blocked = lambda uri: threading.Thread(
            target=self.shell.handle_link, args=(uri,), daemon=True
        ).start()
        self.guard.on_anchor = lambda fragment: threading.Thread(
            target=self.shell.scroll_to_anchor, args=(fragment,), daemon=True
        ).start()
        self.window: Any = None
        self._booted = False
        self.size: tuple[int, int] | None = None
        self.hardening_notes: list[str] = []

    def attach(self, window: Any) -> None:
        self.window = window
        self.backend.window = window
        window.events.loaded += self._on_loaded
        window.events.resized += self._on_resized

    def _on_resized(self, width: int, height: int) -> None:
        self.size = (width, height)

    def _on_loaded(self) -> None:
        if not self._booted:
            self._booted = True
            threading.Thread(target=self._boot, daemon=True).start()
        else:
            self.shell.on_loaded()

    def _fail_closed(self, reason: str) -> None:
        self.shell.locked = True
        self.exit_code = EXIT_FAIL_CLOSED
        print(f"zeile: cannot render documents safely: {reason}", file=sys.stderr)
        message = bilingual(
            "zeile cannot make this web view safe, so it will not show any document."
        )
        try:
            self.backend.load_html(error_page(f"{message}\n\n{reason}"))
        except Exception:  # noqa: BLE001
            pass
        if self.args.self_test:
            if self.args.self_test_report:
                self.args.self_test_report.write_text(
                    json.dumps({"ok": False, "fail_closed": reason}), encoding="utf-8"
                )
            self.window.destroy()

    def _boot(self) -> None:
        try:
            notes = self.hardening_notes = self.backend.harden()
            self.window.events.loaded.clear()
            self.backend.load_html(CANARY_HTML)
            _check(self.window.events.loaded.wait(20), "the canary page did not load")
            _check(
                self.backend.eval_js(CANARY_PROBE) is True,
                "document script ran, or app scripts do not run, in the canary page",
            )
            if notes:
                print(f"zeile: hardening notes: {notes}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - every failure here fails closed
            self._fail_closed(str(exc))
            return
        if self.args.self_test:
            self.exit_code = SelfTest(self, self.args.self_test_report).run()
            self.window.destroy()
            return
        if self.args.file is not None:
            self.shell.open(self.args.file)
            threading.Thread(target=self._watch, daemon=True).start()
        else:
            self.shell.dispatch("open")
            if self.shell.path is None:
                self.window.destroy()
                return
            threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self) -> None:
        while True:
            time.sleep(0.4)
            try:
                self.shell.poll_file()
            except Exception as exc:  # noqa: BLE001 - never let the watcher die
                print(f"zeile: reload failed: {exc}", file=sys.stderr)


def webview2_runtime_present() -> bool:
    """Is an Evergreen WebView2 runtime installed? (pywebview would fall back to IE.)"""
    if sys.platform != "win32":
        return True
    import winreg

    guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, sub in (
        (
            winreg.HKEY_LOCAL_MACHINE,
            rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}",
        ),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}"),
    ):
        try:
            with winreg.OpenKey(root, sub) as key:
                if winreg.QueryValueEx(key, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            continue
    return False


def _fatal_dialog(message: str) -> None:
    print(f"zeile: {message}", file=sys.stderr)
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "zeile", 0x10)  # type: ignore[attr-defined]


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if sys.platform not in ("win32", "darwin"):
        print(
            "zeile_desktop.py is the Windows and macOS shell; use zeile.py here.",
            file=sys.stderr,
        )
        return 2
    if args.file is not None and not args.file.is_file():
        print(f"zeile: no such file: {args.file}", file=sys.stderr)
        return 1

    settings_path = _default_settings_path()
    settings = load_settings(path=settings_path)
    if args.theme is not None:
        settings["theme"] = _coerce_theme(args.theme)
    if args.body_font is not None:
        settings["body_font"] = _coerce_font(args.body_font, kind="body")
    if args.code_font is not None:
        settings["code_font"] = _coerce_font(args.code_font, kind="code")
    if not args.self_test:  # a self-test never touches the user's settings
        save_settings(settings, path=settings_path)
    else:
        settings_path = Path(tempfile.gettempdir()) / f"zeile-selftest-{os.getpid()}.json"

    if sys.platform == "win32" and not webview2_runtime_present():
        _fatal_dialog(
            bilingual(
                "zeile needs the Microsoft Edge WebView2 Runtime. "
                "Install it, then start zeile again."
            )
            + "\n\nhttps://developer.microsoft.com/microsoft-edge/webview2/"
        )
        return EXIT_NO_RUNTIME
    if sys.platform == "win32":
        # Chromium-level switches on top of the settings: no background network
        # work, pings or crash-report uploads from the embedded browser process.
        os.environ.setdefault(
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
            "--disable-background-networking --disable-domain-reliability --no-pings "
            "--disable-breakpad --disable-component-update",
        )

    if args.self_test:
        # A hung webview must fail the CI step, not hang it.
        watchdog = threading.Timer(180, lambda: os._exit(6))
        watchdog.daemon = True
        watchdog.start()

    import webview

    for key, value in (
        ("ALLOW_DOWNLOADS", False),
        ("ALLOW_FILE_URLS", False),
        (
            "OPEN_EXTERNAL_LINKS_IN_BROWSER",
            False,
        ),  # new-window requests go through the guard
        ("OPEN_DEVTOOLS_IN_DEBUG", False),
    ):
        webview.settings[key] = value

    driver = Driver(args, settings, settings_path)
    width = int(settings["window_w"])
    height = int(settings["window_h"])
    window = webview.create_window(
        "zeile",
        html=PLACEHOLDER_HTML,
        width=width,
        height=height,
        min_size=(480, 320),
        text_select=True,
        zoomable=True,
        menu=_pywebview_menu(menu_items(), driver.shell),
    )
    driver.attach(window)
    webview.start(private_mode=True, debug=False)

    if driver.size is not None and not args.self_test:
        settings["window_w"], settings["window_h"] = (str(v) for v in driver.size)
        save_settings(settings, path=settings_path)
    return driver.exit_code


if __name__ == "__main__":
    sys.exit(main())
