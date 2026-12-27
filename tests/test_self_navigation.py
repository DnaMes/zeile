# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Navigation to the open document, and scroll position across documents (#41, 4 and 10).

The view loads the page with load_html(html, base_uri), so a navigation WebKit
starts itself to the document's own URI (a link to the file, a query variant, a
reload) would load the raw markdown source. Only the shell's own load_html call
may be a LOAD of the document itself; a fragment link scrolls in place.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from documents import RenderedDocument
from view import Action, decide


@pytest.fixture
def doc(tmp_path: Path) -> Path:
    path = tmp_path / "a b.md"
    path.write_text("# x\n")
    return path


def test_the_shells_own_load_of_the_document_stays_a_load(doc: Path) -> None:
    assert decide(doc.as_uri(), doc).action is Action.LOAD


@pytest.mark.parametrize("suffix", ["", "?x=1", "?x=1#top", "?", "?#top"])
def test_a_user_navigation_to_the_document_rerenders(doc: Path, suffix: str) -> None:
    decision = decide(doc.as_uri() + suffix, doc, user_navigation=True)
    assert (decision.action, decision.target) == (Action.NAVIGATE, doc.resolve())


@pytest.mark.parametrize("fragment", ["#top", "#section-2", "#a%20b"])
def test_fragment_links_keep_scrolling_in_place(doc: Path, fragment: str) -> None:
    assert decide(doc.as_uri() + fragment, doc, user_navigation=True).action is Action.LOAD


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need a privilege on Windows")
def test_a_fragment_link_through_a_symlink_rerenders(doc: Path) -> None:
    """WebKit sees the symlink's URI as another page than the one it rendered, so a
    "scroll in place" there would load the raw source."""
    link = doc.parent / "alias.md"
    link.symlink_to(doc)
    decision = decide(link.as_uri() + "#top", doc.resolve(), user_navigation=True)
    assert (decision.action, decision.target) == (Action.NAVIGATE, doc.resolve())
    assert decide(doc.as_uri() + "#top", doc.resolve(), user_navigation=True).action is (
        Action.LOAD
    )


def test_user_navigation_does_not_change_other_targets(doc: Path) -> None:
    image = (doc.parent / "pic.png").as_uri()
    other = doc.parent / "b.md"
    assert decide(image, doc, user_navigation=True).action is Action.LOAD
    assert decide(other.as_uri(), doc, user_navigation=True).action is Action.NAVIGATE


def _gi():
    gi = pytest.importorskip("gi")
    try:
        gi.require_version("Gtk", "4.0")
        gi.require_version("WebKit", "6.0")
        from gi.repository import WebKit
    except (ValueError, ImportError):
        pytest.skip("GTK4/WebKitGTK 6.0 bindings not available")
    return WebKit


class _Decision:
    def __init__(self, uri: str, nav_type) -> None:
        self.calls: list[str] = []
        self._uri = uri
        self._type = nav_type

    def get_navigation_action(self):
        request = SimpleNamespace(get_uri=lambda: self._uri)
        return SimpleNamespace(
            get_request=lambda: request, get_navigation_type=lambda: self._type
        )

    def use(self) -> None:
        self.calls.append("use")

    def ignore(self) -> None:
        self.calls.append("ignore")


@pytest.mark.parametrize(
    "nick, loading_html, expected",
    [
        ("OTHER", True, False),  # the shell's own load_html()
        ("OTHER", False, True),  # the page's own <meta http-equiv=refresh>
        ("LINK_CLICKED", True, True),
        ("LINK_CLICKED", False, True),
        ("RELOAD", False, True),
        ("BACK_FORWARD", False, True),
    ],
)
def test_backend_tells_the_shell_who_started_the_navigation(
    nick: str, loading_html: bool, expected: bool
) -> None:
    WebKit = _gi()
    from webkitgtk_view import WebKitGtkView

    seen: list[bool] = []
    fake = SimpleNamespace(user_navigation=None, _loading_html=loading_html)

    def on_navigation(_uri: str):
        seen.append(fake.user_navigation)
        return SimpleNamespace(action=Action.LOAD)

    fake.on_navigation = on_navigation
    decision = _Decision("file:///x", getattr(WebKit.NavigationType, nick))
    WebKitGtkView._on_decide_policy(
        fake, None, decision, WebKit.PolicyDecisionType.NAVIGATION_ACTION
    )
    assert seen == [expected]
    assert fake.user_navigation is False  # not left set for the next caller
    assert fake._loading_html is (loading_html and nick != "OTHER")  # OTHER consumes it


