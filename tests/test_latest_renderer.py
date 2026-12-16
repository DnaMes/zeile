# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""LatestRenderer: stale results are dropped, bursts collapse into one follow-up,
and an oversized or unreadable file becomes an error page instead of a render."""

import threading

import documents
from documents import LatestRenderer, render_document


class _UiQueue:
    """Stands in for GLib.idle_add: callables a worker posts wait for drain()."""

    def __init__(self) -> None:
        self.items: list[tuple] = []
        self.posted = threading.Semaphore(0)

    def post(self, fn, *args) -> None:
        self.items.append((fn, args))
        self.posted.release()

    def run_next(self) -> None:
        assert self.posted.acquire(timeout=5), "worker never posted a result"
        fn, args = self.items.pop(0)
        fn(*args)


def _renderer(gates: dict[str, threading.Event], started: list[str]):
    ui = _UiQueue()
    delivered: list[tuple[str, str]] = []

    def work(request: str) -> str:
        started.append(request)
        assert gates[request].wait(5)
        return request.upper()

    renderer = LatestRenderer(work, lambda req, res: delivered.append((req, res)), ui.post)
    return renderer, ui, delivered


def test_stale_result_is_dropped_and_only_the_latest_is_delivered():
    gates = {"a": threading.Event(), "b": threading.Event()}
    started: list[str] = []
    renderer, ui, delivered = _renderer(gates, started)

    renderer.submit("a")  # starts a worker
    renderer.submit("b")  # arrives while "a" is rendering
    gates["a"].set()
    ui.run_next()  # "a" finishes: stale, must not be delivered
    assert delivered == []
    gates["b"].set()
    ui.run_next()
    assert delivered == [("b", "B")]
    assert not renderer.busy


def test_a_burst_of_requests_runs_at_most_one_follow_up_render():
    gates = {name: threading.Event() for name in "abcd"}
    started: list[str] = []
    renderer, ui, delivered = _renderer(gates, started)

    for name in "abcd":
        renderer.submit(name)
    for gate in gates.values():
        gate.set()
    ui.run_next()  # "a" (stale)
    ui.run_next()  # "d", the newest
    assert started == ["a", "d"]  # "b" and "c" never rendered
    assert delivered == [("d", "D")]


def test_the_newest_result_is_delivered_when_nothing_newer_arrived():
    gates = {"a": threading.Event()}
    gates["a"].set()
    renderer, ui, delivered = _renderer(gates, [])
    renderer.submit("a")
    ui.run_next()
    assert delivered == [("a", "A")]


def test_a_failing_worker_does_not_wedge_the_renderer():
    ui = _UiQueue()
    delivered: list = []

    def work(request: str) -> str:
        if request == "bad":
            raise RuntimeError("boom")
        return request

    renderer = LatestRenderer(work, lambda req, res: delivered.append(res), ui.post)
    renderer.submit("bad")
    ui.run_next()
    assert delivered == [] and not renderer.busy
    renderer.submit("ok")
    ui.run_next()
    assert delivered == ["ok"]


def test_an_oversized_file_is_refused_with_a_message(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "MAX_DOCUMENT_BYTES", 100)
    big = tmp_path / "big.md"
    big.write_text("x" * 101, encoding="utf-8")
    result = render_document(big, enable_mermaid=False, dark=False)
    assert "File too large" in result.html
    assert "xxxx" not in result.html and result.text == ""

    ok = tmp_path / "ok.md"
    ok.write_text("# Hi\n", encoding="utf-8")
    assert "<h1" in render_document(ok, enable_mermaid=False, dark=False).html


def test_statistics_stay_fast_on_a_bracket_flood():
    """An unbounded `[^]]+` made this 16 s for 50,000 brackets; `re` holds the GIL."""
    import time

    start = time.monotonic()
    documents.compute_document_stats("[a" * 50000 + "<" * 50000)
    assert time.monotonic() - start < 2


def test_statistics_stay_fast_on_a_run_of_blank_lines():
    import time

    start = time.monotonic()
    documents.compute_document_stats("\n" * 300000 + "   \n" * 100000)
    assert time.monotonic() - start < 2


def test_statistics_stay_fast_on_a_run_of_unmatched_brackets():
    """Each stray "[" used to scan 200 characters: 500 KB of them held the GIL for ~2 s."""
    import time

    start = time.monotonic()
    documents.compute_document_stats("[" * 1_000_000)
    documents.compute_document_stats("[\n" * 500_000)
    assert time.monotonic() - start < 1


def test_a_worker_that_raised_is_reported_for_the_newest_request_only():
    gates = {"a": threading.Event(), "b": threading.Event()}
    ui, failed = _UiQueue(), []

    def work(request: str) -> str:
        assert gates[request].wait(5)
        raise RuntimeError(request)

    renderer = LatestRenderer(
        work, lambda *_: None, ui.post, lambda req, exc: failed.append((req, str(exc)))
    )
    renderer.submit("a")
    renderer.submit("b")  # supersedes "a", which then fails unreported
    gates["a"].set()
    ui.run_next()
    assert failed == []
    gates["b"].set()
    ui.run_next()
    assert failed == [("b", "b")]
    assert not renderer.busy


def test_invalidate_drops_the_running_and_the_queued_render():
    gates = {"a": threading.Event(), "b": threading.Event()}
    started: list[str] = []
    renderer, ui, delivered = _renderer(gates, started)
    renderer.submit("a")
    renderer.submit("b")  # queued behind "a"
    renderer.invalidate()  # e.g. the user navigated to another document
    gates["a"].set()
    ui.run_next()
    assert delivered == [] and started == ["a"] and not renderer.busy


def test_crlf_files_keep_their_frontmatter_stripped(tmp_path):
    doc = tmp_path / "crlf.md"
    doc.write_bytes(b"---\r\ntitle: x\r\n---\r\n# Hi\r\n")
    result = render_document(doc, enable_mermaid=False, dark=False)
    assert "title: x" not in result.html and "\r" not in result.text
