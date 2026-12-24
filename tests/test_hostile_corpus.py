# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Hostile documents: nothing outside the allowlist may come out of the pipeline.

The oracle is a real HTML parser over the finished page body, not a string search:
an escaped `onerror=` in text is fine, the same characters as an attribute are not.
The corpus lives in tests/hostile/; the fuzz test splices its pieces at random with a
fixed seed, and runs again with an nh3 that leaves brackets raw in attribute values.
"""

from __future__ import annotations

import os
import random
import re
import threading
import time
from html.parser import HTMLParser
from pathlib import Path

import pytest

import documents
import mermaid_render
import zeile_desktop
from documents import AbortableJob, LatestRenderer, render_body, render_document

CORPUS = sorted((Path(__file__).parent / "hostile").glob("*.md"))

# What zeile itself adds after the sanitizer (copy buttons, disabled mermaid blocks).
_OWN_TAGS = {"svg", "rect", "path"}
_OWN_ATTRIBUTES = {
    "a": {"rel", "title", "aria-label"},
    "div": {"class"},
    "pre": {"class"},
    "input": {"type", "disabled"},
    "svg": {"class", "viewbox", "width", "height", "aria-hidden"},
}
_SHAPE = {"x", "y", "width", "height", "rx", "d", "fill", "stroke", "stroke-width"}
_SHAPE |= {"stroke-linecap", "stroke-linejoin"}


class _Audit(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.problems: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in documents._ALLOWED_TAGS | _OWN_TAGS:
            self.problems.append(f"tag <{tag}>")
        allowed = (
            documents._ALLOWED_ATTRIBUTES.get(tag, set())
            | documents._ALLOWED_ATTRIBUTES.get("*", set())
            | _OWN_ATTRIBUTES.get(tag, set())
            | (_SHAPE if tag in {"rect", "path"} else {"title", "lang"})
        )
        for name, value in attrs:
            if name not in allowed:
                self.problems.append(f"<{tag} {name}={value!r}>")
            if name in {"href", "src"}:
                scheme = re.match(r"\s*([a-z][a-z0-9+.-]*):", value or "", re.I)
                if scheme and scheme.group(1).lower() in {
                    "javascript",
                    "data",
                    "vbscript",
                    "file",
                    "blob",
                }:
                    self.problems.append(f"<{tag} {name}={value!r}>")

    def handle_decl(self, decl: str) -> None:
        self.problems.append(f"declaration {decl!r}")

    def handle_comment(self, data: str) -> None:
        self.problems.append(f"comment {data!r}")


def _problems(body: str) -> list[str]:
    audit = _Audit()
    audit.feed(body)
    audit.close()
    return audit.problems


@pytest.fixture(params=["installed nh3", "nh3 0.2"])
def nh3_flavour(request, monkeypatch):
    """nh3 before 0.3.7 (Debian 13: 0.2.18) does not escape < and > in attribute values."""
    if request.param == "nh3 0.2":
        real = documents.nh3.clean

        def old_clean(*args, **kwargs) -> str:
            return re.sub(
                r"<[^>]*>",  # tags only: quotes in text are no attribute
                lambda m: m.group(0).replace("&lt;", "<").replace("&gt;", ">"),
                real(*args, **kwargs),
            )

        monkeypatch.setattr(documents.nh3, "clean", old_clean)


@pytest.fixture
def fake_svg(monkeypatch):
    """--enable-mermaid without mmdc: an SVG full of quotes, as mmdc writes it."""
    monkeypatch.setattr(
        mermaid_render,
        "render_svg",
        lambda _s, *, dark: '<svg class="m" width="1"><path d="M0 0"/></svg>',
    )


@pytest.mark.parametrize("enable_mermaid", [False, True])
@pytest.mark.parametrize("doc", CORPUS, ids=lambda p: p.stem)
def test_corpus_yields_only_allowed_markup(doc, enable_mermaid, nh3_flavour, fake_svg):
    body, _toc, _codes = render_body(
        doc.read_text(encoding="utf-8"), enable_mermaid=enable_mermaid, dark=False
    )
    assert _problems(body) == []
    assert "zeilemermaid" not in body


@pytest.mark.parametrize("doc", CORPUS, ids=lambda p: p.stem)
def test_corpus_survives_the_desktop_page_rewrite(doc, tmp_path):
    settings = dict(theme="auto", body_font="system", code_font="system")
    page, _codes = zeile_desktop.build_page(doc, settings | {"reading_width": "standard"})
    assert (
        _problems(page.split("<article", 1)[1].split(">", 1)[1].split("</article>")[0])
        == []
    )


def test_fuzzed_mixtures_yield_only_allowed_markup(nh3_flavour, fake_svg):
    """Random splices of the corpus: cuts land inside tags, fences and attributes."""
    rng = random.Random(68)
    texts = [p.read_text(encoding="utf-8") for p in CORPUS]
    glue = ['"', "'", ">", "<", "\n", "\n\n", "```", "```mermaid\n", "<pre>", "</pre>"]
    glue += ["<!--", "-->", '<a title="', "{: ", "\x00", "\x02", "\x03", "&lt;", "    "]
    for round_number in range(250):
        parts = []
        for _ in range(rng.randint(2, 6)):
            text = rng.choice(texts)
            start = rng.randrange(len(text))
            parts += [text[start : start + rng.randint(1, 160)], rng.choice(glue)]
        source = "".join(parts)
        body, _toc, _codes = render_body(source, enable_mermaid=True, dark=False)
        assert _problems(body) == [], f"round {round_number}: {source!r}"


@pytest.mark.parametrize("option", ["pygments_formatter=img", "style=x", "full=True"])
def test_a_fence_cannot_configure_pygments(option):
    source = "```{.python OPTION hl_lines=1}\nx = 1\n```\n"
    body, _toc, codes = render_body(
        source.replace("OPTION", option), enable_mermaid=False, dark=False
    )
    assert codes == ["x = 1\n"] and 'class="hll"' in body


def test_many_mermaid_fences_render_in_linear_time():
    """A search of the whole body per diagram made 8,000 fences take minutes."""
    source = "```mermaid\na\n```\n\n" * 2000
    start = time.monotonic()
    body, _toc, codes = render_body(source, enable_mermaid=False, dark=False)
    assert len(codes) == 2000 and "zeilemermaid" not in body
    assert time.monotonic() - start < 20


def test_smart_quotes_and_dashes_still_work_across_line_breaks():
    body, _toc, _codes = render_body(
        "'a'  \n\"b\" -- c...\n\n- *'d'* it's\n", enable_mermaid=False, dark=False
    )
    text = re.sub(r"<[^>]+>", "", body)
    assert "‘a’" in text and "“b” – c…" in text and "‘d’ it’s" in text


def test_a_render_that_takes_too_long_becomes_an_error_page(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "RENDER_TIMEOUT_SEC", 0.3)
    doc = tmp_path / "slow.md"
    doc.write_text("[a](" * 20000, encoding="utf-8")
    start = time.monotonic()
    result = render_document(doc, enable_mermaid=False, dark=False)
    assert "Cannot render this document" in result.html
    assert result.toc_tokens == [] and result.code_texts == []
    assert time.monotonic() - start < 10


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_named_pipe_is_refused_instead_of_waited_for(tmp_path):
    os.mkfifo(tmp_path / "pipe.md")
    result = render_document(tmp_path / "pipe.md", enable_mermaid=False, dark=False)
    assert "Cannot read file" in result.html


def test_a_superseded_render_is_aborted_and_the_next_one_runs():
    posted: list = []
    ready = threading.Semaphore(0)
    started = threading.Event()
    delivered: list = []

    def work(request: str) -> str:
        started.set()
        while request == "endless":
            pass
        return request

    def post(fn, *args) -> None:
        posted.append((fn, args))
        ready.release()

    renderer = LatestRenderer(work, lambda _req, res: delivered.append(res), post)
    renderer.submit("endless")
    assert started.wait(5)
    renderer.submit("next")
    renderer.submit("last")
    for _ in range(2):
        assert ready.acquire(timeout=10), "the endless render was never aborted"
        fn, args = posted.pop(0)
        fn(*args)
    assert delivered == ["last"] and not renderer.busy


def test_aborting_a_finished_job_does_nothing():
    job = AbortableJob()
    assert job.run(lambda: 1) == 1
    job.abort()
    assert sum(range(10000)) == 49995000  # nothing lands in this thread
    with pytest.raises(TimeoutError):
        job.run(lambda: 1)


def test_inlined_images_of_one_page_share_a_budget(tmp_path, monkeypatch):
    (tmp_path / "a.png").write_bytes(b"x" * 400)
    doc = tmp_path / "doc.md"
    doc.write_text("![a](a.png)\n" * 5, encoding="utf-8")
    monkeypatch.setattr(zeile_desktop, "MAX_INLINE_TOTAL_BYTES", 1000)
    page = zeile_desktop.inline_local_images('<img src="a.png">' * 5, doc)
    assert page.count("data:image/png") == 2


def test_an_image_over_the_budget_does_not_push_out_the_next_one(tmp_path, monkeypatch):
    (tmp_path / "big.png").write_bytes(b"x" * 1001)
    (tmp_path / "a.png").write_bytes(b"x")
    monkeypatch.setattr(zeile_desktop, "MAX_INLINE_TOTAL_BYTES", 1000)
    page = zeile_desktop.inline_local_images(
        '<img src="big.png"><img src="a.png">', tmp_path / "doc.md"
    )
    assert page == '<img src="big.png"><img src="data:image/png;base64,eA==">'


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_an_image_swapped_for_a_special_file_is_not_read(tmp_path):
    os.mkfifo(tmp_path / "pipe.png")
    (tmp_path / "zero.png").symlink_to("/dev/zero")
    (tmp_path / "empty.png").write_bytes(b"")
    store = zeile_desktop.ImageStore()
    for name in ("pipe.png", "zero.png", "empty.png"):  # after the check by name
        assert store.lookup(store.url_for(tmp_path / name, "image/png")) is None


def test_only_regular_files_of_sane_size_stay_as_images(tmp_path):
    (tmp_path / "a b.png").write_bytes(b"x")
    (tmp_path / "empty.png").write_bytes(b"")
    (tmp_path / "dir.png").mkdir()
    keep = ["a%20b.png", "./a%20b.png?x#y", ".\\a b.png", "https://example.org/x.png"]
    drop = ["empty.png", "dir.png", "missing.png", "//localhost/dev/zero", "a%00.png"]
    if Path("/dev/zero").exists():
        (tmp_path / "zero.png").symlink_to("/dev/zero")
        drop += ["/dev/zero", "\\dev\\zero", "%2Fdev%2Fzero", "/dev/ze\tro", " /dev/zero"]
        drop += ["zero.png", "../" * 30 + "dev/zero", "/proc/self/pagemap"]
    for src in keep + drop:
        page = documents.drop_unreadable_images(
            f'<img alt=" src=" src="{src}" title="t">', tmp_path / "doc.md"
        )
        assert (f'src="{src}"' in page) is (src in keep), src
        assert page.startswith('<img alt=" src=" src="') and page.endswith('title="t">')


def test_an_attribute_value_that_looks_like_src_is_not_rewritten(tmp_path):
    (tmp_path / "a.png").write_bytes(b"x")
    page = zeile_desktop.inline_local_images(
        '<img alt=" src=" src="a.png">', tmp_path / "doc.md"
    )
    assert page == '<img alt=" src=" src="data:image/png;base64,eA==">'
