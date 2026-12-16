# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""The grep PRIVACY.md tells readers to run covers every module and finds nothing (#41)."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _documented_check() -> tuple[str, list[str]]:
    text = (REPO / "PRIVACY.md").read_text(encoding="utf-8")
    match = re.search(r"^grep -nE '([^']+)' (.+)$", text, re.MULTILINE)
    assert match, "PRIVACY.md has no verification grep"
    return match.group(1), match.group(2).split()


def test_the_documented_grep_names_every_module() -> None:
    _pattern, modules = _documented_check()
    assert sorted(modules) == sorted(p.name for p in REPO.glob("*.py"))


def test_the_documented_grep_finds_no_network_call() -> None:
    pattern, modules = _documented_check()
    hits = [
        f"{name}:{number}: {line.strip()}"
        for name in modules
        for number, line in enumerate(
            (REPO / name).read_text(encoding="utf-8").splitlines(), 1
        )
        if re.search(pattern, line)
    ]
    assert hits == []
