"""Markdown to static HTML for the offline chat export (no dependencies, no scripts).

Covers what chat answers use (GitHub-flavoured Markdown as the web interface renders it
with remark-gfm): paragraphs, hard breaks, ATX headings (shifted to h3-h6 like the chat
view), emphasis, strong, strikethrough, inline code, fenced code blocks, block quotes,
nested lists (also task lists), GFM tables, thematic breaks, links and autolinks.
Images in Markdown become their alt text (an export never loads anything). Raw HTML is
escaped, never passed through.

Math (`$…$`, `$$…$$`, `\\(…\\)`, `\\[…\\]`) becomes MathML for a common subset of TeX
(letters, numbers, operators, super- and subscripts, `\\frac`, `\\sqrt`, Greek letters,
relations, `\\sum`, `\\int`, `\\text`); anything outside the subset stays readable as the
TeX source in `<code class="math">`.

`render(text)` never raises: on an internal error the text comes back escaped in a
paragraph. Links keep only http, https and mailto targets and always get
`rel="noopener noreferrer"`.
"""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, field

from . import charts, choices

log = logging.getLogger("studio.markdown_html")

# Nesting depth for block quotes and lists (deeper levels render as plain text)
MAX_DEPTH = 12
# Table cells in one file; a table that does not fit any more is shown as it was written
MAX_CELLS = 200_000
SAFE_SCHEMES = ("http://", "https://", "mailto:")


def esc(text: str) -> str:
    return html.escape(text, quote=True)


# The renderer marks finished pieces and hard breaks with control characters: none may come from the text
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class Room:
    """The cells that still fit into a file. A row of one character is as wide as the header of its table, so a short
    text can make more cells than the memory holds."""

    def __init__(self) -> None:
        self.cells = MAX_CELLS

    def take(self, cells: int) -> bool:
        if cells > self.cells:
            return False
        self.cells -= cells
        return True


# ---- public ------------------------------------------------------------------------------
def render(text: str, *, answer: bool = True, room: Room | None = None) -> str:
    """Markdown -> HTML fragment (block level). `answer`: written by the model, not by the person (`choices.plain`).
    `room`: shared by all texts of one file."""
    text = choices.plain(_CONTROL.sub("", text or ""), answer)
    try:
        lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").split("\n")
        return _Blocks(lines, 0, room or Room()).render()
    except Exception:  # noqa: BLE001 - an export must never fail on odd Markdown
        log.exception("Markdown could not be rendered; exported as plain text")
        return "<p>" + esc(text).replace("\n", "<br>\n") + "</p>"


def render_inline(text: str) -> str:
    text = _CONTROL.sub("", text or "")
    try:
        return _inline(text)
    except Exception:  # noqa: BLE001
        log.exception("Inline Markdown could not be rendered")
        return esc(text)


def safe_url(url: str) -> str | None:
    """The URL if it is http, https or mailto (case-insensitive scheme), else None."""
    u = (url or "").strip()
    if any(c in u for c in "\x00\n\r\t") or not u:
        return None
    if u.lower().startswith(SAFE_SCHEMES):
        return u
    return None


def link(url: str, label_html: str) -> str:
    """An anchor to a safe URL, or the label alone."""
    safe = safe_url(url)
    if safe is None:
        return label_html
    return f'<a href="{esc(safe)}" rel="noopener noreferrer">{label_html}</a>'


# ---- blocks ------------------------------------------------------------------------------
# A line can be millions of characters long. Neighbouring repeats that accept the same character are possessive (`*+`):
# otherwise a line that does not match is tried in every way it could be split.
FENCE = re.compile(r"^( {0,3})(`{3,}+|~{3,}+)\s*+([^`\s]*+)[^`]*+$")
_ATX = re.compile(r"^ {0,3}(#{1,6})(?: (.*))?$")
_HR = re.compile(r"^ {0,3}((?:\*[ ]*+){3,}+|(?:-[ ]*+){3,}+|(?:_[ ]*+){3,}+)$")
_QUOTE = re.compile(r"^ {0,3}> ?")
_BULLET = re.compile(r"^( {0,3})([-*+])( +|$)(.*)$")
_ORDERED = re.compile(r"^( {0,3})(\d{1,9})([.)])( +|$)(.*)$")
_TABLE_DELIM = re.compile(r"^ {0,3}\|?+\s*+:?+-++:?+\s*+(?:\|\s*+:?+-++:?+\s*+)*+\|?+\s*+$")
_TASK = re.compile(r"^\[([ xX])\][ ]+")


