"""Markdown -> static HTML for the offline chat export (markdown_html.py)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from studio_server.markdown_html import Room, math_html, render, render_inline, safe_url


def test_paragraphs_breaks_and_emphasis():
    out = render("Hello **bold**, *em*, _also_, ~~gone~~ and `x < y`.\nsoft\nhard  \nbreak\\\nend")
    assert out.startswith("<p>") and out.endswith("</p>")
    assert "<strong>bold</strong>" in out and "<em>em</em>" in out and "<em>also</em>" in out
    assert "<del>gone</del>" in out and "<code>x &lt; y</code>" in out
    assert "soft\nhard<br>" in out and "break<br>\nend" in out
    # intraword underscores stay text
    assert "snake_case_name" in render("snake_case_name")


@pytest.mark.parametrize(("text", "expected"), json.loads(
    (Path(__file__).parents[2] / "web/src/lib/writtenAs.cases.json").read_text(encoding="utf-8")))
def test_stars_in_words_and_dates_are_read_as_in_the_chat(text, expected):
    out = re.sub(r"</?p>|\n", "", render(text))
    assert out == expected


def test_bold_text_ends_behind_a_sign_also_without_a_blank():
    # the chat shows the stars here
    assert render("**Hinweis:**Text, **„Titel“**Untertitel") == "<p><strong>Hinweis:</strong>Text, <strong>„Titel“</strong>Untertitel</p>"


def test_numbered_lists_have_boxes_too():
    assert render("1. [ ] eins\n2. [x] zwei").count('<input type="checkbox" disabled') == 2
    # with blank lines between the items the box stays on the line of its text
    assert '<li><p><input type="checkbox" disabled checked> zwei</p></li>' in render("1. [ ] eins\n\n2. [x] zwei")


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
    ("a ≤ ∑_{i=1}^{n} i", '<mi>a</mi><mo>≤</mo><msubsup><mo largeop="true">∑</mo>'),
    ("\\text{area} = \\pi r^2", "<mtext>area</mtext>"),
    ("\\alpha + \\Omega", "<mi>α</mi>"),
    ("\\left( x \\right)", '<mo stretchy="false">(</mo>'),
    ("\\sin x", "<mi>sin</mi>"),
    ("3.14", "<mn>3.14</mn>"),
    ("\\frac{1064{,}60}{24}", "<mn>1064,60</mn>"),
    ("\\left( \\frac12 \\right)", '<mo stretchy="true">(</mo><mfrac><mrow><mn>1</mn></mrow><mrow><mn>2</mn></mrow></mfrac><mo stretchy="true">)</mo>'),
    ("\\begin{pmatrix}1 & 0 \\\\ 0 & 1\\end{pmatrix}", "<mtd style=\"text-align:center\"><mn>0</mn></mtd></mtr><mtr>"),
    ("\\begin{cases}1 & x>0 \\\\ 0 & \\text{sonst}\\end{cases}", '<mo stretchy="true">{</mo><mtable displaystyle="true">'),
    ("\\begin{align*}a &= b \\\\[4pt] &= c\\end{align*}", '<mtd style="text-align:right"><mi>a</mi></mtd>'),
    ("a = b \\\\ c = d", '<mtable displaystyle="true"><mtr>'),
    ("\\underbrace{a+b}_{\\text{n mal}}", "<mtext>n mal</mtext>"),
    ("a \\not= b", "<mo>=\u0338</mo>"),
    ("f'^2", "<msup><mi>f</mi><mrow><mo>′</mo><mrow><mn>2</mn></mrow></mrow></msup>"),
    ("\\text{50\\,\\% von}", "<mtext>50 % von</mtext>"),
])
def test_math_subset_becomes_mathml(tex, needle):
    out = math_html(tex, display=False)
    assert out.startswith('<math xmlns="http://www.w3.org/1998/Math/MathML">') and needle in out
    assert '<annotation encoding="application/x-tex">' in out


@pytest.mark.parametrize("tex", [
    "\\begin{tikzpicture}a\\end{tikzpicture}", "\\begin{matrix}a", "\\left( a", "a & b", "\\unknowncommand{x}", "{unclosed", "x}", "\\frac{a}",
    "\\begin{matrix}" + "&" * 500 + "\\end{matrix}", "\\sqrt" * 390 + "x",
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


SPACES = " " * 300_000


@pytest.mark.parametrize("text", [
    "~" * 20_000 + "`", "~~~" + "a" * 300_000 + "`", f"# a{SPACES}b", "# a" + " #" * 300_000 + "b", f"a|b\n-{SPACES}x",
    "a|b\n" + "|-" * 300_000 + "x", "**a " * 300_000, "~~a " * 300_000, "*a " * 300_000, "_a " * 300_000, "**a __b *c _d ~~e " * 60_000,
    "\\[\n" * 60_000, "\\[ a\n" * 60_000, "a \\( " * 300_000, "`a " * 800_000, "www." + "." * 1_000_000,
    "-" + "\n" * 60_000 + "  a\n\n" * 60_000,
], ids=["tildes", "info", "heading", "heading marks", "delimiter", "delimiters", "strong", "del", "em", "em_", "mixed",
        "formula lines", "formulas with text", "inline formulas", "backticks", "address", "list"])
def test_a_line_that_never_ends_takes_linear_time(text):
    # Python's `re` holds the interpreter: with one of these the whole server stood still, for minutes to hours
    start = time.perf_counter()
    assert render(text)
    assert time.perf_counter() - start < 15


def test_marks_pair_like_in_the_chat():
    assert render("**a *b* c** __d__ ~~e~~ _f_ x_y_z 2 * 3 * 4 **g **h** i") == (
        "<p><strong>a <em>b</em> c</strong> <strong>d</strong> <del>e</del> <em>f</em> x_y_z 2 * 3 * 4 **g <strong>h</strong> i</p>")
    assert render("## Costs ##\n# C#\n#\n### #") == "<h4>Costs</h4>\n<h3>C#</h3>\n<h3></h3>\n<h5></h5>"
    assert render("`a` ``b`c`` `d``") == "<p><code>a</code> <code>b`c</code> `d``</p>"
    assert render("\\[\na\n\n\\[\nx\n\\]").count("<math") == 1
    assert render("~~~ py x\na\n~~~") == '<pre><code class="language-py">a</code></pre>'


def test_a_link_holds_no_other_link():
    assert render("[a http://x.test [b](http://y.test) **c**](http://z.test)") == (
        '<p><a href="http://z.test" rel="noopener noreferrer">a http://x.test [b](http://y.test) <strong>c</strong></a></p>')


def test_a_br_in_a_table_is_a_new_line_and_stays_as_it_is_in_code():
    html = render("| a | b |\n|---|---|\n| **eins<br>zwei** | `<br>` <i>x</i> |")
    assert "<td><strong>eins<br>zwei</strong></td>" in html
    assert "<code>&lt;br&gt;</code> &lt;i&gt;x&lt;/i&gt;" in html


def test_a_table_that_would_fill_the_memory_stays_text():
    from studio_server.markdown_html import MAX_CELLS, Room

    # 40 KB that would be 100 million cells
    huge = "a|" * 5_000 + "\n" + "-|" * 5_000 + "\n" + "|\n" * 20_000
    out = render(f"{huge}\nAfter")
    assert "<td>" not in out and out.startswith("<pre><code>a|a|") and out.endswith("<p>After</p>") and len(out) < 2 * len(huge)
    # many that fit one by one: together they have one limit
    wide = "a|" * 1_000 + "\n" + "-|" * 1_000 + "\n" + "|\n" * 99 + "\n"
    room = Room()
    out = "".join(render(wide, room=room) for _ in range(5))
    assert out.count("<table>") == 2 and out.count("<td>") < MAX_CELLS
    # and a large one of a person is a table
    assert render("a|b|c\n-|-|-\n" + "1|2|3\n" * 20_000).count("<td>") == 60_000


def test_a_question_as_json_is_read_only_in_an_answer():
    question = '{"question": "Tea?", "options": ["Yes", "No"]}'
    assert "<li>Yes</li>" in render(question) and "<li>" not in render(question, answer=False)


def test_footnotes_are_numbers_with_a_list_at_the_end():
    out = render("""Miete[^1] und Kaution[^k], noch einmal[^1], `[^1]`, [^fehlt].

