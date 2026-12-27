# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Markdown to HTML: the platform-neutral heart of zeile.

Nothing in here imports a GUI toolkit, so the same document a Linux WebKitGTK
window renders is the one a Windows WebView2 or macOS WKWebView window
renders, and the whole pipeline is testable without a display.

Three independent layers keep a document from doing anything but being read:

1. the nh3 sanitizer allowlist below strips <script>, on* handlers and
   javascript:/data: URLs outright,
2. the document carries its own Content-Security-Policy (CSP below), which
   every engine enforces -- including a WebView whose scripting setting a
   future upgrade might get wrong,
3. each shell additionally turns document script off in the webview itself
   where the platform exposes such a setting.

Layer 3 is platform-specific and can regress silently with a toolkit upgrade;
layers 1 and 2 cannot, which is why they live here.
"""

from __future__ import annotations

import ctypes
import functools
import html
import math
import re
import stat
import sys
import threading
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

import markdown
import nh3

import mermaid_render
from i18n import _
from markdown_ext import (
    GfmAlertExtension,
    LanguageGuessExtension,
    MermaidExtension,
)
from preferences import (
    _coerce_font,
    _coerce_reading_width,
    _coerce_theme,
    is_theme_dark,
)

EXTENSIONS = [
    "extra",  # tables, fenced_code, footnotes, def_list, abbr, attr_list
    "admonition",
    "codehilite",
    "sane_lists",
    "smarty",
    "toc",
    "pymdownx.tasklist",
    "pymdownx.mark",
    "pymdownx.caret",
    "pymdownx.tilde",
]

EXTENSION_CONFIGS = {
    "codehilite": {"guess_lang": False, "noclasses": False},
    "toc": {"permalink": "#", "permalink_title": _("Link to this section")},
    "pymdownx.tasklist": {"custom_checkbox": False},
}


# A YAML frontmatter block, stripped before conversion -- python-markdown has
# no opinion on frontmatter, so left alone it renders as a literal <hr> plus
# a paragraph of raw "key: value" text, confirmed broken. Anchored to the
# very start of the document; the closing "---" must be alone on its own
# line, same shape most static-site generators use.
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
# A document may also open with a thematic break ("---") and use another one
# later; that pair is not frontmatter (#24). Without a YAML parser the block
# counts as frontmatter only when its first line (after any comments) is a
# "key:" line and every
# other non-blank line is a key, a list item, an indented continuation or a
# comment.
_YAML_KEY_RE = re.compile(r"[^\s#-][^:]*:(?:\s|$)")
_YAML_OTHER_RE = re.compile(r"\s|-(?:\s|$)|#")
_MAX_FRONTMATTER_ENTRIES = 12
_MAX_FRONTMATTER_LIST_ITEMS = 20
_MAX_FRONTMATTER_VALUE_CHARS = 200


def _split_frontmatter(text: str) -> tuple[str | None, str]:
    """Return `(raw_yaml_block, remaining_text)` if `text` starts with YAML frontmatter."""
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return None, text
    raw = match.group(1)
    lines = raw.split("\n")
    while lines and lines[0].startswith("#"):  # leading YAML comments
        lines = lines[1:]
    if not lines or not _YAML_KEY_RE.match(lines[0]):
        return None, text
    for line in lines[1:]:
        if line.strip() and not (_YAML_KEY_RE.match(line) or _YAML_OTHER_RE.match(line)):
            return None, text
    return raw, text[match.end() :]


def _strip_frontmatter(text: str) -> str:
    return _split_frontmatter(text)[1]


def _parse_frontmatter_entries(raw: str) -> list[tuple[str, str | list[str]]]:
    """Parse simple scalar and list YAML frontmatter entries without external deps."""
    entries: list[tuple[str, str | list[str]]] = []
    current_key: str | None = None
    current_list: list[str] | None = None

    def _clean_scalar(val: str) -> str:
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        return val[:_MAX_FRONTMATTER_VALUE_CHARS]

    def _flush() -> None:
        nonlocal current_key, current_list
        if current_key is not None and current_list is not None:
            entries.append((current_key, current_list))
        current_key = None
        current_list = None

    for line in raw.split("\n"):
        if len(entries) >= _MAX_FRONTMATTER_ENTRIES:
            break
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if current_list is not None and stripped.startswith("- "):
            if len(current_list) < _MAX_FRONTMATTER_LIST_ITEMS:
                item = _clean_scalar(stripped[2:])
                if item:
                    current_list.append(item)
            continue
        if not line[0].isspace() and ":" in line:
            _flush()
            key, _, rest = line.partition(":")
            key = key.strip()[:60]
            if not key:
                continue
            rest = rest.strip()
            if not rest:
                current_key = key
                current_list = []
            elif rest.startswith("[") and rest.endswith("]"):
                items = [
                    _clean_scalar(part)
                    for part in rest[1:-1].split(",")
                    if _clean_scalar(part)
                ][:_MAX_FRONTMATTER_LIST_ITEMS]
                if items:
                    entries.append((key, items))
            else:
                entries.append((key, _clean_scalar(rest)))
    _flush()
    return entries[:_MAX_FRONTMATTER_ENTRIES]


def _render_frontmatter_card(entries: list[tuple[str, str | list[str]]]) -> str:
    """Render parsed frontmatter as a static, escaped metadata card (post-sanitizer)."""
    if not entries:
        return ""
    rows: list[str] = []
    for key, value in entries:
        esc_key = html.escape(key)
        if isinstance(value, list):
            if not value:
                continue
            pills = "".join(
                f'<span class="frontmatter-tag">{html.escape(item)}</span>'
                for item in value
            )
            esc_val = f'<span class="frontmatter-tags">{pills}</span>'
        else:
            if not value:
                continue
            esc_val = html.escape(value)
        rows.append(
            f'<dt class="frontmatter-key">{esc_key}</dt>'
            f'<dd class="frontmatter-value">{esc_val}</dd>'
        )
    if not rows:
        return ""
    return (
        '<aside class="frontmatter-card" aria-label="Metadata">'
        f'<dl class="frontmatter-grid">{"".join(rows)}</dl></aside>'
    )


def _visible_text(text: str) -> str:
    """Extract visible document text for reading statistics.

    Strips frontmatter, link URLs (keeping visible anchor text), image definitions,
    HTML tags, reference-style links, and bare URLs so only readable words are counted.
    """
    clean = _strip_frontmatter(text)
    # Every span is length-bounded: an unbounded `[^\]]+` retried from each of
    # 50,000 stray "[" is quadratic, and `re` holds the GIL for the whole call, so
    # even a worker thread would freeze the window (#40). A span never contains
    # another "[": a run of them then fails at once instead of scanning 200
    # characters from each (#60); a nested "[a [b](u)](v)" is counted as the inner link.
    clean = re.sub(r"^[ \t]*\[[^\[\]]{1,200}\]:[ \t]*\S+.*$", "", clean, flags=re.MULTILINE)
    clean = re.sub(r"!\[([^\[\]]{0,200})\]\([^)]{1,1000}\)", "", clean)
    clean = re.sub(r"!\[([^\[\]]{0,200})\]\[[^\[\]]{0,200}\]", "", clean)
    clean = re.sub(r"\[([^\[\]]{1,200})\]\([^)]{1,1000}\)", r"\1", clean)
    clean = re.sub(r"\[([^\[\]]{1,200})\]\[[^\[\]]{0,200}\]", r"\1", clean)
    clean = re.sub(r"<[^>]{1,200}>", " ", clean)
    clean = re.sub(r"https?://\S+", "", clean)
    return clean


@dataclass(frozen=True)
class DocumentStats:
    words: int
    chars: int
    reading_time_minutes: int


def compute_document_stats(text: str) -> DocumentStats:
    """Compute word count, character count, and estimated reading time.

    Frontmatter, link destinations, images, and markup are stripped prior to counting.
    Words are counted via Unicode word tokens. Estimated reading time assumes
    standard 200 WPM silent reading speed.
    """
    visible = _visible_text(text)
    words = len(re.findall(r"\b\w+\b", visible))
    chars = len(visible)
    reading_time = max(1, math.ceil(words / 200)) if words > 0 else 0
    return DocumentStats(words=words, chars=chars, reading_time_minutes=reading_time)


# No script-src entry: enable-javascript-markup=False (set on the WebView
# below) already prevents any document <script> from running, and nh3 (see
# sanitize_html()) strips <script> tags outright regardless. This CSP layer
# exists for the non-script vector that needs no script at all -- an
# `<img src=http://tracker/pixel>` beacon -- which img-src 'self' kills.
# base-uri and form-action do not fall back to default-src, so they are
# closed explicitly in case the sanitizer ever lets <base> or <form> through.
# style-src allows inline <style> since we own all page styling ourselves
# and inject it as a literal <style> block below.
_CSP = (
    "default-src 'none'; img-src 'self' data:; font-src 'self' data:; "
    "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
)

# nh3's own defaults strip `class`/`id` from most tags. Used as-is that
# silently breaks codehilite's <span class="k"> (colourless syntax
# highlighting), every heading id (kills TOC anchors), and footnote id/href
# pairs -- confirmed empirically before wiring this in. Mermaid diagrams are
# deliberately NOT special-cased here: they never reach the sanitizer as SVG
# markup at all (see markdown_ext.MermaidExtension's nonce mechanism), so
# this allowlist stays exactly as narrow as the plain-markdown features
# above actually need.
_ALLOWED_TAGS = nh3.ALLOWED_TAGS | {"input"}
_ALLOWED_ATTRIBUTES = {
    **nh3.ALLOWED_ATTRIBUTES,
    "abbr": {"title"},
    "h1": {"id"},
    "h2": {"id"},
    "h3": {"id"},
    "h4": {"id"},
    "h5": {"id"},
    "h6": {"id"},
    "span": {"class"},
    "code": {"class"},
    "pre": {"class"},
    "div": {"class"},
    "p": {"class"},
    "ul": {"class"},
    "li": {"id", "class"},
    "sup": {"id"},
    "a": {"id", "href", "class", "name"},
    "details": {"open", "class"},
    "summary": {"class"},
    # pymdownx.tasklist checkboxes. `type` and `disabled` are forced by
    # _FORCED_ATTRIBUTES below, so only `checked` is taken from the document.
    "input": {"checked"},
}

# Every <input> that survives becomes a read-only checkbox: a document's raw
# HTML must not put a text, password or file field into the viewer (#25).
# `disabled` is load-bearing (without it a click would try to toggle state
# nothing persists).
_FORCED_ATTRIBUTES = {"input": {"type": "checkbox", "disabled": ""}}


# A tag as nh3 serialises it: every attribute value is double-quoted, a `<` in text is
# always escaped.
_TAG_RE = re.compile(r'<[^<>"]*(?:"[^"]*"[^<>"]*)*>')
_QUOTED_RE = re.compile(r'"[^"]*"')


def _escape_attribute_brackets(tag: re.Match[str]) -> str:
    """Escape `<` and `>` inside a tag's attribute values.

    nh3 before 0.3.7 (Debian 13 ships 0.2.18) leaves them raw, which is valid HTML, but
    everything after the sanitizer finds tags by their brackets: a `<pre>` in a title
    would be taken for a code block, and the quotes in the markup wrapped around it
    would end the attribute and turn the rest of its value into live HTML (#68).
    """
    text = tag.group(0)
    if "<" not in text[1:] and ">" not in text[:-1]:
        return text
    return _QUOTED_RE.sub(
        lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"), text
    )


def sanitize_html(body: str) -> str:
    """Strip everything nh3.clean() doesn't explicitly allow.

    Runs on markdown's converted output, which includes not just markdown
    syntax but any raw HTML a .md source embeds directly (the `extra`
    bundle's html passthrough) -- <script>, on* handlers, javascript:/data:
    URLs, <iframe>/<object>/<embed>, meta-refresh and <style> blocks are all
    removed here, verified empirically against nh3's actual default+override
    behaviour rather than assumed from its docs.
    """
    clean = nh3.clean(
        body,
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        set_tag_attribute_values=_FORCED_ATTRIBUTES,
    )
    return _TAG_RE.sub(_escape_attribute_brackets, clean)


# Code blocks are <pre>...</pre> (codehilite wraps some in a .codehilite
# div, plain/indented ones are bare). Non-greedy so each block maps to one
# match; a <pre> can never nest inside another in valid HTML.
# Line-number gutters (<td class="linenos">...</td>) are matched first so
# `enhance_code_blocks` skips them and never attaches a copy button to row numbers.
_PRE_BLOCK_RE = re.compile(
    r'<td class="linenos">.*?</td>|(?P<pre><pre\b[^>]*>.*?</pre>)', re.S
)
_SAFE_LANG_RE = re.compile(r"^[a-zA-Z0-9_+#.-]{1,32}$")

# Copy affordance for code blocks. The button is an <a> with a zeile-copy:
# URI, NOT a <button> with JS: document JavaScript is structurally disabled
# (enable_javascript-markup=False), so an in-page click handler could never
# run. Clicking the link fires decide-policy instead (a navigation attempt
# is pure HTML, no script involved), where the scheme is intercepted and
# the block's plain text -- captured here at render time -- is put on the
# GTK clipboard. The markup is injected *after* sanitize_html() (the same
# post-sanitizer pattern MermaidExtension.resolve uses) and contains only
# our own static strings plus an int index, so it widens the sanitizer's
# attack surface by nothing. A hostile .md embedding its own zeile-copy:
# link can at worst copy a block of its own content.
_COPY_ICONS = (
    '<svg class="ic ic-copy" viewBox="0 0 16 16" width="14" height="14"'
    ' aria-hidden="true"><rect x="5.5" y="5.5" width="8.5" height="8.5" rx="1.6"'
    ' fill="none" stroke="currentColor" stroke-width="1.4"/>'
    '<path d="M10.5 5.5V3.9A1.4 1.4 0 0 0 9.1 2.5H3.9A1.4 1.4 0 0 0 2.5 3.9'
    'v5.2a1.4 1.4 0 0 0 1.4 1.4h1.6" fill="none" stroke="currentColor"'
    ' stroke-width="1.4"/></svg>'
    '<svg class="ic ic-check" viewBox="0 0 16 16" width="14" height="14"'
    ' aria-hidden="true"><path d="M3 8.5 6.5 12 13 4.5" fill="none"'
    ' stroke="currentColor" stroke-width="1.8" stroke-linecap="round"'
    ' stroke-linejoin="round"/></svg>'
)


# <details>/<summary> are the one pair of allowed tags that hide text on screen. In a
# code block that would make the copy button copy more than the reader can see (#41),
# so their tags go and their content stays, visible. The sanitizer has already
# lower-cased the tags and dropped their attributes.
_DISCLOSURE_TAG_RE = re.compile(r"</?(?:details|summary)>")
_BR_RE = re.compile(r"<br\s*/?>")


def _pre_plain_text(pre_html: str) -> str:
    """Plain text content of a rendered <pre> block (tags stripped, <br> as a
    newline, entities unescaped). The input came out of the sanitizer, so no raw
    unescaped '<' can hide in a text node."""
    return html.unescape(re.sub(r"<[^>]+>", "", _BR_RE.sub("\n", pre_html)))


def enhance_code_blocks(
    body: str,
    langs: list[str | None] | None = None,
    fenced_langs: list[tuple[str, str]] | None = None,
) -> tuple[str, list[str]]:
    """Wrap every <pre> block with a copy affordance and optional language badge.

    Returns (new_body, plain_texts): plain_texts[i] is what clicking the
    i-th block's copy link puts on the clipboard, in document order.
    """
    texts: list[str] = []
    fenced_cursor = 0

    def _match_fenced_lang(plain: str) -> str | None:
        nonlocal fenced_cursor
        if not fenced_langs:
            return None
        norm_plain = plain.rstrip("\n")
        for pos in range(fenced_cursor, len(fenced_langs)):
            lang, raw_body = fenced_langs[pos]
            if norm_plain == raw_body.rstrip("\n"):
                fenced_cursor = pos + 1
                return lang
        return None

    def _wrap(match: re.Match[str]) -> str:
        pre = match.group("pre")
        if pre is None:
            return match.group(0)
        idx = len(texts)
        pre_html = _DISCLOSURE_TAG_RE.sub("", pre)
        plain = _pre_plain_text(pre_html)
        texts.append(plain)
        lang: str | None = None
        if langs and idx < len(langs):
            lang = langs[idx]
        elif fenced_langs:
            lang = _match_fenced_lang(plain)
        badge = ""
        if lang and _SAFE_LANG_RE.match(lang):
            badge = f'<span class="code-lang-badge">{html.escape(lang)}</span>'
        return (
            '<div class="code-block">'
            f"{badge}"
            f'<a class="code-copy" href="zeile-copy://{idx}"'
            f' title="{html.escape(_("Copy"))}"'
            f' aria-label="{html.escape(_("Copy code"))}">'
            f"{_COPY_ICONS}</a>{pre_html}</div>"
        )

    return _PRE_BLOCK_RE.sub(_wrap, body), texts


@functools.cache
def read_asset(name: str) -> str:
    """Return the contents of an asset shipped next to this script (read once)."""
    return (Path(__file__).resolve().parent / "assets" / name).read_text(encoding="utf-8")


# The {...} attributes of a code fence that reach Pygments; python-markdown would pass
# every one on, so a document could pick the formatter (an image writer that needs
# fonts) or fail the whole render with `style=x` (#68).
_FENCE_OPTIONS = frozenset({"hl_lines", "linenums"})


def _limit_fence_options(md: markdown.Markdown) -> None:
    fences = md.preprocessors["fenced_code_block"]
    handle_attrs = fences.handle_attrs

    def limited(attrs):
        fence_id, classes, config = handle_attrs(attrs)
        return fence_id, classes, {k: config[k] for k in config if k in _FENCE_OPTIONS}

    fences.handle_attrs = limited


def render_body(
    text: str,
    *,
    enable_mermaid: bool,
    dark: bool,
    theme_id: str = "auto",
    body_font_id: str = "system",
    code_font_id: str = "system",
    show_frontmatter: bool = False,
) -> tuple[str, list[dict], list[str]]:
    """Convert markdown text to sanitized HTML body content.

    Pure function -- no file I/O, no GTK -- so it's unit-testable directly.
    Returns (body, toc_tokens, code_texts): the `toc` extension already
    computes a heading tree for anchor generation, so the TOC overlay reuses
    it instead of re-deriving it from the rendered HTML; code_texts is the
    plain text of each code block in document order (see
    enhance_code_blocks), consumed by the copy-to-clipboard handler.

    body_font_id/code_font_id don't change the body HTML -- fonts are applied
    purely in CSS via data-font-* attributes on <html> (see build_document) --
    but they're accepted here so render() can forward the full setting set
    without the call sites needing to know which knobs affect which stage.
    """
    # Mermaid SVGs are pre-rendered with a light/dark palette baked in, so a
    # theme's darkness (not the system preference) decides the mmdc theme.
    theme_dark = is_theme_dark(theme_id, fallback=dark)
    raw_frontmatter, text = _split_frontmatter(text)
    frontmatter_card = (
        _render_frontmatter_card(_parse_frontmatter_entries(raw_frontmatter))
        if show_frontmatter and raw_frontmatter is not None
        else ""
    )
    mermaid_ext = MermaidExtension(enable_mermaid=enable_mermaid, dark=theme_dark)
    md = markdown.Markdown(
        extensions=[
            *EXTENSIONS,
            mermaid_ext,
            LanguageGuessExtension(),
            GfmAlertExtension(),
        ],
        extension_configs=EXTENSION_CONFIGS,
    )
    _limit_fence_options(md)
    # Two changes that only affect speed; the output is the same. smarty (6) normally
    # runs after prettify (10), whose newline after every block it then searches,
    # looking each block up among all its siblings: quadratic in the document. And the
    # pattern Registry re-checks its sort order on each of millions of lookups.
    smarty = md.treeprocessors["smarty"]
    md.treeprocessors.deregister("smarty")
    md.treeprocessors.register(smarty, "smarty", 11)
    for processor in (smarty, md.treeprocessors["inline"]):
        processor.inlinePatterns = list(processor.inlinePatterns)
    body = md.convert(text)
    body = sanitize_html(body)
    body = mermaid_ext.resolve(body)
    lang_pre = md.preprocessors["zeile-lang-guess"]
    fenced_langs = getattr(lang_pre, "fenced_langs", None)
    body, code_texts = enhance_code_blocks(body, fenced_langs=fenced_langs)
    if frontmatter_card:
        body = frontmatter_card + body
    return body, md.toc_tokens, code_texts  # type: ignore[attr-defined]


def build_document(
    body: str,
    title: str,
    *,
    theme_id: str = "auto",
    body_font_id: str = "system",
    code_font_id: str = "system",
    reading_width: str = "standard",
) -> str:
    """Wrap a sanitized HTML body in the full page shell (CSP, stylesheet)."""
    theme_id = _coerce_theme(theme_id)
    body_font_id = _coerce_font(body_font_id, kind="body")
    code_font_id = _coerce_font(code_font_id, kind="code")
    reading_width = _coerce_reading_width(reading_width)

    theme_attr = f' data-theme="{html.escape(theme_id)}"' if theme_id != "auto" else ""
    font_body_attr = f' data-font-body="{html.escape(body_font_id)}"'
    font_code_attr = f' data-font-code="{html.escape(code_font_id)}"'
    # Absent for the default so existing documents stay visually unchanged.
    width_attr = (
        f' data-width="{html.escape(reading_width)}"' if reading_width != "standard" else ""
    )
    stylesheet = read_asset("style.css") + "\n" + read_asset("themes.css")

    return (
        "<!DOCTYPE html><html"
        f"{theme_attr}{font_body_attr}{font_code_attr}{width_attr}>"
        "<head><meta charset='utf-8'>"
        f"<meta http-equiv='Content-Security-Policy' content=\"{_CSP}\">"
        f"<title>{html.escape(title)}</title>"
        f"<style>{stylesheet}</style>"
        "</head><body>"
        '<div class="zeile-progress" aria-hidden="true"></div>'
        "<article class='markdown-body'>"
        f"{body}</article></body></html>"
    )


# `src` and `href` in the sanitizer's output. Whole name="value" pairs are skipped, so a
# title or alt that ends in ` src=` is not mistaken for the attribute itself.
_ATTRS = r'(?:\s+[\w:-]+="[^"]*")*?'
IMG_SRC_RE = re.compile(rf'(<img{_ATTRS}\s+src=")([^"]*)(")', re.IGNORECASE)
A_HREF_RE = re.compile(rf'(<a{_ATTRS}\s+href=")([^"]*)(")', re.IGNORECASE)
MAX_IMAGE_BYTES = 100 * 1024 * 1024


def drop_unreadable_images(page: str, document: Path) -> str:
    """Empty every local <img src> that is not a regular file of a sane size.

    For a view that reads images from the file system itself (WebKitGTK): a document
    that names /dev/zero makes it read, and grow, without end; a named pipe never
    answers, and /proc files report size 0 (#68). http(s) stays: the CSP blocks it.
    """

    def keep(src: str) -> bool:
        # A browser reads `\\` as `/` and drops tabs and newlines inside a URL.
        if not src.isprintable():
            return False
        try:
            parsed = urlsplit(src.strip().replace("\\", "/"))
            if parsed.scheme in ("http", "https"):
                return True
            if parsed.scheme or parsed.netloc:
                return False
            info = (document.parent / unquote(parsed.path)).stat()
        except (OSError, ValueError):
            return False
        return stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_IMAGE_BYTES

    return IMG_SRC_RE.sub(
        lambda m: m.group(0) if keep(html.unescape(m.group(2))) else m.group(1) + '"', page
    )


# A file this large is refused instead of rendered: the conversion is superlinear
# for hostile shapes and the page would not fit in the webview anyway.
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024


# Some shapes (thousands of unclosed links or tags) take python-markdown minutes. The
# limit is generous, because a large file on a slow machine is legitimate; a render nobody
# waits for any more is aborted at once (LatestRenderer). Mermaid's own limits (diagrams
# per document, seconds per diagram) come on top.
RENDER_TIMEOUT_SEC = 300.0


class _Aborted(BaseException):
    """Raised inside a running job. Not an Exception, so no library code swallows it."""


class AbortableJob:
    """Run a pure-Python function that another thread can stop.

    python-markdown has no cancellation, so the exception is injected into the
    running thread (PyThreadState_SetAsyncExc). It is delivered between bytecodes: a
    single long C call (one regex match, one sanitizer pass) finishes first.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread_id: int | None = None
        self._aborted = False

    def abort(self) -> None:
        # Once only, and checked before taking the lock: the exception may have landed
        # in run() while it held the lock, and a second one would hit the cleanup.
        if self._aborted:
            return
        with self._lock:
            self._aborted = True
            self._inject(_Aborted)

    def _inject(self, exc: type[BaseException] | None) -> None:
        if self._thread_id is not None:
            ctypes.pythonapi.PyThreadState_SetAsyncExc(
                ctypes.c_ulong(self._thread_id), ctypes.py_object(exc) if exc else None
            )

    def run(self, work, *args, **kwargs):
        """The result of `work`, or TimeoutError if abort() was called meanwhile."""
        try:
            with self._lock:
                self._thread_id = threading.get_ident()
                if self._aborted:
                    raise _Aborted
            try:
                return work(*args, **kwargs)
            finally:
                with self._lock:
                    self._inject(None)  # an abort that has not landed yet must not
                    self._thread_id = None
        except _Aborted:
            raise TimeoutError("render aborted") from None


class RenderedDocument(NamedTuple):
    html: str
    toc_tokens: list[dict]
    code_texts: list[str]
    text: str  # the markdown source that was read, for the lazy statistics


def _error_body(heading: str, detail: str) -> str:
    return f"<h1>{html.escape(heading)}</h1><pre>{html.escape(detail)}</pre>"


def render_document(
    path: Path,
    *,
    enable_mermaid: bool,
    dark: bool,
    theme_id: str = "auto",
    body_font_id: str = "system",
    code_font_id: str = "system",
    reading_width: str = "standard",
    show_frontmatter: bool = False,
) -> RenderedDocument:
    """Read `path` once, render and sanitize it. Safe to call from a worker thread.

    Never raises for a bad document: an unreadable, oversized or unrenderable
    file becomes an error page, so a worker always has a result to deliver.
    """
    code_texts: list[str] = []
    toc_tokens: list[dict] = []
    text = ""
    try:
        # Opening a named pipe would wait forever, a device may never end.
        if stat.S_IFMT(path.stat().st_mode) not in (stat.S_IFREG, stat.S_IFDIR):
            raise OSError(_("Not a regular file: %s") % path)
        with path.open("rb") as fh:
            raw = fh.read(MAX_DOCUMENT_BYTES + 1)
    except OSError as exc:
        body = _error_body(_("Cannot read file"), str(exc))
    else:
        if len(raw) > MAX_DOCUMENT_BYTES:
            body = _error_body(
                _("File too large"),
                _("zeile shows files up to %d MB; this one is bigger.")
                % (MAX_DOCUMENT_BYTES // (1024 * 1024)),
            )
        else:
            # Malformed bytes become U+FFFD instead of aborting the whole render.
            # Universal newlines, as Path.read_text() gave: frontmatter detection and
            # the statistics expect "\n".
            text = (
                raw.decode("utf-8", errors="replace")
                .replace("\r\n", "\n")
                .replace("\r", "\n")
            )
            limit = RENDER_TIMEOUT_SEC
            if enable_mermaid:
                limit += (
                    mermaid_render.MAX_DIAGRAMS_PER_DOCUMENT
                    * mermaid_render.RENDER_TIMEOUT_SEC
                )
            job = AbortableJob()
            timer = threading.Timer(limit, job.abort)
            timer.daemon = True
            timer.start()
            try:
                body, toc_tokens, code_texts = job.run(
                    render_body,
                    text,
                    enable_mermaid=enable_mermaid,
                    dark=dark,
                    theme_id=theme_id,
                    body_font_id=body_font_id,
                    code_font_id=code_font_id,
                    show_frontmatter=show_frontmatter,
                )
            except TimeoutError:
                body = _error_body(
                    _("Cannot render this document"),
                    _("Rendering took longer than %d seconds and was stopped.") % limit,
                )
                toc_tokens, code_texts = [], []
            except Exception as exc:  # e.g. RecursionError on absurd nesting
                body = _error_body(_("Cannot render this document"), repr(exc))
                toc_tokens, code_texts = [], []
            finally:
                timer.cancel()

    page = build_document(
        body,
        path.name,
        theme_id=theme_id,
        body_font_id=body_font_id,
        code_font_id=code_font_id,
        reading_width=reading_width,
    )
    return RenderedDocument(page, toc_tokens, code_texts, text)


def render(path: Path, **kwargs) -> tuple[str, list[dict], list[str]]:
    """Read `path`, render and sanitize markdown.

    Returns (html_doc, toc_tokens, code_texts) -- code_texts being the
    plain text of each code block in document order, for the clipboard.
    Keyword arguments are those of render_document().
    """
    result = render_document(path, **kwargs)
    return result.html, result.toc_tokens, result.code_texts


class LatestRenderer:
    """Run `work(request)` on a worker thread; deliver only the newest result.

    Every submit() bumps a generation counter. A result whose generation is no
    longer current is dropped, and at most one worker runs at a time: requests
    that arrive while it is busy collapse into a single follow-up (the latest),
    so a burst of saves never queues more than one extra render, and the superseded
    run is aborted instead of finished for nothing. `post` runs a
    callable on the UI thread (GLib.idle_add in the shell); `deliver(request,
    result)` is called there, never on the worker. If `work` raises, the newest
    request's `on_error(request, exc)` is called there instead.
    """

    def __init__(self, work, deliver, post, on_error=None) -> None:
        self._work = work
        self._deliver = deliver
        self._on_error = on_error
        self._post = post
        self.generation = 0
        self.busy = False
        self._pending: tuple[int, object] | None = None
        self._job = AbortableJob()

    def invalidate(self) -> None:
        """Drop whatever is running or queued: its result will not be delivered."""
        self.generation += 1
        self._pending = None
        if self.busy:
            self._job.abort()

    def submit(self, request) -> None:
        """Call on the UI thread only."""
        self.generation += 1
        if self.busy:
            self._pending = (self.generation, request)
            self._job.abort()
            return
        self._start(self.generation, request)

    def _start(self, generation: int, request) -> None:
        self.busy = True
        self._job = AbortableJob()
        threading.Thread(
            target=self._run,
            args=(self._job, generation, request),
            name="zeile-render",
            daemon=True,
        ).start()

    def _run(self, job: AbortableJob, generation: int, request) -> None:
        try:
            result = job.run(self._work, request)
        except Exception as exc:
            result = exc
        self._post(self._finish, generation, request, result)

    def _finish(self, generation: int, request, result) -> bool:
        self.busy = False
        try:
            if generation != self.generation:
                pass  # superseded, usually aborted
            elif isinstance(result, Exception):
                print(f"zeile: render failed: {result!r}", file=sys.stderr)
                if self._on_error is not None:
                    self._on_error(request, result)
            else:
                self._deliver(request, result)
        finally:
            if self._pending is not None:
                pending, self._pending = self._pending, None
                self._start(*pending)
        return False  # GLib.SOURCE_REMOVE when posted through idle_add


def safe_display(text: str, limit: int) -> str:
    """Text for a dialog: unprintable characters (control codes, bidi overrides that
    could fake a file extension) become U+FFFD, and a long value is shortened in the
    middle so its end, the file name and extension, always stays visible."""
    text = "".join(c if c.isprintable() else "\ufffd" for c in text)
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    head = (limit - 1) // 3
    return text[:head] + "\u2026" + text[len(text) - (limit - 1 - head) :]


def flatten_toc(tokens: list[dict], depth: int = 0) -> list[tuple[int, str, str]]:
    """Flatten the `toc` extension's nested heading tree to (depth, id, name)."""
    flat: list[tuple[int, str, str]] = []
    for token in tokens:
        # The toc extension escapes names for HTML; the TOC list shows plain text.
        flat.append((depth, token["id"], html.unescape(token["name"])))
        flat.extend(flatten_toc(token.get("children", []), depth + 1))
    return flat


_MARKDOWN_SUFFIXES = {".md", ".markdown"}
# Local files WebKit may load directly in the view. Anything else (.html, .svg,
# ...) would render without the generated document's CSP and sanitizer, so it
# goes to the system opener instead.
_DIRECT_LOAD_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"}


def is_network_path(text: str) -> bool:
    """True if `text` could name a UNC, device or NUL-carrying path on Windows.

    Windows reads `/` and `\\` alike, so `\\/host`, `/\\host` and `//host` are all
    `\\\\host`, and resolve() on one contacts the host (SMB, NTLM) before any
    containment check can say no. One function for every place that maps a URI to a
    path: judge the decoded text, with separators normalised, before touching the
    file system. A single leading separator (rooted on the current drive) is local.
    """
    if "\x00" in text:
        return True
    normal = text.replace("/", "\\")
    return normal.startswith("\\\\") or PureWindowsPath(normal).drive.startswith("\\\\")


def classify_local_target(target: Path, document: Path) -> str:
    """Decide what a link to a local file does: "navigate", "load" or "external"."""
    if not target.is_relative_to(document.parent):
        return "external"
    suffix = target.suffix.lower()
    if target == document:
        return "load"  # reload / same-document navigation stays in the view
    if suffix in _MARKDOWN_SUFFIXES:
        return "navigate"
    return "load" if suffix in _DIRECT_LOAD_SUFFIXES else "external"