def _shift_heading(level: int) -> int:
    # like the chat view: # -> h3, ## -> h4, ### -> h5, deeper -> h6
    return min(6, level + 2)


def _heading_text(m: re.Match[str]) -> str:
    text = (m[2] or "").strip()
    bare = text.rstrip("#")  # "## Costs ##"
    return bare.rstrip() if not bare or bare.endswith(" ") else text


def _split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells: list[str] = []
    cur: list[str] = []
    i = 0
    in_code = False
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if c == "`":
            in_code = not in_code
        if c == "|" and not in_code:
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    cells.append("".join(cur).strip())
    return cells


def _list_marker(line: str) -> tuple[str, int, int, str, str | None] | None:
    """(kind, indent, content_offset, rest, start) for a list item line, else None."""
    m = _BULLET.match(line)
    if m and not _HR.match(line):
        indent = len(m.group(1))
        spaces = len(m.group(3)) if m.group(3) else 1
        if spaces > 4:
            spaces = 1
        return "ul", indent, indent + 1 + spaces, m.group(4), None
    m = _ORDERED.match(line)
    if m:
        indent = len(m.group(1))
        marker = len(m.group(2)) + 1
        spaces = len(m.group(4)) if m.group(4) else 1
        if spaces > 4:
            spaces = 1
        return "ol", indent, indent + marker + spaces, m.group(5), m.group(2)
    return None


def _blank(line: str) -> bool:
    return not line.strip()


def _starts_block(line: str) -> bool:
    """Does this line interrupt a paragraph?"""
    if FENCE.match(line) or _ATX.match(line) or _HR.match(line) or _QUOTE.match(line):
        return True
    stripped = line.strip()
    if stripped.startswith("$$") or stripped.startswith("\\["):
        return True
    marker = _list_marker(line)
    if marker is not None and marker[3].strip():
        # an ordered list interrupts a paragraph only when it starts at 1 (CommonMark)
        return marker[0] == "ul" or marker[4] == "1"
    return False