def test_a_refresh_after_the_shells_load_is_a_user_navigation() -> None:
    WebKit = _gi()
    from webkitgtk_view import WebKitGtkView

    seen: list[bool] = []
    fake = SimpleNamespace(user_navigation=None, _loading_html=False)

    def on_navigation(_uri: str):
        seen.append(fake.user_navigation)
        return SimpleNamespace(action=Action.LOAD)

    fake.on_navigation = on_navigation
    fake.widget = SimpleNamespace(load_html=lambda *_a: None)
    WebKitGtkView.load_html(fake, "<p>", "file:///x")
    assert fake._loading_html is True
    other = WebKit.NavigationType.OTHER
    for _ in range(2):  # the shell's own load, then a meta refresh to the same URI
        WebKitGtkView._on_decide_policy(
            fake,
            None,
            _Decision("file:///x", other),
            WebKit.PolicyDecisionType.NAVIGATION_ACTION,
        )
    assert seen == [False, True]


def test_user_navigation_is_reset_even_when_the_shell_raises() -> None:
    WebKit = _gi()
    from webkitgtk_view import WebKitGtkView

    def boom(_uri: str):
        raise RuntimeError("shell bug")

    fake = SimpleNamespace(user_navigation=False, _loading_html=False, on_navigation=boom)
    decision = _Decision("file:///x", WebKit.NavigationType.LINK_CLICKED)
    WebKitGtkView._on_decide_policy(
        fake, None, decision, WebKit.PolicyDecisionType.NAVIGATION_ACTION
    )
    assert decision.calls == ["ignore"]
    assert fake.user_navigation is False


def _shell(zeile, doc: Path, **attrs):
    fake = SimpleNamespace(
        path=doc,
        display_name=doc.name,
        _back_stack=[],
        _forward_stack=[],
        _title_label=SimpleNamespace(set_label=lambda _t: None),
        set_title=lambda _t: None,
        _update_nav_sensitivity=lambda: None,
        _watch=lambda: None,
        **attrs,
    )
    fake.navigate_to = types.MethodType(zeile.Viewer.navigate_to, fake)
    return fake


def test_navigating_to_another_document_starts_at_the_top(tmp_path: Path) -> None:
    _gi()
    import zeile

    a, b = tmp_path / "a.md", tmp_path / "b.md"
    a.write_text("# a\n")
    b.write_text("# b\n")
    calls: list[dict] = []
    fake = _shell(zeile, a, reload=lambda **kw: calls.append(kw))
    fake.navigate_to(b)
    assert calls == [{"keep_scroll": False}]
    assert fake._back_stack == [a]


def test_navigating_to_the_open_document_reloads_in_place(doc: Path) -> None:
    _gi()
    import zeile

    calls: list[dict] = []
    fake = _shell(zeile, doc.resolve(), reload=lambda **kw: calls.append(kw))
    fake.navigate_to(doc)
    assert calls == [{}]  # default: keep the scroll offset
    assert fake._back_stack == []  # no history entry for the same file


