# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""The boundary between zeile and the toolkit's web view.

A shell (zeile.py today; a pywebview shell for Windows and macOS later) owns the
window and the menus and talks to the page only through `DocumentView`. A backend
(`webkitgtk_view.py`: WebKitGTK on Linux) implements it. What a link click may do
is decided here, once, by `decide()`, so every backend enforces the same policy.

This module must stay importable without a GUI toolkit (tests/test_core_isolation.py).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from documents import classify_local_target, is_network_path

COPY_SCHEME = "zeile-copy"
_COPY_URI_RE = re.compile(rf"{COPY_SCHEME}://(\d+)")


class Action(Enum):
    LOAD = "load"  # let the view load it (the document itself, a local image)
    NAVIGATE = "navigate"  # another .md file: re-render it in the same window
    COPY = "copy"  # a code-block copy button
    EXTERNAL = "external"  # http, https, mailto: the system opener; the view loads nothing
    CONFIRM_OPEN = "confirm-open"  # a local file: ask first, then the system opener
    IGNORE = "ignore"  # do nothing at all (unparsable, unsafe or unsupported)


@dataclass(frozen=True)
class Decision:
    action: Action
    target: Path | None = None  # NAVIGATE, CONFIRM_OPEN: the file
    copy_index: int | None = None  # COPY: the code block


# The only schemes a clicked link may hand to the system's opener. Anything else
# (ssh:, smb:, vnc:, steam:, ... whatever the desktop has a handler for) is ignored.
_OPENER_SCHEMES = frozenset({"http", "https", "mailto"})
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def decide(uri: str, document: Path, *, user_navigation: bool = False) -> Decision:
    """Decide what a navigation request to `uri` does while `document` is open.

    Only file:// URIs under the document's directory ever load in the view; a
    local markdown link re-enters our renderer (loading it directly would show the
    raw source with no way back); only http, https and mailto reach the system
    opener; any other local file is CONFIRM_OPEN (the shell asks before opening);
    every other scheme is IGNORE. It fails closed:
    a URI that cannot be parsed or resolved (a NUL byte, a malformed host) is
    IGNORE, never an exception, because a backend whose handler raises may fall
    back to loading the URI.

    `user_navigation` is False for the shell's own load_html() and True for
    anything the page or the user started (a clicked link, reload, back). The
    document is loaded with load_html(html, base_uri), so such a navigation to the
    document's own URI would load the raw source: unless it only adds a fragment
    (which scrolls in place), it is NAVIGATE, and the shell re-renders.
    """
    try:
        return _decide(uri, document, user_navigation)
    except (ValueError, OSError, RuntimeError):
        return Decision(Action.IGNORE)


def _decide(uri: str, document: Path, user_navigation: bool) -> Decision:
    if not isinstance(uri, str) or _CONTROL_CHARS_RE.search(uri):
        return Decision(Action.IGNORE)
    parsed = urlparse(uri)
    scheme = parsed.scheme.lower()
    if scheme == COPY_SCHEME:
        match = _COPY_URI_RE.fullmatch(uri)
        return Decision(Action.COPY, copy_index=int(match.group(1)) if match else None)
    if scheme == "file" and parsed.netloc in ("", "localhost"):
        text = url2pathname(unquote(parsed.path))
        # Decoded %5C%5Chost%5Cshare, file:////host/share and mixed `\/host` are UNC paths:
        # on Windows resolve() would contact the host (SMB, NTLM) before containment.
        if is_network_path(text):
            return Decision(Action.IGNORE)
        target = Path(text).resolve()
        action = classify_local_target(target, document)
        if action == "navigate":
            return Decision(Action.NAVIGATE, target=target)
        if action == "load":
            if user_navigation and target == document.resolve():
                # urlparse() reports an empty query ("doc.md?#top") as none at all.
                has_query = "?" in uri.split("#", 1)[0]
                # Scrolling in place needs the very URI the page was loaded under: a
                # symlink to the document is another URI to WebKit, which would load
                # the raw source there.
                same_uri = Path(text) == document
                if has_query or not parsed.fragment or not same_uri:
                    return Decision(Action.NAVIGATE, target=target)
            return Decision(Action.LOAD)
        return Decision(Action.CONFIRM_OPEN, target=target)
    if scheme in _OPENER_SCHEMES and (scheme == "mailto" or parsed.hostname):
        return Decision(Action.EXTERNAL)
    return Decision(Action.IGNORE)


class DocumentView(Protocol):
    """The calls a shell may make on the web view (document JavaScript is always off)."""

    widget: object  # the toolkit widget the shell embeds
    zoom: float

    # Set by the shell. `on_navigation` returns the decision the backend enforces.
    on_navigation: Callable[[str], Decision]
    # Set by the backend while on_navigation runs: False for the shell's own
    # load_html(), True for a link click, reload or history navigation.
    user_navigation: bool
    on_load_finished: Callable[[], None]
    on_hover_link: Callable[[str | None], None]
    on_find_result: Callable[[int], None]  # match count, 0 = none

    def load_html(self, html: str, base_uri: str) -> None: ...

    def run_js(self, js: str) -> None:
        """Run app-authored script (never document-sourced) in the page."""

    def get_scroll_y(self, callback: Callable[[int], None]) -> None:
        """Deliver the vertical scroll offset in pixels (0 if it cannot be read)."""

    def find(self, text: str) -> None: ...

    def find_next(self) -> None: ...

    def find_previous(self) -> None: ...

    def find_finish(self) -> None: ...

    def print_dialog(self, parent: object) -> None: ...

    def export_pdf(self, uri: str) -> None: ...

    def grab_focus(self) -> None: ...