@dataclass
class _Blocks:
    lines: list[str]
    depth: int
    room: Room
    out: list[str] = field(default_factory=list)
    # closing mark of a formula -> the line up to which none stands on its own
    no_math: dict[str, int] = field(default_factory=dict)

    def render(self) -> str:
        lines = self.lines
        i = 0
        n = len(lines)
        while i < n:
            line = lines[i]
            if _blank(line):
                i += 1
                continue
            if self.depth >= MAX_DEPTH:
                # too deep: the rest as plain paragraphs
                self.out.append("<p>" + esc("\n".join(lines[i:]).strip()) + "</p>")
                break
            m = FENCE.match(line)
            if m:
                i = self._fence(i, m)
                continue
            stripped = line.strip()
            if stripped.startswith("$$") or (stripped.startswith("\\[") and not stripped.startswith("\\[[")):
                j = self._display_math(i)
                if j is not None:
                    i = j
                    continue
            m = _ATX.match(line)
            if m:
                level = _shift_heading(len(m.group(1)))
                self.out.append(f"<h{level}>{_inline(_heading_text(m))}</h{level}>")
                i += 1
                continue
            if _HR.match(line):
                self.out.append("<hr>")
                i += 1
                continue
            if _QUOTE.match(line):
                i = self._quote(i)
                continue
            marker = _list_marker(line)
            if marker is not None:
                i = self._list(i, marker)
                continue
            if "|" in line and i + 1 < n and _TABLE_DELIM.match(lines[i + 1]) and "-" in lines[i + 1]:
                header = _split_row(line)
                delim = _split_row(lines[i + 1])
                if len(header) == len(delim):
                    i = self._table(i, header, delim)
                    continue
            i = self._paragraph(i)
        return "\n".join(self.out)

    # -- pieces --
    def _fence(self, i: int, m: re.Match[str]) -> int:
        indent = len(m.group(1))
        fence = m.group(2)
        lang = m.group(3) or ""
        body: list[str] = []
        j = i + 1
        while j < len(self.lines):
            line = self.lines[j]
            close = line.strip()
            if close.startswith(fence[0] * len(fence)) and set(close) == {fence[0]}:
                j += 1
                break
            body.append(line[indent:] if line[:indent].strip() == "" else line.lstrip())
            j += 1
        name = _lang_name(lang)
        chart = charts.read("\n".join(body)) if name.lower() == "chart" else None
        if chart and self.room.take(len(chart["labels"]) * len(chart["series"])):
            self.out.append(charts.table_html(chart))
            return j
        cls = f' class="language-{esc(name)}"' if name else ""
        self.out.append(f"<pre><code{cls}>{esc(chr(10).join(body))}</code></pre>")
        return j

    def _display_math(self, i: int) -> int | None:
        first = self.lines[i].strip()
        opener, closer = ("$$", "$$") if first.startswith("$$") else ("\\[", "\\]")
        rest = first[len(opener):]
        if closer in rest:
            body, after = rest.split(closer, 1)
            if after.strip():
                return None  # "$$a$$ text": inline math inside a paragraph
            self.out.append(math_html(body.strip(), display=True))
            return i + 1
        if self.no_math.get(closer, 0) > i:
            return None
        body = [rest] if rest.strip() else []
        j = i + 1
        while j < len(self.lines):
            line = self.lines[j]
            if closer in line:
                before, after = line.split(closer, 1)
                if after.strip():
                    break
                if before.strip():
                    body.append(before)
                self.out.append(math_html("\n".join(body).strip(), display=True))
                return j + 1
            if _blank(line):
                break  # no closing delimiter before the paragraph ends
            body.append(line)
            j += 1
        self.no_math[closer] = j
        return None

    def _quote(self, i: int) -> int:
        inner: list[str] = []
        j = i
        while j < len(self.lines):
            line = self.lines[j]
            m = _QUOTE.match(line)
            if m:
                inner.append(line[m.end():])
            elif not _blank(line) and inner and not _blank(inner[-1]) and not _starts_block(line):
                inner.append(line)  # lazy continuation of a paragraph
            else:
                break
            j += 1
        self.out.append("<blockquote>\n" + _Blocks(inner, self.depth + 1, self.room).render() + "\n</blockquote>")
        return j

    def _list(self, i: int, first: tuple[str, int, int, str, str | None]) -> int:
        kind, base_indent, _, _, start = first
        items: list[list[str]] = []
        loose = False
        j = i
        current: list[str] | None = None
        offset = 0
        blank_seen = filled = False
        while j < len(self.lines):
            line = self.lines[j]
            marker = _list_marker(line)
            if marker is not None and marker[0] == kind and (current is None or marker[1] < offset):
                if current is not None and blank_seen:
                    loose = True
                current = [marker[3]]
                items.append(current)
                offset = marker[2]
                blank_seen, filled = False, bool(marker[3].strip())
                j += 1
                continue
            if current is None:
                break
            if _blank(line):
                current.append("")
                blank_seen = True
                j += 1
                continue
            indent = len(line) - len(line.lstrip(" "))
            if indent >= offset:
                if blank_seen and filled:
                    # a blank line inside one item makes the list loose only between blocks
                    loose = loose or not _list_marker(line[offset:])
                current.append(line[offset:])
                blank_seen, filled = False, True
                j += 1
                continue
            if not blank_seen and not _starts_block(line):
                current.append(line.strip())  # lazy continuation of the item's paragraph
                filled = True
                j += 1
                continue
            break
        # trailing blank lines belong to nobody
        for item in items:
            while item and not item[-1].strip():
                item.pop()
        attrs = ""
        if kind == "ol" and start is not None and start.lstrip("0") not in ("1",):
            attrs = f' start="{int(start)}"'
        parts = [f"<{kind}{attrs}>"]
        for item in items:
            body = item
            check = ""
            if body and kind == "ul":
                t = _TASK.match(body[0])
                if t:
                    checked = " checked" if t.group(1) in "xX" else ""
                    check = f'<input type="checkbox" disabled{checked}> '
                    body = [body[0][t.end():], *body[1:]]
            inner = _Blocks(body, self.depth + 1, self.room).render()
            if not loose and inner.startswith("<p>"):
                # tight list: first paragraph without <p>
                end = inner.find("</p>")
                inner = inner[3:end] + inner[end + 4:]
            parts.append(f"<li>{check}{inner}</li>")
        parts.append(f"</{kind}>")
        self.out.append("\n".join(parts))
        return j

    def _table(self, i: int, header: list[str], delim: list[str]) -> int:
        aligns: list[str] = []
        for d in delim:
            d = d.strip()
            left, right = d.startswith(":"), d.endswith(":")
            aligns.append("center" if left and right else "right" if right else "left" if left else "")
        cols = len(header)
        end = i + 2
        while end < len(self.lines) and "|" in self.lines[end] and not _starts_block(self.lines[end]):
            end += 1
        if not self.room.take(cols * (end - i - 1)):
            self.out.append(f"<pre><code>{esc(chr(10).join(self.lines[i:end]))}</code></pre>")
            return end

        def cell(tag: str, text: str, k: int) -> str:
            style = f' style="text-align:{aligns[k]}"' if aligns[k] else ""
            return f"<{tag}{style}>{_inline(text)}</{tag}>"

        rows = ["<thead><tr>" + "".join(cell("th", h, k) for k, h in enumerate(header)) + "</tr></thead>"]
        body: list[str] = []
        for line in self.lines[i + 2:end]:
            cells = (_split_row(line) + [""] * cols)[:cols]
            body.append("<tr>" + "".join(cell("td", c, k) for k, c in enumerate(cells)) + "</tr>")
        if body:
            rows.append("<tbody>" + "".join(body) + "</tbody>")
        self.out.append('<div class="table"><table>' + "".join(rows) + "</table></div>")
        return end

    def _paragraph(self, i: int) -> int:
        buf: list[str] = []
        j = i
        while j < len(self.lines):
            line = self.lines[j]
            if _blank(line):
                break
            if buf and _starts_block(line):
                break
            if buf and "|" in line and j + 1 < len(self.lines) and _TABLE_DELIM.match(self.lines[j + 1]) \
                    and "-" in self.lines[j + 1]:
                break
            buf.append(line)
            j += 1
        if not buf:  # a line that looked like a block but was not one
            buf.append(self.lines[i])
            j = i + 1
        self.out.append("<p>" + _paragraph_inline(buf) + "</p>")
        return j


