#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Headless check that a pathological document no longer freezes the window (#40).

Run inside a headless wlroots compositor (see tests/test_headless_gui.py):

    WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 \
        cage -d python3 tests/headless_render.py

Opens 500 KB of <div> lines (about 18 s of rendering on the reference machine,
32 s before the fix) and, while the worker renders, ticks a 20 ms GLib timeout on
the main loop. The window counts as responsive when no tick arrives more than
200 ms late; the rendering hint must show during the wait and the final page
must reach the WebView.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")

from gi.repository import GLib, WebKit  # noqa: E402

import zeile  # noqa: E402
from zeile import ZeileApp  # noqa: E402

TICK_MS = 20
MAX_GAP_MS = 200
DOC_LINES = 38000  # 13 bytes each: about 494 KB

results: list[tuple[str, bool, str]] = []


def check(tag: str, ok: bool, detail: str = "") -> None:
    results.append((tag, ok, detail))


def run() -> None:
    with tempfile.TemporaryDirectory(prefix="zeile-render-") as td:
        tmp = Path(td)
        md = tmp / "big.md"
        md.write_text("<div>x</div>\n" * DOC_LINES, encoding="utf-8")
        settings_path = tmp / "settings.json"
        app = ZeileApp(
            md,
            enable_mermaid=False,
            debug=False,
            settings={"theme": "auto", "body_font": "system", "code_font": "system"},
            settings_path=settings_path,
            launch_sequence=False,
        )

        def on_activate(a) -> None:
            started = time.monotonic()
            win = zeile.Viewer(
                a,
                md,
                enable_mermaid=False,
                debug=False,
                theme_id="auto",
                body_font_id="system",
                code_font_id="system",
                settings_path=settings_path,
            )
            win.present()
            state = {"last": time.monotonic(), "gap": 0.0, "ticks": 0, "hint": False}
            state["done"] = False

            def tick() -> bool:
                now = time.monotonic()
                state["gap"] = max(state["gap"], (now - state["last"]) * 1000 - TICK_MS)
                state["last"] = now
                state["ticks"] += 1
                state["hint"] = state["hint"] or win._rendering_hint.get_visible()
                return not state["done"]

            GLib.timeout_add(TICK_MS, tick)

            def finish(count: str) -> None:
                state["done"] = True
                elapsed = time.monotonic() - started
                check(
                    "main-loop-responsive-while-rendering",
                    state["gap"] < MAX_GAP_MS and state["ticks"] > 100,
                    f"max tick delay {state['gap']:.0f} ms over {state['ticks']} ticks "
                    f"in {elapsed:.1f} s",
                )
                check("rendering-hint-shown", state["hint"])
                check(
                    "rendering-hint-hidden-after",
                    not win._rendering_hint.get_visible(),
                )
                check("final-page-present", count == str(DOC_LINES), f"divs={count}")
                app.quit()

            def on_load(_wv, event) -> None:
                if event != WebKit.LoadEvent.FINISHED or state["done"]:
                    return

                def got(src, res, _u) -> None:
                    try:
                        finish(src.evaluate_javascript_finish(res).to_string())
                    except Exception as exc:  # noqa: BLE001
                        finish(f"ERR {exc}")

                win.webview.evaluate_javascript(
                    "document.querySelectorAll('article div').length",
                    -1,
                    None,
                    None,
                    None,
                    got,
                    None,
                )

            win.webview.connect("load-changed", on_load)

            def give_up() -> bool:
                if not state["done"]:
                    finish("timeout")
                return GLib.SOURCE_REMOVE

            GLib.timeout_add_seconds(120, give_up)

        app.connect("activate", on_activate)
        app.run([])


def main() -> int:
    run()
    for tag, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'} {tag}  {detail}")
    failed = [r for r in results if not r[1]]
    expected = 4
    if len(results) != expected:
        print(f"FAIL expected {expected} checks, got {len(results)}")
        return 1
    print(f"==== {len(results) - len(failed)}/{len(results)} passed ====")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
