"""Markdown -> static HTML for the offline chat export (markdown_html.py)."""

from __future__ import annotations

import re
import time

import pytest

from studio_server.markdown_html import math_html, render, render_inline, safe_url


def test_paragraphs_breaks_and_emphasis():
    out = render("Hello **bold**, *em*, _also_, ~~gone~~ and `x < y`.\nsoft\nhard  \nbreak\\\nend")
    assert out.startswith("<p>") and out.endswith("</p>")
    assert "<strong>bold</strong>" in out and "<em>em</em>" in out and "<em>also</em>" in out
    assert "<del>gone</del>" in out and "<code>x &lt; y</code>" in out
    assert "soft\nhard<br>" in out and "break<br>\nend" in out
    # intraword underscores stay text
    assert "snake_case_name" in render("snake_case_name")


def test_headings_are_shifted_like_the_chat_view():
    out = render("# One\n## Two\n### Three\n#### Four\n###### Six")
    assert "<h3>One</h3>" in out and "<h4>Two</h4>" in out and "<h5>Three</h5>" in out
    assert "<h6>Four</h6>" in out and "<h6>Six</h6>" in out
    assert "<h1" not in out and "<h2" not in out


def test_code_blocks_keep_content_and_language():
    out = render("```python\nif a < b:\n    print('<b>')\n```\n\n~~~\nplain\n~~~")
    assert '<pre><code class="language-python">if a &lt; b:\n    print(&#x27;&lt;b&gt;&#x27;)</code></pre>' in out
    assert "<pre><code>plain</code></pre>" in out
    # unclosed fence: the rest is code
    assert render("```\nopen").startswith("<pre><code>open")
    # a hostile info string is reduced to safe characters
    assert 'class="language-js"' in render('```js"><script>\nx\n```')


def test_lists_nested_ordered_and_tasks():
    out = render("- a\n- b\n  - b1\n  - b2\n- c\n\n3. three\n4. four\n\n- [x] done\n- [ ] open")
    assert re.sub(r"\s", "", out).startswith("<ul><li>a</li><li>b<ul><li>b1</li><li>b2</li></ul></li><li>c</li></ul>")
    assert '<ol start="3">' in out
    assert '<input type="checkbox" disabled checked> done' in out and '<input type="checkbox" disabled> open' in out
    loose = render("- one\n\n- two")
    assert "<li><p>one</p></li>" in loose.replace("\n", "")
    assert "<ol>" in render("text\n\n1. first")


def test_tables_with_alignment_and_escaped_pipes():
    out = render("| a | b | c |\n|:--|:-:|--:|\n| 1 | `x|y` | **3** |\n| 4 \\| 5 |")
    assert '<th style="text-align:left">a</th>' in out and '<th style="text-align:center">b</th>' in out
    assert '<td style="text-align:right"><strong>3</strong></td>' in out
    assert "<code>x|y</code>" in out and "4 | 5" in out
    assert out.count("<tr>") == 3


def test_blockquote_and_rule():
    out = render("> quoted **text**\nlazy line\n\n---\n\n***")
    assert out.startswith("<blockquote>") and "<strong>text</strong>" in out and "lazy line" in out
    assert out.count("<hr>") == 2


def test_links_are_restricted_and_marked_noreferrer():
    out = render("[ok](https://example.com/a_b) [mail](mailto:a@b.c) [js](javascript:alert(1)) "
                 "[data](data:text/html,x) <https://auto.link/x> and https://bare.example/path.")
    assert '<a href="https://example.com/a_b" rel="noopener noreferrer">ok</a>' in out
    assert '<a href="mailto:a@b.c" rel="noopener noreferrer">mail</a>' in out
    assert "javascript:" not in out and "data:text" not in out
    assert '<a href="https://auto.link/x" rel="noopener noreferrer">https://auto.link/x</a>' in out
    assert '<a href="https://bare.example/path" rel="noopener noreferrer">https://bare.example/path</a>.' in out
    assert safe_url(" HTTPS://x.y ") == "HTTPS://x.y" and safe_url("vbscript:x") is None and safe_url("") is None


def test_raw_html_and_images_never_pass_through():
    out = render('<script>alert(1)</script><img src=x onerror=alert(1)> ![a cat](https://x/cat.png) '
                 '<a href="https://evil">x</a>')
    assert "<script" not in out and "<img" not in out and "onerror=alert" not in out.replace("&lt;img src=x onerror=alert", "")
    assert "&lt;script&gt;" in out and "&lt;a href=&quot;" in out and '<span class="img-alt">[a cat]</span>' in out
    assert "https://x/cat.png" not in out
    assert render_inline("a <b> & c") == "a &lt;b&gt; &amp; c"