def _lang_name(lang: str) -> str:
    m = re.match(r"[A-Za-z0-9_+#.-]+", lang)
    return m.group(0)[:40] if m else ""


def _paragraph_inline(lines: list[str]) -> str:
    """Join paragraph lines; two trailing spaces or a backslash make a hard break."""
    parts: list[str] = []
    for k, line in enumerate(lines):
        last = k == len(lines) - 1
        text = line.strip() if last else line.lstrip()
        hard = False
        if not last:
            if text.endswith("  "):
                hard = True
            elif text.endswith("\\") and not text.endswith("\\\\"):
                hard = True
                text = text[:-1]
            text = text.rstrip()
        parts.append(text + ("\x00BR\x00" if hard else ("\n" if not last else "")))
    html_text = _inline("".join(parts))
    return html_text.replace("\x00BR\x00", "<br>\n")


# ---- inline ------------------------------------------------------------------------------
_ESCAPABLE = set("\\`*_{}[]()#+-.!|~<>$\"'")
_AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^\s<>]+)>", re.IGNORECASE)
_BARE_URL = re.compile(r"(?<![\w/@])((?:https?://|www\.)[^\s<>()]+(?:\([^\s<>()]*\)[^\s<>()]*)*)", re.IGNORECASE)
_TRAIL_PUNCT = ".,:;!?'\""
_TICKS = re.compile("`+")


def _inline(text: str, links: bool = True) -> str:
    return _Inline(text, links).run()


