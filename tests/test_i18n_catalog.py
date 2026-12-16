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

Entry = tuple[str, str | None]  # (msgid, msgid_plural)


def _unquote(lines: list[str]) -> str:
    parts = [m.group(1) for ln in lines if (m := re.search(r'"(.*)"$', ln))]
    return (
        "".join(parts).encode().decode("unicode_escape").encode("latin-1").decode("utf-8")
    )


def _entries(text: str) -> set[Entry]:
    """Every (msgid, msgid_plural) in a .po/.pot text, plural entries included."""
    found: set[Entry] = set()
    for block in text.split("\n\n"):
        lines = [ln for ln in block.split("\n") if not ln.startswith("#")]
        ids: list[str] = []
        plurals: list[str] = []
        current = None
        for ln in lines:
            if ln.startswith("msgid_plural "):
                current = plurals
            elif ln.startswith("msgid "):
                current = ids
            elif ln.startswith("msgstr"):
                current = None
            if current is not None:
                current.append(ln)
        msgid = _unquote(ids)
        if msgid:
            found.add((msgid, _unquote(plurals) if plurals else None))
    return found


def _pot_entries() -> set[Entry]:
    return _entries((REPO / "po" / "zeile.pot").read_text(encoding="utf-8"))


def test_the_parser_sees_the_plural_entries() -> None:
    assert ("%d match", "%d matches") in _pot_entries()


def test_compiled_catalogue_translates_every_template_string() -> None:
    with _MO.open("rb") as fh:
        catalogue = gettext.GNUTranslations(fh)._catalog  # type: ignore[attr-defined]
    missing = []
    for msgid, plural in sorted(_pot_entries()):
        keys = [msgid] if plural is None else [(msgid, 0), (msgid, 1)]  # German: 2 forms
        missing += [k for k in keys if not catalogue.get(k)]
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
            *sorted(p.name for p in REPO.glob("*.py") if p.name != "conftest.py"),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    found = _entries(result.stdout)
    assert found <= _pot_entries(), sorted(found - _pot_entries())
