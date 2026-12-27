#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Custom python-markdown preprocessor for ```mermaid fences.

Replaces the old approach: extracting fences from the raw source string
before markdown.convert() saw it, and re-inserting rendered output afterward
by string-replacing a fixed marker like "MDVIEW-MERMAID-0". That had two
confirmed bugs: a fence indented inside a list or blockquote never matched a
regex anchored to column 0, and a document that happened to contain that
literal marker text hijacked a real diagram's slot.

This preprocessor fixes both: it captures the fence's own indentation instead
of assuming column 0, and it never emits the rendered diagram into text that
untrusted markdown source or the HTML sanitizer ever sees. Each diagram gets
a random per-render nonce; the preprocessor stashes the nonce (not the
diagram) via md.htmlStash so the block parser doesn't wrap it in a stray
<p>, and the caller in zeile.py substitutes the real rendered HTML back in
*after* running the sanitizer over the nonce-bearing body. The sanitizer
therefore never has to reason about SVG content at all.
"""

from __future__ import annotations

import bisect
import html
import re
import secrets
import xml.etree.ElementTree as etree

from markdown.extensions import Extension
from markdown.preprocessors import Preprocessor
from markdown.treeprocessors import Treeprocessor

import mermaid_render
from code_lang import guess_code_language

# One line each; no pattern ever spans lines, so none can backtrack across a
# document. `indent` of a mermaid fence is kept so its closing line must match it.
_MERMAID_OPEN_RE = re.compile(r"(?P<indent>[ \t]*)```mermaid[ \t]*")
_MERMAID_CLOSE_RE = re.compile(r"(?P<indent>[ \t]*)```[ \t]*")
# python-markdown's fenced_code, mirrored exactly (FencedBlockPreprocessor.FENCED_BLOCK_RE):
# the fence at column 0, then spaces, then either {attrs} or an optional language and
# hl_lines, and nothing else on the line; closed by the identical string at column 0
# followed by spaces only. A line that merely starts with backticks (inline code such
# as ```x``` text) is no fence there, so it must not hide a mermaid block here.
_OTHER_OPEN_RE = re.compile(
    r"(?P<fence>~{3,}|`{3,})[ ]*"
    r"(?:\{[^\n]*\}|"
    r"(?:[\w#.+-]+[ ]*)?"
    r"(?:hl_lines=(?P<quot>\"|')(?:.*?)(?P=quot)[ ]*)?)"
)
_OTHER_CLOSE_RE = re.compile(r"(?P<fence>~{3,}|`{3,})[ ]*")


# MermaidExtension.resolve(): a nonce in text, or a whole tag (the sanitizer guarantees
# that no attribute value holds a raw bracket).
_NONCE_RE = re.compile(r"zeilemermaid[0-9a-f]{32}")
_NONCE_OR_TAG_RE = re.compile(
    rf"<p>(?P<wrapped>{_NONCE_RE.pattern})</p>|(?P<bare>{_NONCE_RE.pattern})|<[^>]*>"
)


def _index_closers(lines: list[str]) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """Line numbers of every possible closing line, by what a closer must match.

    One pass over the document. Finding "the next closer after line i" is then a
    bisect, so a document full of fences that never close costs O(n log n)
    instead of rescanning to the end for each opener.
    """
    by_indent: dict[str, list[int]] = {}
    by_fence: dict[str, list[int]] = {}
    for number, line in enumerate(lines):
        if m := _MERMAID_CLOSE_RE.fullmatch(line):
            by_indent.setdefault(m.group("indent"), []).append(number)
        if m := _OTHER_CLOSE_RE.fullmatch(line):
            by_fence.setdefault(m.group("fence"), []).append(number)
    return by_indent, by_fence


def _next_after(numbers: list[int] | None, line: int) -> int | None:
    if not numbers:
        return None
    pos = bisect.bisect_right(numbers, line)
    return numbers[pos] if pos < len(numbers) else None


def _dedent(body: str, indent: str) -> str:
    """Strip a fence's own indentation from each line of its body.

    A line that is shorter than the fence's indent (e.g. a blank line) is
    left as-is rather than having leading whitespace stripped from it --
    that would silently reindent content nested inside the diagram source.
    """
    if not indent:
        return body
    return "\n".join(
        line[len(indent) :] if line.startswith(indent) else line
        for line in body.split("\n")
    )


class MermaidPreprocessor(Preprocessor):
    def __init__(self, md, enable_mermaid: bool, dark: bool) -> None:
        super().__init__(md)
        self.enable_mermaid = enable_mermaid
        self.dark = dark
        # nonce -> rendered HTML for this run, consumed by MermaidExtension.resolve()
        self.pending: dict[str, str] = {}
        self.rendered = 0  # diagrams sent to mmdc (or its cache) in this run

    def run(self, lines: list[str]) -> list[str]:
        """Replace each ```mermaid fence with a stashed nonce, line by line.

        Content inside any other fence (``` or ~~~, any length) is skipped, so a
        mermaid fence shown as an example in a longer fence stays code.
        """
        self.pending.clear()
        self.rendered = 0
        closers_by_indent, closers_by_fence = _index_closers(lines)
        out: list[str] = []
        i = 0
        while i < len(lines):
            line = lines[i]
            if m := _MERMAID_OPEN_RE.fullmatch(line):
                indent = m.group("indent")
                end = _next_after(closers_by_indent.get(indent), i)
                if end is not None:
                    body = lines[i + 1 : end]
                    out.append(
                        self._replace(indent, "\n".join(body) + "\n" if body else "")
                    )
                    i = end + 1
                    continue
            elif m := _OTHER_OPEN_RE.fullmatch(line):
                end = _next_after(closers_by_fence.get(m.group("fence")), i)
                if end is not None:
                    out.extend(lines[i : end + 1])
                    i = end + 1
                    continue
            out.append(line)
            i += 1
        return out

    def _replace(self, indent: str, body: str) -> str:
        source = _dedent(body, indent)
        nonce = f"zeilemermaid{secrets.token_hex(16)}"
        self.pending[nonce] = self._render(source)
        return self.md.htmlStash.store(nonce)

    def _render(self, source: str) -> str:
        if not self.enable_mermaid:
            return f"<pre class='mermaid-disabled'>{html.escape(source)}</pre>"
        if self.rendered >= mermaid_render.MAX_DIAGRAMS_PER_DOCUMENT:
            return mermaid_render.error_html("limit", source=source)
        self.rendered += 1
        try:
            svg = mermaid_render.render_svg(source, dark=self.dark)
        except mermaid_render.MermaidRenderError as exc:
            return mermaid_render.error_html(exc.kind, detail=exc.detail, source=source)
        return f"<div class='mermaid-diagram'>{svg}</div>"


class MermaidExtension(Extension):
    def __init__(self, **kwargs) -> None:
        self.config = {
            "enable_mermaid": [False, "Render mermaid fences via mmdc"],
            "dark": [False, "Use dark theme for mermaid diagrams"],
        }
        self.preprocessor: MermaidPreprocessor | None = None
        super().__init__(**kwargs)

    def extendMarkdown(self, md) -> None:
        self.preprocessor = MermaidPreprocessor(
            md, self.getConfig("enable_mermaid"), self.getConfig("dark")
        )
        # `extra`'s fenced_code_block preprocessor also registers at priority
        # 25 -- confirmed empirically that ties go to whichever registered
        # first, which is fenced_code_block since EXTENSIONS lists "extra"
        # before this extension. Must run strictly before it (26) or a
        # ```mermaid fence gets consumed as an ordinary code block first.
        md.preprocessors.register(self.preprocessor, "mermaid", 26)

    def resolve(self, body: str) -> str:
        """Substitute rendered diagrams into `body`, once it has been sanitized.

        Must be called after the sanitizer, not before -- the whole point of
        stashing a nonce instead of the diagram is that the sanitizer never
        sees SVG markup.

        The nonce itself (plain hex, no markup) doesn't look like block-level
        HTML to markdown's paragraph processor, so it usually ends up wrapped
        as `<p>{nonce}</p>` -- confirmed empirically. The fragments here are
        always block-level (<pre>/<div>), so leaving that wrapper in place
        would nest a <div> inside a <p>, which is invalid and gets silently
        "fixed" by the HTML parser at render time. Strip the wrapper when
        present; fall back to a bare substitution for any other context
        (e.g. a fence inside a list item may wrap differently).

        A fence written inside a raw HTML attribute leaves its nonce in the attribute
        value. The fragment's quotes would end that value, so there the nonce is only
        removed (#68). One pass over the body: a search per diagram is quadratic.
        """
        assert self.preprocessor is not None, "extendMarkdown() was not called"
        pending = self.preprocessor.pending
        if not pending:
            return body

        def replace(match: re.Match[str]) -> str:
            nonce = match.group("wrapped") or match.group("bare")
            if nonce:
                return pending.get(nonce, match.group(0))
            return _NONCE_RE.sub("", match.group(0))

        return _NONCE_OR_TAG_RE.sub(replace, body)


class LanguageGuessPreprocessor(Preprocessor):
    """Add a detected language to *unlabeled* fenced code blocks.

    A fence with no info string renders as plain uncoloured code (codehilite
    runs with guess_lang deliberately off -- Pygments' guess_lexer misfires
    badly on short snippets, see code_lang.py). This preprocessor scans
    fences and, for blocks with an empty info string, runs code_lang's
    detector over the body and writes the detected alias into the fence line
    so codehilite highlights the block as if the author had tagged it.

    It mirrors python-markdown's own FENCED_BLOCK_RE acceptance exactly
    (verified against the installed source): opening fence at column 0,
    closing fence the *identical* string (` ```` vs ` ``` ` lengths matter)
    at column 0 with only trailing spaces. A fence shape fenced_code itself
    would not treat as a block (indented, longer/shorter closer, no closer)
    is left completely alone -- rewriting a line fenced_code ignores would
    leak the injected alias into the surrounding paragraph as visible text.
    Labeled fences and ```mermaid fences are never touched either, and the
    scanner jumps past each consumed block, so a code block *containing*
    example fence lines is walked correctly.
    """

    _FENCE_OPEN = re.compile(r"^(?P<fence>[`~]{3,})[ ]*(?P<info>.*?)[ ]*$")

    def __init__(self, md) -> None:
        super().__init__(md)
        # (normalized_lang, raw_body) for each non-mermaid fenced block in order,
        # used by documents.enhance_code_blocks() for optional language badges.
        self.fenced_langs: list[tuple[str, str]] = []

    def run(self, lines: list[str]) -> list[str]:
        self.fenced_langs = []
        out = list(lines)
        n = len(out)
        i = 0
        while i < n:
            m = self._FENCE_OPEN.match(out[i])
            if not m:
                i += 1
                continue
            info = m.group("info").strip()
            fence = m.group("fence")
            # Exact same fence string at column 0, trailing spaces only --
            # precisely what fenced_code's (?P=fence)[ ]*$ requires.
            close_re = re.compile(r"^" + re.escape(fence) + r"[ ]*$")
            j = i + 1
            while j < n and not close_re.match(out[j]):
                j += 1
            if j < n:
                body = "\n".join(out[i + 1 : j])
                lang: str | None = None
                if not info:
                    # fenced_code-recognized block with no language: detect.
                    lang = guess_code_language(body)
                    if lang:
                        out[i] = fence + lang
                else:
                    # Take the first token unless it's a mermaid fence or attribute block.
                    token = info.split()[0]
                    if token.lower() != "mermaid" and not token.startswith("{"):
                        lang = token
                if lang:
                    self.fenced_langs.append((lang.lower(), body))
            # Jump past the whole block either way: labeled blocks need no
            # rewrite, and inner lines must not be re-scanned as opens.
            i = j + 1 if j < n else n
        return out