class _Inline:
    def __init__(self, text: str, links: bool = True) -> None:
        self.s = text
        self.links = links  # not inside the label of a link
        self.out: list[str] = []
        # finished HTML pieces, protected from the emphasis pass by placeholders
        self.tokens: list[str] = []
        self.brackets = _pairs(text, "[", "]")
        self.parens = _pairs(text, "(", ")", stop="\n")
        self.gone: set[str] = set()  # marks that do not come again
        self.ticks: dict[int, list[int]] = {}  # length of a run of backticks -> where such runs start, the last one first
        for m in reversed(list(_TICKS.finditer(text))):
            self.ticks.setdefault(len(m[0]), []).append(m.start())

    def _token(self, html_text: str) -> str:
        self.tokens.append(html_text)
        return f"\x01{len(self.tokens) - 1}\x02"

    def _untoken(self, text: str) -> str:
        return _TOKEN_RE.sub(lambda m: self.tokens[int(m.group(1))], text)

    def _find(self, mark: str, start: int) -> int:
        """Like `str.find`, but text without the mark is searched for it only once."""
        at = -1 if mark in self.gone else self.s.find(mark, start)
        if at < 0:
            self.gone.add(mark)
        return at

    def _code_end(self, start: int, run: int) -> int:
        """Where the next run of exactly `run` backticks starts."""
        later = self.ticks.get(run, [])
        while later and later[-1] < start:
            later.pop()
        return later[-1] if later else -1

    def run(self) -> str:
        s = self.s
        i = 0
        n = len(s)
        buf: list[str] = []

        def flush() -> None:
            if buf:
                self.out.append(_emphasis("".join(buf)))
                buf.clear()

        while i < n:
            c = s[i]
            if c == "\x00":
                # placeholder for a hard break (see _paragraph_inline)
                end = s.find("\x00", i + 1)
                if end != -1:
                    buf.append(s[i:end + 1])
                    i = end + 1
                    continue
            if c == "\\" and i + 1 < n:
                nxt = s[i + 1]
                if nxt == "(":
                    end = self._find("\\)", i + 2)
                    if end != -1:
                        flush()
                        self.out.append(self._token(math_html(s[i + 2:end].strip(), display=False)))
                        i = end + 2
                        continue
                if nxt == "[":
                    end = self._find("\\]", i + 2)
                    if end != -1:
                        flush()
                        self.out.append(self._token(math_html(s[i + 2:end].strip(), display=True)))
                        i = end + 2
                        continue
                if nxt in _ESCAPABLE:
                    buf.append(self._token(esc(nxt)))
                    i += 2
                    continue
            if c == "`":
                run = _TICKS.match(s, i).end() - i  # type: ignore[union-attr]
                end = self._code_end(i + run, run)
                if end != -1:
                    code = s[i + run:end].replace("\n", " ")
                    if code.startswith(" ") and code.endswith(" ") and code.strip():
                        code = code[1:-1]
                    flush()
                    self.out.append(self._token(f"<code>{esc(code)}</code>"))
                    i = end + run
                    continue
                buf.append(s[i:i + run])
                i += run
                continue
            if c == "$":
                m = self._dollar_math(i)
                if m is not None:
                    end, body, display = m
                    flush()
                    self.out.append(self._token(math_html(body, display=display)))
                    i = end
                    continue
            if c == "<" and self.links:
                m = _AUTOLINK.match(s, i)
                if m:
                    flush()
                    url = m.group(1)
                    self.out.append(self._token(link(url, esc(url))))
                    i = m.end()
                    continue
            if c == "!" and i + 1 < n and s[i + 1] == "[":
                parsed = self._link(i + 1)
                if parsed is not None:
                    end, label, _url = parsed
                    flush()
                    alt = _plain(label)
                    self.out.append(self._token(f'<span class="img-alt">[{esc(alt)}]</span>' if alt else ""))
                    i = end
                    continue
            if c == "[" and self.links:
                parsed = self._link(i)
                if parsed is not None:
                    end, label, url = parsed
                    flush()
                    self.out.append(self._token(link(url, _inline(label, links=False))))
                    i = end
                    continue
            if c in "hHwW" and self.links and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] in "/@")):
                m = _BARE_URL.match(s, i)
                if m:
                    url = m.group(1).rstrip(_TRAIL_PUNCT)
                    if url:
                        flush()
                        href = url if not url.lower().startswith("www.") else "https://" + url
                        self.out.append(self._token(link(href, esc(url))))
                        i += len(url)
                        continue
            buf.append(c)
            i += 1
        flush()
        return self._untoken("".join(self.out))

    def _dollar_math(self, i: int) -> tuple[int, str, bool] | None:
        s = self.s
        if s.startswith("$$", i):
            end = s.find("$$", i + 2)
            if end != -1 and s[i + 2:end].strip():
                return end + 2, s[i + 2:end].strip(), True
            return None
        # $…$: not "$ ", not after a digit or another $, closing "$" not followed by a digit
        if i + 1 >= len(s) or s[i + 1].isspace() or (i > 0 and s[i - 1] in "$\\"):
            return None
        j = i + 1
        while True:
            end = s.find("$", j)
            if end == -1:
                return None
            if s[end - 1] == "\\":
                j = end + 1
                continue
            body = s[i + 1:end]
            if "\n\n" in body:
                return None
            if body.endswith(" ") or (end + 1 < len(s) and s[end + 1].isdigit()):
                return None
            return end + 1, body, False

    def _link(self, i: int) -> tuple[int, str, str] | None:
        """[label](url "title") starting at s[i] == '['. Returns (end, label, url)."""
        s = self.s
        j = self.brackets.get(i)
        k = self.parens.get(j + 1) if j is not None else None
        if j is None or k is None:
            return None
        label = s[i + 1:j]
        target = s[j + 2:k].strip()
        if target.startswith("<") and ">" in target:
            url = target[1:target.index(">")]
        else:
            url = target.split()[0] if target else ""
        return k + 1, label, url


