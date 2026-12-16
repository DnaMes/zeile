# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Every script and module carries the licence and copyright lines (#41)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
LINES = (
    "# SPDX-License-Identifier: GPL-3.0-or-later",
    "# Copyright (C) 2026 André Semek (erdlabs)",
)


def _sources() -> list[Path]:
    try:
        out = (
            subprocess.run(
                ["git", "ls-files", "-z", "*.py", "*.sh"],
                cwd=REPO,
                capture_output=True,
                check=True,
            )
            .stdout.decode("utf-8")
            .split("\0")
        )
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [REPO / name for name in out if name]


def test_every_tracked_script_and_module_has_the_two_header_lines() -> None:
    sources = _sources()
    assert sources, "found no sources to check"
    missing = []
    for path in sources:
        lines = path.read_text(encoding="utf-8").splitlines()
        if lines and lines[0].startswith("#!"):
            lines = lines[1:]
        if tuple(lines[:2]) != LINES:
            missing.append(path.relative_to(REPO).as_posix())
    assert not missing, f"missing the SPDX/copyright lines: {missing}"
