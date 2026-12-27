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
import secrets
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Protocol
from urllib.parse import ParseResult, parse_qs, quote, unquote, urlparse
from urllib.request import url2pathname

from documents import (
    A_HREF_RE,
    IMG_SRC_RE,
    flatten_toc,
    is_network_path,
    render,
    safe_display,
)
from i18n import _, _n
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
__version__ = "0.7.0"

ZOOM_MIN, ZOOM_MAX, ZOOM_STEP = 0.4, 3.0, 0.1
# Only these schemes ever reach the system opener. A file: URI handed to
# ShellExecute / `open` would run an executable that sits next to the document.
EXTERNAL_SCHEMES = frozenset({"http", "https", "mailto"})
MAX_INLINE_IMAGE_BYTES = 25 * 1024 * 1024
# All data: images of one page together: a document can name one large file many times.
MAX_INLINE_TOTAL_BYTES = 100 * 1024 * 1024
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
                Item("export_pdf", _("Export PDF…"), "Mod+Shift+E"),
                Item("print", _("Print"), "Mod+P"),
                None,
                Item("close", _("Close"), "Mod+W"),
            ),
        ),
        Submenu(
            _("Find"),
            (
                Item("find", _("Find…"), "Mod+F"),
                Item("find_next", _("Find next"), "Mod+G"),
                Item("find_prev", _("Find previous"), "Mod+Shift+G"),
                Item("find_close", _("Close find bar"), "Esc"),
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
        # Filled from the document's headings after every render (Shell.set_outline).
        Submenu(_("Outline"), (Item("outline_none", _("No headings found")),)),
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


def _has_native_shortcut(accel: str | None, *, mac: bool) -> bool:
    """Whether the platform's menu can carry `accel`: macOS reserves most function keys,
    and a WinForms menu shortcut needs a modifier or an F-key, so a bare Esc is handled
    by the WebView2 controller instead (harden_windows)."""
    if not accel:
        return False
    key = parse_accel(accel)[1]
    return not (_is_function_key(key) if mac else key == "ESC")


def expected_accelerators(*, mac: bool) -> int:
    """How many menu items a native shell can give a shortcut."""
    return sum(1 for i in flat_menu_items() if _has_native_shortcut(i.accel, mac=mac))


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


def big_png(min_bytes: int) -> bytes:
    """A valid, incompressible RGB PNG of at least `min_bytes` (for the self-test)."""
    side = int((min_bytes / 3) ** 0.5) + 1
    raw = b"".join(b"\x00" + os.urandom(side * 3) for _ in range(side))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 0))
        + chunk(b"IEND", b"")
    )


def is_plain_relative_path(decoded: str) -> bool:
    """True for a path that stays relative on every platform, judged on the decoded text.

    Both the Windows and the POSIX reading must agree: nothing network-like (the
    shared `is_network_path`), nothing rooted or drive-qualified, no colon (drive
    letters, NTFS streams). `..` is left to the caller's containment check.
    """
    if not decoded or ":" in decoded or is_network_path(decoded):
        return False
    windows = PureWindowsPath(decoded)
    if windows.anchor or windows.drive or windows.root:
        return False
    return not PurePosixPath(decoded).is_absolute()


_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _crosses_reparse_point(root: Path, target: Path) -> bool:
    """Windows only: a symlink or junction between `root` and `target` (or one that
    cannot be inspected) could lead to a network share before any check sees it."""
    if sys.platform != "win32":
        return False
    current = root
    for part in target.relative_to(root).parts:
        current = current / part
        try:
            attributes = getattr(os.lstat(current), "st_file_attributes", 0)
        except OSError:
            return True
        if attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            return True
    return False


def _local_target(document_dir: Path, raw_path: str) -> Path | None:
    """The file a relative reference points at, or None if it is not strictly local.

    Order matters: decode, judge the decoded text, normalise lexically, check the
    containment lexically, refuse reparse points, and only then resolve().
    """
    decoded = unquote(raw_path)
    if not is_plain_relative_path(decoded):
        return None
    lexical = Path(os.path.normpath(document_dir / decoded))
    if not lexical.is_relative_to(document_dir) or lexical == document_dir:
        return None
    if _crosses_reparse_point(document_dir, lexical):
        return None
    try:
        target = lexical.resolve()
    except (OSError, ValueError):
        return None
    return target if target.is_relative_to(document_dir) else None


def _split_relative(raw: str) -> ParseResult | None:
    """The parts of a relative reference (no scheme, no host, a path), else None."""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return None  # e.g. an unbalanced [ in the host part: leave it to the browser
    if parsed.scheme or parsed.netloc or not parsed.path:
        return None
    return parsed