def _pairs(s: str, opening: str, closing: str, stop: str = "") -> dict[int, int]:
    """Where each opening bracket closes, found in one pass. A pair never spans `stop`."""
    pairs: dict[int, int] = {}
    waiting: list[int] = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == opening:
            waiting.append(i)
        elif ch == closing and waiting:
            pairs[waiting.pop()] = i
        elif ch == stop:
            waiting.clear()
        i += 1
    return pairs


_TOKEN_RE = re.compile("\x01(\\d+)\x02")


def _plain(markdown: str) -> str:
    """Alt text: Markdown markers removed."""
    return re.sub(r"[*_`~\[\]]", "", markdown).strip()


# What opens and what closes each mark, with something between them that does not start or end with a space
_MARKS = [(re.compile(opening), re.compile(closing), tag) for opening, closing, tag in (
    (r"\*\*(?=\S)", r"(?<=\S)\*\*", "strong"),
    (r"__(?=\S)", r"(?<=\S)__", "strong"),
    (r"~~(?=\S)", r"(?<=\S)~~", "del"),
    (r"(?<!\*)\*(?=[^\s*])", r"(?<=[^\s*])\*(?!\*)", "em"),
    (r"(?<![A-Za-z0-9_])_(?=[^\s_])", r"(?<=[^\s_])_(?![A-Za-z0-9_])", "em"),
)]


def _wrap(text: str, opening: re.Pattern[str], closing: re.Pattern[str], tag: str) -> str:
    """Every mark with the next one that closes it. Where none follows, none follows a later mark either: one pass."""
    out: list[str] = []
    done = 0
    while (first := opening.search(text, done)) and (last := closing.search(text, first.end() + 1)):
        out += [text[done:first.start()], f"<{tag}>", text[first.end():last.start()], f"</{tag}>"]
        done = last.end()
    return "".join([*out, text[done:]])


def _emphasis(text: str) -> str:
    """Escape plain text and apply **strong**, *em*, _em_, ~~del~~ (tokens stay as they are)."""
    out = esc(text)
    # esc() leaves \x01n\x02 tokens and \x00BR\x00 untouched
    for _ in range(3):
        before = out
        for mark in _MARKS:
            out = _wrap(out, *mark)
        if out == before:
            break
    return out


# ---- math: TeX subset -> MathML ----------------------------------------------------------
class Unsupported(Exception):
    """TeX outside the subset: the caller falls back to the source."""


GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ϵ", "varepsilon": "ε", "zeta": "ζ",
    "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ",
    "upsilon": "υ", "phi": "ϕ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
    "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}
OPERATORS = {
    "cdot": "⋅", "times": "×", "div": "÷", "pm": "±", "mp": "∓", "ast": "∗", "star": "⋆", "circ": "∘",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "neq": "≠", "ne": "≠", "approx": "≈", "sim": "∼",
    "simeq": "≃", "equiv": "≡", "propto": "∝", "ll": "≪", "gg": "≫",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "Rightarrow": "⇒", "Leftarrow": "⇐",
    "leftrightarrow": "↔", "Leftrightarrow": "⇔", "implies": "⟹", "iff": "⟺", "mapsto": "↦",
    "in": "∈", "notin": "∉", "ni": "∋", "subset": "⊂", "subseteq": "⊆", "supset": "⊃", "supseteq": "⊇",
    "cup": "∪", "cap": "∩", "setminus": "∖", "emptyset": "∅", "forall": "∀", "exists": "∃", "neg": "¬",
    "land": "∧", "lor": "∨", "wedge": "∧", "vee": "∨", "partial": "∂", "nabla": "∇", "infty": "∞",
    "ldots": "…", "cdots": "⋯", "dots": "…", "vdots": "⋮", "prime": "′", "degree": "°", "angle": "∠",
    "perp": "⊥", "parallel": "∥", "mid": "∣", "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋",
    "lceil": "⌈", "rceil": "⌉", "{": "{", "}": "}", "|": "‖", "%": "%", "#": "#", "&": "&", "_": "_", "$": "$",
}
LARGE_OPS = {"sum": "∑", "prod": "∏", "int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮", "bigcup": "⋃",
             "bigcap": "⋂", "coprod": "∐"}
