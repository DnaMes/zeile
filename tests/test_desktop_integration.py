# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Real window, real webview: only runs where one exists (Windows and macOS runners).

Plan Task 4 step 4. `zeile_desktop.py --self-test` opens the shell, loads a document
with a <script> and a remote <img> against a loopback server that counts requests,
and fails unless no script ran and the server saw nothing. The same flag is the smoke
step of every package job.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(
    sys.platform not in ("win32", "darwin"), reason="needs WebView2 or WKWebView"
)


def test_self_test_passes_in_a_real_webview(tmp_path: Path) -> None:
    pytest.importorskip("webview")
    report = tmp_path / "report.json"
    result = subprocess.run(
        [
            sys.executable,
            str(REPO / "zeile_desktop.py"),
            "--self-test",
            "--self-test-report",
            str(report),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=240,
    )
    print(result.stdout)
    print(result.stderr, file=sys.stderr)
    assert report.exists(), (
        f"no self-test report: exit {result.returncode}\n"
        f"stdout: {result.stdout[-2000:]}\nstderr: {result.stderr[-2000:]}"
    )
    data = json.loads(report.read_text(encoding="utf-8"))
    failed = [r for r in data["results"] if not r["ok"]]
    assert result.returncode == 0 and data["ok"] and not failed, failed
