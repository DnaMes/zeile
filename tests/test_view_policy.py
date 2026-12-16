# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""The link policy every web view backend enforces (view.decide), and that it ships."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from view import Action, decide

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def doc(tmp_path: Path) -> Path:
    (tmp_path / "sub").mkdir()
    path = tmp_path / "a b.md"
    path.write_text("# x\n")
    return path


def test_same_document_and_local_image_load(doc: Path) -> None:
    assert decide(doc.as_uri() + "#top", doc).action is Action.LOAD
    assert decide((doc.parent / "pic.PNG").as_uri(), doc).action is Action.LOAD


def test_other_markdown_navigates_with_its_resolved_path(doc: Path) -> None:
    target = doc.parent / "sub" / "b.md"
    decision = decide(target.as_uri(), doc)
    assert (decision.action, decision.target) == (Action.NAVIGATE, target.resolve())


@pytest.mark.parametrize(
    "uri",
    [
        "https://example.com/",
        "http://example.com/a.md",
        "HTTPS://example.com/",
        "mailto:a@b.c",
    ],
)
def test_web_and_mail_links_go_to_the_system_opener(doc: Path, uri: str) -> None:
    assert decide(uri, doc).action is Action.EXTERNAL


@pytest.mark.parametrize(
    "uri",
    [
        "javascript:alert(1)",
        "data:text/html,<b>x</b>",
        "ftp://example.com/a",
        "ssh://host/",
        "vnc://host/",
        "smb://host/share",
        "x-scheme-handler://anything",
        "tel:+491234",
        "sms:+491234",
        "steam://run/10",
        "file://otherhost/etc/passwd",
        "https:///nohost",
        "",
    ],
)
def test_every_other_scheme_is_ignored(doc: Path, uri: str) -> None:
    assert decide(uri, doc).action is Action.IGNORE


@pytest.mark.parametrize("name", ["passwd", "run.sh", "notes.md", "pic.png"])
def test_local_files_outside_the_viewer_need_confirmation(doc: Path, name: str) -> None:
    outside = doc.parent.parent / name  # not under the document's directory
    decision = decide(outside.as_uri(), doc)
    assert decision.action is Action.CONFIRM_OPEN
    assert decision.target == outside.resolve()


def test_local_non_markdown_non_image_target_needs_confirmation(doc: Path) -> None:
    for name in ("x.html", "x.svg", "x.pdf", "run.sh", "x.desktop", "noext"):
        decision = decide((doc.parent / name).as_uri(), doc)
        assert decision.action is Action.CONFIRM_OPEN, name
        assert decision.target == (doc.parent / name).resolve()


def test_copy_links(doc: Path) -> None:
    assert decide("zeile-copy://3", doc).copy_index == 3
    assert decide("zeile-copy://3", doc).action is Action.COPY
    assert decide("zeile-copy://x", doc).copy_index is None


@pytest.mark.parametrize(
    "staging", ["packaging/stage.sh", "packaging/flatpak/com.erdlabs.zeile.yml"]
)
def test_every_top_level_module_is_packaged(staging: str) -> None:
    """A module missing from a staging list is an ImportError in the installed app."""
    text = (REPO / staging).read_text(encoding="utf-8")
    # zeile_desktop.py ships only in the Windows and macOS packages (packaging/desktop).
    for module in sorted(p.name for p in REPO.glob("*.py") if p.name != "zeile_desktop.py"):
        assert re.search(rf"(?<![\w]){re.escape(module)}\b", text), (
            f"{module} not in {staging}"
        )


# -- UNC and rooted paths hidden in a file: URI (Windows: SMB contact, NTLM leak) ---- #

_UNC_URIS = [
    "file:////host/share/x.md",
    "file:///%5C%5Chost%5Cshare%5Cx.md",
    "file:///%255C%255Chost%255Cshare%255Cx.md",  # decoded twice by url2pathname
    "file:////%5Chost/x.md",
    "file:///%00.md",
]
# Whether these become a UNC path depends on the Python version's url2pathname (newer
# ones read them as a rooted path on the current drive, which is local): either way
# nothing that looks like a network path may reach resolve().
_MAYBE_UNC_URIS = [
    "file://///host/share/x.md",
    "file:///%2F%2Fhost%2Fshare%2Fx.png",
    "file:///%252Fhost/share/x.md",  # a mixed `\\/host` after the second decode
    "file:///%255C%252Fhost/share/x.md",
]


def _nt_url2pathname(path: str) -> str:
    """An older nturl2path for a path without drive letter (non-Windows runs)."""
    from urllib.parse import unquote

    if path[:4] == "////":
        path = path[2:]
    return unquote("\\".join(path.split("/")))


def _decide_spying_on_resolve(
    uri: str, doc: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Action, list[str]]:
    import sys

    import view

    if sys.platform != "win32":
        monkeypatch.setattr(view, "url2pathname", _nt_url2pathname)
    resolved: list[str] = []
    original = Path.resolve

    def spy(self: Path, *args: object, **kwargs: object) -> Path:
        resolved.append(str(self))
        return original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "resolve", spy)
    return decide(uri, doc).action, resolved


def _network_looking(paths: list[str]) -> list[str]:
    return [p for p in paths if p.startswith(("\\\\", "//")) or "\x00" in p]


@pytest.mark.parametrize("uri", _UNC_URIS)
def test_a_unc_path_in_a_file_uri_is_ignored_before_any_filesystem_access(
    uri: str, doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    action, resolved = _decide_spying_on_resolve(uri, doc, monkeypatch)
    assert action is Action.IGNORE
    assert not _network_looking(resolved), resolved


@pytest.mark.parametrize("uri", _MAYBE_UNC_URIS)
def test_no_file_uri_makes_resolve_see_a_network_path(
    uri: str, doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    action, resolved = _decide_spying_on_resolve(uri, doc, monkeypatch)
    assert action in (Action.IGNORE, Action.CONFIRM_OPEN)
    assert not _network_looking(resolved), resolved


@pytest.mark.parametrize(
    "text",
    ["\\\\h\\s", "//h/s", "\\/h/s", "/\\h\\s", "\\\\?\\C:\\x", "\\\\.\\pipe", "a\x00b"],
)
def test_the_shared_check_calls_every_separator_mix_a_network_path(text: str) -> None:
    from documents import is_network_path

    assert is_network_path(text)


@pytest.mark.parametrize(
    "text",
    [
        "/home/u/doc.md",
        "C:\\Users\\u\\a.md",
        "C:/Users/u/a.md",
        "\\rooted\\a.md",
        "rel/a.md",
    ],
)
def test_the_shared_check_leaves_local_paths_alone(text: str) -> None:
    from documents import is_network_path

    assert not is_network_path(text)