FUNCTIONS = {"sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh",
             "log", "ln", "lg", "exp", "lim", "max", "min", "sup", "inf", "det", "gcd", "deg", "dim", "ker",
             "arg", "Pr", "mod"}
LIMIT_FUNCTIONS = {"lim", "max", "min", "sup", "inf"}
SPACES = {",": "0.1667em", ":": "0.2222em", ";": "0.2778em", "quad": "1em", "qquad": "2em", " ": "0.25em",
          "!": "0em"}
ACCENTS = {"hat": "^", "bar": "¯", "vec": "→", "dot": "˙", "ddot": "¨", "tilde": "~", "overline": "¯"}
FONTS = {"mathrm": "normal", "mathbf": "bold", "mathit": "italic", "mathbb": "double-struck",
         "mathcal": "script", "boldsymbol": "bold", "operatorname": "normal"}
IGNORED = {"left", "right", "big", "Big", "bigg", "Bigg", "displaystyle", "limits", "nolimits", "textstyle"}
MATH_MAX = 2000


def math_html(tex: str, display: bool) -> str:
    """MathML for a TeX subset, else the TeX source as <code class="math">."""
    tex = tex.strip()
    if not tex:
        return ""
    try:
        if len(tex) > MATH_MAX:
            raise Unsupported("too long")
        body = _TexParser(tex).parse()
    except (Unsupported, IndexError, RecursionError):
        cls = "math math-display" if display else "math"
        code = f'<code class="{cls}">{esc(tex)}</code>'
        return f'<div class="math-block">{code}</div>' if display else code
    attr = ' display="block"' if display else ""
    return (
        f'<math xmlns="http://www.w3.org/1998/Math/MathML"{attr}><semantics><mrow>{body}</mrow>'
        f'<annotation encoding="application/x-tex">{esc(tex)}</annotation></semantics></math>'
    )


