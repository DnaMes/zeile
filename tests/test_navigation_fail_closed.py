# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""A navigation the policy cannot decide must never load (#41, finding 1).

WebKit allows a navigation by default when the decide-policy handler raises, so
every failure path has to end in an explicit ignore().
"""

from __future__ import annotations

import types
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


def _fake_shell(zeile, **attrs):
    """A stand-in for a Viewer: the real methods bound to a plain namespace, so the
    link handling runs without a display or a WebKit view."""
    fake = SimpleNamespace(**attrs)
    for name in ("_open_externally", "_on_open_confirmed"):
        if name not in attrs:
            setattr(fake, name, types.MethodType(getattr(zeile.Viewer, name), fake))
    return fake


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
    fake = _fake_shell(
        zeile,
        path=doc,
        view=SimpleNamespace(user_navigation=False),
        _show_open_error=lambda uri: shown.append(uri),
    )
    uri = "https://example.com/"
    decision = zeile.Viewer._on_navigation(fake, uri)
    assert decision.action is not Action.LOAD
    assert shown == [uri]


def _shell_fake(zeile, doc: Path, confirmed: list[Path]):
    return _fake_shell(
        zeile,
        path=doc,
        view=SimpleNamespace(user_navigation=False),
        _show_open_error=lambda uri: None,
        _confirm_open_file=lambda target: confirmed.append(target),
    )


def test_shell_opens_only_web_and_mail_links_without_asking(
    doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _GLib, Gio, _WebKit = _gi_modules()
    import zeile

    launched: list[str] = []
    confirmed: list[Path] = []
    monkeypatch.setattr(
        Gio.AppInfo, "launch_default_for_uri", lambda uri: launched.append(uri) or True
    )
    fake = _shell_fake(zeile, doc, confirmed)
    for uri in ("https://example.com/", "mailto:a@b.c"):
        zeile.Viewer._on_navigation(fake, uri)
    for uri in ("ssh://host/", "javascript:alert(1)", "smb://h/s", "file://otherhost/x"):
        assert zeile.Viewer._on_navigation(fake, uri).action is Action.IGNORE
    assert launched == ["https://example.com/", "mailto:a@b.c"]
    assert confirmed == []


def test_shell_asks_before_opening_a_local_file(
    doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _GLib, Gio, _WebKit = _gi_modules()
    import zeile

    launched: list[str] = []
    confirmed: list[Path] = []
    monkeypatch.setattr(
        Gio.AppInfo, "launch_default_for_uri", lambda uri: launched.append(uri) or True
    )
    target = doc.parent / "run.sh"
    decision = zeile.Viewer._on_navigation(
        _shell_fake(zeile, doc, confirmed), target.as_uri()
    )
    assert decision.action is Action.CONFIRM_OPEN
    assert launched == []
    assert confirmed == [target.resolve()]


class _Dialog:
    def __init__(self, answer: int) -> None:
        self.answer = answer

    def choose_finish(self, _result):
        return self.answer


@pytest.mark.parametrize("answer, opened", [(1, True), (0, False), (None, False)])
def test_only_the_open_button_opens_the_file(
    doc: Path, monkeypatch: pytest.MonkeyPatch, answer: int | None, opened: bool
) -> None:
    GLib, Gio, _WebKit = _gi_modules()
    import zeile

    launched: list[str] = []
    monkeypatch.setattr(
        Gio.AppInfo, "launch_default_for_uri", lambda uri: launched.append(uri) or True
    )
    if answer is None:

        class _Dismissed(_Dialog):
            def choose_finish(self, _result):
                raise GLib.Error("dismissed")  # what Gtk does on Esc or close

        dialog = _Dismissed(0)
    else:
        dialog = _Dialog(answer)
    fake = _fake_shell(zeile, _show_open_error=lambda uri: None)
    target = doc.parent / "run.sh"
    zeile.Viewer._on_open_confirmed(fake, dialog, None, target)
    assert launched == ([target.as_uri()] if opened else [])


def test_display_text_replaces_unprintables_and_keeps_the_end() -> None:
    _gi_modules()
    import zeile

    spoof = "/home/u/\u202egpj.sh\x00\n"
    shown = zeile._safe_display(spoof, 100)
    assert "\u202e" not in shown and "\x00" not in shown and "\n" not in shown
    long_path = "/srv/" + "d" * 500 + "/report.pdf"
    shown = zeile._safe_display(long_path, 80)
    assert len(shown) <= 80
    assert shown.startswith("/srv/") and shown.endswith("/report.pdf")  # extension intact
    assert zeile._safe_display("/short/a.md", 80) == "/short/a.md"


def test_the_confirmation_names_the_full_resolved_path(doc: Path) -> None:
    _gi_modules()
    import zeile

    details: list[str] = []

    class Dialog:
        def set_message(self, _m): ...
        def set_detail(self, d):
            details.append(d)

        def set_buttons(self, _b): ...
        def set_cancel_button(self, _i): ...
        def set_default_button(self, _i): ...
        def choose(self, *_a): ...

    gtk = SimpleNamespace(AlertDialog=Dialog)
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(zeile, "Gtk", gtk)
        target = (doc.parent / "sub dir" / "run.sh").resolve()
        zeile.Viewer._confirm_open_file(SimpleNamespace(_on_open_confirmed=None), target)
    finally:
        mp.undo()
    assert details == [str(target)]


def test_the_open_error_sanitizes_the_address(doc: Path) -> None:
    _gi_modules()
    import zeile

    details: list[str] = []

    class Dialog:
        def set_message(self, _m): ...
        def set_detail(self, d):
            details.append(d)

        def show(self, _w): ...

    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(zeile, "Gtk", SimpleNamespace(AlertDialog=Dialog))
        zeile.Viewer._show_open_error(SimpleNamespace(), "https://a/\u202e\x07evil")
    finally:
        mp.undo()
    assert "\u202e" not in details[0] and "\x07" not in details[0]