@pytest.mark.parametrize("keep, expected", [(True, 480), (False, 0)])
def test_reload_restores_the_offset_only_when_asked(
    doc: Path, monkeypatch: pytest.MonkeyPatch, keep: bool, expected: int
) -> None:
    _gi()
    import zeile

    settings = SimpleNamespace(get_property=lambda _n: False)
    monkeypatch.setattr(
        zeile,
        "Gtk",
        SimpleNamespace(Settings=SimpleNamespace(get_default=lambda: settings)),
    )
    submitted: list[dict] = []
    loaded: list[str] = []
    fake = SimpleNamespace(
        path=doc,
        enable_mermaid=False,
        dark=False,
        theme_id="auto",
        body_font_id="system",
        code_font_id="system",
        reading_width="standard",
        show_frontmatter=False,
        _scroll_to_restore=-1,
        _pending_restore_scroll=False,
        view=SimpleNamespace(
            get_scroll_y=lambda cb: cb(480),
            load_html=lambda html, _base: loaded.append(html),
        ),
        _sync_theme_with_gtk=lambda: None,
        toc_popover=SimpleNamespace(get_visible=lambda: False),
        _renderer=SimpleNamespace(submit=submitted.append, invalidate=lambda: None),
        _reload_token=0,
        _hint_source=None,
        _cancel_rendering_hint_timer=lambda: None,
        _show_rendering_hint=lambda: False,
        _rendering_hint=SimpleNamespace(set_visible=lambda _v: None),
    )
    fake._show_render = types.MethodType(zeile.Viewer._show_render, fake)
    zeile.Viewer.reload(fake, keep_scroll=keep)
    # The render runs on a worker; the scroll offset travels with the request and
    # is applied together with the result.
    (request,) = submitted
    zeile.Viewer._apply_render(
        fake, request, RenderedDocument("<html></html>", [], [], "text")
    )
    assert loaded == ["<html></html>"]
    assert fake._scroll_to_restore == expected


def _viewer_fake(zeile, **attrs):
    fake = SimpleNamespace(
        _reload_token=1,
        _scroll_to_restore=-1,
        _pending_restore_scroll=False,
        _cancel_rendering_hint_timer=lambda: None,
        _rendering_hint=SimpleNamespace(set_visible=lambda _v: None),
        _sync_theme_with_gtk=lambda: None,
        toc_popover=SimpleNamespace(get_visible=lambda: False),
        view=SimpleNamespace(load_html=lambda *_a: None),
        **attrs,
    )
    fake._show_render = types.MethodType(zeile.Viewer._show_render, fake)
    return fake


def test_a_scroll_made_while_the_render_ran_is_kept(doc: Path) -> None:
    _gi()
    import zeile

    live = [480]  # where the user is when the render lands, not when it began
    fake = _viewer_fake(zeile)
    fake.view.get_scroll_y = lambda cb: cb(live[0])
    live[0] = 900
    request = {"path": doc, "keep_scroll": True}
    zeile.Viewer._apply_render(fake, request, RenderedDocument("<p>", [], [], "t"))
    assert fake._scroll_to_restore == 900


def test_a_render_is_not_shown_after_a_newer_reload_began(doc: Path) -> None:
    _gi()
    import zeile

    waiting: list = []
    fake = _viewer_fake(zeile)
    fake.view.get_scroll_y = waiting.append
    request = {"path": doc, "keep_scroll": True}
    zeile.Viewer._apply_render(fake, request, RenderedDocument("<p>", [], [], "t"))
    fake._reload_token += 1  # a reload (or the window closing) while the offset is read
    waiting[0](300)
    assert fake._pending_restore_scroll is False


def test_closing_the_window_drops_the_running_workers(doc: Path) -> None:
    _gi()
    import threading

    import zeile
    from documents import LatestRenderer

    gate, posted, shown = threading.Event(), [], []
    renderer = LatestRenderer(
        lambda _r: gate.wait(5) or "done",
        lambda *a: shown.append(a),
        lambda f, *a: posted.append((f, a)),
    )
    fake = SimpleNamespace(
        _reload_token=0,
        _renderer=renderer,
        _stats_worker=LatestRenderer(
            lambda _r: 1, lambda *a: shown.append(a), lambda *a: None
        ),
        _cancel_rendering_hint_timer=lambda: None,
        _save_window_state=lambda: None,
    )
    renderer.submit("req")
    assert zeile.Viewer._on_close_request(fake) is False
    gate.set()
    for _ in range(500):
        if posted:
            break
        threading.Event().wait(0.01)
    ((fn, args),) = posted
    fn(*args)  # the UI thread gets to the result after the window is gone
    assert shown == [] and fake._reload_token == 1


def test_a_failed_render_clears_the_rendering_hint() -> None:
    _gi()
    import zeile

    hint: list[bool] = []
    fake = SimpleNamespace(
        _cancel_rendering_hint_timer=lambda: hint.append(None),
        _rendering_hint=SimpleNamespace(set_visible=hint.append),
    )
    zeile.Viewer._render_failed(fake, {}, RuntimeError("boom"))
    assert hint == [None, False]