class LanguageGuessExtension(Extension):
    """Wire LanguageGuessPreprocessor into the markdown pipeline."""

    def extendMarkdown(self, md) -> None:
        pre = LanguageGuessPreprocessor(md)
        # 27: strictly before extra's fenced_code (25) and the mermaid
        # preprocessor (26) -- same ordering constraint MermaidExtension
        # documents; ties go to whichever registered first, so be explicit.
        md.preprocessors.register(pre, "zeile-lang-guess", 27)


GFM_ALERT_RE = re.compile(
    r"^\[!(?P<kind>NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?P<fold>[+-])?[ \t]*"
    r"(?P<title>[^\n]*)(?:\n(?P<rest>.*))?$",
    re.DOTALL | re.IGNORECASE,
)


class GfmAlertTreeprocessor(Treeprocessor):
    """Transform GitHub-Flavored Markdown alert blockquotes into admonitions.

    Matches blockquotes whose paragraphs begin with `[!NOTE]`, `[!TIP]`,
    `[!IMPORTANT]`, `[!WARNING]`, or `[!CAUTION]`. Converts each alert section
    into `<div class="admonition {kind}">` and prepends an admonition title
    (`<p class="admonition-title">Title</p>`).

    Optional Obsidian-style fold markers (`[!NOTE]+` expanded, `[!NOTE]-`
    collapsed) emit `<details class="admonition {kind}">` with a
    `<summary class="admonition-title">` so callouts collapse with zero JS.

    Handles adjacent alerts and mixed blockquote/alert sections by splitting
    them into distinct sibling blocks in their parent container.

    Runs at priority 25 (before `inline` at 20), so inline markup in the body
    and title is parsed naturally afterwards and the first paragraph's text has
    not yet been partitioned into child elements.
    """

    def run(self, root: etree.Element) -> None:
        self._process_element(root)

    def _process_element(self, parent: etree.Element) -> None:
        new_children: list[etree.Element] = []
        for child in parent:
            if child.tag == "blockquote":
                sub_blocks = self._split_blockquote(child)
                for sb in sub_blocks:
                    self._process_element(sb)
                new_children.extend(sub_blocks)
            else:
                self._process_element(child)
                new_children.append(child)
        parent[:] = new_children

    def _split_blockquote(self, bq: etree.Element) -> list[etree.Element]:
        has_alert = any(c.tag == "p" and c.text and GFM_ALERT_RE.match(c.text) for c in bq)
        if not has_alert:
            return [bq]

        blocks: list[etree.Element] = []
        current_block: etree.Element | None = None

        for c in bq:
            m = GFM_ALERT_RE.match(c.text) if (c.tag == "p" and c.text) else None
            if m:
                kind = m.group("kind").lower()
                fold = m.group("fold")
                custom_title = m.group("title").strip()
                rest = m.group("rest")
                title = custom_title if custom_title else kind.capitalize()

                if fold:
                    attrs = {"class": f"admonition {kind}"}
                    if fold == "+":
                        attrs["open"] = "open"
                    current_block = etree.Element("details", attrs)
                    title_el = etree.Element("summary", {"class": "admonition-title"})
                else:
                    current_block = etree.Element("div", {"class": f"admonition {kind}"})
                    title_el = etree.Element("p", {"class": "admonition-title"})
                title_el.text = title
                current_block.append(title_el)

                if rest is not None and rest.strip():
                    c.text = rest.lstrip("\n")
                    current_block.append(c)
                blocks.append(current_block)
            else:
                if current_block is not None:
                    current_block.append(c)
                else:
                    if not blocks or blocks[-1].tag != "blockquote":
                        current_block = etree.Element("blockquote")
                        blocks.append(current_block)
                    else:
                        current_block = blocks[-1]
                    current_block.append(c)

        return blocks


class GfmAlertExtension(Extension):
    """Wire GfmAlertTreeprocessor into the markdown pipeline."""

    def extendMarkdown(self, md) -> None:
        md.treeprocessors.register(GfmAlertTreeprocessor(md), "zeile-gfm-alerts", 25)
