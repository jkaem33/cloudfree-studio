"""Markdown to static HTML for the offline chat export (no dependencies, no scripts).

Covers what chat answers use (GitHub-flavoured Markdown as the web interface renders it
with remark-gfm): paragraphs, hard breaks, ATX headings (shifted to h3-h6 like the chat
view), emphasis, strong, strikethrough, inline code, fenced code blocks, block quotes,
nested lists (also task lists), GFM tables, thematic breaks, links and autolinks, footnotes
(a raised number in the text, the notes as a list at its end).
Images in Markdown become their alt text (an export never loads anything). Raw HTML is
escaped, never passed through.

Math (`$…$`, `$$…$$`, `\\(…\\)`, `\\[…\\]`) becomes MathML (`tex_math.py`); anything outside
its subset of TeX stays readable as the source in `<code class="math">`.

`render(text)` never raises: on an internal error the text comes back escaped in a
paragraph. Links keep only http, https and mailto targets and always get
`rel="noopener noreferrer"`.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from itertools import pairwise

from . import charts, choices, i18n
from .i18n import msg
from .tex_math import esc, math_html

log = logging.getLogger("studio.markdown_html")

# Nesting depth for block quotes and lists (deeper levels render as plain text)
MAX_DEPTH = 12
# Table cells in one file; a table that does not fit any more is shown as it was written
MAX_CELLS = 200_000
SAFE_SCHEMES = ("http://", "https://", "mailto:")

i18n.register({
    "markdown.footnotes": {"en": "Footnotes", "de": "Fußnoten"},
})

# The renderer marks finished pieces and hard breaks with control characters: none may come from the text
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class Room:
    """The cells that still fit into a file. A row of one character is as wide as the header of its table, so a short
    text can make more cells than the memory holds."""

    def __init__(self) -> None:
        self.cells = MAX_CELLS
        self.noted = 0  # texts with footnotes: each has its own numbers, so their links need the number of the text too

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
        return _with_notes(lines, room or Room())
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


# ---- footnotes ---------------------------------------------------------------------------
_NOTE = re.compile(r"^ {0,3}\[\^([^\]\s]{1,80})\]: ?(.*)$")
_NOTE_MARK = re.compile(r"\[\^([^\]\s]{1,80})\]")


class _Notes:
    """The footnotes of one text, numbered in the order in which the text names them."""

    def __init__(self, texts: dict[str, list[str]], n: int) -> None:
        self.texts, self.n = texts, n
        self.order: list[str] = []
        self.at: dict[str, int] = {}

    def mark(self, name: str) -> str | None:
        key = name.lower()
        if key not in self.texts:
            return None
        first = key not in self.at
        if first:
            self.order.append(key)
        at = self.at.setdefault(key, len(self.order))
        back = f' id="fnref{self.n}-{at}"' if first else ""
        return f'<sup><a href="#fn{self.n}-{at}"{back}>{at}</a></sup>'


def _with_notes(lines: list[str], room: Room) -> str:
    rest, texts = _take_notes(lines)
    if not texts:
        return _Blocks(lines, 0, room).render()
    room.noted += 1
    notes = _Notes(texts, room.noted)
    out = [_Blocks(rest, 0, room, notes).render()]
    items: list[str] = []
    left = iter(texts)
    while len(items) < len(texts):
        if len(items) == len(notes.order):  # nobody names it: it comes last, so that nothing is lost
            notes.mark(next(key for key in left if key not in notes.at))
        n = len(items) + 1  # a note may name another one
        items.append(f'<li id="fn{notes.n}-{n}">{_Blocks(texts[notes.order[n - 1]], 1, room, notes).render()}</li>')
    out.append(f'<section class="footnotes"><h6>{esc(msg("markdown.footnotes"))}</h6>\n<ol>\n' + "\n".join(items) + "\n</ol></section>")
    return "\n".join(out)


def _take_notes(lines: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """The lines without "[^1]: …", and those texts by their name."""
    rest: list[str] = []
    texts: dict[str, list[str]] = {}
    note: list[str] | None = None
    fence = ""
    for i, line in enumerate(lines):
        if fence:
            end = line.strip()
            if end.startswith(fence) and set(end) == {fence[0]}:
                fence = ""
        elif found := _NOTE.match(line):
            note = [found[2]]
            if found[1].lower() not in texts:
                texts[found[1].lower()] = note
            continue
        elif opened := FENCE.match(line):
            fence, note = opened[2], None
        if note is not None:
            if line.startswith("    "):
                note.append(line[4:])
                continue
            if _blank(line):
                following = next((later for later in lines[i + 1:i + 20] if not _blank(later)), "")
                if following.startswith("    "):
                    note.append("")
                    continue
            elif not _blank(note[-1]) and not _starts_block(line):
                note.append(line)  # goes on without being indented
                continue
            note = None
        rest.append(line)
    return rest, texts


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


_MONTH = re.compile(r"[*_]*(?:J[aä]n(?:uar|ner)?|Feb(?:ruar|er)?|März?|Apr(?:il)?|Mai|Juni?|Juli?|Aug(?:ust)?|Sept?(?:ember)?|Okt(?:ober)?"
                    r"|Nov(?:ember)?|Dez(?:ember)?)(?![^\W_])", re.IGNORECASE)


def _numbers(written: list[int], items: list[list[str]]) -> list[str]:
    """The attribute of each item with its number as it is written: "14. Mai … / 16. Mai …" are not 14 and 15. None if
    counting from the first gives the same, or if a 1 or 0 comes twice in a row: then the list is meant to be counted,
    unless it is the first of a month. The chat reads it the same way (web: lib/writtenAs.ts)."""
    counted = all(n == written[0] + i for i, n in enumerate(written))
    if counted or any(a == b < 2 and not _MONTH.match(item[0]) for (a, b), item in zip(pairwise(written), items[1:], strict=True)):
        return [""] * len(written)
    return [f' value="{n}"' for n in written]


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
    notes: _Notes | None = None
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
                self.out.append(f"<h{level}>{_inline(_heading_text(m), notes=self.notes)}</h{level}>")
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
        self.out.append("<blockquote>\n" + _Blocks(inner, self.depth + 1, self.room, self.notes).render() + "\n</blockquote>")
        return j

    def _list(self, i: int, first: tuple[str, int, int, str, str | None]) -> int:
        kind, base_indent, _, _, start = first
        items: list[list[str]] = []
        written: list[int] = []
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
                written.append(int(marker[4] or 0))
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
        numbers = _numbers(written, items)
        for item, number in zip(items, numbers, strict=True):
            body = item
            check = ""
            if body:
                t = _TASK.match(body[0])
                if t:
                    checked = " checked" if t.group(1) in "xX" else ""
                    check = f'<input type="checkbox" disabled{checked}> '
                    body = [body[0][t.end():], *body[1:]]
            inner = _Blocks(body, self.depth + 1, self.room, self.notes).render()
            if not loose and inner.startswith("<p>"):
                # tight list: first paragraph without <p>
                end = inner.find("</p>")
                inner = inner[3:end] + inner[end + 4:]
            elif check and inner.startswith("<p>"):
                check, inner = "", f"<p>{check}{inner[3:]}"
            parts.append(f"<li{number}>{check}{inner}</li>")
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
            return f"<{tag}{style}>{_inline(text, notes=self.notes)}</{tag}>"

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
        self.out.append("<p>" + _paragraph_inline(buf, self.notes) + "</p>")
        return j


def _lang_name(lang: str) -> str:
    m = re.match(r"[A-Za-z0-9_+#.-]+", lang)
    return m.group(0)[:40] if m else ""


def _paragraph_inline(lines: list[str], notes: _Notes | None = None) -> str:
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
    html_text = _inline("".join(parts), notes=notes)
    return html_text.replace("\x00BR\x00", "<br>\n")


# ---- inline ------------------------------------------------------------------------------
_ESCAPABLE = set("\\`*_{}[]()#+-.!|~<>$\"'")
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^\s<>]+)>", re.IGNORECASE)
_BARE_URL = re.compile(r"(?<![\w/@])((?:https?://|www\.)[^\s<>()]+(?:\([^\s<>()]*\)[^\s<>()]*)*)", re.IGNORECASE)
_TRAIL_PUNCT = ".,:;!?'\""
_TICKS = re.compile("`+")


def _inline(text: str, links: bool = True, notes: _Notes | None = None) -> str:
    return _Inline(text, links, notes).run()


class _Inline:
    def __init__(self, text: str, links: bool = True, notes: _Notes | None = None) -> None:
        self.s = text
        self.notes = notes
        self.links = links  # not inside the label of a link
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
                        buf.append(self._token(math_html(s[i + 2:end].strip(), display=False)))
                        i = end + 2
                        continue
                if nxt == "[":
                    end = self._find("\\]", i + 2)
                    if end != -1:
                        buf.append(self._token(math_html(s[i + 2:end].strip(), display=True)))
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
                    buf.append(self._token(f"<code>{esc(code)}</code>"))
                    i = end + run
                    continue
                buf.append(s[i:i + run])
                i += run
                continue
            if c == "$":
                m = self._dollar_math(i)
                if m is not None:
                    end, body, display = m
                    buf.append(self._token(math_html(body, display=display)))
                    i = end
                    continue
            if c == "<" and (m := _BREAK.match(s, i)):  # models write it in the cells of a table
                buf.append(self._token("<br>"))
                i = m.end()
                continue
            if c == "<" and self.links:
                m = _AUTOLINK.match(s, i)
                if m:
                    url = m.group(1)
                    buf.append(self._token(link(url, esc(url))))
                    i = m.end()
                    continue
            if c == "!" and i + 1 < n and s[i + 1] == "[":
                parsed = self._link(i + 1)
                if parsed is not None:
                    end, label, _url = parsed
                    alt = _plain(label)
                    buf.append(self._token(f'<span class="img-alt">[{esc(alt)}]</span>' if alt else ""))
                    i = end
                    continue
            if c == "[" and self.notes and (m := _NOTE_MARK.match(s, i)) and (mark := self.notes.mark(m[1])):
                buf.append(self._token(mark))
                i = m.end()
                continue
            if c == "[" and self.links:
                parsed = self._link(i)
                if parsed is not None:
                    end, label, url = parsed
                    buf.append(self._token(link(url, _inline(label, links=False))))
                    i = end
                    continue
            if c in "hHwW" and self.links and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] in "/@")):
                m = _BARE_URL.match(s, i)
                if m:
                    url = m.group(1).rstrip(_TRAIL_PUNCT)
                    if url:
                        href = url if not url.lower().startswith("www.") else "https://" + url
                        buf.append(self._token(link(href, esc(url))))
                        i += len(url)
                        continue
            buf.append(c)
            i += 1
        return self._untoken(_emphasis("".join(buf)))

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


_STAR = re.compile(r"(?<=[^\W_])\*(?=[^\W_])")
_PLAIN_STAR = "\x03"
_ENDING = re.compile(r"in(nen)?(?![^\W_])", re.IGNORECASE)


def _plain_stars(text: str) -> str:
    """A single star between two letters stands for itself ("Nutzer*innen und Bürger*innen", "3*4"). It is a mark only
    where it clearly belongs to one at the edge of the same word: "*Haus*tür", "Haus*tür*". The chat reads it the same
    way (web: lib/writtenAs.ts)."""
    if not _STAR.search(text):
        return text
    lines = re.split("(\n|\x00BR\x00)", text)
    for i, line in enumerate(lines):
        chars = list(line)
        for word in re.finditer(r"\S+", line):
            for star in _STAR.finditer(line, word.start(), word.end()):
                at = star.start()
                before = line.rfind("*", word.start(), at)
                opens = before >= 0 and chars[before] == "*" and line[before - 1:before] != "*"
                other = line.find("*", at + 1)
                behind = line[other + 1:other + 2]
                closes = other > 0 and not line[other - 1].isspace() and not behind.isalnum() and behind != "*"
                if closes and other < word.end():
                    own = opens or _ENDING.match(line, at + 1)
                else:
                    own = not opens or closes
                if own:
                    chars[at] = _PLAIN_STAR
        lines[i] = "".join(chars)
    return "".join(lines)


_MARK = re.compile(r"\*+|_+|~~+")
# A longer row of marks is a line, and only the last so many open marks wait for their end: nobody nests deeper
ROW_MAX = 12
WAITING_MAX = 20


@dataclass(slots=True)
class _Mark:
    """A run of stars, underscores or tildes: how many are still to be paired, and the tags made of the others."""
    sign: str
    left: int
    opens: bool = False
    closes: bool = False
    least: int = 1  # as many marks at once, or it does not close
    ends: list[str] = field(default_factory=list)
    starts: list[str] = field(default_factory=list)

    def fits(self, opener: _Mark) -> bool:
        if self.sign != opener.sign or opener.left < self.least or (self.sign == "~" and opener.left != self.left):
            return False
        return not ((self.opens or (opener.closes and opener.least == 1)) and self.left % 3 and (opener.left + self.left) % 3 == 0)


def _beside(char: str) -> str:
    """What stands beside a mark: " " for a blank or the edge, "." for a sign (also a finished piece), "" for a letter."""
    if not char or char == "\x00" or char.isspace():
        return " "
    return "." if char in "\x01\x02\x03" or unicodedata.category(char)[0] in "PS" else ""


def _mark(text: str, m: re.Match[str]) -> _Mark:
    last = text[m.start() - 1:m.start()]
    before, after = _beside(last), _beside(text[m.end():m.end() + 1])
    mark = _Mark(m[0][0], len(m[0]))
    opens = not after or (after == "." and bool(before))
    closes = not before or (before == "." and bool(after))
    if mark.sign == "_":
        opens, closes = opens and (bool(before) or not closes), closes and (bool(after) or not opens)
    elif not closes and mark.left > 1 and before == "." and unicodedata.category(last) != "Ps":
        closes, mark.least = True, 2  # "**Note:**Text": the chat shows the stars, a document is better off without
    mark.opens, mark.closes = opens, closes
    return mark


def _emphasis(text: str) -> str:
    """Escape plain text and apply **strong**, *em*, _em_, ~~del~~ (tokens stay as they are). The marks are paired as in
    CommonMark, so as in the chat: "**5 €*** now" is bold with a star behind it."""
    text = _plain_stars(text)
    parts: list[str | _Mark] = []
    waiting: list[_Mark] = []
    done = 0
    for m in _MARK.finditer(text):
        parts.append(esc(text[done:m.start()]))
        done = m.end()
        mark = _mark(text, m)
        parts.append(mark)
        if mark.left > ROW_MAX or (mark.sign == "~" and mark.left != 2):
            continue
        while mark.closes and mark.left:
            at = next((i for i in range(len(waiting) - 1, -1, -1) if mark.fits(waiting[i])), -1)
            if at < 0:
                break
            opener = waiting[at]
            use = min(2, mark.left, opener.left)
            tag = "del" if mark.sign == "~" else "strong" if use == 2 else "em"
            mark.ends.append(f"</{tag}>")
            opener.starts.append(f"<{tag}>")
            mark.left -= use
            opener.left -= use
            del waiting[at + bool(opener.left):]
        if mark.opens and mark.left:
            waiting = [*waiting[1 - WAITING_MAX:], mark]
    parts.append(esc(text[done:]))
    return "".join(
        part if isinstance(part, str) else "".join([*part.ends, part.sign * part.left, *reversed(part.starts)]) for part in parts
    ).replace(_PLAIN_STAR, "*")