def test_attribute_injection_through_links_is_escaped():
    out = render('[x](https://a.b/"onmouseover="alert(1))')
    assert 'onmouseover="' not in out
    assert "&quot;" in out


@pytest.mark.parametrize("tex,needle", [
    ("e^{i\\pi} + 1 = 0", "<msup><mi>e</mi><mrow><mi>i</mi><mi>π</mi></mrow></msup>"),
    ("\\frac{a}{b}", "<mfrac><mrow><mi>a</mi></mrow><mrow><mi>b</mi></mrow></mfrac>"),
    ("\\sqrt{x}", "<msqrt><mrow><mi>x</mi></mrow></msqrt>"),
    ("\\sqrt[3]{x}", "<mroot><mrow><mi>x</mi></mrow><mrow><mn>3</mn></mrow></mroot>"),
    ("x_1^2", "<msubsup><mi>x</mi><mrow><mn>1</mn></mrow><mrow><mn>2</mn></mrow></msubsup>"),
    ("\\sum_{i=1}^{n} i", '<mo largeop="true">∑</mo>'),
    ("\\int_0^1 f(x)\\,dx", '<mo largeop="true">∫</mo>'),
    ("a \\le b \\neq c \\cdot d", "<mo>≤</mo>"),
    ("\\text{area} = \\pi r^2", "<mtext>area</mtext>"),
    ("\\alpha + \\Omega", "<mi>α</mi>"),
    ("\\left( x \\right)", '<mo stretchy="false">(</mo>'),
    ("\\sin x", "<mi>sin</mi>"),
    ("3.14", "<mn>3.14</mn>"),
])
def test_math_subset_becomes_mathml(tex, needle):
    out = math_html(tex, display=False)
    assert out.startswith('<math xmlns="http://www.w3.org/1998/Math/MathML">') and needle in out
    assert '<annotation encoding="application/x-tex">' in out


@pytest.mark.parametrize("tex", [
    "\\begin{matrix}a\\end{matrix}", "a & b", "\\unknowncommand{x}", "{unclosed", "x}", "\\frac{a}", "a \\\\ b",
])
def test_math_outside_the_subset_falls_back_to_source(tex):
    out = math_html(tex, display=False)
    assert out.startswith('<code class="math">') and "<math" not in out
    block = math_html(tex, display=True)
    assert block.startswith('<div class="math-block"><code class="math math-display">')


def test_math_delimiters_in_text():
    out = render("Inline $a^2$, \\(b_1\\), money $5 and $10, display:\n\n$$\n\\frac{1}{2}\n$$\n\n\\[x\\]")
    assert out.count("<math") == 4
    assert "$5 and $10" in out
    assert out.count('display="block"') == 2
    # code spans protect dollars
    assert "<math" not in render("`$x$`")
    # escaped dollars stay
    assert "<math" not in render("\\$x\\$")


def test_math_text_is_escaped_in_the_annotation():
    out = math_html("a<b", display=False)
    assert "a&lt;b" in out and "a<b" not in out


def test_render_never_raises(monkeypatch):
    import studio_server.markdown_html as md

    def boom(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(md._Blocks, "render", boom)
    assert md.render("a <b>\nc") == "<p>a &lt;b&gt;<br>\nc</p>"


def test_deep_nesting_and_long_input_stay_bounded():
    deep = "\n".join(">" * i + " x" for i in range(1, 40))
    assert "<blockquote>" in render(deep)
    long_text = ("word " * 20000) + "\n" + ("- item\n" * 2000)
    out = render(long_text)
    assert out.count("<li>") == 2000
    assert "<math" not in render("$" + "x" * 3000 + "$")


def test_marks_of_the_renderer_cannot_come_from_the_text():
    text = "[AAAAAAAAAA](http://x.test)"
    for _ in range(4):
        text = "[" + text + "\x010\x02" * 15 + "](http://x.test)"
    for out in (render(text), render_inline(text)):
        assert len(out) < 2 * len(text) + 100
    assert render("a\x00BR\x00b\x1fc") == "<p>aBRbc</p>"
    assert "\x01" not in render("```\n\x010\x02\n```")


@pytest.mark.parametrize("text", ["[" * 50000, "[a](" * 20000])
def test_open_brackets_take_linear_time(text):
    start = time.perf_counter()
    assert render(text) == f"<p>{text}</p>"
    assert time.perf_counter() - start < 5  # a search per bracket took 8 seconds for 8,000 of "[a]("


def test_brackets_still_pair_like_before():
    out = render("[a [b] \\] c](http://x.test/(1)) [open [d](http://y.test) (e\n[f](z\n)")
    assert out.count("<a ") == 2 and 'href="http://x.test/(1)"' in out and 'href="http://y.test"' in out
