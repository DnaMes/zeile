# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""The pure parts of the Windows/macOS shell: no webview, no display, any OS."""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

import documents
import preferences
import zeile_desktop as zd

SETTINGS = {
    "theme": "nord",
    "body_font": "system",
    "code_font": "system",
    "reading_width": "standard",
    "zoom": "1.0",
    "window_w": "900",
    "window_h": "1000",
    "window_maximized": "false",
    "intro_seen": "true",
}

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/"
    "iZk9HQAAAABJRU5ErkJggg=="
)


class FakeBackend:
    def __init__(self) -> None:
        self.pages: list[str] = []
        self.js: list[str] = []
        self.copied: list[str] = []
        self.titles: list[str] = []
        self.messages: list[tuple[str, str]] = []
        self.chosen: Path | None = None
        self.closed = False
        self.scroll: object = 0
        self.evals: list[str] = []
        self.eval_answers: list[object] = []  # consumed first, then `scroll`
        self.outline: list[tuple[str, Any]] = []
        self.printed = 0
        self.save_choice: Path | None = None
        self.pdf_written = True
        self.pdf_targets: list[Path] = []
        self.answers: list[tuple[str, str]] = []

    def load_html(self, page: str) -> None:
        self.pages.append(page)

    def run_js(self, js: str) -> None:
        self.js.append(js)

    def eval_js(self, js: str) -> object:
        self.evals.append(js)
        return self.eval_answers.pop(0) if self.eval_answers else self.scroll

    def set_title(self, title: str) -> None:
        self.titles.append(title)

    def copy_text(self, text: str) -> None:
        self.copied.append(text)

    def choose_file(self, start_dir: Path | None) -> Path | None:
        return self.chosen

    def show_message(self, title: str, text: str) -> None:
        self.messages.append((title, text))

    def toggle_fullscreen(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def set_outline(self, entries: Any) -> None:
        self.outline = list(entries)

    def print_page(self) -> None:
        self.printed += 1

    def choose_save_file(self, name: str, start_dir: Path | None) -> Path | None:
        self.save_name = name
        return self.save_choice

    def export_pdf(self, target: Path) -> bool:
        self.pdf_targets.append(
            target
        )  # the shell hands over a temp path beside the real one
        if self.pdf_written:
            target.write_bytes(b"%PDF-1.7 fake")
        return self.pdf_written

    def confirm(self, message: str, detail: str, ok_label: str | None = None) -> bool:
        self.answers.append((message, detail))
        return False


@pytest.fixture
def doc(tmp_path: Path) -> Path:
    path = tmp_path / "doc.md"
    path.write_text(
        "# Title\n\n```python\nprint('a')\n```\n\n```sh\necho b\n```\n", "utf-8"
    )
    return path


@pytest.fixture
def shell(tmp_path: Path):
    backend = FakeBackend()
    opened: list[str] = []
    sh = zd.Shell(
        backend,
        dict(SETTINGS),
        settings_path=tmp_path / "settings.json",
        opener=lambda uri: opened.append(uri) or True,
    )
    sh.opened = opened  # type: ignore[attr-defined]
    sh.find_poll_interval = 0  # no as-you-type thread in unit tests
    return sh


# -- one render, one menu ---------------------------------------------------- #


def test_build_html_is_the_core_render(doc: Path) -> None:
    expected, _toc, _codes = documents.render(
        doc, enable_mermaid=False, dark=False, theme_id="nord", reading_width="standard"
    )
    assert zd.build_html(doc, SETTINGS) == expected


def test_menu_is_one_definition_for_both_platforms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    windows = zd.menu_items()
    monkeypatch.setattr(sys, "platform", "darwin")
    assert zd.menu_items() == windows


def test_every_menu_item_has_a_unique_label_and_a_working_action(
    shell: zd.Shell, doc: Path
) -> None:
    items = zd.flat_menu_items()
    labels = [i.label for i in items]
    assert len(labels) == len(set(labels)), "labels are how native accelerators are matched"
    shell.open(doc)
    for item in items:
        shell.dispatch(item.key)  # must not raise
    accels = [i.accel for i in items if i.accel]
    assert len(accels) == len(set(accels))
    for accel in accels:
        mods, key = zd.parse_accel(accel)
        assert key and mods <= {"mod", "shift"}


def test_menu_labels_have_a_german_translation(monkeypatch: pytest.MonkeyPatch) -> None:
    import gettext

    translation = gettext.translation(
        "zeile", localedir=Path(documents.__file__).parent / "locale", languages=["de"]
    )
    # Build the menu with an identity translator: under a German locale the labels
    # would already be German and no longer be the msgids to look up.
    monkeypatch.setattr(zd, "_", lambda text: text)
    # Theme and font names are brand names; every other label must be translated.
    own = [i for i in zd.flat_menu_items() if ":" not in i.key]
    missing = [i.label for i in own if translation.gettext(i.label) == i.label]
    assert missing == []


# -- images ------------------------------------------------------------------ #


def test_local_images_are_inlined_and_nothing_else(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a b.png").write_bytes(PNG)
    (tmp_path / "doc.txt").write_text("secret", "utf-8")
    outside = tmp_path.parent / "outside.png"
    outside.write_bytes(PNG)
    doc = tmp_path / "doc.md"
    doc.write_text("x", "utf-8")
    page = (
        '<img src="sub/a%20b.png" alt="ok">'
        '<img src="../outside.png">'
        '<img src="http://127.0.0.1:9/x.png">'
        '<img src="doc.txt">'
        '<img src="C:\\Users\\x.png">'
        '<img src="/etc/passwd.png">'
        '<img src="missing.png">'
    )
    out = zd.inline_local_images(page, doc)
    assert out.count("data:image/png;base64,") == 1
    assert 'src="../outside.png"' in out
    assert 'src="http://127.0.0.1:9/x.png"' in out
    assert 'src="doc.txt"' in out
    assert 'src="/etc/passwd.png"' in out
    assert 'src="missing.png"' in out


_HOSTILE_SRCS = [
    "%5C%5Chost%5Cshare%5Cx.png",
    "%5c%5chost%5cshare%5cx.png",
    "%2F%2Fhost%2Fshare%2Fx.png",
    "%2F%2Fhost/share/x.png",
    "%43:%5Cx.png",
    "%43%3A%5Cx.png",
    "%2Fetc%2Fpasswd.png",
    "%5Cwindows%5Cx.png",
    "x.png%00.png",
    "dir%3Ax.png",
    "..%2F..%2Foutside.png",
]


@pytest.mark.parametrize("src", _HOSTILE_SRCS)
def test_an_encoded_unc_rooted_or_drive_path_never_reaches_the_filesystem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, src: str
) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("x", "utf-8")
    (tmp_path.parent / "outside.png").write_bytes(PNG)
    touched: list[str] = []
    original = Path.resolve

    def spy(self: Path, *args: Any, **kwargs: Any) -> Path:
        touched.append(str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", spy)
    page = f'<img src="{src}">'
    assert zd.inline_local_images(page, doc) == page
    # only the document itself was ever resolved: nothing decoded from the src was
    assert len(touched) <= 2, touched
    assert not [t for t in touched if "host" in t or "passwd" in t or "windows" in t], (
        touched
    )


def test_plain_relative_paths_pass_the_decoded_check() -> None:
    for ok in ("a.png", "sub/a b.png", "sub\\a.png", "../up.png", "a%b.png"):
        assert zd.is_plain_relative_path(ok), ok
    for bad in (
        "",
        "\\\\h\\s\\a.png",
        "//h/s/a.png",
        "/a.png",
        "\\a.png",
        "C:\\a.png",
        "c:a.png",
        "a\x00.png",
    ):
        assert not zd.is_plain_relative_path(bad), bad


def test_oversized_images_stay_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.png").write_bytes(PNG)
    doc = tmp_path / "doc.md"
    doc.write_text("x", "utf-8")
    monkeypatch.setattr(zd, "MAX_INLINE_IMAGE_BYTES", 10)
    assert "data:" not in zd.inline_local_images('<img src="a.png">', doc)


# -- watching ---------------------------------------------------------------- #


def test_watcher_reports_a_stable_change_once(tmp_path: Path) -> None:
    f = tmp_path / "a.md"
    f.write_text("one", "utf-8")
    w = zd.MtimeWatcher(f)
    assert w.poll() is False
    f.write_text("two!", "utf-8")
    assert w.poll() is False  # first sight of the new signature: wait for it to settle
    assert w.poll() is True
    assert w.poll() is False


def test_watcher_survives_rename_and_create(tmp_path: Path) -> None:
    f = tmp_path / "a.md"
    f.write_text("one", "utf-8")
    w = zd.MtimeWatcher(f)
    f.rename(tmp_path / "a.md~")  # the editor's save: old file moves away ...
    assert w.poll() is False  # ... a missing file is never a change
    assert w.poll() is False
    f.write_text("brand new content", "utf-8")  # ... and the new one appears
    assert w.poll() is False
    assert w.poll() is True


def test_reload_keeps_the_page_while_the_file_is_missing(
    shell: zd.Shell, doc: Path
) -> None:
    shell.open(doc)
    pages = len(shell.backend.pages)
    doc.rename(doc.with_suffix(".md~"))
    shell.reload()
    assert len(shell.backend.pages) == pages  # nothing loaded, so nothing went blank


def test_reload_restores_scroll_after_load(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    shell.backend.scroll = 420
    shell.reload()
    shell.on_loaded()
    assert "window.scrollTo(0,420)" in shell.backend.js[-1]


# -- navigation policy ------------------------------------------------------- #


def test_guard_allows_only_the_load_the_shell_started() -> None:
    blocked: list[str] = []
    guard = zd.NavigationGuard(blocked.append)
    assert guard.allow("http://127.0.0.1:1/") is False  # nothing expected: cancel
    guard.expect_load()
    assert guard.allow("http://127.0.0.1:1/") is False  # expected, but not our kind of URI
    guard.expect_load()
    assert guard.allow("data:text/html;base64,AAAA") is True
    assert guard.allow("data:text/html;base64,AAAA") is False  # a second load is not ours
    assert blocked == [
        "http://127.0.0.1:1/",
        "http://127.0.0.1:1/",
        "data:text/html;base64,AAAA",
    ]


def test_guard_lets_heading_anchors_stay() -> None:
    guard = zd.NavigationGuard()
    guard.expect_load()
    assert guard.allow("about:blank")
    assert guard.allow("about:blank#section") is True
    assert guard.allow("about:blankx#section") is False


def test_guard_cancels_a_navigation_to_a_file_or_network_uri() -> None:
    blocked: list[str] = []
    guard = zd.NavigationGuard(blocked.append)
    guard.expect_load()
    guard.allow("about:blank")
    for uri in (
        "file:///C:/Windows/system32/calc.exe",
        "javascript:alert(1)",
        "https://x.test/",
    ):
        assert guard.allow(uri) is False
    assert len(blocked) == 3


def test_links_go_through_view_decide(shell: zd.Shell, doc: Path) -> None:
    other = doc.parent / "other.md"
    other.write_text("# Other\n", "utf-8")
    shell.open(doc)
    shell.handle_link("https://example.org/a")
    shell.handle_link("mailto:a@example.org")
    assert shell.opened == ["https://example.org/a", "mailto:a@example.org"]
    shell.handle_link(other.as_uri())
    assert shell.path == other.resolve()
    shell.dispatch("back")
    assert shell.path == doc.resolve()
    shell.dispatch("forward")
    assert shell.path == other.resolve()


def test_external_opener_refuses_files_paths_and_odd_schemes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(zd.webbrowser, "open", lambda uri: calls.append(uri) or True)
    for uri in (
        "file:///C:/Users/x/run.exe",
        "C:\\Users\\x\\run.exe",
        "javascript:alert(1)",
        "vbscript:x",
        "ms-msdt:/id",
        "zeile-copy://0",
        "",
    ):
        assert zd.open_external(uri) is False
    assert calls == []
    assert zd.open_external("https://example.org/") is True
    assert calls == ["https://example.org/"]


def test_a_windows_path_link_is_not_navigated_or_opened(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    pages = len(shell.backend.pages)
    shell.handle_link("C:\\Users\\someone\\secret.md")
    assert len(shell.backend.pages) == pages
    assert shell.opened == []


def test_copy_button_copies_that_block_only(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    shell.handle_link("zeile-copy://1")
    assert shell.backend.copied == ["echo b\n"] or shell.backend.copied == ["echo b"]
    shell.handle_link("zeile-copy://9")  # out of range: silent no-op
    shell.handle_link("zeile-copy://x")
    assert len(shell.backend.copied) == 1
    assert "a.code-copy[href='zeile-copy://1']" in shell.backend.js[-1]


def test_a_locked_shell_renders_and_opens_nothing(shell: zd.Shell, doc: Path) -> None:
    shell.locked = True
    shell.open(doc)
    shell.dispatch("reload")
    shell.handle_link("https://example.org/")
    assert shell.backend.pages == [] and shell.opened == []


# -- settings through the menu ----------------------------------------------- #


def test_zoom_and_theme_are_clamped_validated_and_saved(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    for _ in range(40):
        shell.dispatch("zoom_in")
    assert shell.zoom == zd.ZOOM_MAX
    shell.dispatch("zoom_reset")
    assert shell.zoom == 1.0
    shell.dispatch("theme:dracula")
    assert preferences.load_settings(path=shell.settings_path)["theme"] == "dracula"
    shell.dispatch("theme:not-a-theme")
    assert preferences.load_settings(path=shell.settings_path)["theme"] == "auto"
    assert "<html data-theme" not in shell.backend.pages[-1]  # auto: no attribute


def test_open_failure_is_reported_not_raised(shell: zd.Shell, tmp_path: Path) -> None:
    failed: list[Path] = []
    shell.on_open_failed = failed.append
    shell.open(tmp_path / "nope.md")
    assert failed and shell.backend.pages == []


# -- command line and pages -------------------------------------------------- #


def test_a_dash_file_name_reaches_the_viewer_as_one_argument() -> None:
    args = zd.parse_args(["--theme", "nord", "--", "-weird name\n.md"])
    assert args.file == Path("-weird name\n.md")
    assert args.theme == "nord"


def test_error_page_has_no_script_and_escapes() -> None:
    page = zd.error_page("<script>alert(1)</script>\nsecond")
    assert "<script>alert" not in page and "&lt;script&gt;" in page
    assert "default-src 'none'" in page


def test_canary_is_unprotected_on_purpose() -> None:
    assert "Content-Security-Policy" not in zd.CANARY_HTML
    assert "<script>" in zd.CANARY_HTML and "onerror" in zd.CANARY_HTML


def test_shortcut_overview_names_the_platform_modifier() -> None:
    assert "Ctrl+R" in zd.shortcut_overview(mac=False)
    assert "Cmd+R" in zd.shortcut_overview(mac=True)


# -- per-user settings location ---------------------------------------------- #


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_settings_live_in_each_platforms_user_config_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform: str
) -> None:
    expected_base = {
        "win32": tmp_path / "appdata",
        "darwin": Path.home() / "Library" / "Application Support",
        "linux": tmp_path / "xdg",
    }[platform]
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert preferences._default_settings_path() == expected_base / "zeile" / "settings.json"


@pytest.mark.parametrize("appdata", ["", "relative-dir", "."])
def test_a_relative_appdata_falls_back_to_the_home_directory(
    monkeypatch: pytest.MonkeyPatch, appdata: str
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", appdata)
    home_based = Path.home() / "AppData" / "Roaming" / "zeile" / "settings.json"
    assert preferences._default_settings_path() == home_based


def _apple_plist(*languages: str) -> bytes:
    import plistlib

    return plistlib.dumps({"AppleLanguages": list(languages), "Other": 1})


def test_german_is_picked_up_where_no_locale_variable_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    import i18n

    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=_apple_plist("de-DE", "en-US"))

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert i18n.system_languages() == ["de_DE", "en_US"]  # the whole ordered list
    assert calls[0][1:3] == ["export", "-g"]
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert i18n.system_languages() is None


def test_apple_languages_are_read_as_a_plist_not_by_quote_hunting() -> None:
    import i18n

    # An unquoted first entry used to be skipped in favour of a later quoted one.
    assert i18n._apple_languages(_apple_plist(" de ", "zh-Hans-CN")) == ["de", "zh_Hans_CN"]
    assert i18n._apple_languages(_apple_plist()) is None
    assert i18n._apple_languages(b"<plist><dict/></plist>") is None


def test_the_language_list_stops_at_english() -> None:
    """English has no catalogue: with German ranked below it, gettext would pick German."""
    import gettext

    import i18n

    assert i18n._apple_languages(_apple_plist("en-GB", "de-DE")) == ["en_GB"]
    assert i18n._apple_languages(_apple_plist("fr-FR", "EN", "de")) == ["fr_FR", "EN"]
    assert i18n._apple_languages(_apple_plist("de-DE", "en-US")) == ["de_DE", "en_US"]
    picked = gettext.translation(
        "zeile",
        localedir=str(Path(i18n.__file__).parent / "locale"),
        languages=i18n._apple_languages(_apple_plist("en-GB", "de-DE")),
        fallback=True,
    )
    assert picked.gettext("Close") == "Close"


def test_a_broken_defaults_export_means_no_language_not_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    import i18n

    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, stdout=b"<plist><dict>"),
    )
    assert i18n.system_languages() is None


# -- fail closed ------------------------------------------------------------- #


class _Event:
    def __init__(self, value: bool = True) -> None:
        self.value = value

    def wait(self, timeout: float | None = None) -> bool:
        return self.value

    def clear(self) -> None:
        pass


class _Events:
    def __init__(self, loaded: bool = True) -> None:
        self.loaded = _Event(loaded)


class FakeWindow:
    def __init__(self, loaded: bool = True) -> None:
        self.events = _Events(loaded)
        self.pages: list[str] = []
        self.destroyed = False

    def load_html(self, page: str, base_uri: str = "") -> None:
        self.pages.append(page)

    def destroy(self) -> None:
        self.destroyed = True


def _driver(window: FakeWindow, doc: Path, tmp_path: Path) -> zd.Driver:
    args = zd.parse_args([str(doc)])
    driver = zd.Driver(args, dict(SETTINGS), tmp_path / "settings.json")
    driver.window = window
    driver.backend.window = window
    return driver


def test_a_webview_that_cannot_be_hardened_never_shows_the_document(
    tmp_path: Path, doc: Path
) -> None:
    window = FakeWindow()
    driver = _driver(window, doc, tmp_path)

    def refuse() -> list[str]:
        raise zd.HardeningError("IsScriptEnabled is still on")

    driver.backend.harden = refuse  # type: ignore[method-assign]
    driver._boot()
    assert driver.exit_code == zd.EXIT_FAIL_CLOSED
    assert driver.shell.locked
    assert len(window.pages) == 1 and "cannot make this web view safe" in window.pages[0]
    assert (
        "IsScriptEnabled is still on" in window.pages[0] and "Title" not in window.pages[0]
    )
    driver.shell.open(doc)
    driver.shell.dispatch("reload")
    assert len(window.pages) == 1  # still only the error page


def test_a_canary_that_ran_fails_closed(tmp_path: Path, doc: Path) -> None:
    window = FakeWindow()
    driver = _driver(window, doc, tmp_path)
    driver.backend.harden = lambda: []  # type: ignore[method-assign]
    driver.backend.eval_js = lambda js: False  # type: ignore[method-assign]  # script ran
    driver._boot()
    assert driver.shell.locked and driver.exit_code == zd.EXIT_FAIL_CLOSED
    assert all("Title" not in page for page in window.pages)


def test_a_canary_page_that_never_loads_fails_closed(tmp_path: Path, doc: Path) -> None:
    window = FakeWindow(loaded=False)
    driver = _driver(window, doc, tmp_path)
    driver.backend.harden = lambda: []  # type: ignore[method-assign]
    driver._boot()
    assert driver.shell.locked and driver.exit_code == zd.EXIT_FAIL_CLOSED


def test_a_hardened_webview_opens_the_document(
    tmp_path: Path, doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class NoThread:  # the file-watcher thread would poll forever
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def start(self) -> None:
            pass

    monkeypatch.setattr(zd.threading, "Thread", NoThread)
    window = FakeWindow()
    driver = _driver(window, doc, tmp_path)
    driver.backend.harden = lambda: []  # type: ignore[method-assign]
    driver.backend.eval_js = lambda js: True  # type: ignore[method-assign]
    driver.backend.set_title = lambda title: None  # type: ignore[method-assign]
    driver._boot()
    assert not driver.shell.locked and driver.exit_code == 0
    assert "Title" in window.pages[-1]


def test_native_shortcut_count_matches_the_menu() -> None:
    # F1, F11 and Esc never reach a native menu on one of the two platforms:
    # macOS reserves the function keys, a WinForms shortcut needs a modifier or an F-key.
    assert (
        zd.expected_accelerators(mac=False)
        == len([i for i in zd.flat_menu_items() if i.accel]) - 1
    )
    assert zd.expected_accelerators(mac=True) == zd.expected_accelerators(mac=False) - 1


def test_guard_scrolls_a_mangled_anchor_by_hand() -> None:
    anchors: list[str] = []
    blocked: list[str] = []
    guard = zd.NavigationGuard(blocked.append)
    guard.on_anchor = anchors.append
    guard.expect_load()
    assert guard.allow("about:blank")
    assert guard.allow("about:blank%23smoke-heading") is False
    assert anchors == ["smoke-heading"]
    assert blocked == []
    assert guard.allow("about:blankx%23a") is False  # not this document
    assert blocked == ["about:blankx%23a"]


def test_scroll_by_hand_quotes_the_id(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    shell.scroll_to_anchor('a");alert(1);("')
    assert 'getElementById("a\\");alert(1);(\\"")' in shell.backend.js[-1]


def test_unsafe_and_local_file_links_open_nothing(
    shell: zd.Shell, doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.open(doc)
    data = doc.parent / "notes.txt"
    data.write_text("x", "utf-8")
    for uri in (
        "javascript:alert(1)",
        "ssh://host/",
        "smb://host/share",
        "vnc://host",
        data.as_uri(),
        "https://example.org/a\x00b",
    ):
        shell.handle_link(uri)
    assert shell.opened == []
    assert shell.path == doc.resolve()


def test_an_error_in_the_policy_path_blocks_and_does_not_raise(
    shell: zd.Shell, doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.open(doc)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("policy blew up")

    monkeypatch.setattr(zd, "decide", boom)
    shell.handle_link("https://example.org/")
    assert shell.opened == []


# -- WebView2 request filter (fakes for the .NET objects) -------------------- #


class _Ev:
    def __init__(self, log: list[str], name: str) -> None:
        self._log, self._name = log, name

    def __iadd__(self, handler: Any) -> _Ev:
        self._log.append(f"subscribe {self._name}")
        self.handler = handler
        return self


def _fake_webview2(
    monkeypatch: pytest.MonkeyPatch, *, filter_raises: bool
) -> tuple[Any, list[str]]:
    import types

    log: list[str] = []

    class _Func:
        def __class_getitem__(cls, _item: Any) -> Any:
            return lambda fn: fn

    def add_filter(uri: str, context: Any) -> None:
        if filter_raises:
            raise RuntimeError("filter refused")
        log.append(f"filter {uri} {context}")

    core = types.SimpleNamespace(
        Settings=types.SimpleNamespace(),
        FrameNavigationStarting=_Ev(log, "FrameNavigationStarting"),
        WebResourceRequested=_Ev(log, "WebResourceRequested"),
        NavigationCompleted=_Ev(log, "NavigationCompleted"),
        AddWebResourceRequestedFilter=add_filter,
        Environment=types.SimpleNamespace(
            CreateWebResourceResponse=lambda stream, status, reason, headers: (
                stream,
                status,
                reason,
                headers,
            )
        ),
    )
    webview = types.SimpleNamespace(
        CoreWebView2=core, NavigationStarting=_Ev(log, "NavigationStarting")
    )
    form = types.SimpleNamespace(
        browser=types.SimpleNamespace(webview=webview), Invoke=lambda fn: fn()
    )
    window = types.SimpleNamespace(native=form)
    system = types.ModuleType("System")
    system.Func, system.Type = _Func, object  # type: ignore[attr-defined]
    system.Byte = int  # type: ignore[attr-defined]
    system.Array = types.SimpleNamespace(__getitem__=None)  # replaced below
    system.Array = type("Array", (), {"__class_getitem__": classmethod(lambda c, i: bytes)})  # type: ignore[attr-defined]
    system_io = types.ModuleType("System.IO")
    system_io.MemoryStream = lambda data: ("stream", bytes(data))  # type: ignore[attr-defined]
    ctx = types.SimpleNamespace(All="All")
    core_mod = types.ModuleType("Microsoft.Web.WebView2.Core")
    core_mod.CoreWebView2WebResourceContext = ctx  # type: ignore[attr-defined]
    for name, mod in (
        ("System", system),
        ("System.IO", system_io),
        ("Microsoft", types.ModuleType("Microsoft")),
        ("Microsoft.Web", types.ModuleType("Microsoft.Web")),
        ("Microsoft.Web.WebView2", types.ModuleType("Microsoft.Web.WebView2")),
        ("Microsoft.Web.WebView2.Core", core_mod),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(zd, "_apply_windows_accelerators", lambda _form: 0)
    return window, log


def test_the_webview2_request_filter_is_registered_before_the_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, log = _fake_webview2(monkeypatch, filter_raises=False)
    notes = zd.harden_windows(window, zd.NavigationGuard())
    assert "request filter registered" in notes
    assert log.index("filter * All") < log.index("subscribe WebResourceRequested")


def test_a_failing_request_filter_fails_hardening_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, log = _fake_webview2(monkeypatch, filter_raises=True)
    with pytest.raises(zd.HardeningError, match="filter refused"):
        zd.harden_windows(window, zd.NavigationGuard())
    assert "subscribe WebResourceRequested" not in log


def _resource_handler(
    monkeypatch: pytest.MonkeyPatch, images: Any, guard: Any
) -> tuple[Any, Any]:
    window, _log = _fake_webview2(monkeypatch, filter_raises=False)
    zd.harden_windows(window, guard, images)
    core = window.native.browser.webview.CoreWebView2
    return core.WebResourceRequested.handler, core


def _request(uri: str) -> Any:
    import types

    return types.SimpleNamespace(
        Request=types.SimpleNamespace(Uri=uri), Response="untouched"
    )


def test_the_request_handler_serves_only_tokens_minted_for_this_render(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    image = tmp_path / "a.png"
    image.write_bytes(PNG)
    store = zd.ImageStore()
    guard = zd.NavigationGuard()
    handler, _core = _resource_handler(monkeypatch, store, guard)

    url = store.url_for(image, "image/png")
    served = _request(url)
    handler(None, served)
    stream, status, _reason, headers = served.Response
    assert (status, stream) == (200, ("stream", PNG))
    assert "Content-Type: image/png" in headers
    assert guard.served_requests == 1

    for uri in (
        f"{zd.ImageStore.ORIGIN}/img/not-a-token",
        f"{zd.ImageStore.ORIGIN}/other/{url.rsplit('/', 1)[1]}",
        "https://example.org/a.png",
        "http://127.0.0.1:9/x.png",
    ):
        blocked = _request(uri)
        handler(None, blocked)
        assert blocked.Response[1] == 403, uri

    for uri in ("data:image/png;base64,AAAA", "about:blank"):
        own = _request(uri)
        handler(None, own)
        assert own.Response == "untouched"  # the engine's own pages pass untouched

    store.begin_render()  # the next page: the old token stops working
    gone = _request(url)
    handler(None, gone)
    assert gone.Response[1] == 403
    assert guard.blocked_requests == 5 and guard.served_requests == 1


def test_a_file_that_grew_past_the_cap_is_not_served(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = tmp_path / "a.png"
    image.write_bytes(PNG)
    store = zd.ImageStore()
    url = store.url_for(image, "image/png")
    monkeypatch.setattr(zd, "MAX_INLINE_IMAGE_BYTES", 10)
    assert store.lookup(url) is None


# -- big images, relative links, path rules ----------------------------------- #


def test_big_png_is_a_real_png_of_the_requested_size() -> None:
    import struct
    import zlib

    data = zd.big_png(5 * 1024 * 1024)
    assert data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 5 * 1024 * 1024
    width, height = struct.unpack(">II", data[16:24])
    idat = data[data.index(b"IDAT") + 4 :]
    assert len(zlib.decompress(idat[: struct.unpack(">I", data[33:37])[0]])) == height * (
        width * 3 + 1
    )


def test_images_become_private_origin_urls_when_a_store_is_given(tmp_path: Path) -> None:
    (tmp_path / "a.png").write_bytes(PNG)
    doc = tmp_path / "doc.md"
    doc.write_text("x", "utf-8")
    store = zd.ImageStore()
    out = zd.inline_local_images('<img src="a.png">', doc, store)
    assert out.startswith(f'<img src="{zd.ImageStore.ORIGIN}/img/') and "base64" not in out
    token_url = out.split('"')[1]
    assert store.lookup(token_url) == (PNG, "image/png")
    assert "base64" in zd.inline_local_images('<img src="a.png">', doc)  # no store: data:


def test_build_page_limits_img_src_to_the_private_origin_and_data(
    tmp_path: Path,
) -> None:
    import documents

    assert "img-src 'self' data:" in documents._CSP  # the string build_page rewrites
    doc = tmp_path / "doc.md"
    doc.write_text("# x\n", "utf-8")
    page, _ = zd.build_page(doc, dict(SETTINGS), images=zd.ImageStore())
    assert f"img-src {zd.ImageStore.ORIGIN} data:;" in page
    img_src = [d for d in page.split(";") if "img-src" in d][0]
    assert "'self'" not in img_src


def test_a_malformed_image_url_does_not_abort_the_render(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("x", "utf-8")
    page = '<img src="//["><img src="http://[::1"><img src="ok.png">'
    assert zd.inline_local_images(page, doc) == page
    assert zd.rewrite_relative_links('<a href="//[">x</a>', doc) == '<a href="//[">x</a>'


def test_image_paths_that_cross_a_windows_reparse_point_are_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import types

    (tmp_path / "link").mkdir()
    (tmp_path / "link" / "a.png").write_bytes(PNG)
    doc = tmp_path / "doc.md"
    doc.write_text("x", "utf-8")
    real_lstat = os.lstat

    def fake_lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path).name == "link":
            return types.SimpleNamespace(st_file_attributes=0x400)  # a junction
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "lstat", fake_lstat)
    page = '<img src="link/a.png">'
    assert zd.inline_local_images(page, doc) == page
    monkeypatch.setattr(os, "lstat", real_lstat)
    monkeypatch.setattr(sys, "platform", "linux")
    assert "base64" in zd.inline_local_images(page, doc)


def test_relative_links_become_absolute_file_uris(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    doc = tmp_path / "doc.md"
    doc.write_text("x", "utf-8")
    page = (
        '<a href="other.md">a</a><a href="sub/x%20y.md#h">b</a><a href="#top">c</a>'
        '<a href="https://example.org/">d</a><a href="mailto:a@b.c">e</a>'
        '<a href="../up.md">f</a><a href="%5C%5Chost%5Cs%5Cx.md">g</a>'
        '<a href="C:/x.md">h</a><a href="?q=1">i</a>'
    )
    out = zd.rewrite_relative_links(page, doc)
    targets = [
        zd.unwrap_open_link(h)
        for h in re.findall(r'href="(zeile-open://[^"]+)"', out.replace("&amp;", "&"))
    ]
    assert targets == [
        (tmp_path / "other.md").as_uri(),
        (tmp_path / "sub" / "x y.md").as_uri() + "#h",
    ]
    for kept in (
        'href="#top"',
        'href="https://example.org/"',
        'href="mailto:a@b.c"',
        'href="../up.md"',
        'href="%5C%5Chost%5Cs%5Cx.md"',
        'href="C:/x.md"',
        'href="?q=1"',
    ):
        assert kept in out, kept


def test_only_a_well_formed_open_link_unwraps() -> None:
    good = zd.open_link("file:///tmp/a%20b.md#h")
    assert zd.unwrap_open_link(good) == "file:///tmp/a%20b.md#h"
    for bad in (
        "zeile-open://other?u=file%3A%2F%2F%2Fa.md",
        "zeile-open://link?u=http%3A%2F%2Fx",
        "zeile-open://link?u=file%3A%2F%2F%2Fa&u=file%3A%2F%2F%2Fb",
        "zeile-open://link",
        "zeile-copy://0",
        "file:///a.md",
        "zeile-open://[",
    ):
        assert zd.unwrap_open_link(bad) is None, bad


def test_a_rewritten_relative_link_opens_the_other_document(
    shell: zd.Shell, doc: Path
) -> None:
    other = doc.parent / "other.md"
    other.write_text("# Other\n", "utf-8")
    shell.open(doc)
    page = zd.rewrite_relative_links('<a href="other.md">x</a>', doc)
    uri = re.search(r'href="([^"]+)"', page).group(1).replace("&amp;", "&")
    shell.handle_link(uri)
    assert shell.path == other.resolve()
    # an open link that wraps anything but a file: URI is dropped, not handed on
    shell.handle_link("zeile-open://link?u=https%3A%2F%2Fexample.org%2F")
    shell.handle_link("zeile-open://nope")
    assert shell.opened == [] and shell.path == other.resolve()


def test_a_link_to_a_heading_of_the_open_document_scrolls(
    shell: zd.Shell, doc: Path
) -> None:
    shell.open(doc)
    pages = len(shell.backend.pages)
    shell.handle_link(doc.as_uri() + "#install")
    assert len(shell.backend.pages) == pages  # no reload
    assert 'getElementById("install")' in shell.backend.js[-1]


def test_going_back_to_a_deleted_file_keeps_the_history(shell: zd.Shell, doc: Path) -> None:
    other = doc.parent / "other.md"
    other.write_text("# Other\n", "utf-8")
    failed: list[Path] = []
    shell.on_open_failed = failed.append
    shell.open(doc)
    shell.open(other)
    doc.unlink()
    shell.dispatch("back")
    assert shell.path == other.resolve()
    assert failed == [doc.resolve()]
    doc.write_text("# Back\n", "utf-8")
    shell.dispatch("back")  # the entry was kept: it works once the file is back
    assert shell.path == doc.resolve()


def test_the_watcher_poll_runs_under_the_shell_lock(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    entered: list[bool] = []

    class _Lock:
        def __enter__(self) -> None:
            entered.append(True)

        def __exit__(self, *_exc: object) -> None:
            return None

    shell._lock = _Lock()  # type: ignore[assignment]
    shell.poll_file()
    assert entered == [True]


def test_browser_arguments_keep_what_is_set_and_add_the_privacy_switches() -> None:
    merged = zd.merge_browser_arguments("--my-flag --no-pings")
    assert merged.startswith("--my-flag --no-pings")
    for switch in zd._PRIVACY_BROWSER_ARGUMENTS:
        assert merged.split().count(switch) == 1
    assert zd.merge_browser_arguments("").split() == list(zd._PRIVACY_BROWSER_ARGUMENTS)
    assert zd.merge_browser_arguments(merged) == merged  # idempotent


def test_the_desktop_image_check_shares_the_network_path_rule() -> None:
    import documents

    for mixed in ("/\\h\\s.png", "\\/h/s.png", "//h/s.png"):
        assert documents.is_network_path(mixed)
        assert not zd.is_plain_relative_path(mixed)


# -- find, outline, PDF, print, the open-file question ------------------------ #


def test_outline_lists_the_headings_and_an_entry_scrolls_with_a_quoted_id(
    shell: zd.Shell, tmp_path: Path
) -> None:
    doc = tmp_path / "o.md"
    doc.write_text("# One\n\n## Two & three\n\n### Deep\n", "utf-8")
    shell.open(doc)
    labels = [label for label, _action in shell.backend.outline]  # type: ignore[attr-defined]
    assert [x.strip() for x in labels] == ["One", "Two & three", "Deep"]
    assert [len(x) - len(x.lstrip()) for x in labels] == [0, 4, 8]
    shell.backend.outline[1][1]()  # type: ignore[attr-defined]
    script = shell.backend.js[-1]  # type: ignore[attr-defined]
    assert 'document.getElementById("two-three")' in script
    assert script.count("getElementById(") == 1 and "scrollIntoView" in script


def test_outline_label_is_plain_one_line_text(shell: zd.Shell, tmp_path: Path) -> None:
    doc = tmp_path / "o.md"
    doc.write_text("# A\u202eB\n", "utf-8")  # a bidi override must not reach a menu
    shell.open(doc)
    ((label, _action),) = shell.backend.outline  # type: ignore[attr-defined]
    assert "\u202e" not in label


def test_a_document_without_headings_gives_an_empty_outline(
    shell: zd.Shell, tmp_path: Path
) -> None:
    doc = tmp_path / "o.md"
    doc.write_text("just text\n", "utf-8")
    shell.open(doc)
    assert shell.backend.outline == []  # type: ignore[attr-defined]


def test_find_injects_the_bar_with_translated_labels(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    shell.dispatch("find")
    script = shell.backend.js[-1]  # type: ignore[attr-defined]
    assert shell.find_active and "zeileFind.open(" in script and "zeile-find://" in script
    assert FIND_LABELS <= {w.strip('"') for w in re.findall(r'"[^"]+"', script)}


FIND_LABELS = {"Find", "Previous match", "Next match", "Close"}


def test_find_searches_a_new_query_then_steps_through_the_matches(
    shell: zd.Shell, doc: Path
) -> None:
    shell.open(doc)
    shell.dispatch("find")
    backend = shell.backend
    backend.eval_answers[:] = ["print", [3, 1]]  # type: ignore[attr-defined]
    shell.find_step()
    assert 'zeileFind.search("print")' in backend.evals[-1]  # type: ignore[attr-defined]
    assert shell.find_count == 3
    assert "3 matches" in backend.js[-1]  # type: ignore[attr-defined]
    backend.eval_answers[:] = ["print", [3, 2]]  # type: ignore[attr-defined]
    shell.find_step(1)
    assert "zeileFind.step(1)" in backend.evals[-1]  # type: ignore[attr-defined]
    backend.eval_answers[:] = ["print", [3, 1]]  # type: ignore[attr-defined]
    shell.find_step(-1)
    assert "zeileFind.step(-1)" in backend.evals[-1]  # type: ignore[attr-defined]


def test_find_quotes_the_query_and_reports_no_matches(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    shell.dispatch("find")
    hostile = '"); alert(1); ("'
    shell.backend.eval_answers[:] = [hostile, [0, 0]]  # type: ignore[attr-defined]
    shell.find_step()
    assert f"zeileFind.search({json.dumps(hostile)})" in shell.backend.evals[-1]  # type: ignore[attr-defined]
    assert shell.find_count == 0 and "No matches" in shell.backend.js[-1]  # type: ignore[attr-defined]


def test_find_links_and_escape_drive_the_same_functions(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    shell.dispatch("find")
    shell.backend.eval_answers[:] = ["a", [2, 1]]  # type: ignore[attr-defined]
    shell.handle_link("zeile-find://next")
    assert shell.find_count == 2
    shell.backend.eval_answers[:] = ["a", [2, 2]]  # type: ignore[attr-defined]
    shell.handle_link("zeile-find://next")
    assert "zeileFind.step(1)" in shell.backend.evals[-1]  # type: ignore[attr-defined]
    shell.backend.eval_answers[:] = ["a", [2, 1]]  # type: ignore[attr-defined]
    shell.handle_link("zeile-find://prev")
    assert "zeileFind.step(-1)" in shell.backend.evals[-1]  # type: ignore[attr-defined]
    shell.handle_link("zeile-find://close")
    assert not shell.find_active and "zeileFind.close()" in shell.backend.js[-1]  # type: ignore[attr-defined]
    before = len(shell.backend.js)  # type: ignore[attr-defined]
    shell.dispatch("find_close")  # nothing open: nothing to do
    shell.handle_link("zeile-find://next")  # a stale link from an old page does nothing
    assert len(shell.backend.js) == before  # type: ignore[attr-defined]


def test_a_reload_drops_the_find_state(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    shell.dispatch("find")
    shell.reload()
    assert not shell.find_active


def test_export_pdf_asks_for_a_file_and_adds_the_extension(
    shell: zd.Shell, doc: Path, tmp_path: Path
) -> None:
    shell.open(doc)
    backend = shell.backend
    assert shell.export_pdf() is False  # dialog cancelled
    assert backend.pdf_targets == [] and backend.messages == []  # type: ignore[attr-defined]
    backend.save_choice = tmp_path / "out"  # type: ignore[attr-defined]
    assert shell.export_pdf() is True
    assert backend.save_name == "doc.pdf"  # type: ignore[attr-defined]
    assert (tmp_path / "out.pdf").read_bytes().startswith(b"%PDF-")
    assert [t.parent for t in backend.pdf_targets] == [tmp_path]  # type: ignore[attr-defined]
    assert not any(p.name.startswith(".zeile-") for p in tmp_path.iterdir())  # no leftovers
    shell.dispatch("export_pdf")  # "out" -> out.pdf exists, the replace question says no
    assert len(backend.pdf_targets) == 1  # type: ignore[attr-defined]


def test_a_failed_pdf_export_says_so(shell: zd.Shell, doc: Path, tmp_path: Path) -> None:
    shell.open(doc)
    shell.backend.pdf_written = False  # type: ignore[attr-defined]
    assert shell.export_pdf(tmp_path / "x.pdf") is False
    assert shell.backend.messages[-1][1] == "Could not export the PDF"  # type: ignore[attr-defined]

    def boom(target: Path) -> bool:
        raise OSError("disk full")

    shell.backend.export_pdf = boom  # type: ignore[method-assign,attr-defined]
    assert shell.export_pdf(tmp_path / "y.pdf") is False
    assert len(shell.backend.messages) == 2  # type: ignore[attr-defined]


def test_print_goes_to_the_native_print_dialog(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    shell.dispatch("print")
    assert shell.backend.printed == 1  # type: ignore[attr-defined]


def test_a_local_file_link_asks_first_and_only_a_yes_opens_it(
    shell: zd.Shell, doc: Path
) -> None:
    target = doc.parent / "run me\u202e.txt"
    target.write_text("x", "utf-8")
    opened: list[Path] = []
    asked: list[tuple[str, str]] = []
    answer = [False]
    shell.file_opener = opened.append
    shell.confirm = lambda message, detail: asked.append((message, detail)) or answer[0]
    shell.open(doc)
    shell.handle_link(target.as_uri())
    assert opened == []
    message, detail = asked[0]
    assert message == "Open this file with another application?"
    assert detail == str(target.resolve()).replace("\u202e", "\ufffd")
    answer[0] = True
    shell.handle_link(target.as_uri())
    assert opened == [target.resolve()]


def test_the_real_confirm_default_is_the_fake_backends_cancel(
    shell: zd.Shell, doc: Path
) -> None:
    other = doc.parent / "a.txt"
    other.write_text("x", "utf-8")
    opened: list[Path] = []
    shell.file_opener = opened.append
    shell.open(doc)
    shell.handle_link(other.as_uri())  # the default confirm is backend.confirm (answers no)
    assert shell.backend.answers[0][1] == str(other.resolve())  # type: ignore[attr-defined]
    assert opened == []


def test_only_one_open_question_at_a_time(shell: zd.Shell, doc: Path) -> None:
    other = doc.parent / "a.txt"
    other.write_text("x", "utf-8")
    shell.open(doc)
    inner: list[bool] = []

    def ask(message: str, detail: str) -> bool:
        inner.append(shell.confirm_open(other))  # a second click while the box is up
        return False

    shell.confirm = ask
    assert shell.confirm_open(other) is False
    assert inner == [False]


def test_a_network_path_link_never_reaches_the_question(shell: zd.Shell, doc: Path) -> None:
    asked: list[tuple[str, str]] = []
    shell.confirm = lambda m, d: asked.append((m, d)) or True
    shell.open(doc)
    shell.handle_link("file:///%5C%5Chost%5Cshare%5Ca.exe")
    shell.handle_link("file:////host/share/a.exe")
    assert asked == []


def test_the_windows_message_box_makes_cancel_the_default_button() -> None:
    assert zd.CONFIRM_BOX_FLAGS & 0xF == zd.MB_OKCANCEL  # the button-type nibble
    assert zd.CONFIRM_BOX_FLAGS & zd.MB_DEFBUTTON2
    assert zd.CONFIRM_BOX_FLAGS & zd.MB_ICONWARNING
    assert zd.CONFIRM_BOX_FLAGS & 0xF00 == zd.MB_DEFBUTTON2  # no other default flag


def test_the_new_menu_entries_exist_with_their_shortcuts() -> None:
    accel = {i.key: i.accel for i in zd.flat_menu_items()}
    assert accel["find"] == "Mod+F" and accel["export_pdf"] == "Mod+Shift+E"
    assert accel["find_close"] == "Esc"
    assert "Outline" in [m.label for m in zd.menu_items()]


def test_typing_searches_once_per_change(shell: zd.Shell, doc: Path) -> None:
    shell.open(doc)
    shell.dispatch("find")
    backend = shell.backend
    backend.eval_answers[:] = ["pri", [2, 1]]  # type: ignore[attr-defined]
    shell.find_step(0, only_if_changed=True)
    assert shell.find_count == 2
    searched = len(backend.evals)  # type: ignore[attr-defined]
    backend.eval_answers[:] = ["pri"]  # type: ignore[attr-defined]
    shell.find_step(0, only_if_changed=True)  # unchanged: read the field, do nothing else
    assert len(backend.evals) == searched + 1  # type: ignore[attr-defined]
    assert shell.find_count == 2


def test_escape_closes_find_only_when_it_is_open(
    tmp_path: Path, doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver = _driver(FakeWindow(), doc, tmp_path)
    driver.shell.backend = FakeBackend()  # type: ignore[assignment]
    driver.shell.open(doc)
    assert driver.guard.on_escape() is False  # nothing open: the key passes through
    driver.shell.find_poll_interval = 0
    driver.shell.dispatch("find")
    assert driver.guard.on_escape() is True
    import time

    for _ in range(500):
        if not driver.shell.find_active:
            break
        time.sleep(0.02)
    assert not driver.shell.find_active


def test_a_pdf_name_that_gets_an_extension_never_overwrites_silently(
    shell: zd.Shell, doc: Path, tmp_path: Path
) -> None:
    shell.open(doc)
    backend = shell.backend
    existing = tmp_path / "x.txt.pdf"
    existing.write_text("precious", "utf-8")
    backend.save_choice = tmp_path / "x.txt"  # type: ignore[attr-defined]
    asked: list[tuple[str, str]] = []
    answer = [False]
    shell.confirm_replace = lambda m, d: asked.append((m, d)) or answer[0]
    assert shell.export_pdf() is False
    assert backend.pdf_targets == []  # type: ignore[attr-defined]
    assert asked == [("Replace this file?", str(existing))]
    answer[0] = True
    assert shell.export_pdf() is True
    assert existing.read_bytes().startswith(b"%PDF-")
    # a free name, or one that already ends in .pdf (the dialog asked), is not asked about
    asked.clear()
    backend.save_choice = tmp_path / "y.txt"  # type: ignore[attr-defined]
    shell.export_pdf()
    backend.save_choice = existing  # type: ignore[attr-defined]
    shell.export_pdf()
    assert asked == []


def test_the_replace_question_defaults_to_the_native_confirm(
    shell: zd.Shell, doc: Path, tmp_path: Path
) -> None:
    shell.open(doc)
    (tmp_path / "z.txt.pdf").write_text("x", "utf-8")
    shell.backend.save_choice = tmp_path / "z.txt"  # type: ignore[attr-defined]
    assert shell.export_pdf() is False  # the fake backend's confirm answers no
    assert shell.backend.answers == [("Replace this file?", str(tmp_path / "z.txt.pdf"))]  # type: ignore[attr-defined]


def test_a_failed_export_leaves_an_existing_pdf_byte_identical(
    shell: zd.Shell, doc: Path, tmp_path: Path
) -> None:
    shell.open(doc)
    target = tmp_path / "keep.pdf"
    target.write_bytes(b"%PDF-1.4 the original")

    def half_written(part: Path) -> bool:
        part.write_bytes(b"%PDF-1.7 half")  # then the disk is full
        raise OSError("no space left on device")

    shell.backend.export_pdf = half_written  # type: ignore[method-assign,attr-defined]
    assert shell.export_pdf(target) is False
    assert target.read_bytes() == b"%PDF-1.4 the original"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".zeile-")] == []
    assert shell.backend.messages[-1][1] == "Could not export the PDF"  # type: ignore[attr-defined]


def test_an_engine_that_reports_failure_or_writes_no_pdf_keeps_the_original(
    shell: zd.Shell, doc: Path, tmp_path: Path
) -> None:
    shell.open(doc)
    target = tmp_path / "keep.pdf"
    target.write_bytes(b"%PDF-1.4 the original")
    shell.backend.pdf_written = False  # type: ignore[attr-defined]
    assert shell.export_pdf(target) is False
    assert target.read_bytes() == b"%PDF-1.4 the original"

    def not_a_pdf(part: Path) -> bool:
        part.write_bytes(b"<html>an error page")
        return True  # the engine claims success

    shell.backend.export_pdf = not_a_pdf  # type: ignore[method-assign,attr-defined]
    assert shell.export_pdf(target) is False
    assert target.read_bytes() == b"%PDF-1.4 the original"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".zeile-")] == []


def test_a_successful_export_replaces_the_original_in_one_step(
    shell: zd.Shell, doc: Path, tmp_path: Path
) -> None:
    shell.open(doc)
    target = tmp_path / "new.pdf"
    target.write_bytes(b"%PDF-1.4 old")
    assert shell.export_pdf(target) is True
    assert target.read_bytes() == b"%PDF-1.7 fake"


def test_exporting_closes_the_find_bar_first(
    shell: zd.Shell, doc: Path, tmp_path: Path
) -> None:
    shell.open(doc)
    shell.dispatch("find")
    backend = shell.backend
    seen: list[list[str]] = []
    real = backend.export_pdf

    def export(part: Path) -> bool:
        seen.append(list(backend.js))  # type: ignore[attr-defined]
        return real(part)

    backend.export_pdf = export  # type: ignore[method-assign]
    assert shell.export_pdf(tmp_path / "f.pdf") is True
    assert "zeileFind.close();" in seen[0]  # already gone while the page is captured
    assert shell._find_open is False


def test_a_file_that_appears_during_the_export_is_asked_about(
    shell: zd.Shell, doc: Path, tmp_path: Path
) -> None:
    shell.open(doc)
    target = tmp_path / "late.pdf"
    real = shell.backend.export_pdf

    def export(part: Path) -> bool:
        target.write_bytes(b"%PDF-1.4 someone else")  # created while the PDF is made
        return real(part)

    shell.backend.export_pdf = export  # type: ignore[method-assign,attr-defined]
    asked: list[str] = []
    answer = [False]
    shell.confirm_replace = lambda _m, d: asked.append(d) or answer[0]
    assert shell.export_pdf(target) is False
    assert asked == [str(target)]
    assert target.read_bytes() == b"%PDF-1.4 someone else"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".zeile-")] == []
    answer[0] = True
    target.unlink()  # a file already there at the start is asked about up front instead
    assert shell.export_pdf(target) is True
    assert asked == [str(target)] * 2  # and the late file was asked about again
    assert target.read_bytes() == b"%PDF-1.7 fake"


def test_a_cleanup_error_does_not_hide_the_failed_export(
    shell: zd.Shell, doc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.open(doc)
    shell.backend.pdf_written = False  # type: ignore[attr-defined]

    def refuse(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("cannot remove")

    monkeypatch.setattr(Path, "unlink", refuse)
    assert shell.export_pdf(tmp_path / "x.pdf") is False
    assert shell.backend.messages[-1][1] == "Could not export the PDF"  # type: ignore[attr-defined]


def test_find_never_looks_its_own_elements_up_by_id() -> None:
    """A document can carry any id (raw <h1 id=...> survives the sanitizer), so the bar,
    its field and its label are held by reference, and the API name is an own property."""
    assert "getElementById" not in zd.FIND_JS
    assert not re.search(r"zeile-find(bar|-input|-status)", zd.FIND_JS)
    assert "hasOwnProperty.call(window, 'zeileFind')" in zd.FIND_JS
    assert "defineProperty(window, 'zeileFind'" in zd.FIND_JS


def test_the_match_count_is_read_under_the_find_lock(shell: zd.Shell, doc: Path) -> None:
    import threading

    shell.open(doc)
    shell.dispatch("find")
    shell.backend.eval_answers[:] = ["a", [2, 1]]  # type: ignore[attr-defined]
    seen: list[int] = []
    reader = threading.Thread(target=lambda: seen.append(shell.find_count))
    shell._find_lock.acquire()
    try:
        reader.start()
        reader.join(0.2)
        assert reader.is_alive()  # blocked while a search holds the lock
    finally:
        shell._find_lock.release()  # a failed assertion must not leave it held
    reader.join(2)
    assert seen == [0]


def test_safe_display_with_no_room_is_empty() -> None:
    assert documents.safe_display("/a/b.txt", 0) == ""
    assert documents.safe_display("/a/b.txt", -3) == ""
