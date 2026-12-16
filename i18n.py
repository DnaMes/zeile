# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""The one gettext lookup shared by the core modules and the shells.

fallback=True: on a system with no compiled translation for the current
locale (or none at all), _() returns the original English string instead of
raising -- translation is additive, never a hard requirement to run.
ngettext is exposed as _n for plural forms such as the search-bar match count.
"""

from __future__ import annotations

import gettext
import os
import subprocess
import sys
from pathlib import Path


def system_languages() -> list[str] | None:
    """The user's UI languages where the C environment variables say nothing.

    gettext reads LANGUAGE/LC_ALL/LC_MESSAGES/LANG, which a GUI launch on Windows
    or macOS (Start menu, Finder) never sets; without this, the German catalogue
    would never load there. None means "let gettext decide" (Linux, or a shell
    that did set one of them).
    """
    if any(os.environ.get(name) for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")):
        return None
    try:
        if sys.platform == "win32":
            import ctypes
            import locale

            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()  # type: ignore[attr-defined]
            name = locale.windows_locale.get(lang_id)
            return [name] if name else None
        if sys.platform == "darwin":
            out = subprocess.run(
                ["/usr/bin/defaults", "read", "-g", "AppleLanguages"],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            ).stdout
            # ( "de-DE", "en-US" ) -> the first quoted entry
            first = out.split('"')[1] if '"' in out else out.strip("() \n,").split(",")[0]
            return [first.replace("-", "_")] if first else None
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    return None


_translation = gettext.translation(
    "zeile",
    localedir=Path(__file__).resolve().parent / "locale",
    languages=system_languages(),
    fallback=True,
)
_ = _translation.gettext
_n = _translation.ngettext
