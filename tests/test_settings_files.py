# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Where settings live and how they are written (#41, findings 11 and 16)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import documents
import preferences
from preferences import _default_settings_path, load_settings, save_settings


@pytest.mark.parametrize("value", ["", "relative/dir", "."])
def test_an_empty_or_relative_xdg_config_home_is_ignored(
    value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """XDG says an empty or relative value is invalid; it must not mean the cwd."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", value)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert _default_settings_path() == tmp_path / ".config" / "zeile" / "settings.json"


def test_an_absolute_xdg_config_home_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    assert _default_settings_path() == tmp_path / "cfg" / "zeile" / "settings.json"


def test_an_unset_xdg_config_home_falls_back_to_dot_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert _default_settings_path() == tmp_path / ".config" / "zeile" / "settings.json"


def test_a_failed_save_leaves_the_old_file_and_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "zeile" / "settings.json"
    save_settings({"theme": "nord"}, path=path)
    before = path.read_text(encoding="utf-8")

    def refuse(_src: object, _dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(preferences.os, "replace", refuse)
    save_settings({"theme": "github-dark"}, path=path)
    assert path.read_text(encoding="utf-8") == before
    assert [p.name for p in path.parent.iterdir()] == ["settings.json"]


def test_save_goes_through_a_temp_file_in_the_same_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "settings.json"
    real_replace = preferences.os.replace
    calls: list[tuple[Path, Path]] = []

    def spy(src, dst) -> None:
        calls.append((Path(src), Path(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(preferences.os, "replace", spy)
    save_settings({"theme": "nord"}, path=path)
    assert len(calls) == 1
    src, dst = calls[0]
    assert dst == path and src != path and src.parent == path.parent
    assert json.loads(path.read_text(encoding="utf-8"))["theme"] == "nord"
    assert load_settings(path=path)["theme"] == "nord"


def test_read_asset_reads_each_file_once() -> None:
    documents.read_asset.cache_clear()
    first = documents.read_asset("style.css")
    assert documents.read_asset("style.css") is first
    assert documents.read_asset.cache_info().hits == 1


def _run_main(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, argv: list[str]
) -> list[dict]:
    zeile = pytest.importorskip("zeile")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["zeile", *argv])
    saved: list[dict] = []
    monkeypatch.setattr(zeile, "save_settings", lambda s, **_k: saved.append(dict(s)))
    monkeypatch.setattr(
        zeile, "ZeileApp", lambda *_a, **_k: SimpleNamespace(run=lambda _args: 0)
    )
    assert zeile.main() == 0
    return saved


def test_starting_without_flags_does_not_write_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _run_main(monkeypatch, tmp_path, []) == []


def test_a_flag_that_changes_a_setting_saves_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    saved = _run_main(monkeypatch, tmp_path, ["--theme", "nord"])
    assert [s["theme"] for s in saved] == ["nord"]


def test_a_flag_equal_to_the_saved_value_does_not_rewrite_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    save_settings({"theme": "nord"}, path=tmp_path / "zeile" / "settings.json")
    assert _run_main(monkeypatch, tmp_path, ["--theme", "nord"]) == []


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="needs /proc/self/fd")
def test_a_failing_fdopen_does_not_leak_the_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def count() -> int:
        return len(list(Path("/proc/self/fd").iterdir()))

    def refuse(*_a: object, **_k: object):
        raise OSError("fdopen failed")

    path = tmp_path / "settings.json"
    before = count()
    monkeypatch.setattr(preferences.os, "fdopen", refuse)
    for _ in range(5):
        save_settings({"theme": "nord"}, path=path)
    assert count() == before
    assert list(tmp_path.iterdir()) == []  # no temp file left either


def test_the_descriptor_is_closed_exactly_once_and_never_owned_by_the_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_fdopen, real_close = os.fdopen, os.close
    opened: list[dict] = []
    closed: list[int] = []

    def spy_fdopen(fd: int, *args: object, **kwargs: object):
        opened.append({"fd": fd, **kwargs})
        return real_fdopen(fd, *args, **kwargs)

    def spy_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(preferences.os, "fdopen", spy_fdopen)
    monkeypatch.setattr(preferences.os, "close", spy_close)
    path = tmp_path / "settings.json"
    save_settings({"theme": "nord"}, path=path)
    assert path.is_file()
    assert [o["closefd"] for o in opened] == [False]
    assert closed == [opened[0]["fd"]]
