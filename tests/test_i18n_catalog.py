# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Every user-visible string has a German entry in the shipped catalogue (#41)."""

from __future__ import annotations

import gettext
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
_MO = REPO / "locale" / "de" / "LC_MESSAGES" / "zeile.mo"


def _msgids(text: str) -> set[str]:
    ids: set[str] = set()
    for block in text.split("\n\n"):
        if "msgid_plural" in block:
            continue
        lines = block.split("\n")
        start = next((i for i, ln in enumerate(lines) if ln.startswith("msgid ")), None)
        if start is None:
            continue
        parts = []
        for ln in lines[start:]:
            if ln.startswith("msgstr"):
                break
            m = re.search(r'"(.*)"$', ln)
            parts.append(m.group(1) if m else "")
        text = "".join(parts).encode().decode("unicode_escape").encode("latin-1")
        if text:
            ids.add(text.decode("utf-8"))
    return ids


def _pot_msgids() -> set[str]:
    return _msgids((REPO / "po" / "zeile.pot").read_text(encoding="utf-8"))


def test_compiled_catalogue_translates_every_template_string() -> None:
    with _MO.open("rb") as fh:
        catalogue = gettext.GNUTranslations(fh)._catalog  # type: ignore[attr-defined]
    missing = sorted(i for i in _pot_msgids() if not catalogue.get(i))
    assert not missing, f"no German translation for: {missing}"


def test_template_is_current() -> None:
    """po/zeile.pot lists every string the code marks with _() or _n()."""
    if shutil.which("xgettext") is None:
        pytest.skip("xgettext (gettext) not installed")
    result = subprocess.run(
        [
            "xgettext",
            "--from-code=UTF-8",
            "-L",
            "Python",
            "--keyword=_n:1,2",
            "-o",
            "-",
            *sorted(p.name for p in REPO.glob("*.py") if p.name not in ("conftest.py",)),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    found = _msgids(result.stdout)
    assert found <= _pot_msgids(), sorted(found - _pot_msgids())
