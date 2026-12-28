#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Headless check of link navigation against the real WebKit view (#41).

Run inside a headless wlroots compositor (see tests/test_headless_gui.py):

    WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 \
        cage -d python3 tests/headless_navigation.py

Proves, with a real WebView and not a stub, that a link to the open document
(plain, or with a query) re-renders instead of loading the raw markdown, that a
fragment link scrolls in place, and that another document starts at the top.
"""

from __future__ import annotations

import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")

from gi.repository import GLib  # noqa: E402

import zeile  # noqa: E402
from zeile import ZeileApp  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(tag: str, ok: bool, detail: str = "") -> None:
    results.append((tag, ok, detail))


def run() -> None:
    with tempfile.TemporaryDirectory(prefix="zeile-nav-") as td:
        tmp = Path(td)
        md = tmp / "doc.md"
        filler = "\n\n".join(f"paragraph {i}" for i in range(160))
        md.write_text(
            "# Top\n\n[self](doc.md) [query](doc.md?x=1) [frag](#end) "
            f"[other](other.md)\n\n{filler}\n\n## End\n\nbye\n",
            encoding="utf-8",
        )
        (tmp / "other.md").write_text("# Other\n\nshort\n", encoding="utf-8")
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
            # Without this the app opens its own window on top. The compositor then sends
            # this one no frames, and smooth scrolling never moves.
            a.stop_emission_by_name("activate")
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
            wv = win.webview

            def js(expr: str, cb: Callable[[str], None]) -> None:
                def done(src, res, _u) -> None:
                    try:
                        cb(src.evaluate_javascript_finish(res).to_string())
                    except Exception as exc:  # noqa: BLE001
                        cb(f"ERR {exc}")

                wv.evaluate_javascript(expr, -1, None, None, None, done, None)

            def after(ms: int, fn: Callable[[], None]) -> None:
                GLib.timeout_add(ms, lambda: (fn(), False)[1])

            state = (
                "document.querySelector('article h1').childNodes[0].textContent"
                "+'|'+(window.scrollY|0)"
                "+'|'+(document.documentElement.dataset.marker||'')"
            )

            def fields(v: str) -> tuple[str, int, str]:
                head, y, marker = (v.split("|") + ["", ""])[:3]
                return head, int(y or 0) if y.lstrip("-").isdigit() else -1, marker

            def poll(
                ready: Callable[[str, int, str], bool],
                nxt: Callable[[str], None],
                timeout_s: float = 8.0,
            ) -> None:
                """Sample the page until `ready` holds, then hand over the last sample.

                Bounded, so a slow runner only waits longer while a broken navigation
                still ends in a failed check instead of a hang."""
                deadline = time.monotonic() + timeout_s

                def tick() -> None:
                    def got(v: str) -> None:
                        if ready(*fields(v)) or time.monotonic() >= deadline:
                            nxt(v)
                        else:
                            after(100, tick)

                    js(state, got)

                tick()

            def step_self() -> None:
                wv.evaluate_javascript(
                    "window.scrollTo(0, 900)", -1, None, None, None, None, None
                )
                poll(
                    lambda _h, y, _m: y >= 895,
                    lambda _v: click('a[href="doc.md"]', after_self),
                )

            def click(selector: str, nxt: Callable[[], None]) -> None:
                # The marker lives in the DOM: a re-render replaces the document and
                # drops it, a fragment scroll keeps it. A click WebKit ignored would
                # leave heading and scroll position unchanged and still look fine.
                script = (
                    "document.documentElement.dataset.marker='1';"
                    f"document.querySelector('{selector}').click()"
                )
                wv.evaluate_javascript(script, -1, None, None, None, None, None)
                nxt()

            def rerendered(head: str, y: int, marker: str) -> bool:
                return head == "Top" and marker == "" and abs(y - 900) < 5

            def after_self() -> None:
                def got(v: str) -> None:
                    check("self-link-rerenders-and-keeps-scroll", rerendered(*fields(v)), v)
                    click('a[href="doc.md?x=1"]', after_query)

                poll(rerendered, got)

            def after_query() -> None:
                def got(v: str) -> None:
                    check("query-link-rerenders-keeps-scroll", rerendered(*fields(v)), v)
                    wv.evaluate_javascript(
                        "window.scrollTo(0, 0)", -1, None, None, None, None, None
                    )
                    poll(
                        lambda _h, y, _m: y == 0,
                        lambda _v: click('a[href="#end"]', after_frag),
                    )

                poll(rerendered, got)

            def scrolled(head: str, y: int, marker: str) -> bool:
                return head == "Top" and marker == "1" and y > 100

            def after_frag() -> None:
                def got(v: str) -> None:
                    check("fragment-link-scrolls-in-place", scrolled(*fields(v)), v)
                    click('a[href="other.md"]', after_other)

                poll(scrolled, got)

            def after_other() -> None:
                def got(v: str) -> None:
                    head, y, _marker = fields(v)
                    check("other-document-starts-at-top", head == "Other" and y == 0, v)
                    a.quit()

                poll(lambda head, _y, _m: head == "Other", got)

            # the first page is up once its heading is there
            poll(lambda head, _y, _m: head == "Top", lambda _v: step_self(), timeout_s=20.0)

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
