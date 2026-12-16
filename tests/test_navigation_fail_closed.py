# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""A navigation the policy cannot decide must never load (#41, finding 1).

WebKit allows a navigation by default when the decide-policy handler raises, so
every failure path has to end in an explicit ignore().
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from view import Action, decide


@pytest.fixture
def doc(tmp_path: Path) -> Path:
    path = tmp_path / "a.md"
    path.write_text("# x\n")
    return path


@pytest.mark.parametrize(
    "uri",
    [
        "file:///tmp/a%00b.md",  # NUL in the path: Path.resolve() raises ValueError
        "http://[::1/",  # urlparse raises ValueError
        "https://exa\x00mple.com/",
    ],
)
def test_decide_never_raises_and_never_loads(doc: Path, uri: str) -> None:
    assert decide(uri, doc).action is Action.IGNORE


def _gi_modules():
    gi = pytest.importorskip("gi")
    try:
        gi.require_version("Gtk", "4.0")
        gi.require_version("WebKit", "6.0")
        from gi.repository import Gio, GLib, WebKit
    except (ValueError, ImportError):
        pytest.skip("GTK4/WebKitGTK 6.0 bindings not available")
    return GLib, Gio, WebKit


class _Decision:
    def __init__(self, uri: str) -> None:
        self.calls: list[str] = []
        self._uri = uri

    def get_navigation_action(self):
        request = SimpleNamespace(get_uri=lambda: self._uri)
        return SimpleNamespace(
            get_request=lambda: request, get_navigation_type=lambda: None
        )

    def use(self) -> None:
        self.calls.append("use")

    def ignore(self) -> None:
        self.calls.append("ignore")


def test_backend_ignores_when_the_shell_raises() -> None:
    _GLib, _Gio, WebKit = _gi_modules()
    from webkitgtk_view import WebKitGtkView

    def boom(_uri: str):
        raise ValueError("embedded null byte")

    fake_view = SimpleNamespace(on_navigation=boom)
    decision = _Decision("file:///x")
    handled = WebKitGtkView._on_decide_policy(
        fake_view, None, decision, WebKit.PolicyDecisionType.NAVIGATION_ACTION
    )
    assert handled is True
    assert decision.calls == ["ignore"]


def test_shell_survives_an_opener_failure(
    doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    GLib, Gio, _WebKit = _gi_modules()
    import zeile

    def refuse(_uri: str) -> bool:
        raise GLib.Error("no handler")

    monkeypatch.setattr(Gio.AppInfo, "launch_default_for_uri", refuse)
    shown: list[str] = []
    fake = SimpleNamespace(
        path=doc, _show_open_error=lambda uri: shown.append(uri), user_navigation=False
    )
    uri = "https://example.com/"
    decision = zeile.Viewer._on_navigation(fake, uri)
    assert decision.action is not Action.LOAD
    assert shown == [uri]