def _read_image(target: Path, limit: int) -> bytes | None:
    """The bytes of a regular, non-empty file of at most `limit` bytes, else None.

    Checked on the open descriptor and read with a bound: a path can be swapped for a
    pipe or device after a check by name, and /proc files report size 0 (#68).
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(target, flags), "rb") as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            return None
        data = fh.read(limit + 1)
    return data if len(data) <= limit else None


class ImageStore:
    """Local images the WebView2 handler may serve at a private origin.

    NavigateToString refuses pages over 2 MB, so base64-inlining one ordinary photo
    breaks the document. Instead the page names `https://zeile.invalid/img/<token>`
    and the engine-level request handler answers exactly those tokens, minted for
    the page being shown, with the validated file; every other request stays a 403.
    """

    ORIGIN = "https://zeile.invalid"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, tuple[Path, str]] = {}

    def begin_render(self) -> None:
        with self._lock:
            self._items.clear()

    def url_for(self, target: Path, mime: str) -> str:
        token = secrets.token_urlsafe(12)
        with self._lock:
            self._items[token] = (target, mime)
        return f"{self.ORIGIN}/img/{token}"

    def lookup(self, uri: str) -> tuple[bytes, str] | None:
        """(bytes, mime) for a token minted for this render, else None."""
        prefix = f"{self.ORIGIN}/img/"
        if not uri.startswith(prefix):
            return None
        with self._lock:
            item = self._items.get(uri[len(prefix) :])
        if item is None:
            return None
        target, mime = item
        try:
            data = _read_image(target, MAX_INLINE_IMAGE_BYTES)
        except OSError:
            return None
        return None if data is None else (data, mime)


OPEN_SCHEME = "zeile-open"


def open_link(file_uri: str) -> str:
    """The href a relative link gets. Engines refuse a link from a page without a file
    origin to a file: address before the navigation guard sees it, so it travels as
    our own scheme (like zeile-copy) and is unwrapped in Shell.handle_link."""
    return f"{OPEN_SCHEME}://link?u={quote(file_uri, safe='')}"


def unwrap_open_link(uri: str) -> str | None:
    """The file: URI inside an `open_link`, or None if `uri` is not one."""
    try:
        parsed = urlparse(uri)
        if parsed.scheme != OPEN_SCHEME or parsed.netloc != "link":
            return None
        values = parse_qs(parsed.query).get("u", [])
    except ValueError:
        return None
    inner = values[0] if len(values) == 1 else ""
    return inner if inner.startswith("file:///") else None


def inline_local_images(page: str, document: Path, images: ImageStore | None = None) -> str:
    """Make relative <img src> work in a page that has no file base.

    The webview never gets file access. Without an `images` store the validated
    file is read here and embedded as a data: URI (WKWebView has no size limit
    that matters; the self-test loads a 5 MB image to prove it); with one the src
    becomes a private-origin URL the Windows request handler answers. Only images
    next to or below the document (view.decide's own rule) and under 25 MiB; anything
    else stays as it is and the CSP blocks it.
    """
    document = document.resolve()
    budget = MAX_INLINE_TOTAL_BYTES

    def repl(match: re.Match[str]) -> str:
        parsed = _split_relative(html.unescape(match.group(2)))
        if parsed is None:
            return match.group(0)
        suffix = Path(unquote(parsed.path)).suffix.lower()
        if suffix not in _IMAGE_MIME:
            return match.group(0)
        target = _local_target(document.parent, parsed.path)
        try:
            if target is None or not target.is_file():
                return match.group(0)
            if target.stat().st_size > MAX_INLINE_IMAGE_BYTES:
                return match.group(0)
            if images is not None:
                src = images.url_for(target, _IMAGE_MIME[suffix])
            else:
                nonlocal budget
                data = _read_image(target, min(MAX_INLINE_IMAGE_BYTES, budget))
                if data is None:
                    return match.group(0)
                budget -= len(data)
                encoded = base64.b64encode(data).decode("ascii")
                src = f"data:{_IMAGE_MIME[suffix]};base64,{encoded}"
        except (OSError, ValueError):
            return match.group(0)
        return f"{match.group(1)}{src}{match.group(3)}"

    return IMG_SRC_RE.sub(repl, page)


def rewrite_relative_links(page: str, document: Path) -> str:
    """Turn `other.md` and `sub/x.md#h` into `open_link`s of the absolute file: URI.

    The page has an about:blank base, so a relative href could never name a
    document. The wrapped absolute URI is what Shell.handle_link hands to
    view.decide(..., user_navigation=True) against the open document. Fragments,
    http(s) and mailto links, and anything not strictly below the document stay.
    """
    document = document.resolve()

    def repl(match: re.Match[str]) -> str:
        parsed = _split_relative(html.unescape(match.group(2)))
        if parsed is None:
            return match.group(0)
        decoded = unquote(parsed.path)
        if not is_plain_relative_path(decoded):
            return match.group(0)
        lexical = Path(os.path.normpath(document.parent / decoded))
        if not lexical.is_relative_to(document.parent) or lexical == document.parent:
            return match.group(0)
        uri = lexical.as_uri()
        if parsed.query:
            uri += "?" + parsed.query
        if parsed.fragment:
            uri += "#" + parsed.fragment
        return f"{match.group(1)}{html.escape(open_link(uri), quote=True)}{match.group(3)}"

    return A_HREF_RE.sub(repl, page)


def render_page(
    path: Path,
    settings: dict[str, str],
    *,
    enable_mermaid: bool = False,
    dark: bool = False,
    images: ImageStore | None = None,
) -> tuple[str, list[str], list[tuple[int, str, str]]]:
    """Render `path` for the webview: (html, code texts, headings)."""
    page, toc_tokens, code_texts = render(
        path,
        enable_mermaid=enable_mermaid,
        dark=dark,
        theme_id=settings["theme"],
        body_font_id=settings["body_font"],
        code_font_id=settings["code_font"],
        reading_width=settings["reading_width"],
        show_frontmatter=(settings.get("show_frontmatter") == "true"),
    )
    if images is not None:
        # The private image origin is allowed next to data:, and nothing else.
        page = page.replace("img-src 'self' data:", f"img-src {ImageStore.ORIGIN} data:", 1)
    page = inline_local_images(page, path, images)
    return rewrite_relative_links(page, path), code_texts, flatten_toc(toc_tokens)


def build_page(
    path: Path, settings: dict[str, str], **kwargs: Any
) -> tuple[str, list[str]]:
    """Render `path` for the webview: (html, plain text of each code block)."""
    page, code_texts, _headings = render_page(path, settings, **kwargs)
    return page, code_texts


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

FIND_SCHEME = "zeile-find"

# Find in page, driven entirely from Python. Document script is off, so the page has no
# event handlers and no engine callbacks (WebView2 skips a TreeWalker filter function too,
# which is why the walk below filters in plain code); the document's CSP has
# `form-action 'none'`, so there is no <form> either. The bar's links navigate to
# zeile-find:// URLs that the navigation guard cancels and Shell.handle_link turns into
# find_step()/find_close(); typing is picked up by Shell._find_poll reading the field back.
# Matches are wrapped in <mark> by walking text nodes, styled through the CSSOM (allowed by
# the CSP) and removed again on close; nothing is evaluated from document text: the query
# arrives as a JSON string literal and goes through an escaped RegExp.
# ponytail: a match must sit inside one text node, so "foo bar" is not found across
# "foo <b>bar</b>"; the engines' native find (WebView2 CoreWebView2Find, WKWebView
# find(_:)) would span elements, but WKWebView reports no match count and no
# highlight-all, and WebView2's needs a recent runtime and draws its own bar.
FIND_JS = r"""
if (!Object.prototype.hasOwnProperty.call(window, 'zeileFind')) {
Object.defineProperty(window, 'zeileFind', {configurable: true, value: (function () {
  var marks = [], cur = -1, BG = '#ffe066', ACTIVE = '#ff9632';
  var bar = null, input = null, status = null, prevLink = null, nextLink = null;
  function clear() {
    marks.forEach(function (m) {
      var p = m.parentNode;
      if (!p) { return; }
      while (m.firstChild) { p.insertBefore(m.firstChild, m); }
      p.removeChild(m);
      p.normalize();
    });
    marks = []; cur = -1;
  }
  function go(i) {
    if (!marks.length) { return [0, 0]; }
    if (cur >= 0 && marks[cur]) { marks[cur].style.background = BG; }
    cur = ((i % marks.length) + marks.length) % marks.length;
    marks[cur].style.background = ACTIVE;
    marks[cur].scrollIntoView({block: 'center'});
    return [marks.length, cur + 1];
  }
  function search(q) {
    clear();
    if (!q) { return [0, 0]; }
    var re = new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
    var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    var nodes = [];
    while (walker.nextNode()) {
      var n = walker.currentNode, p = n.parentNode;
      var skip = (bar && bar.contains(n)) || (p.closest && p.closest('script, style, svg'));
      if (n.nodeValue && !skip) { nodes.push(n); }
    }
    nodes.forEach(function (n) {
      var t = n.nodeValue, m, last = 0, frag = null;
      re.lastIndex = 0;
      while ((m = re.exec(t)) !== null) {
        if (!m[0].length) { re.lastIndex++; continue; }
        frag = frag || document.createDocumentFragment();
        frag.appendChild(document.createTextNode(t.slice(last, m.index)));
        var mk = document.createElement('mark');
        mk.setAttribute('data-zeile-find', '');
        mk.style.background = BG; mk.style.color = '#000';
        mk.textContent = m[0];
        frag.appendChild(mk); marks.push(mk);
        last = m.index + m[0].length;
      }
      if (frag) {
        frag.appendChild(document.createTextNode(t.slice(last)));
        n.parentNode.replaceChild(frag, n);
      }
    });
    return go(0);
  }
  function link(act, text, title) {
    var a = document.createElement('a');
    a.href = 'zeile-find://' + act; a.textContent = text; a.title = title;
    a.setAttribute('aria-label', title); a.setAttribute('data-act', act);
    a.style.cssText = 'color:inherit;text-decoration:none;padding:0 4px;cursor:pointer';
    return a;
  }
  function open(labels) {
    if (!bar || !bar.isConnected) {
      bar = document.createElement('div');
      bar.setAttribute('role', 'search');
      bar.style.cssText = 'position:fixed;top:8px;right:16px;z-index:2147483647;'
        + 'display:flex;gap:8px;align-items:center;padding:6px 10px;background:Canvas;'
        + 'color:CanvasText;'
        + 'border:1px solid GrayText;border-radius:6px;font:14px system-ui,sans-serif;'
        + 'box-shadow:0 2px 8px rgba(0,0,0,.3)';
      input = document.createElement('input');
      input.type = 'text';
      input.setAttribute('autocomplete', 'off');
      input.setAttribute('placeholder', labels.placeholder);
      input.setAttribute('aria-label', labels.placeholder);
      input.style.cssText = 'width:16em;font:inherit;padding:2px 6px';
      status = document.createElement('span');
      status.style.minWidth = '6em';
      prevLink = link('prev', '▲', labels.prev);
      nextLink = link('next', '▼', labels.next);
      bar.appendChild(input);
      bar.appendChild(prevLink);
      bar.appendChild(nextLink);
      bar.appendChild(status);
      bar.appendChild(link('close', '✕', labels.close));
      document.body.appendChild(bar);
    }
    input.focus(); input.select();
  }
  // The bar, field and label are held by reference: a document can carry any id
  // (raw <h1 id=...> passes the sanitizer), so nothing is looked up by id.
  return {
    open: open,
    value: function () { return (bar && bar.isConnected) ? input.value : null; },
    search: search,
    step: function (d) { return go(cur + d); },
    status: function (text) { if (status) { status.textContent = text; } },
    close: function () {
      clear();
      if (bar) { bar.remove(); }
      bar = input = status = prevLink = nextLink = null;
    },
    // read-only views for the self-test
    count: function () { return marks.length; },
    parts: function () {
      return {open: !!(bar && bar.isConnected), input: input, status: status,
              prev: prevLink, next: nextLink};
    }
  };
})()}); }
"""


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
        # WebView2: True when Escape closed the find bar, so the key is consumed.
        self.on_escape: Callable[[], bool] = lambda: False
        self.seen: list[str] = []  # for the self-test report; capped, truncated
        self.notes: list[str] = []  # engine-level diagnostics for the self-test report
        self.resource_requests = 0  # WebView2: every WebResourceRequested invocation
        self.blocked_requests = 0  # ... of which answered 403
        self.served_requests = 0  # ... of which answered with one of our own images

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
    def set_outline(self, entries: Sequence[tuple[str, Callable[[], None]]]) -> None: ...
    def print_page(self) -> None: ...
    def choose_save_file(self, name: str, start_dir: Path | None) -> Path | None: ...
    def export_pdf(self, target: Path) -> bool: ...
    def confirm(self, message: str, detail: str, ok_label: str | None = None) -> bool: ...


_PRIVACY_BROWSER_ARGUMENTS = (
    "--disable-background-networking",
    "--disable-domain-reliability",
    "--no-pings",
    "--disable-breakpad",
    "--disable-component-update",
)


def merge_browser_arguments(existing: str) -> str:
    """Keep what the user or the environment set and add each privacy switch it lacks."""
    present = set(existing.split())
    missing = [a for a in _PRIVACY_BROWSER_ARGUMENTS if a not in present]
    return " ".join([existing.strip(), *missing]).strip()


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


def open_local_file(path: Path) -> None:
    """Hand a local file to the system (the user confirmed it): the registered program."""
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.run(["/usr/bin/open", "--", str(path)], check=False, timeout=30)


# MessageBoxW flags: OK/Cancel, warning icon, Cancel (the second button) is the default
# one, so an accidental Enter or Space never opens anything.
MB_OKCANCEL, MB_ICONWARNING, MB_DEFBUTTON2, MB_SETFOREGROUND = 0x1, 0x30, 0x100, 0x10000
CONFIRM_BOX_FLAGS = MB_OKCANCEL | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND
IDOK = 1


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
        images: ImageStore | None = None,
        file_opener: Callable[[Path], None] = open_local_file,
    ) -> None:
        self.backend = backend
        self.images = images
        self.file_opener = file_opener
        # The confirmation dialog is a seam: the real one cannot be clicked in CI.
        self.confirm: Callable[[str, str], bool] = lambda m, d: self.backend.confirm(m, d)
        self.confirm_replace: Callable[[str, str], bool] = lambda m, d: (
            self.backend.confirm(m, d, _("Replace"))
        )
        self._confirm_lock = threading.Lock()
        self._find_gen = 0
        self._headings: list[tuple[int, str, str]] = []
        self._find_open = False
        self._find_text = ""
        self._find_count = 0
        self.find_poll_interval = 0.25  # seconds; 0 turns the as-you-type poll off
        self._find_lock = threading.Lock()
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
        if self.images is not None:
            self.images.begin_render()  # tokens of the previous page stop working
        with self._find_lock:  # the render below replaces the page, bar and marks
            self._find_open = False
            self._find_text = ""
            self._find_count = 0
            self._find_gen += 1  # a poller still sleeping from the old page stops
        page, self._code_texts, self._headings = render_page(
            self.path,
            self.settings,
            enable_mermaid=self.enable_mermaid,
            dark=system_prefers_dark(),
            images=self.images,
        )
        self.set_outline()
        self.backend.load_html(page)

    def on_loaded(self) -> None:
        """After every document load: restore zoom and scroll (app-authored script)."""
        if self.locked or self.path is None:
            return
        js = f"document.documentElement.style.zoom={self.zoom!r};"
        if self._scroll:
            js += f"window.scrollTo({{top:{int(self._scroll)},behavior:'instant'}});"
        self.backend.run_js(js)

    def poll_file(self) -> None:
        """Called by the watcher thread."""
        with self._lock:  # open() retargets the watcher from another thread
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

    # -- outline ------------------------------------------------------------ #

    def set_outline(self) -> None:
        """Rebuild the native Outline menu from the headings; an entry scrolls to it."""
        entries = [
            (
                "    " * min(depth, 5) + safe_display(" ".join(name.split()), 80),
                functools.partial(self.scroll_to_anchor, heading_id),
            )
            for depth, heading_id, name in self._headings
        ]
        self.backend.set_outline(entries)

    # -- find --------------------------------------------------------------- #

    @property
    def find_active(self) -> bool:
        return self._find_open

    @property
    def find_count(self) -> int:
        """Matches of the last search; read under the lock, so the status is set as well."""
        with self._find_lock:
            return self._find_count

    def find_open(self) -> None:
        if self.locked or self.path is None:
            return
        labels = {
            "placeholder": _("Find"),
            "prev": _("Previous match"),
            "next": _("Next match"),
            "close": _("Close"),
        }
        with self._find_lock:
            self.backend.run_js(FIND_JS + f"zeileFind.open({json.dumps(labels)});")
            was_open, self._find_open = self._find_open, True
            if not was_open and self.find_poll_interval > 0:
                self._find_gen += 1  # an older poller that has not noticed its end stops
                threading.Thread(
                    target=self._find_poll, args=(self._find_gen,), daemon=True
                ).start()

    def _find_poll(self, generation: int) -> None:
        """Search while the user types. The page has no event handlers (script is off),
        so the field is read back; the bar's buttons arrive as links instead."""
        while self._find_open and not self.locked and generation == self._find_gen:
            time.sleep(self.find_poll_interval)
            try:
                self.find_step(0, only_if_changed=True)
            except Exception as exc:  # noqa: BLE001 - a failed poll must not end the search
                print(f"zeile: find poll failed: {type(exc).__name__}", file=sys.stderr)

    def find_step(self, delta: int = 1, *, only_if_changed: bool = False) -> None:
        """A changed query searches, the same one moves on (`delta` matches)."""
        with self._find_lock:
            if self.locked or not self._find_open:
                return
            text = self.backend.eval_js("zeileFind.value()")
            if not isinstance(text, str) or (only_if_changed and text == self._find_text):
                return
            if text != self._find_text:
                self._find_text = text
                result = self.backend.eval_js(f"zeileFind.search({json.dumps(text)})")
            else:
                result = self.backend.eval_js(f"zeileFind.step({int(delta)})")
            try:
                self._find_count = int(result[0])
            except (TypeError, ValueError, IndexError):
                self._find_count = 0
            if self._find_count:
                status = _n("%d match", "%d matches", self._find_count) % self._find_count
            else:
                status = _("No matches") if text else ""
            self.backend.run_js(f"zeileFind.status({json.dumps(status)});")

    def find_close(self) -> None:
        with self._find_lock:
            if self._find_open:
                self._find_open = False
                self._find_text = ""
                self._find_count = 0
                self.backend.run_js("zeileFind.close();")

    def _handle_find_link(self, uri: str) -> None:
        action = urlparse(uri).netloc
        if action == "next":
            self.find_step(1)
        elif action == "prev":
            self.find_step(-1)
        elif action == "close":
            self.find_close()

    # -- print, PDF, confirmation ------------------------------------------- #

    def export_pdf(self, target: Path | None = None) -> bool:
        """Save the page as a PDF: the save dialog unless `target` is given (self-test)."""
        if self.locked or self.path is None:
            return False
        if target is None:
            target = self.backend.choose_save_file(
                self.path.stem + ".pdf", self.path.parent
            )
            if target is None:
                return False  # cancelled
        # The save dialog asks about a name that is already taken; the name made below,
        # and a file that appears while the PDF is being made, were never asked about.
        approved = target.exists()
        if target.suffix.lower() != ".pdf":
            target = target.with_name(target.name + ".pdf")
            approved = False
            if target.exists():
                if not self._ask_replace(target):
                    return False
                approved = True
        # The search bar and its highlights are page content: they would print.
        self.find_close()
        # Written beside the target and moved over it only when complete, so a failure
        # (disk full, a crash, a refused write) never touches an existing file.
        part = target.with_name(f".zeile-{secrets.token_hex(4)}.pdf")
        try:
            done = bool(self.backend.export_pdf(part))
            with part.open("rb") as written:
                done = done and written.read(5) == b"%PDF-"
            # ponytail: exists() then replace() leaves microseconds, not the seconds the
            # PDF takes; os.link() would close it but not every filesystem has it.
            if done and not approved and target.exists() and not self._ask_replace(target):
                return False
            if done:
                os.replace(part, target)
        except Exception as exc:  # noqa: BLE001 - reported to the user below
            print(f"zeile: PDF export failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            done = False
        finally:
            try:
                part.unlink(missing_ok=True)
            except OSError as exc:  # must not hide the result (or the failure dialog)
                print(f"zeile: could not remove {part.name}: {exc}", file=sys.stderr)
        if not done:
            self.backend.show_message(_("Export PDF"), _("Could not export the PDF"))
        return done

    def _ask_replace(self, target: Path) -> bool:
        if not self._confirm_lock.acquire(blocking=False):
            return False  # one question at a time
        try:
            return self.confirm_replace(
                _("Replace this file?"), safe_display(str(target), 300)
            )
        finally:
            self._confirm_lock.release()

    def confirm_open(self, target: Path | None) -> bool:
        """Ask before a clicked link opens a local file in another program.

        A document is untrusted: a link to a script or an office file must never
        launch silently. The dialog shows the full resolved path (unprintable
        characters replaced, so no spoofed extension) and Cancel is the default.
        """
        if target is None or not self._confirm_lock.acquire(blocking=False):
            return False  # one question at a time
        try:
            if not self.confirm(
                _("Open this file with another application?"),
                safe_display(str(target), 300),
            ):
                return False
            self.file_opener(target)
            return True
        finally:
            self._confirm_lock.release()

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
        if urlparse(uri).scheme == FIND_SCHEME:
            self._handle_find_link(uri)
            return
        inner = unwrap_open_link(uri)
        if inner is not None:
            uri = inner  # a relative link: judged like the file: link it stands for
        elif urlparse(uri).scheme == OPEN_SCHEME:
            return  # malformed zeile-open: nothing to open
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
        elif decision.action is Action.LOAD:
            self._scroll_to_own_fragment(uri)
        elif decision.action is Action.CONFIRM_OPEN:
            self.confirm_open(decision.target)
        # IGNORE (unsupported or unsafe scheme) does nothing.

    def _scroll_to_own_fragment(self, uri: str) -> None:
        """`[x](README.md#install)` in README.md: scroll, never reload."""
        parsed = urlparse(uri)
        if parsed.scheme != "file" or not parsed.fragment or self.path is None:
            return
        text = url2pathname(unquote(parsed.path))
        if not is_network_path(text) and Path(text).resolve() == self.path:
            self.scroll_to_anchor(unquote(parsed.fragment))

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
            self.backend.print_page()
        elif name == "export_pdf":
            self.export_pdf()
        elif name == "find":
            self.find_open()
        elif name in ("find_next", "find_prev"):
            self.find_step(1 if name == "find_next" else -1)
        elif name == "find_close":
            self.find_close()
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
        with self._lock:
            target = source[-1]
            if not target.is_file():  # deleted since: leave both stacks as they are
                if self.on_open_failed:
                    self.on_open_failed(target)
                return
            other.append(self.path)
            source.pop()
            self.open(target, record_history=False)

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


def harden_windows(
    window: Any, guard: NavigationGuard, images: ImageStore | None = None
) -> list[str]:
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
                    served = images.lookup(uri) if images is not None else None
                    if served is not None:
                        from System import Array, Byte  # type: ignore[import-not-found]
                        from System.IO import MemoryStream  # type: ignore[import-not-found]

                        data, mime = served
                        args.Response = core.Environment.CreateWebResourceResponse(
                            MemoryStream(Array[Byte](data)),
                            200,
                            "OK",
                            f"Content-Type: {mime}\r\nCache-Control: no-store",
                        )
                        guard.served_requests += 1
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

            def on_accelerator_key(_sender: Any, args: Any) -> None:
                # Escape closes the find bar. The handler blocks the browser process
                # until it returns, so it only decides; the work runs on a thread.
                try:
                    if int(args.VirtualKey) == 0x1B and int(args.KeyEventKind) == 0:
                        if guard.on_escape():
                            args.Handled = True
                except Exception:  # noqa: BLE001 - a key press must never break the view
                    pass

            # Only a convenience (Escape closes find): never worth failing the hardening.
            try:
                # The WinForms control keeps its controller in a private field only.
                from System.Reflection import (  # type: ignore[import-not-found]
                    BindingFlags,
                )

                field = webview.GetType().GetField(
                    "_coreWebView2Controller",
                    BindingFlags.NonPublic | BindingFlags.Instance,
                )
                controller = field.GetValue(webview)
                controller.AcceleratorKeyPressed += on_accelerator_key
                notes.append("escape key handler registered")
            except Exception as exc:  # noqa: BLE001
                notes.append(f"escape key handler unavailable: {type(exc).__name__}")
            webview.NavigationStarting += on_navigation_starting
            core.FrameNavigationStarting += on_frame_navigation
            core.WebResourceRequested += on_resource_requested
            core.NavigationCompleted += on_navigation_completed
            outcome["keep"] = (
                on_navigation_starting,
                on_frame_navigation,
                on_resource_requested,
                on_navigation_completed,
                on_accelerator_key,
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
        if not _has_native_shortcut(item.accel, mac=False):
            continue
        mods, key = parse_accel(item.accel or "")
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
        if not _has_native_shortcut(item.accel, mac=True):
            continue
        mods, key = parse_accel(item.accel or "")
        mask = AppKit.NSEventModifierFlagCommand if "mod" in mods else 0
        if "shift" in mods:
            mask |= AppKit.NSEventModifierFlagShift
        table[item.label] = ({"=": "+", "ESC": "\x1b"}.get(key, key), mask)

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


# -- outline, print, PDF and the confirmation dialog ------------------------- #


def _on_ui_thread(window: Any, work: Callable[[], Any]) -> Any:
    """Windows: run `work` on the form's UI thread, return its result or re-raise."""
    from System import Func, Type  # type: ignore[import-not-found]

    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = work()
        except Exception as exc:  # noqa: BLE001 - re-raised on the calling thread
            box["error"] = exc

    window.native.Invoke(Func[Type](run))
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _windows_outline_menu(window: Any) -> Any:
    from System.Windows.Forms import MenuStrip  # type: ignore[import-not-found]

    for control in window.native.Controls:
        if isinstance(control, MenuStrip):
            for item in control.Items:
                if str(item.Text) == _("Outline"):
                    return item
    raise RuntimeError("the Outline menu is missing")


def set_outline_windows(
    window: Any, entries: Sequence[tuple[str, Callable[[], None]]]
) -> None:
    from System.Windows.Forms import ToolStripMenuItem  # type: ignore[import-not-found]

    def apply() -> None:
        top = _windows_outline_menu(window)
        top.DropDownItems.Clear()
        for label, action in entries or [(_("No headings found"), None)]:
            item = ToolStripMenuItem(label.replace("&", "&&"))  # & would be a mnemonic
            if action is None:
                item.Enabled = False
            else:
                item.Click += lambda _s, _e, run=action: threading.Thread(
                    target=run, daemon=True
                ).start()
            top.DropDownItems.Add(item)

    _on_ui_thread(window, apply)


def set_outline_macos(
    window: Any, entries: Sequence[tuple[str, Callable[[], None]]]
) -> None:
    import AppKit  # type: ignore[import-not-found]
    from PyObjCTools import AppHelper  # type: ignore[import-not-found]
    from webview.menu import MenuAction  # type: ignore[import-not-found]
    from webview.platforms.cocoa import BrowserView  # type: ignore[import-not-found]

    def apply() -> None:
        try:
            submenu = AppKit.NSApp.mainMenu().itemWithTitle_(_("Outline")).submenu()
            submenu.removeAllItems()
            # pywebview's own item builder: it registers each action with its menu handler.
            BrowserView.instances[window.uid]._process_menu_items(
                [MenuAction(label, action) for label, action in entries]
                or [MenuAction(_("No headings found"), lambda: None)],
                submenu,
            )
        except Exception as exc:  # noqa: BLE001 - a broken menu must not stop the viewer
            print(f"zeile: outline menu failed: {exc!r}", file=sys.stderr)

    AppHelper.callAfter(apply)


def _on_main_thread(work: Callable[[], Any], timeout: float = 30.0) -> Any:
    """macOS: run `work` on the main (AppKit) thread and wait for its result."""
    import Foundation  # type: ignore[import-not-found]
    from PyObjCTools import AppHelper  # type: ignore[import-not-found]

    if Foundation.NSThread.isMainThread():
        return work()  # waiting for ourselves would only run into the timeout
    done = threading.Event()
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = work()
        except Exception as exc:  # noqa: BLE001 - re-raised on the calling thread
            box["error"] = exc
        finally:
            done.set()

    AppHelper.callAfter(run)
    if not done.wait(timeout):
        raise TimeoutError("the main thread did not answer")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _mac_confirm_alert(message: str, detail: str, ok_label: str | None = None) -> Any:
    """The NSAlert for a question. The first button is the default one: Cancel."""
    import AppKit  # type: ignore[import-not-found]

    alert = AppKit.NSAlert.alloc().init()
    alert.setAlertStyle_(AppKit.NSAlertStyleWarning)
    alert.setMessageText_(message)
    alert.setInformativeText_(detail)
    alert.addButtonWithTitle_(_("Cancel"))
    alert.addButtonWithTitle_(ok_label or _("Open"))
    return alert


def _mac_print_operation(webview: Any) -> Any:
    import AppKit  # type: ignore[import-not-found]

    operation = webview.printOperationWithPrintInfo_(AppKit.NSPrintInfo.sharedPrintInfo())
    operation.view().setFrame_(
        webview.bounds()
    )  # WKWebView prints a zero-size view otherwise
    return operation


class PywebviewBackend:
    """Backend over a pywebview window (WebView2 or WKWebView)."""

    def __init__(self, guard: NavigationGuard, images: ImageStore | None = None) -> None:
        self.guard = guard
        self.images = images
        self.window: Any = None

    def harden(self) -> list[str]:
        import webview  # noqa: F401

        if sys.platform == "win32":
            _check(webview.renderer == "edgechromium", f"renderer is {webview.renderer!r}")
            return harden_windows(self.window, self.guard, self.images)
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

    # Only the self-test uses these four: they read the native state back.
    def outline_labels(self) -> list[str]:
        if sys.platform == "win32":
            return _on_ui_thread(
                self.window,
                lambda: [
                    str(i.Text) for i in _windows_outline_menu(self.window).DropDownItems
                ],
            )
        import AppKit  # type: ignore[import-not-found]

        return _on_main_thread(
            lambda: [
                str(i.title())
                for i in AppKit.NSApp.mainMenu()
                .itemWithTitle_(_("Outline"))
                .submenu()
                .itemArray()
            ]
        )

    def outline_select(self, index: int) -> None:
        """Activate an Outline entry through the native menu, as a click does."""
        if sys.platform == "win32":
            _on_ui_thread(
                self.window,
                lambda: (
                    _windows_outline_menu(self.window).DropDownItems[index].PerformClick()
                ),
            )
            return
        import AppKit  # type: ignore[import-not-found]

        _on_main_thread(
            lambda: (
                AppKit.NSApp.mainMenu()
                .itemWithTitle_(_("Outline"))
                .submenu()
                .performActionForItemAtIndex_(index)
            )
        )

    def confirm_dialog_facts(self) -> dict[str, Any]:
        """What the confirmation dialog would show and which button is the default."""
        if sys.platform == "win32":
            return {"default_button_is_cancel": bool(CONFIRM_BOX_FLAGS & MB_DEFBUTTON2)}

        def build() -> dict[str, Any]:
            buttons = _mac_confirm_alert("m", "d").buttons()
            titles = [str(b.title()) for b in buttons]
            # AppKit makes the first button the default one (Return); the key
            # equivalent is only assigned when the alert is shown, so read the order.
            return {
                "buttons": titles,
                "default_button_is_cancel": titles[:1] == [_("Cancel")],
            }

        return _on_main_thread(build)

    def print_available(self) -> bool:
        """The print API exists and (macOS) a print operation can be made; none is run."""
        if sys.platform == "win32":
            return _on_ui_thread(
                self.window,
                lambda: (
                    hasattr(self._core(), "ShowPrintUI")
                    and hasattr(self._core(), "PrintToPdfAsync")
                ),
            )
        from webview.platforms.cocoa import BrowserView  # type: ignore[import-not-found]

        return _on_main_thread(
            lambda: (
                _mac_print_operation(BrowserView.instances[self.window.uid].webview)
                is not None
            )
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

    def choose_save_file(self, name: str, start_dir: Path | None) -> Path | None:
        import webview

        chosen = self.window.create_file_dialog(
            webview.FileDialog.SAVE,
            directory=str(start_dir) if start_dir else "",
            save_filename=name,
            file_types=(f"{_('PDF files')} (*.pdf)",),
        )
        if isinstance(chosen, list | tuple):
            chosen = chosen[0] if chosen else None
        return Path(chosen) if chosen else None

    def set_outline(self, entries: Sequence[tuple[str, Callable[[], None]]]) -> None:
        try:
            if sys.platform == "win32":
                set_outline_windows(self.window, entries)
            elif sys.platform == "darwin":
                set_outline_macos(self.window, entries)
        except Exception as exc:  # noqa: BLE001 - the viewer works without the menu
            print(f"zeile: outline menu failed: {exc!r}", file=sys.stderr)

    def _core(self) -> Any:
        """WebView2's CoreWebView2; only valid on the form's UI thread."""
        return self.window.native.browser.webview.CoreWebView2

    def print_page(self) -> None:
        """The system's print dialog (WebView2 ShowPrintUI, NSPrintOperation)."""
        try:
            if sys.platform == "win32":
                from Microsoft.Web.WebView2.Core import (  # type: ignore[import-not-found]
                    CoreWebView2PrintDialogKind,
                )

                _on_ui_thread(
                    self.window,
                    lambda: self._core().ShowPrintUI(CoreWebView2PrintDialogKind.Browser),
                )
            elif sys.platform == "darwin":
                from webview.platforms.cocoa import (  # type: ignore[import-not-found]
                    BrowserView,
                )

                def run() -> None:
                    instance = BrowserView.instances[self.window.uid]
                    _mac_print_operation(
                        instance.webview
                    ).runOperationModalForWindow_delegate_didRunSelector_contextInfo_(  # noqa: E501
                        instance.window, None, None, None
                    )

                _on_main_thread(run)
        except Exception as exc:  # noqa: BLE001
            print(f"zeile: print failed: {exc!r}", file=sys.stderr)

    def export_pdf(self, target: Path) -> bool:
        """Write the page to `target` without any print dialog. True when it was written."""
        if sys.platform == "win32":

            def start() -> Any:
                core = self._core()
                settings = core.Environment.CreatePrintSettings()
                settings.ShouldPrintHeaderAndFooter = False
                return core.PrintToPdfAsync(str(target), settings)

            task = _on_ui_thread(self.window, start)  # awaited here, off the UI thread
            return bool(task.Wait(60000) and task.Result and target.is_file())
        if sys.platform == "darwin":
            return self._export_pdf_macos(target)
        return False

    def _export_pdf_macos(self, target: Path) -> bool:
        # ponytail: WKWebView.createPDF makes one continuous page as tall as the document
        # (the print dialog's own "Save as PDF" paginates). Upgrade: NSPrintOperation with
        # NSPrintSaveJob, which needs a delegate class for its async completion.
        import WebKit  # type: ignore[import-not-found]
        from webview.platforms.cocoa import BrowserView  # type: ignore[import-not-found]

        size = self.eval_js(
            "[document.documentElement.scrollWidth,document.documentElement.scrollHeight]"
        )
        width, height = (float(v) for v in size) if size else (800.0, 1000.0)
        box: dict[str, Any] = {}
        done = threading.Event()

        def finished(data: Any, error: Any) -> None:
            box["data"] = bytes(data) if data is not None else None
            box["error"] = error
            done.set()

        def start() -> None:
            config = WebKit.WKPDFConfiguration.alloc().init()
            config.setRect_(((0.0, 0.0), (width, height)))
            BrowserView.instances[
                self.window.uid
            ].webview.createPDFWithConfiguration_completionHandler_(config, finished)

        _on_main_thread(start)
        if not done.wait(60) or not box.get("data"):
            return False
        target.write_bytes(box["data"])
        return True

    def confirm(self, message: str, detail: str, ok_label: str | None = None) -> bool:
        """A native OK/Cancel question (open this file? replace this file?). Cancel is the
        default button; the Windows box takes its button names from the system."""
        if sys.platform == "win32":
            import ctypes

            handle = _on_ui_thread(
                self.window, lambda: int(self.window.native.Handle.ToInt64())
            )
            message_box = ctypes.windll.user32.MessageBoxW  # type: ignore[attr-defined]
            message_box.argtypes = [
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_wchar_p,
                ctypes.c_uint,
            ]
            message_box.restype = ctypes.c_int
            answer = message_box(
                ctypes.c_void_p(handle),
                f"{message}\n\n{detail}",
                "zeile",
                CONFIRM_BOX_FLAGS,
            )
            return answer == IDOK
        if sys.platform == "darwin":
            import AppKit  # type: ignore[import-not-found]

            answer = _on_main_thread(
                lambda: _mac_confirm_alert(message, detail, ok_label).runModal(), 3600
            )
            return answer == AppKit.NSAlertSecondButtonReturn
        return False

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
                self._content_checks(Path(tmp))
                self._parity_checks(Path(tmp))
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
            "window.__pwned===undefined,"
            "document.documentElement.style.zoom]"
        )
        try:
            h1, code, table, no_script, _zoom = probe
        except (TypeError, ValueError):
            self.record("probe the rendered DOM", False, f"unexpected result {probe!r}")
            return
        self.record(
            "heading rendered", str(h1).rstrip("#").strip() == "Smoke heading", repr(h1)
        )
        self.record("code block rendered", "smoke payload" in str(code), repr(code))
        self.record("table rendered", bool(table))
        local_img = self._poll_js(
            "(function(){var i=document.querySelector('img[alt=\"local image\"]');"
            "return !!i && i.complete && i.naturalWidth > 0;})()",
            lambda v: v is True,
            timeout=10,
        )
        self.record("local image shown and decoded", local_img is True, repr(local_img))
        self.record("document <script> and onerror did not run", bool(no_script))
        time.sleep(1.5)  # a beacon, if any, has been sent by now
        self.record("remote <img> sent no request", not server.hits, f"hits={server.hits}")
        self._click_checks(external)

    def _poll_js(
        self, expression: str, done: Callable[[Any], bool], timeout: float = 20.0
    ) -> Any:
        value: Any = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = self.driver.backend.eval_js(expression)
            if done(value):
                break
            time.sleep(0.3)
        return value

    def _content_checks(self, tmp: Path) -> None:
        """A 5 MB image must show (WebView2's page limit is 2 MB) and a relative link
        to another document must open it, in the real engine."""
        d = self.driver
        (tmp / "big.png").write_bytes(big_png(5 * 1024 * 1024))
        (tmp / "next.md").write_text("# Next document\n", encoding="utf-8")
        links = tmp / "links.md"
        links.write_text(
            "# Links\n\n![big](big.png)\n\n[next](next.md)\n", encoding="utf-8"
        )
        d.window.events.loaded.clear()
        d.shell.open(links)
        self.record("document with a 5 MB image loads", self._wait_loaded())
        width = self._poll_js(
            "(function(){var i=document.querySelector('img');"
            "return i && i.complete ? i.naturalWidth : 0;})()",
            lambda v: isinstance(v, int | float) and v > 0,
        )
        self.record(
            "5 MB image decoded (naturalWidth > 0)",
            isinstance(width, int | float) and width > 0,
            f"naturalWidth={width}",
        )
        if d.images is not None:
            self.record(
                "the image came from the app's request handler",
                d.guard.served_requests >= 1,
                f"served={d.guard.served_requests}",
            )
        d.window.events.loaded.clear()
        d.backend.eval_js("document.querySelector('a[href$=\"next.md\"]').click(), true")
        heading = self._poll_js(
            "(document.querySelector('h1')||{}).textContent || ''",
            lambda v: "Next document" in str(v),
        )
        self.record(
            "a relative link opened the other document",
            "Next document" in str(heading) and d.shell.path == (tmp / "next.md").resolve(),
            f"h1={heading!r} path={d.shell.path} seen={d.guard.seen[-3:]}",
        )
        self._wait_loaded()

    def _wait_for(self, check: Callable[[], bool], timeout: float = 8.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if check():
                return True
            time.sleep(0.2)
        return False

    def _parity_checks(self, tmp: Path) -> None:
        """Find, outline, PDF export and the open-file confirmation, in the real engine.

        What CI cannot do: press a key, click a real dialog button, or print. Those
        paths are covered up to the seam (the shell function behind the key or button).
        """
        d = self.driver
        (tmp / "notes.txt").write_text("not markdown\n", encoding="utf-8")
        doc = tmp / "parity.md"
        filler = "\n\n".join(f"filler line {i}" for i in range(200))
        doc.write_text(
            "# Parity heading\n\nA needle in the first paragraph.\n\n"
            "## Second heading\n\nAnother needle here, and a NEEDLE again.\n\n"
            f"{filler}\n\n## Last heading\n\nThe last needle. [notes](notes.txt)\n",
            encoding="utf-8",
        )
        d.window.events.loaded.clear()
        d.shell.open(doc)
        self.record("parity document loads", self._wait_loaded())
        self._outline_check()
        self._find_check()
        self._find_ids_check(tmp)
        d.window.events.loaded.clear()
        d.shell.open(doc)  # back to the parity document for the PDF and confirm checks
        self._wait_loaded()
        self._pdf_check(tmp)
        self._confirm_check()
        self.record(
            "print API available (the dialog itself cannot be clicked in CI)",
            d.backend.print_available() is True,
        )

    def _scroll_y(self) -> float:
        value = self.driver.backend.eval_js("window.scrollY")
        return float(value) if isinstance(value, int | float) else -1.0

    def _outline_check(self) -> None:
        d = self.driver
        want = ["Parity heading", "Second heading", "Last heading"]
        labels: list[str] = []

        def has_outline() -> bool:
            labels[:] = [x.strip() for x in d.backend.outline_labels()]
            return labels == want

        self.record(
            "outline menu lists the headings", self._wait_for(has_outline), repr(labels)
        )
        indent = [len(x) - len(x.lstrip()) for x in d.backend.outline_labels()]
        self.record(
            "outline indents by heading depth", indent[0] == 0 < indent[1], repr(indent)
        )
        before = self._scroll_y()
        d.backend.outline_select(2)
        moved = self._wait_for(lambda: self._scroll_y() > before + 100)
        self.record(
            "selecting an outline entry scrolls to the heading",
            moved,
            f"scrollY {before} -> {self._scroll_y()}",
        )

    def _find_check(self) -> None:
        d = self.driver
        js = d.backend.eval_js
        d.backend.run_js("window.scrollTo(0, 0);")
        text_before = js("document.body.textContent")
        d.shell.dispatch("find")
        self.record("find bar opens", js("zeileFind.parts().open") is True)
        # Typing: the shell reads the field back (the page has no event handlers).
        js("(zeileFind.parts().input.value = 'needle', 1)")
        want = _n("%d match", "%d matches", 4) % 4
        found = self._wait_for(
            lambda: (
                d.shell.find_count == 4
                and js("zeileFind.parts().status.textContent") == want
            )
        )
        self.record(
            "find: typing highlights every match and the bar shows the count",
            found,
            f"count={d.shell.find_count} seen={d.guard.seen[-3:]}",
        )
        marks = js("zeileFind.count()")
        self.record(
            "find: four <mark> elements in the page",
            marks == 4 and js("document.querySelectorAll('mark').length") == 4,
            repr(marks),
        )

        def active() -> int:
            result = js("zeileFind.step(0)")
            return int(result[1]) if isinstance(result, list) else -1

        self.record("find: first match is active", active() == 1, f"index={active()}")
        js("zeileFind.parts().next.click(), true")
        self.record(
            "find: the next button moves to match 2",
            self._wait_for(lambda: active() == 2),
            f"index={active()} seen={d.guard.seen[-3:]}",
        )
        js("zeileFind.parts().prev.click(), true")
        self.record(
            "find: the previous button moves back to match 1",
            self._wait_for(lambda: active() == 1),
            f"index={active()}",
        )
        js("zeileFind.parts().prev.click(), true")  # wraps to the last, far down the page
        self.record(
            "find: previous wraps to the last match and scrolls there",
            self._wait_for(lambda: active() == 4 and self._scroll_y() > 100),
            f"index={active()} scrollY={self._scroll_y()}",
        )
        self.record(
            "find: Escape (the guard's key hook) closes the bar",
            d.guard.on_escape() is True
            and self._wait_for(lambda: js("zeileFind.parts().open") is False),
        )
        self.record(
            "find: closing removed every mark and restored the text",
            js("document.querySelectorAll('mark').length") == 0
            and js("document.body.textContent") == text_before,
        )
        self.record("find: no bar, no Escape to swallow", d.guard.on_escape() is False)

    def _find_ids_check(self, tmp: Path) -> None:
        """A document can carry any id (raw <h1 id=...> passes the sanitizer): the bar
        must neither mistake those elements for its own nor remove them."""
        d = self.driver
        doc = tmp / "ids.md"
        doc.write_text(
            "# zeile-findbar\n\n## zeile-find-input\n\n### zeile-find-status\n\n"
            '<h2 id="zeileFind">hijack</h2>\n\nbanana and banana\n',
            encoding="utf-8",
        )
        d.window.events.loaded.clear()
        d.shell.open(doc)
        self._wait_loaded()
        js = d.backend.eval_js
        ids_before = js(
            "Array.from(document.querySelectorAll('[id]')).map(e => e.id).join()"
        )
        d.shell.dispatch("find")
        self.record(
            "find with document ids that match the bar's own: it still opens",
            js("zeileFind.parts().open") is True and "zeile-findbar" in str(ids_before),
            repr(ids_before),
        )
        js("(zeileFind.parts().input.value = 'banana', 1)")
        self.record(
            "find with such ids: it still searches",
            self._wait_for(lambda: d.shell.find_count == 2),
            f"count={d.shell.find_count}",
        )
        d.shell.dispatch("find_close")
        ids_after = js(
            "Array.from(document.querySelectorAll('[id]')).map(e => e.id).join()"
        )
        self.record(
            "find with such ids: closing leaves the document's own elements",
            ids_after == ids_before and js("zeileFind.parts().open") is False,
            f"before={ids_before!r} after={ids_after!r}",
        )

    def _pdf_check(self, tmp: Path) -> None:
        out = tmp / "export.pdf"
        shown: list[str] = []
        # A failed export shows a modal message; in CI that would hang, so record it.
        self.driver.backend.show_message = lambda title, text: shown.append(text)  # type: ignore[method-assign]
        ok = self.driver.shell.export_pdf(out)
        head = out.read_bytes()[:5] if out.is_file() else b""
        size = out.stat().st_size if out.is_file() else 0
        self.record(
            "PDF export wrote a non-empty file starting with %PDF",
            ok and size > 0 and head == b"%PDF-",
            f"ok={ok} size={size} head={head!r} shown={shown}",
        )
        data = out.read_bytes() if out.is_file() else b""
        pages = len(re.findall(rb"/Type\s*/Page\b", data))
        box = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)", data)
        height = float(box.group(2)) if box else 0.0
        # macOS makes one page as tall as the document, Windows paginates: 200 filler
        # lines are far more than one page either way.
        covers = pages > 1 or height > 1500 or (not box and sys.platform == "win32")
        self.record(
            "PDF covers the whole document, not only the visible part",
            covers,
            f"pages={pages} mediabox_height={height}",
        )

    def _confirm_check(self) -> None:
        """A local non-markdown link reaches the confirmation, and only a yes opens it."""
        d = self.driver
        target = (d.shell.path.parent / "notes.txt").resolve()  # type: ignore[union-attr]
        asked: list[tuple[str, str]] = []
        opened: list[Path] = []
        answer = {"yes": False}
        d.shell.confirm = lambda message, detail: (
            asked.append((message, detail)) or answer["yes"]
        )
        d.shell.file_opener = opened.append
        click = (
            "Array.from(document.querySelectorAll('a')).find("
            "function(a){return a.textContent==='notes';}).click(), true"
        )
        d.backend.eval_js(click)
        self.record(
            "confirm: a local file link asks first", self._wait_for(lambda: len(asked) == 1)
        )
        time.sleep(0.5)
        self.record("confirm: Cancel opens nothing", opened == [], repr(opened))
        self.record(
            "confirm: the question names the full resolved path",
            bool(asked)
            and asked[0] == (_("Open this file with another application?"), str(target)),
            repr(asked),
        )
        answer["yes"] = True
        d.backend.eval_js(click)
        self.record(
            "confirm: OK hands the file to the opener",
            self._wait_for(lambda: opened == [target]),
            repr(opened),
        )
        facts = d.backend.confirm_dialog_facts()
        self.record(
            "confirm: the native dialog makes Cancel the default button (built, not shown)",
            facts.get("default_button_is_cancel") is True,
            repr(facts),
        )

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
                u.startswith(
                    (
                        "data:",
                        "about:",
                        "zeile-copy://",
                        "zeile-open://",
                        "zeile-find://",
                        url,
                    )
                )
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
        # WebView2 only: its 2 MB page limit rules out data: URI images (see ImageStore).
        self.images = ImageStore() if sys.platform == "win32" else None
        self.backend = PywebviewBackend(self.guard, self.images)
        self.shell = Shell(
            self.backend,
            settings,
            enable_mermaid=args.enable_mermaid,
            settings_path=settings_path,
            images=self.images,
        )
        self.guard.on_blocked = lambda uri: threading.Thread(
            target=self.shell.handle_link, args=(uri,), daemon=True
        ).start()
        self.guard.on_anchor = lambda fragment: threading.Thread(
            target=self.shell.scroll_to_anchor, args=(fragment,), daemon=True
        ).start()
        self.guard.on_escape = self._on_escape
        self.window: Any = None
        self._booted = False
        self.size: tuple[int, int] | None = None
        self.hardening_notes: list[str] = []

    def _on_escape(self) -> bool:
        if not self.shell.find_active:
            return False
        threading.Thread(target=self.shell.find_close, daemon=True).start()
        return True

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
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = merge_browser_arguments(
            os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")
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