[^k]: Zweite[^1]
geht weiter

    - Punkt
[^nie]: Nie genannt
[^1]: *BGB* § 551

```
[^1]: Code
```
Ende""")
    assert out.startswith('<p>Miete<sup><a href="#fn1-1" id="fnref1-1">1</a></sup> und Kaution<sup><a href="#fn1-2" id="fnref1-2">2</a></sup>, '
                          'noch einmal<sup><a href="#fn1-1">1</a></sup>, <code>[^1]</code>, [^fehlt].</p>')
    assert "<pre><code>[^1]: Code</code></pre>\n<p>Ende</p>\n<section" in out
    assert out.index("<em>BGB</em> § 551") < out.index("Zweite<sup>") < out.index("geht weiter") < out.index("Punkt") < out.index("Nie genannt")
    assert render("[^1]: x") .count("<li") == 1 and "<section" not in render("[^1] ohne Text")
    # two texts of one file do not share their links
    room = Room()
    assert 'href="#fn2-1"' in render("a[^1]\n\n[^1]: b", room=room) + render("a[^1]\n\n[^1]: b", room=room)


def test_countless_footnotes_take_no_time():
    started = time.monotonic()
    out = render("\n".join(f"[^{n}]: x" for n in range(20_000)) + "\n\n" + " ".join(f"[^{n}]" for n in range(20_000)))
    assert out.count("<li") == 20_000 and time.monotonic() - started < 10
