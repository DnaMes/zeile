#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Headless check of the PDF export and the print dialog (#71, #2).

Run inside a headless wlroots compositor (see tests/test_headless_gui.py). CUPS
is pointed at a dead address, so nothing can reach a real printer: the export
must still find GTK's own file printer, in the language of the session.
"""

from __future__ import annotations

import os

os.environ["CUPS_SERVER"] = "127.0.0.1:1"

import sys  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")

from gi.repository import GLib, Gtk  # noqa: E402

import zeile  # noqa: E402

results: list[tuple[str, bool]] = []


def run() -> None:
    with tempfile.TemporaryDirectory(prefix="zeile-print-") as td:
        tmp = Path(td)
        md = tmp / "Prüf Datei.md"
        md.write_text("# Überschrift\n\nText.\n", encoding="utf-8")
        target = tmp / "Prüf Datei.pdf"
        settings = {"theme": "auto", "body_font": "system", "code_font": "system"}
        app = zeile.ZeileApp(
            md,
            enable_mermaid=False,
            debug=False,
            settings=settings,
            settings_path=tmp / "settings.json",
            launch_sequence=False,
        )

        def export() -> bool:
            app.get_windows()[0].view.export_pdf(target.as_uri())
            GLib.timeout_add(3000, after_export)
            return False

        def after_export() -> bool:
            written = target.is_file() and target.read_bytes()[:5] == b"%PDF-"
            results.append(("pdf-written", written))
            GLib.timeout_add(1500, after_dialog)  # before the call: the dialog blocks
            app.get_windows()[0]._print_dialog()
            app.quit()
            return False

        def after_dialog() -> bool:
            dialogs = [
                w for w in Gtk.Window.list_toplevels() if "Print" in type(w).__name__
            ]
            results.append(("print-dialog", bool(dialogs)))
            for dialog in dialogs:
                dialog.close()
            return False

        app.connect_after("activate", lambda _a: GLib.timeout_add(3000, export) and None)
        app.run([])


if not zeile.print_backends_available():
    print("SKIP: this GTK4 has no print backends")
    sys.exit(0)
run()
for tag, ok in results:
    print(f"{'PASS' if ok else 'FAIL'} {tag}")
sys.exit(0 if len(results) == 2 and all(ok for _, ok in results) else 1)
