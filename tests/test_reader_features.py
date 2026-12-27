# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
"""Tests for reader polish features: frontmatter card, foldable callouts,
extended inline syntax, code-block badges, linenums gutter skip, and CSS.
"""

from __future__ import annotations

from pathlib import Path

from documents import build_document, enhance_code_blocks, render_body

REPO = Path(__file__).resolve().parent.parent


def test_frontmatter_card_disabled_by_default() -> None:
    doc = "---\ntitle: Secret\nauthor: Alice\n---\n\n# Body\n"
    out, _toc, _codes = render_body(doc, enable_mermaid=False, dark=False)
    assert "frontmatter-card" not in out
    assert "Secret" not in out
    assert '<h1 id="body">Body' in out


def test_frontmatter_card_rendered_and_escaped_when_enabled() -> None:
    doc = (
        "---\n"
        "title: <script>alert(1)</script>\n"
        "author: 'Jane Doe'\n"
        "tags: [python, gtk]\n"
        "topics:\n"
        "  - reader\n"
        "  - security\n"
        "---\n\n"
        "Body text.\n"
    )
    out, _toc, _codes = render_body(
        doc, enable_mermaid=False, dark=False, show_frontmatter=True
    )
    assert '<aside class="frontmatter-card"' in out
    assert "<script>alert(1)</script>" not in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out
    assert "Jane Doe" in out
    assert '<span class="frontmatter-tag">python</span>' in out
    assert '<span class="frontmatter-tag">gtk</span>' in out
    assert '<span class="frontmatter-tag">reader</span>' in out
    assert '<span class="frontmatter-tag">security</span>' in out
    assert "<p>Body text.</p>" in out


def test_frontmatter_thematic_break_not_rendered_as_card() -> None:
    doc = "---\n\nIntro\n\n---\n\nMore\n"
    out, _toc, _codes = render_body(
        doc, enable_mermaid=False, dark=False, show_frontmatter=True
    )
    assert "frontmatter-card" not in out
    assert "Intro" in out and "More" in out


def test_collapsible_gfm_callouts() -> None:
    doc = (
        "> [!NOTE]+ Expanded title\n"
        "> Visible by default.\n\n"
        "> [!TIP]- Collapsed tip\n"
        "> Hidden until clicked.\n\n"
        "> [!WARNING] Plain warning\n"
        "> Still a static div.\n"
    )
    out, _toc, _codes = render_body(doc, enable_mermaid=False, dark=False)
    assert '<details class="admonition note" open="open">' in out
    assert '<summary class="admonition-title">Expanded title</summary>' in out
    assert '<details class="admonition tip">' in out
    assert '<summary class="admonition-title">Collapsed tip</summary>' in out
    assert '<div class="admonition warning">' in out
    assert '<p class="admonition-title">Plain warning</p>' in out


def test_extended_inline_markdown_mark_sub_sup_del() -> None:
    doc = "Use ==highlight== with H~2~O, x^2^, and ~~old~~."
    out, _toc, _codes = render_body(doc, enable_mermaid=False, dark=False)
    assert "<mark>highlight</mark>" in out
    assert "<sub>2</sub>" in out
    assert "<sup>2</sup>" in out
    assert "<del>old</del>" in out


def test_enhance_code_blocks_skips_linenos_and_validates_lang_badge() -> None:
    html_in = (
        '<table class="codehilitetable"><tr>'
        '<td class="linenos"><div class="linenodiv"><pre>1\n2</pre></div></td>'
        '<td class="code"><div class="codehilite"><pre>a = 1\nb = 2</pre></div></td>'
        "</tr></table>"
        "<pre>raw</pre>"
    )
    out, texts = enhance_code_blocks(html_in, langs=["python", "<img src=x>"])
    assert out.count('<div class="code-block">') == 2
    assert texts == ["a = 1\nb = 2", "raw"]
    assert '<span class="code-lang-badge">python</span>' in out
    assert "<img src=x>" not in out


def test_build_document_includes_progress_bar() -> None:
    page = build_document("<p>hi</p>", "doc.md")
    assert '<div class="zeile-progress" aria-hidden="true"></div>' in page


def test_style_css_has_polish_rules() -> None:
    css = (REPO / "assets" / "style.css").read_text(encoding="utf-8")
    for snippet in (
        "@media (prefers-reduced-motion: reduce)",
        "animation-timeline: scroll(root block)",
        ".frontmatter-card",
        ".code-lang-badge",
        "details.admonition",
        "table.codehilitetable td.linenos",
        "mark {",
    ):
        assert snippet in css, f"missing CSS rule: {snippet}"


def test_auto_language_badges_for_labeled_and_guessed_fences() -> None:
    doc = (
        "    indented_block = True\n\n"
        "```python\nx = 1\n```\n\n"
        "```\ndef greet():\n    return 'hi'\n```\n"
    )
    out, _toc, codes = render_body(doc, enable_mermaid=False, dark=False)
    assert out.count('<span class="code-lang-badge">python</span>') == 2
    assert len(codes) == 3
    assert codes[0].strip() == "indented_block = True"


def test_show_frontmatter_setting_roundtrip(tmp_path: Path) -> None:
    from preferences import load_settings, save_settings

    settings_file = tmp_path / "settings.json"
    defaults = load_settings(path=settings_file)
    assert defaults["show_frontmatter"] == "false"
    defaults["show_frontmatter"] = "true"
    save_settings(defaults, path=settings_file)
    reloaded = load_settings(path=settings_file)
    assert reloaded["show_frontmatter"] == "true"