class _TexParser:
    def __init__(self, tex: str) -> None:
        self.s = tex
        self.i = 0
        self.depth = 0

    def parse(self) -> str:
        out = self._row(end=None)
        if self.i < len(self.s):
            raise Unsupported("trailing")
        return out

    def _skip_ws(self) -> None:
        while self.i < len(self.s) and self.s[self.i].isspace():
            self.i += 1

    def _row(self, end: str | None) -> str:
        parts: list[str] = []
        while True:
            self._skip_ws()
            if self.i >= len(self.s):
                if end is not None:
                    raise Unsupported("unclosed group")
                break
            if end is not None and self.s[self.i] == end:
                self.i += 1
                break
            if self.s[self.i] == "}":
                raise Unsupported("stray brace")
            atom = self._atom()
            if atom is None:
                continue
            atom = self._scripts(atom)
            parts.append(atom)
        return "".join(parts)

    def _scripts(self, base: str) -> str:
        sub = sup = None
        while True:
            self._skip_ws()
            if self.i >= len(self.s):
                break
            c = self.s[self.i]
            if c == "^" and sup is None:
                self.i += 1
                sup = self._argument()
            elif c == "_" and sub is None:
                self.i += 1
                sub = self._argument()
            elif c == "'" and sup is None:
                primes = 0
                while self.i < len(self.s) and self.s[self.i] == "'":
                    primes += 1
                    self.i += 1
                sup = "<mo>" + "′" * primes + "</mo>"
            else:
                break
        if sub is not None and sup is not None:
            return f"<msubsup>{base}{sub}{sup}</msubsup>"
        if sub is not None:
            return f"<msub>{base}{sub}</msub>"
        if sup is not None:
            return f"<msup>{base}{sup}</msup>"
        return base

    def _argument(self) -> str:
        """One argument: {group} or a single atom, wrapped in mrow."""
        self._skip_ws()
        if self.i >= len(self.s):
            raise Unsupported("missing argument")
        if self.s[self.i] == "{":
            self.i += 1
            return f"<mrow>{self._group_body()}</mrow>"
        atom = self._atom()
        if atom is None:
            raise Unsupported("empty argument")
        return f"<mrow>{atom}</mrow>"

    def _group_body(self) -> str:
        self.depth += 1
        if self.depth > 40:
            raise Unsupported("too deep")
        try:
            return self._row(end="}")
        finally:
            self.depth -= 1

    def _raw_group(self) -> str:
        """{text} as raw text (for \\text)."""
        self._skip_ws()
        if self.i >= len(self.s) or self.s[self.i] != "{":
            raise Unsupported("expected {")
        depth = 0
        start = self.i + 1
        while self.i < len(self.s):
            c = self.s[self.i]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    text = self.s[start:self.i]
                    self.i += 1
                    return text
            self.i += 1
        raise Unsupported("unclosed text")

    def _atom(self) -> str | None:
        s = self.s
        c = s[self.i]
        if c == "{":
            self.i += 1
            return f"<mrow>{self._group_body()}</mrow>"
        if c == "\\":
            return self._command()
        if c.isdigit() or (c == "." and self.i + 1 < len(s) and s[self.i + 1].isdigit()):
            j = self.i
            while j < len(s) and (s[j].isdigit() or (s[j] == "." and j + 1 < len(s) and s[j + 1].isdigit())):
                j += 1
            num = s[self.i:j]
            self.i = j
            return f"<mn>{esc(num)}</mn>"
        if c.isalpha():
            self.i += 1
            return f"<mi>{esc(c)}</mi>"
        if c in "+-=<>()[]|,;:!/.*?":
            self.i += 1
            ch = {"-": "−", "*": "∗"}.get(c, c)
            if c in "()[]|":
                return f'<mo stretchy="false">{esc(ch)}</mo>'
            return f"<mo>{esc(ch)}</mo>"
        if c in "&~":
            if c == "&":
                raise Unsupported("alignment")
            self.i += 1
            return '<mspace width="0.25em"></mspace>'
        if ord(c) > 127:
            self.i += 1
            return f"<mi>{esc(c)}</mi>"
        raise Unsupported(f"char {c!r}")

    def _command(self) -> str | None:
        s = self.s
        self.i += 1
        if self.i >= len(s):
            raise Unsupported("lone backslash")
        if not s[self.i].isalpha():
            name = s[self.i]
            self.i += 1
        else:
            j = self.i
            while j < len(s) and s[j].isalpha():
                j += 1
            name = s[self.i:j]
            self.i = j
        if name == "\\":
            raise Unsupported("line break")
        if name in SPACES:
            return f'<mspace width="{SPACES[name]}"></mspace>'
        if name in IGNORED:
            return None
        if name in GREEK:
            return f"<mi>{GREEK[name]}</mi>"
        if name in OPERATORS:
            return f"<mo>{esc(OPERATORS[name])}</mo>"
        if name in LARGE_OPS:
            return f'<mo largeop="true">{LARGE_OPS[name]}</mo>'
        if name in FUNCTIONS:
            return f"<mi>{name}</mi>"
        if name in ("frac", "dfrac", "tfrac"):
            num = self._argument()
            den = self._argument()
            return f"<mfrac>{num}{den}</mfrac>"
        if name == "binom":
            top = self._argument()
            bottom = self._argument()
            return (f'<mrow><mo>(</mo><mfrac linethickness="0">{top}{bottom}</mfrac><mo>)</mo></mrow>')
        if name == "sqrt":
            self._skip_ws()
            if self.i < len(s) and s[self.i] == "[":
                end = s.find("]", self.i)
                if end == -1:
                    raise Unsupported("unclosed root index")
                index = _TexParser(s[self.i + 1:end]).parse()
                self.i = end + 1
                return f"<mroot>{self._argument()}<mrow>{index}</mrow></mroot>"
            return f"<msqrt>{self._argument()}</msqrt>"
        if name in ("text", "textrm", "textit", "textbf", "mbox"):
            return f"<mtext>{esc(self._raw_group())}</mtext>"
        if name in FONTS:
            variant = FONTS[name]
            if name == "operatorname":
                return f"<mi>{esc(self._raw_group())}</mi>"
            return f'<mstyle mathvariant="{variant}">{self._argument()}</mstyle>'
        if name in ACCENTS:
            return f'<mover accent="true">{self._argument()}<mo>{ACCENTS[name]}</mo></mover>'
        raise Unsupported(f"command {name}")
