"""An answer or a chat as a PowerPoint file (.pptx).

`outline` turns the parsed Markdown (`office_export.Blocks`) into slides: every heading is a slide,
its text, lists, tables, charts and pictures are the content, "Speaker notes: …" goes into the notes. `Layout`
places the content: text is measured, what does not fit goes on on the next slide with the same title
("Costs (2)"), a table repeats its header row. Charts are real PowerPoint charts with their numbers in
an embedded workbook. `_package` writes the file, with real layouts and placeholders, so the
presentation can be given another design. Nothing is left out without a word: what has no place on a
slide (a long question, the sources of a chat, names of attachments) stands in the notes; the sources one answer names
are its last slide.
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from xml.sax.saxutils import quoteattr
from zipfile import ZIP_DEFLATED, ZipFile

from . import choices, charts, i18n
from .chat_html import IMAGE_BUDGET, ImageLoader, load_image
from .export import date_text, document_label, numbered, source_label
from .i18n import msg
from .markdown_html import FENCE, Room, render
from .office_export import BASE, FONT, REL, XML, Blocks, Picture, Run, clean, em as _em, picture, plain
from .pptx_text import MAX_SLIDES

i18n.register({
    "pptx.untitled": {"en": "Presentation", "de": "Präsentation"},
    "pptx.table": {"en": "Table", "de": "Tabelle"},
    "pptx.chart": {"en": "Chart", "de": "Diagramm"},
    "pptx.picture": {"en": "Image", "de": "Bild"},
    "pptx.question": {"en": "Question: {text}", "de": "Frage: {text}"},
    "pptx.attached": {"en": "Attached: {names}", "de": "Angehängt: {names}"},
    "pptx.images": {"en": "Images: {names}", "de": "Bilder: {names}"},
    "pptx.sources": {"en": "Sources: {sources}", "de": "Fundstellen: {sources}"},
    "pptx.stopped": {"en": "The answer was stopped.", "de": "Die Antwort wurde abgebrochen."},
    "pptx.truncated": {"en": "The answer was cut short.", "de": "Die Antwort wurde gekürzt."},
    "pptx.summary": {"en": "Summary of the earlier chat", "de": "Zusammenfassung des früheren Chats"},
    "pptx.full": {"en": "The rest does not fit: a presentation holds {count} slides. The whole text is in the chat.",
                  "de": "Der Rest passt nicht hinein: Eine Präsentation fasst {count} Folien. Der ganze Text steht im Chat."},
})

A = BASE + "drawingml/2006/main"
P = BASE + "presentationml/2006/main"
C = BASE + "drawingml/2006/chart"
NS = f'xmlns:a="{A}" xmlns:r="{REL}" xmlns:p="{P}"'
PT = 12700
WIDTH, HEIGHT = 12_192_000, 6_858_000  # 16:9
# the area below the title, in points
LEFT, TOP, WIDE, HIGH = 50.4, 122.0, 859.2, 366.0
GAP = 12.0
LINE = 1.2
CODE_FONT = "Courier New"
SIZES = {"text": (24, 20, 18), "quote": (20, 20, 18), "code": (16, 16, 16), "sub": (24, 24, 24)}
# few words in large letters; the more text, the smaller; below the last size it goes on on the next slide
SCALES, FULL = (1.0, 0.92, 0.84, 0.76, 0.7), 0.84
INDENT = 22.5  # per list level
CHART_MIN = 200.0  # a chart or a picture is at least as high as this
ABREAST = 3  # pictures next to each other
TITLE_CHARS, TITLE_MOST = 120, 280
INTRO_CHARS = 400
TABLE_COLUMNS = 9
BREAK = "\ue0f0break\ue0f1"
CHART = "\ue0f0chart{}\ue0f1"
_OWN_MARKS = dict.fromkeys(map(ord, "\ue0f0\ue0f1"))  # what a text itself holds of them is taken out
NATIVE_SERIES = 6

_HR = re.compile(r"^ {0,3}([-*_])[ \t]*(?:\1[ \t]*){2,}$")
_SLIDE = re.compile(r"^(?:slide|folie|seite)\s*\d+\s*(?:[:.)–—-]\s*|$)", re.I)
_NAMED = re.compile(r"^(?:title|titel|überschrift|heading)\s*:\s*", re.I)
_AMOUNT = re.compile(r"[~≈<>+\-−–]?\s*(?:[€$£]\s*|[A-Z]{3}\s)?\d(?!\d?\.\s+[A-Za-z])[\d.,'’\s]*(?:%|€|\$|£|[A-Za-z²³/°]{1,5})?")
_NOTES = re.compile(r"^(?:speaker'?s? notes?|presenter'?s? notes?|notes|sprecher-?notizen|sprech-?notizen|vortrags-?notizen|"
                    r"notizen(?: für den vortrag)?|sprechertext)\s*:\s*", re.I)


# ---- Reading the Markdown ----------------------------------------------------------------------
def chart_spec(code: str) -> dict[str, Any] | None:
    """The numbers of a ```chart block, when PowerPoint can draw it; what the page shows as a table stays one."""
    chart = charts.read(code)
    if chart is None:
        return None
    kind = {"column": "bar", "donut": "pie", "doughnut": "pie"}.get(chart["type"], chart["type"])
    if kind == "pie":
        values = [v for v in chart["series"][0][1] if v is not None]
        if len(chart["series"]) > 1 or any(v < 0 for v in values) or not any(values):
            return None
    elif len(chart["series"]) > NATIVE_SERIES:
        return None
    return {**chart, "type": kind}


def blocks(markdown: str, room: Room | None = None) -> list[dict[str, Any]]:
    """The flat list of `office_export.Blocks` with two more kinds: "chart" and "break" (a line between two parts)."""
    room = room or Room()
    lines: list[str] = []
    found: dict[int, dict[str, Any]] = {}
    fence, language, start = "", "", 0
    markdown = choices.plain(markdown).translate(_OWN_MARKS)
    for line in markdown.replace("\r\n", "\n").split("\n"):
        if fence:
            lines.append(line)
            end = line.strip()
            if end.startswith(fence) and set(end) == {fence[0]}:
                if language == "chart" and (spec := chart_spec("\n".join(lines[start + 1:-1]))) \
                        and room.take(len(spec["labels"]) * len(spec["series"])):
                    lines[start:] = ["", CHART.format(len(found)), ""]
                    found[len(found)] = spec
                fence = ""
            continue
        opened = FENCE.match(line)
        if opened:
            fence, language, start = opened[2], opened[3].lower(), len(lines)
        named = re.fullmatch(r"\s*\*\*(.+?)\*\*\s*", line)
        # "**Slide 2: Costs**" directly above its text is a paragraph of its own
        lines.extend(("", BREAK, "") if _HR.match(line) else ("", line, "") if named and _SLIDE.match(named[1]) else (line,))
    out = []
    for block in Blocks(f"<main>{render(chr(10).join(lines), room=room)}</main>").blocks:
        text = plain(block["runs"]) if "runs" in block else ""
        if text == BREAK:
            out.append({"kind": "break"})
        elif (m := re.fullmatch(CHART.format(r"(\d+)"), text)) and found.get(int(m[1])):
            out.append({"kind": "chart", "spec": found.pop(int(m[1]))})
        else:
            if block["kind"] == "heading":
                block["level"] -= 2  # `render` starts at 3
            out.append(block)
    return out


def _strip(runs: list[Run], pattern: re.Pattern[str]) -> list[Run] | None:
    """The runs without what `pattern` finds at their start; None when it does not match."""
    found = pattern.match("".join(text for text, _ in runs).lstrip())
    if not found:
        return None
    left = len("".join(text for text, _ in runs)) - len("".join(text for text, _ in runs).lstrip()) + found.end()
    return cut(runs, left)[1]


def cut(runs: list[Run], at: int) -> tuple[list[Run], list[Run]]:
    first: list[Run] = []
    for i, (text, formats) in enumerate(runs):
        if at < len(text):
            head = [*first, (text[:at], formats)] if at else first
            return head, [(text[at:], formats), *runs[i + 1:]]
        first.append((text, formats))
        at -= len(text)
    return first, []


def _bold_line(block: dict[str, Any]) -> bool:
    runs = [r for r in block.get("runs", []) if r[0].strip()]
    return (block["kind"] == "text" and bool(runs) and all("b" in f for _, f in runs) and len(plain(runs)) <= 90
            and not _NOTES.match(plain(runs)))


def outline(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The parts of a text: {"level", "title" (runs), "body", "notes", "own"}; the first may have no title.

    `own`: the heading names a slide ("Slide 3: Costs"), so it is never put on the slide above. The footnotes are the
    last part, marked with "foot", and count for nothing that is decided from the headings."""
    end = next((i for i, b in enumerate(content) if b.get("foot")), len(content))
    content, foot = content[:end], content[end:]
    if sum(b["kind"] == "heading" for b in content) <= 1:
        # many models write **bold lines** where others write headings
        lines = [i for i, b in enumerate(content[:-1]) if _bold_line(b) and content[i + 1]["kind"] not in ("break", "heading")]
        if len(lines) > 1:
            for i in lines:
                content[i] = {"kind": "heading", "level": 2, "runs": [(t, f - {"b"}) for t, f in content[i]["runs"]]}
    parts: list[dict[str, Any]] = [{"level": 0, "title": None, "body": [], "notes": [], "own": False}]
    for block in content:
        if block["kind"] == "heading":
            own = _strip(block["runs"], _SLIDE)
            parts.append({"level": block["level"], "title": own if own is not None else block["runs"], "heading": block["runs"],
                          "body": [], "notes": [], "own": own is not None})
        else:
            parts[-1]["body"].append(block)
    last = parts[-1]
    breaks = [i for i, b in enumerate(last["body"]) if b["kind"] == "break"]
    if len(parts) > 1 and breaks:
        after = last["body"][breaks[-1] + 1:]
        if all(b["kind"] == "text" for b in after) and sum(len(plain(b["runs"])) for b in after) <= INTRO_CHARS:
            # "Shall I shorten it?" below the last line is said to the reader, not to the audience
            last["notes"] += [plain(b["runs"]) for b in after]
            del last["body"][breaks[-1]:]
    for part in parts:
        body, taking = [], False
        for block in part["body"]:
            if block["kind"] == "break":
                taking = False
                continue
            rest = _strip(block["runs"], _NOTES) if "runs" in block and block["kind"] in ("text", "quote", "item") else None
            if rest is not None:
                taking = not plain(rest)
                if not taking:
                    part["notes"].append(plain(rest))
            elif taking and "runs" in block:
                part["notes"].append(plain(block["runs"]))
            else:
                taking = False
                body.append(block)
        if part["own"] and not plain(part["title"]) and body and "runs" in body[0]:
            named = _strip(body[0]["runs"], _NAMED)  # "Slide 1", and below it "Title: Costs"
            if named and plain(named):
                part["title"], body = named, body[1:]
        if part["own"] and not plain(part["title"]):
            part["title"] = part["heading"]
        part["body"] = body
    if foot:
        parts.append({"level": 9, "title": foot[0]["runs"], "body": [b for b in foot[1:] if b["kind"] != "break"],
                      "notes": [], "own": False, "foot": True})
    return parts


# ---- Measuring ---------------------------------------------------------------------------------
def lines_of(text: str, size: float, width: float, em: float = 0) -> int:
    """How many lines the text takes; `em`: width of each character of a font where all are the same."""
    count = 0
    for line in text.split("\n"):
        used, count = 0.0, count + 1
        for word in re.findall(r"\S+\s*|\s+", line):
            wide = size * (len(word) * em or sum(map(_em, word)))
            if used and used + wide - size * 0.29 > width:
                count, used = count + 1, 0.0
            count += int(wide // width)  # a word longer than the line
            used += wide % width
    return count


def _size(block: dict[str, Any]) -> int:
    return SIZES.get(block["kind"], SIZES["text"])[min(block.get("depth", 0), 2)]


def _height(block: dict[str, Any], scale: float = 1.0) -> float:
    size = _size(block) * scale
    width = WIDE - 14.4 - (INDENT * (block.get("depth", 0) + 1) if block["kind"] in ("item", "quote") else 0)
    code = block["kind"] == "code"
    space = 0 if code else 12 if block["kind"] == "sub" else 6
    return lines_of("".join(t for t, _ in block["runs"]), size, width, 0.6 if code else 0) * size * LINE + space


def _pieces(block: dict[str, Any], most: float) -> list[dict[str, Any]]:
    """A paragraph higher than a slide in parts, cut at the end of a sentence or, without one, of a word."""
    if block["kind"] == "code":
        rows = "".join(t for t, _ in block["runs"]).rstrip("\n").split("\n")
        block = {**block, "runs": [], "kind": "code"}
        return [piece for row in rows for piece in _halves({**block, "runs": [(row, frozenset())]}, most)]
    return _halves(block, most)


def _halves(block: dict[str, Any], most: float) -> list[dict[str, Any]]:
    text = "".join(t for t, _ in block["runs"])
    if _height(block, FULL) <= most - 8 or len(text) < 2:
        return [block]
    middle = len(text) // 2
    ends = [m.end() for m in re.finditer(r"[.!?:;]\s+|\n", text)] or [m.end() for m in re.finditer(r"\s+", text)]
    ends = [e for e in ends if 0 < e < len(text)]
    first, rest = cut(block["runs"], min(ends, key=lambda e: abs(e - middle), default=middle))
    return _halves({**block, "runs": first}, most) + _halves({**block, "runs": rest, "first": False}, most)


# ---- Slides ------------------------------------------------------------------------------------
class Layout:
    """`self.slides`: {"kind": title|section|content, "title", "sub", "boxes", "notes"} in order."""

    def __init__(self, title: str, subtitle: str = "") -> None:
        self.slides: list[dict[str, Any]] = [
            {"kind": "title", "title": title, "sub": [[(subtitle, frozenset())]] if subtitle else [], "boxes": [], "notes": []}]
        self.room = Room()
        self.full = False

    def _add(self, kind: str, title: str, boxes: list[dict[str, Any]], notes: list[str]) -> None:
        if len(self.slides) >= MAX_SLIDES:
            self.full = True
            kind, title, boxes, notes = "section", msg("pptx.full", count=str(MAX_SLIDES)), [], []
            self.slides.pop()
        self.slides.append({"kind": kind, "title": title, "sub": [], "boxes": boxes, "notes": notes})

    def text(self, markdown: str, first: str | None = None, notes: list[str] | None = None,
             above: Sequence[dict[str, Any]] = (), below: Sequence[dict[str, Any]] = ()) -> None:
        """Adds a text. `first`: title for what stands before the first heading (the question of a chat).
        `above`, `below`: the pictures of the question and those of the answer."""
        if self.full:
            return
        parts = outline(blocks(markdown, self.room))
        if first is not None:
            parts[0]["title"] = [(first, frozenset())]
            parts[0]["notes"] = [*(notes or []), *parts[0]["notes"]]
            for part in parts[1:]:
                part["level"] += 1
        parts[0]["body"] = [*above, *parts[0]["body"], *below]
        self._parts(parts if first is not None or parts[0]["body"] or parts[0]["notes"] else parts[1:], first is not None)

    def _parts(self, parts: list[dict[str, Any]], chat: bool = False) -> None:
        merge = 4 if chat else 3  # a heading of this level or deeper may share the slide of the one above
        i = 0
        while i < len(parts) and not self.full:
            part = parts[i]
            under = i + 1
            while under < len(parts) and parts[under]["level"] > part["level"]:
                under += 1
            below = parts[i + 1:under]
            if (part["title"] is not None and below and all(p["level"] >= merge and not p["own"] for p in below)
                    and all("runs" in b for p in (part, *below) for b in p["body"])):
                body = list(part["body"])
                for p in below:
                    body += [{"kind": "sub", "runs": [(t, f | {"b"}) for t, f in p["title"]]}, *p["body"]]
                if sum(_height(b, SCALES[-1]) for b in body) + 8 <= HIGH:
                    self._content(part["title"], body, part["notes"] + [n for p in below for n in p["notes"]])
                    i = under
                    continue
            if not part["body"] and below:
                self._add("section", plain(part["title"] or []), [], part["notes"])
            else:
                self._content(part["title"], part["body"], part["notes"])
            i += 1

    def _content(self, title: list[Run] | None, body: list[dict[str, Any]], notes: list[str]) -> None:
        name = plain(title or []) or self.slides[0]["title"]
        if len(name) > TITLE_MOST:
            body = [{"kind": "sub", "runs": [(name, frozenset("b"))]}, *body]
            name = shortened(name, TITLE_CHARS)
        if not body:
            self._add("section", name, [], notes)
            return
        pages = self._flow(body)
        for n, boxes in enumerate(pages, 1):
            if self.full:
                return
            self._add("content", name if n == 1 else f"{name} ({n})", boxes, notes if n == 1 else [])

    def _flow(self, body: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        groups: list[tuple[str, Any]] = []
        for block in body:
            if block["kind"] == "chart":
                groups.append(("chart", block))
            elif block["kind"] == "table":
                groups += [("table", t) for t in _tables(block)]
            elif block["kind"] == "picture":
                if not groups or groups[-1][0] != "pictures" or len(groups[-1][1]["pictures"]) == ABREAST:
                    groups.append(("pictures", {"pictures": []}))
                groups[-1][1]["pictures"].append(block)
            else:
                if not groups or groups[-1][0] != "text":
                    groups.append(("text", []))
                groups[-1][1].extend(_pieces(block, HIGH))
        if len(groups) == 1 and groups[0][0] == "text":
            return [[{"kind": "text", "paragraphs": page, "y": 0.0, "h": HIGH, "scale": scale}]
                    for page, scale in _spread(groups[0][1])]
        pages: list[list[dict[str, Any]]] = []
        y = HIGH
        most = MAX_SLIDES - len(self.slides)  # one page more shows that something does not fit

        def add(box: dict[str, Any]) -> None:
            nonlocal y
            if y + box["h"] > HIGH + 1:
                pages.append([])
                y = 0.0
            box["y"] = y
            pages[-1].append(box)
            y += box["h"] + GAP

        for i, (kind, item) in enumerate(groups):
            if len(pages) > most:
                break
            if kind == "text":
                following = groups[i + 1] if i + 1 < len(groups) else None
                need = 0.0 if following is None else CHART_MIN if following[0] != "table" else _table_height(following[1], 4)
                for page in _pack(item, HIGH, first=HIGH - y if y < HIGH else 0):
                    high = _sum(page) + 8
                    if page[-1] is item[-1] and need and len(page) <= 3 and high + GAP + need <= HIGH < y + high + GAP + need:
                        y = HIGH  # the lines that introduce a table or chart stand on its slide
                    add({"kind": "text", "paragraphs": page, "h": min(high, HIGH), "scale": FULL})
            elif kind != "table":
                left = HIGH - y
                after = groups[i + 1][1] if i + 1 < len(groups) and groups[i + 1][0] == "text" else []
                below = _sum(after) + 8 + GAP if after else 0.0
                if left < CHART_MIN:
                    left = HIGH
                high = left - below if left - below >= CHART_MIN else left
                if kind == "pictures":
                    high = min(high, max(tall for _, _, tall in _abreast(item["pictures"], high)))
                add({**item, "kind": kind, "h": high})
            else:
                rows = item["rows"]
                while rows is not None and len(pages) <= most:
                    if y < HIGH and _table_height({**item, "rows": rows}, 4) > HIGH - y:
                        y = HIGH
                    now, rows = _table_rows({**item, "rows": rows}, HIGH - y if y < HIGH else HIGH)
                    add({"kind": "table", **item, "rows": now, "h": _table_height({**item, "rows": now})})
        return pages


def _abreast(pictures: list[dict[str, Any]], high: float) -> list[tuple[float, float, float]]:
    """(x, width, height) of pictures that stand side by side, none larger than it is on a screen."""
    room = (WIDE - 14.4 - GAP * (len(pictures) - 1)) / len(pictures)
    x, out = 7.2, []  # where the text of a slide starts
    for block in pictures:
        shown = block["picture"]
        scale = min(0.75, room / shown.width, high / shown.height)
        out.append((x, shown.width * scale, shown.height * scale))
        x += out[-1][1] + GAP
    return out


def shortened(text: str, most: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else (text[:most].rsplit(" ", 1)[0].rstrip(" ,;:.–-") or text[:most]) + "…"


def _sum(paragraphs: list[dict[str, Any]], scale: float = FULL) -> float:
    return sum(_height(p, scale) for p in paragraphs)


def _pack(paragraphs: list[dict[str, Any]], most: float, first: float = 0) -> list[list[dict[str, Any]]]:
    """Fills slides from the top. `first`: space that is left on the slide before."""
    pages: list[list[dict[str, Any]]] = [[]]
    room = (first or most) - 8
    for paragraph in paragraphs:
        high = _height(paragraph, FULL)
        if high > room and (pages[-1] or first):
            carry: list[dict[str, Any]] = []
            while len(carry) < 3 and len(pages[-1]) > 1 and (pages[-1][-1]["kind"] == "sub" or plain(pages[-1][-1]["runs"]).endswith(":")):
                carry.insert(0, pages[-1].pop())  # a line that announces what follows goes with it
            if pages[-1]:
                pages.append(carry)
            room = most - 8 - _sum(carry)
            first = 0
        pages[-1].append(paragraph)
        room -= high
    return [page for page in pages if page]


def _spread(paragraphs: list[dict[str, Any]]) -> list[tuple[list[dict[str, Any]], float]]:
    """Text without tables: on one slide if smaller letters are enough, else on slides that are equally full."""
    for scale in SCALES:
        if _sum(paragraphs, scale) + 8 <= HIGH:
            return [(paragraphs, scale)]
    count = len(_pack(paragraphs, HIGH))
    low, high = HIGH / 3, HIGH
    while high - low > 8:
        middle = (low + high) / 2
        pages = _pack(paragraphs, middle)
        fits = len(pages) <= count and all(_sum(page) + 8 <= HIGH for page in pages)
        low, high = (low, middle) if fits else (middle, high)
    return [(page, FULL) for page in _pack(paragraphs, high)]


# ---- Tables ------------------------------------------------------------------------------------
def _tables(block: dict[str, Any]) -> list[dict[str, Any]]:
    """The table as {"rows": texts and formats, "widths", "size"}; one with many columns in parts that repeat the first."""
    columns = max(map(len, block["rows"]), default=0)
    if not columns:
        return []
    rows = [row + [[]] * (columns - len(row)) for row in block["rows"]]
    picks = [list(range(columns))]
    if columns > TABLE_COLUMNS + 1:
        rest = list(range(1, columns))
        picks = [[0, *rest[i:i + TABLE_COLUMNS]] for i in range(0, len(rest), TABLE_COLUMNS)]
    out = []
    for pick in picks:
        part = [[row[i] for i in pick] for row in rows]
        size = 16 if len(pick) <= 4 else 14 if len(pick) <= 6 else 12 if len(pick) <= 8 else 11
        want = [min(48, max(5, max(len(plain(row[i])) for row in part))) for i in range(len(pick))]
        # columns with long text get more room, but not in proportion: short ones must stay readable
        want = [w ** 0.75 for w in want]
        widths = [WIDE * w / sum(want) for w in want]
        numbers = [len(part) > 1 and all(_AMOUNT.fullmatch(plain(row[i])) or plain(row[i]) in ("", "–", "-") for row in part[1:])
                   and any(plain(row[i]) for row in part[1:]) for i in range(len(pick))]
        most = HIGH - 60
        table = {"widths": widths, "size": size, "numbers": numbers}
        table["rows"] = [piece for row in part for piece in _row_pieces(row, table, most)]
        out.append(table)
    return out


def _row_height(row: list[list[Run]], table: dict[str, Any]) -> float:
    size = table["size"]
    most = max(lines_of("".join(t for t, _ in cell), size, width - 14.4) for cell, width in zip(row, table["widths"], strict=True))
    return most * size * LINE + 9


def _row_pieces(row: list[list[Run]], table: dict[str, Any], most: float) -> list[list[list[Run]]]:
    """A row higher than a slide goes on in the next row."""
    if _row_height(row, table) <= most:
        return [row]
    halves: tuple[list[list[Run]], list[list[Run]]] = ([], [])
    tallest = _row_height(row, table)
    for cell, width in zip(row, table["widths"], strict=True):
        text = "".join(t for t, _ in cell)
        high = lines_of(text, table["size"], width - 14.4) * table["size"] * LINE + 9
        spaces = [m.end() for m in re.finditer(r"\s+", text) if m.end() < len(text)]
        at = min(spaces, key=lambda e: abs(e - len(text) // 2), default=len(text) // 2) if high > tallest / 2 and len(text) > 1 else len(text)
        first, rest = cut(cell, at)
        halves[0].append(first)
        halves[1].append(rest)
    return _row_pieces(halves[0], table, most) + _row_pieces(halves[1], table, most)


def _table_height(table: dict[str, Any], rows: int | None = None) -> float:
    return sum(_row_height(row, table) for row in table["rows"][:rows])


def _table_rows(table: dict[str, Any], room: float) -> tuple[list[Any], list[Any] | None]:
    """The rows that fit, and the rest with the header row again."""
    rows, used, n = table["rows"], 0.0, 0
    while n < len(rows) and (n < 2 or used + _row_height(rows[n], table) <= room):
        used += _row_height(rows[n], table)
        n += 1
    return rows[:n], [rows[0], *rows[n:]] if n < len(rows) else None


# ---- Slide XML ---------------------------------------------------------------------------------
def _runs(runs: list[Run], extra: str = "", inside: str = "") -> str:
    out = []
    for text, formats in runs:
        props = extra + (' b="1"' if "b" in formats else "") + (' i="1"' if "i" in formats else "") \
            + (' strike="sngStrike"' if "s" in formats else "") + (' baseline="30000"' if "sup" in formats else "")
        font = f'<a:latin typeface="{CODE_FONT}"/><a:cs typeface="{CODE_FONT}"/>' if "code" in formats else ""
        rpr = f"<a:rPr{props} dirty=\"0\">{inside}{font}</a:rPr>"
        out.append(f"<a:br>{rpr}</a:br>".join(
            f'<a:r>{rpr}<a:t>{clean(part)}</a:t></a:r>' if part else "" for part in text.replace("\t", "    ").split("\n")))
    return "".join(out)


def _paragraphs(items: list[dict[str, Any]]) -> str:
    out: list[str] = []
    counting: dict[int, tuple[int, int]] = {}  # list level -> (list, number the count starts from)
    for item in items:
        kind, depth = item["kind"], min(item.get("depth", 0), 8)
        if kind == "item":
            left = round(INDENT * PT * (depth + 1))
            if not item["first"]:
                counting = {d: c for d, c in counting.items() if d < depth}
                props = f'<a:pPr marL="{left}" lvl="{depth}" indent="0"><a:buNone/></a:pPr>'
            elif item["list"]:
                counting = {d: c for d, c in counting.items() if d <= depth}
                if counting.get(depth, (0, 0))[0] != item["list"]:
                    counting[depth] = (item["list"], item["n"])
                start = max(1, min(counting[depth][1], 32767))
                props = (f'<a:pPr marL="{left}" lvl="{depth}" indent="-{round(INDENT * PT)}"><a:buFont typeface="+mj-lt"/>'
                         f'<a:buAutoNum type="arabicPeriod"{f" startAt={chr(34)}{start}{chr(34)}" if start > 1 else ""}/></a:pPr>')
            else:
                counting = {d: c for d, c in counting.items() if d < depth}
                props = f'<a:pPr marL="{left}" lvl="{depth}" indent="-{round(INDENT * PT)}"/>' if depth else ""
        elif kind == "quote":
            counting, props = {}, f'<a:pPr marL="{round(INDENT * PT)}" indent="0"><a:buNone/></a:pPr>'
        elif kind == "code":
            counting, props = {}, '<a:pPr marL="0" indent="0"><a:spcBef><a:spcPts val="0"/></a:spcBef><a:buNone/></a:pPr>'
        else:
            space = '<a:spcBef><a:spcPts val="1200"/></a:spcBef>' if kind == "sub" and out else ""
            counting, props = {}, f'<a:pPr marL="0" indent="0">{space}<a:buNone/></a:pPr>'
        runs = item["runs"]
        if kind == "code":
            runs = [(text, frozenset({"code"})) for text, _ in runs]
        elif kind == "quote":
            runs = [(text, formats | {"i"}) for text, formats in runs]
        size = f' sz="{_size(item) * 100}"' if kind in ("code", "quote") else ""
        out.append(f"<a:p>{props}{_runs(runs, size)}</a:p>")
    return "".join(out) or "<a:p/>"


def _xfrm(tag: str, y: float, high: float) -> str:
    return (f'<{tag}:xfrm><a:off x="{round(LEFT * PT)}" y="{round((TOP + y) * PT)}"/>'
            f'<a:ext cx="{round(WIDE * PT)}" cy="{round(high * PT)}"/></{tag}:xfrm>')


def _placeholder(n: int, name: str, kind: str, body: str, place: str = "") -> str:
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{n}" name={quoteattr(name)}/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            f'<p:nvPr><p:ph {kind}/></p:nvPr></p:nvSpPr><p:spPr>{place}</p:spPr><p:txBody>{body}</p:txBody></p:sp>')


def _slide_number(n: int, place: str = "", style: str = "") -> str:
    return _placeholder(n, f"Slide Number {n}", 'type="sldNum" sz="quarter" idx="12"',
                        f'<a:bodyPr/><a:lstStyle>{style}</a:lstStyle><a:p><a:fld id="{{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}}" type="slidenum">'
                        '<a:rPr dirty="0"/><a:t>‹#›</a:t></a:fld><a:endParaRPr dirty="0"/></a:p>', place)


def _table_xml(n: int, box: dict[str, Any]) -> str:
    size = f' sz="{box["size"] * 100}"'
    line = "".join(f'<a:ln{side} w="0"><a:noFill/></a:ln{side}>' for side in "LRT") \
        + '<a:lnB w="6350"><a:solidFill><a:srgbClr val="C9CBCF"/></a:solidFill></a:lnB>'
    rows = []
    for i, row in enumerate(box["rows"]):
        head = i == 0
        fill = '<a:solidFill><a:srgbClr val="0C6B4A"/></a:solidFill>' if head else "<a:noFill/>"
        color = '<a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill>' if head else '<a:solidFill><a:schemeClr val="tx1"/></a:solidFill>'
        cells = ""
        for cell, number in zip(row, box["numbers"], strict=True):
            runs = [(t, f | {"b"}) for t, f in cell] if head else cell
            align = '<a:pPr algn="r"/>' if number else ""
            text = _runs(runs, size, color) or f'<a:endParaRPr{size} dirty="0"/>'
            cells += (f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p>{align}{text}</a:p></a:txBody>'
                      f'<a:tcPr marT="57150" marB="57150" anchor="{"b" if head else "t"}">{line}{fill}</a:tcPr></a:tc>')
        rows.append(f'<a:tr h="{round(_row_height(row, box) * PT)}">{cells}</a:tr>')
    grid = "".join(f'<a:gridCol w="{round(w * PT)}"/>' for w in box["widths"])
    return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{n}" name={quoteattr(f"{msg("pptx.table")} {n}")}/>'
            f'<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
            f'{_xfrm("p", box["y"], box["h"])}<a:graphic><a:graphicData uri="{BASE}drawingml/2006/table">'
            f'<a:tbl><a:tblPr firstRow="1"/><a:tblGrid>{grid}</a:tblGrid>{"".join(rows)}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')


def _chart_frame(n: int, box: dict[str, Any], rid: str) -> str:
    spec = box["spec"]
    # what a screen reader says instead of the picture
    values = "; ".join(f"{label}: " + ", ".join(charts._shown(v[i], spec["unit"]) for _, v in spec["series"])
                       for i, label in enumerate(spec["labels"][:20]))
    about = f'{spec["title"] or msg("pptx.chart")}. {values}'
    return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{n}" name={quoteattr(f"{msg("pptx.chart")} {n}")} '
            f'descr={quoteattr(clean_attr(about))}/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
            f'{_xfrm("p", box["y"], box["h"])}<a:graphic><a:graphicData uri="{C}"><c:chart xmlns:c="{C}" r:id="{rid}"/>'
            '</a:graphicData></a:graphic></p:graphicFrame>')


def _pictures_xml(n: int, box: dict[str, Any], rids: list[str]) -> str:
    out = ""
    for i, (block, (x, wide, high)) in enumerate(zip(box["pictures"], _abreast(box["pictures"], box["h"]), strict=True)):
        at = n * 100 + i
        out += (f'<p:pic><p:nvPicPr><p:cNvPr id="{at}" name={quoteattr(f"{msg("pptx.picture")} {at}")} descr={quoteattr(clean_attr(block["name"]))}/>'
                f'<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="{rids[i]}"/>'
                f'<a:stretch><a:fillRect/></a:stretch></p:blipFill><p:spPr>{_place(LEFT + x, TOP + box["y"], wide, high)}</p:spPr></p:pic>')
    return out


def clean_attr(text: str) -> str:
    return re.sub(r"[^\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", " ", text)


def _title(slide: dict[str, Any], kind: str = "title") -> str:
    text = slide["title"]
    # two lines of the design's 28 points fit above the content, bold letters are a little wider
    long = len(text) > TITLE_CHARS or slide["kind"] == "content" and lines_of(text, 28 * 1.05, WIDE - 14.4) > 2
    size = ' sz="2200"' if long else ""
    if len(text) > 180:
        size = ' sz="1800"'
    return _placeholder(2, "Title 1", f'type="{kind}"', "<a:bodyPr><a:normAutofit/></a:bodyPr><a:lstStyle/><a:p>"
                        + (_runs([(text, frozenset())], size)) + "</a:p>")


def _slide_xml(slide: dict[str, Any], rids: dict[int, list[str]]) -> str:
    shapes = [_title(slide, "ctrTitle" if slide["kind"] == "title" else "title")]
    if slide["kind"] == "title":
        text = "".join(f"<a:p>{_runs(runs)}</a:p>" for runs in slide["sub"])
        if text:
            shapes.append(_placeholder(3, "Subtitle 2", 'type="subTitle" idx="1"', f"<a:bodyPr><a:normAutofit/></a:bodyPr><a:lstStyle/>{text}"))
    placed = False
    for i, box in enumerate(slide["boxes"]):
        n = 4 + i
        if box["kind"] == "table":
            shapes.append(_table_xml(n, box))
        elif box["kind"] == "chart":
            shapes.append(_chart_frame(n, box, rids[i][0]))
        elif box["kind"] == "pictures":
            shapes.append(_pictures_xml(n, box, rids[i]))
        else:
            fit = f'<a:normAutofit fontScale="{round(box["scale"] * 100_000)}" lnSpcReduction="0"/>' if box["scale"] < 1 else "<a:normAutofit/>"
            full = len(slide["boxes"]) == 1
            place = "" if full else _xfrm("a", box["y"], box["h"])
            body = f"<a:bodyPr>{fit}</a:bodyPr><a:lstStyle/>{_paragraphs(box['paragraphs'])}"
            if not placed:
                shapes.append(_placeholder(n, f"Content Placeholder {n - 1}", 'idx="1"', body, place))
            else:
                # a second text on the slide has no placeholder: a text box in the same letters
                shapes.append(f'<p:sp><p:nvSpPr><p:cNvPr id="{n}" name="TextBox {n - 1}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
                              f'<p:spPr>{place}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr><p:txBody>'
                              f'<a:bodyPr wrap="square">{fit}</a:bodyPr><a:lstStyle>{_levels()}</a:lstStyle>'
                              f'{_paragraphs(box["paragraphs"])}</p:txBody></p:sp>')
            placed = True
    if slide["kind"] == "content":
        shapes.append(_slide_number(4 + len(slide["boxes"])))
    return (f'{XML}<p:sld {NS}><p:cSld>{_tree("".join(shapes))}</p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


def _tree(shapes: str) -> str:
    return ('<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/>'
            f'<a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>{shapes}</p:spTree>')


# ---- Charts ------------------------------------------------------------------------------------
def _column(i: int) -> str:
    return chr(65 + i)


def _chart_xml(spec: dict[str, Any]) -> str:
    labels, kind = spec["labels"], spec["type"]
    rows = len(labels) + 1
    whole = all(v is None or v == int(v) for _, values in spec["series"] for v in values)
    unit = spec["unit"].replace('"', "")
    form = ("#,##0" if whole else "#,##0.0#") + (f'"{"" if unit == "%" else " "}{unit}"' if unit else "")
    text = lambda size, more="": (f'<c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr sz="{size}"{more}><a:solidFill>'  # noqa: E731
                                  '<a:srgbClr val="3A3A3E"/></a:solidFill></a:defRPr></a:pPr><a:endParaRPr lang="en-US"/></a:p></c:txPr>')
    few = len(spec["series"]) == 1 and len(labels) <= 12
    series = ""
    for i, (name, values) in enumerate(spec["series"]):
        color = f'<a:solidFill><a:schemeClr val="accent{i + 1}"/></a:solidFill>'
        look = (f'<c:spPr><a:ln w="31750" cap="rnd">{color}<a:round/></a:ln></c:spPr>' if kind == "line" else
                "" if kind == "pie" else f"<c:spPr>{color}</c:spPr>")
        labeled = ""
        if kind == "pie":
            labeled = (f'<c:dLbls><c:numFmt formatCode="0%" sourceLinked="0"/><c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>{text(1400)}'
                       '<c:dLblPos val="outEnd"/><c:showLegendKey val="0"/><c:showVal val="0"/><c:showCatName val="0"/>'
                       '<c:showSerName val="0"/><c:showPercent val="1"/><c:showBubbleSize val="0"/><c:showLeaderLines val="1"/></c:dLbls>')
        elif kind == "bar" and few:
            labeled = (f'<c:dLbls><c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>{text(1300)}<c:dLblPos val="outEnd"/>'
                       '<c:showLegendKey val="0"/><c:showVal val="1"/><c:showCatName val="0"/><c:showSerName val="0"/>'
                       '<c:showPercent val="0"/><c:showBubbleSize val="0"/></c:dLbls>')
        points = "".join(f'<c:pt idx="{n}"><c:v>{v!r}</c:v></c:pt>' for n, v in enumerate(values) if v is not None)
        cats = "".join(f'<c:pt idx="{n}"><c:v>{clean(label)}</c:v></c:pt>' for n, label in enumerate(labels))
        slices = "".join(f'<c:dPt><c:idx val="{n}"/><c:bubble3D val="0"/><c:spPr><a:solidFill><a:schemeClr val="accent{n + 1}"/></a:solidFill>'
                         '<a:ln w="19050"><a:solidFill><a:schemeClr val="bg1"/></a:solidFill></a:ln></c:spPr></c:dPt>'
                         for n in range(len(labels))) if kind == "pie" and len(labels) <= 6 else ""
        col = _column(i + 1)
        series += (
            f'<c:ser><c:idx val="{i}"/><c:order val="{i}"/><c:tx><c:strRef><c:f>Sheet1!${col}$1</c:f><c:strCache><c:ptCount val="1"/>'
            f'<c:pt idx="0"><c:v>{clean(name)}</c:v></c:pt></c:strCache></c:strRef></c:tx>{look}'
            + ('<c:invertIfNegative val="0"/>' if kind == "bar" else "")
            + ('<c:marker><c:symbol val="circle"/><c:size val="7"/><c:spPr>' + color + "</c:spPr></c:marker>" if kind == "line" else "")
            + slices + labeled
            + f'<c:cat><c:strRef><c:f>Sheet1!$A$2:$A${rows}</c:f><c:strCache><c:ptCount val="{len(labels)}"/>{cats}</c:strCache></c:strRef></c:cat>'
            f'<c:val><c:numRef><c:f>Sheet1!${col}$2:${col}${rows}</c:f><c:numCache><c:formatCode>{clean(form)}</c:formatCode>'
            f'<c:ptCount val="{len(labels)}"/>{points}</c:numCache></c:numRef></c:val>'
            + ('<c:smooth val="0"/>' if kind == "line" else "") + "</c:ser>")
    axes = '<c:axId val="111111111"/><c:axId val="222222222"/>'
    if kind == "pie":
        plot = f'<c:pieChart><c:varyColors val="1"/>{series}<c:firstSliceAng val="0"/></c:pieChart>'
    else:
        plot = {
            "bar": f'<c:barChart><c:barDir val="col"/><c:grouping val="clustered"/><c:varyColors val="0"/>{series}<c:gapWidth val="70"/>{axes}</c:barChart>',
            "line": f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{series}<c:marker val="1"/>{axes}</c:lineChart>',
            "area": f'<c:areaChart><c:grouping val="standard"/><c:varyColors val="0"/>{series}{axes}</c:areaChart>',
        }[kind]
        plot += (
            '<c:catAx><c:axId val="111111111"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="b"/>'
            '<c:numFmt formatCode="General" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="low"/>'
            f'<c:spPr><a:ln w="9525"><a:solidFill><a:srgbClr val="9A9CA3"/></a:solidFill></a:ln></c:spPr>{text(1300)}'
            '<c:crossAx val="222222222"/><c:crosses val="autoZero"/><c:auto val="1"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/>'
            '<c:noMultiLvlLbl val="0"/></c:catAx>'
            '<c:valAx><c:axId val="222222222"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="l"/>'
            '<c:majorGridlines><c:spPr><a:ln w="6350"><a:solidFill><a:srgbClr val="E3E4E8"/></a:solidFill></a:ln></c:spPr></c:majorGridlines>'
            f'<c:numFmt formatCode={quoteattr(clean_attr(form))} sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/>'
            f'<c:tickLblPos val="nextTo"/><c:spPr><a:ln><a:noFill/></a:ln></c:spPr>{text(1200)}<c:crossAx val="111111111"/>'
            '<c:crosses val="autoZero"/><c:crossBetween val="between"/></c:valAx>')
    title = ""
    if spec["title"]:
        title = ('<c:title><c:tx><c:rich><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr sz="1600" b="1"/></a:pPr><a:r><a:rPr sz="1600" b="1"/>'
                 f'<a:t>{clean(spec["title"])}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>')
    legend = kind == "pie" or len(spec["series"]) > 1
    return (
        f'{XML}<c:chartSpace xmlns:c="{C}" xmlns:a="{A}" xmlns:r="{REL}"><c:date1904 val="0"/><c:roundedCorners val="0"/><c:chart>{title}'
        f'<c:autoTitleDeleted val="{0 if title else 1}"/><c:plotArea><c:layout/>{plot}</c:plotArea>'
        + (f'<c:legend><c:legendPos val="{"r" if kind == "pie" else "b"}"/><c:overlay val="0"/>{text(1300)}</c:legend>' if legend else "")
        + '<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart><c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>'
    )


def _workbook(spec: dict[str, Any]) -> bytes:
    """The numbers behind the chart, for "Edit data" in PowerPoint."""
    def text(ref: str, value: str) -> str:
        return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{clean(value)}</t></is></c>'

    rows = ['<row r="1">' + "".join(text(f"{_column(i + 1)}1", name) for i, (name, _) in enumerate(spec["series"])) + "</row>"]
    for n, label in enumerate(spec["labels"]):
        numbers = "".join(f'<c r="{_column(i + 1)}{n + 2}"><v>{values[n]!r}</v></c>'
                          for i, (_, values) in enumerate(spec["series"]) if values[n] is not None)
        rows.append(f'<row r="{n + 2}">{text(f"A{n + 2}", label)}{numbers}</row>')
    main = BASE + "spreadsheetml/2006/main"
    kind = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    return _zip({
        "[Content_Types].xml": _types({"xl/workbook.xml": f"{kind}sheet.main+xml", "xl/worksheets/sheet1.xml": f"{kind}worksheet+xml"}),
        "_rels/.rels": _rels([("officeDocument", "xl/workbook.xml")]),
        "xl/workbook.xml": f'{XML}<workbook xmlns="{main}" xmlns:r="{REL}"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": _rels([("worksheet", "worksheets/sheet1.xml")]),
        "xl/worksheets/sheet1.xml": f'{XML}<worksheet xmlns="{main}"><sheetData>{"".join(rows)}</sheetData></worksheet>',
    })


# ---- Design ------------------------------------------------------------------------------------
def _theme(name: str) -> str:
    colors = {"dk1": "1C1C1E", "lt1": "FFFFFF", "dk2": "0B3D2E", "lt2": "F4F4F5", "accent1": "0C8A5F", "accent2": "6A4CE2",
              "accent3": "E8622A", "accent4": "257DE0", "accent5": "F2A600", "accent6": "EE7FAC", "hlink": "0A5F42", "folHlink": "5B5B60"}
    scheme = "".join(f'<a:{key}><a:srgbClr val="{value}"/></a:{key}>' for key, value in colors.items())
    font = f'<a:latin typeface="{FONT}"/><a:ea typeface=""/><a:cs typeface=""/>'
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    line = "".join(f'<a:ln w="{w}">{fill}</a:ln>' for w in (6350, 12700, 19050))
    effect = "<a:effectStyle><a:effectLst/></a:effectStyle>"
    return (f'{XML}<a:theme xmlns:a="{A}" name="{name}"><a:themeElements><a:clrScheme name="{name}">{scheme}</a:clrScheme>'
            f'<a:fontScheme name="{name}"><a:majorFont>{font}</a:majorFont><a:minorFont>{font}</a:minorFont></a:fontScheme>'
            f'<a:fmtScheme name="{name}"><a:fillStyleLst>{fill * 3}</a:fillStyleLst><a:lnStyleLst>{line}</a:lnStyleLst>'
            f'<a:effectStyleLst>{effect * 3}</a:effectStyleLst><a:bgFillStyleLst>{fill * 3}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>')


def _levels() -> str:
    out = ""
    for n in range(9):
        size = SIZES["text"][min(n, 2)] * 100
        left = round(INDENT * PT * (n + 1))
        out += (f'<a:lvl{n + 1}pPr marL="{left}" indent="-{round(INDENT * PT)}" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1">'
                '<a:spcBef><a:spcPts val="600"/></a:spcBef><a:buClr><a:srgbClr val="0C6B4A"/></a:buClr><a:buFont typeface="Arial"/>'
                f'<a:buChar char="{"•" if n % 2 == 0 else "–"}"/>'
                f'<a:defRPr sz="{size}" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/>'
                f'<a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl{n + 1}pPr>')
    return out


def _plain_style() -> str:
    """Text outside the placeholders: tables, text boxes."""
    return ('<a:defPPr><a:defRPr/></a:defPPr><a:lvl1pPr marL="0" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1">'
            '<a:defRPr sz="1800" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/>'
            '<a:cs typeface="+mn-cs"/></a:defRPr></a:lvl1pPr>')


def _place(x: float, y: float, wide: float, high: float) -> str:
    return (f'<a:xfrm><a:off x="{round(x * PT)}" y="{round(y * PT)}"/><a:ext cx="{round(wide * PT)}" cy="{round(high * PT)}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>')


TITLE_PLACE = _place(LEFT, 34, WIDE, 80)
BODY_PLACE = _place(LEFT, TOP, WIDE, HIGH)
NUMBER_PLACE = _place(LEFT + WIDE - 90, 498, 90, 26)


def _bar(n: int) -> str:
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{n}" name="Accent"/><p:cNvSpPr/><p:nvPr userDrawn="1"/></p:nvSpPr><p:spPr>{_place(LEFT + 7.2, 26, 40, 4)}'
            '<a:solidFill><a:schemeClr val="accent1"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr>'
            '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:endParaRPr dirty="0"/></a:p></p:txBody></p:sp>')


def _master(layouts: int) -> str:
    body = "".join(f'<a:p><a:pPr lvl="{n}"/><a:r><a:rPr dirty="0"/><a:t>{word}</a:t></a:r></a:p>' for n, word in enumerate(("Text", "Text", "Text")))
    shapes = (_placeholder(2, "Title Placeholder 1", 'type="title"', '<a:bodyPr anchor="b"><a:normAutofit/></a:bodyPr><a:lstStyle/>'
                           '<a:p><a:r><a:rPr dirty="0"/><a:t>Title</a:t></a:r></a:p>', TITLE_PLACE)
              + _placeholder(3, "Text Placeholder 2", 'type="body" idx="1"', f"<a:bodyPr><a:normAutofit/></a:bodyPr><a:lstStyle/>{body}", BODY_PLACE)
              + _placeholder(4, "Slide Number Placeholder 3", 'type="sldNum" sz="quarter" idx="4"',
                             '<a:bodyPr anchor="ctr"/><a:lstStyle><a:lvl1pPr algn="r"><a:defRPr sz="1200"><a:solidFill><a:srgbClr val="5B5B60"/>'
                             '</a:solidFill></a:defRPr></a:lvl1pPr></a:lstStyle><a:p><a:fld id="{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}" '
                             'type="slidenum"><a:rPr dirty="0"/><a:t>‹#›</a:t></a:fld><a:endParaRPr dirty="0"/></a:p>', NUMBER_PLACE))
    ids = "".join(f'<p:sldLayoutId id="{2147483649 + i}" r:id="rId{i + 1}"/>' for i in range(layouts))
    return (f'{XML}<p:sldMaster {NS}><p:cSld><p:bg><p:bgPr><a:solidFill><a:schemeClr val="bg1"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
            f'{_tree(shapes)}</p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" '
            f'accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst>{ids}</p:sldLayoutIdLst>'
            '<p:txStyles><p:titleStyle><a:lvl1pPr algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1"><a:lnSpc><a:spcPct val="95000"/>'
            '</a:lnSpc><a:spcBef><a:spcPct val="0"/></a:spcBef><a:buNone/><a:defRPr sz="2800" b="1" kern="1200"><a:solidFill><a:schemeClr val="tx1"/>'
            '</a:solidFill><a:latin typeface="+mj-lt"/><a:ea typeface="+mj-ea"/><a:cs typeface="+mj-cs"/></a:defRPr></a:lvl1pPr></p:titleStyle>'
            f'<p:bodyStyle>{_levels()}</p:bodyStyle><p:otherStyle>{_plain_style()}</p:otherStyle></p:txStyles></p:sldMaster>')


def _layouts() -> list[str]:
    dark = '<p:bg><p:bgPr><a:solidFill><a:schemeClr val="tx2"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
    prompt = lambda word: f'<a:p><a:r><a:rPr dirty="0"/><a:t>{word}</a:t></a:r></a:p>'  # noqa: E731
    white = lambda size, color, bold: (f'<a:lvl1pPr marL="0" indent="0" algn="l"><a:buNone/><a:defRPr sz="{size}" b="{bold}"><a:solidFill>'  # noqa: E731
                                       f'<a:srgbClr val="{color}"/></a:solidFill></a:defRPr></a:lvl1pPr>')

    def layout(kind: str, name: str, shapes: str, background: str = "") -> str:
        return (f'{XML}<p:sldLayout {NS} type="{kind}" preserve="1"><p:cSld name="{name}">{background}{_tree(shapes)}</p:cSld>'
                '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>')

    title = _placeholder(2, "Title 1", 'type="title"', f"<a:bodyPr/><a:lstStyle/>{prompt('Title')}")
    number = _slide_number(9)
    return [
        layout("title", "Title Slide",
               _placeholder(2, "Title 1", 'type="ctrTitle"', f'<a:bodyPr anchor="b"><a:normAutofit/></a:bodyPr><a:lstStyle>{white(4400, "FFFFFF", 1)}</a:lstStyle>'
                            f"{prompt('Title')}", _place(72, 110, 816, 190))
               + _placeholder(3, "Subtitle 2", 'type="subTitle" idx="1"', '<a:bodyPr anchor="t"><a:normAutofit/></a:bodyPr>'
                              f'<a:lstStyle>{white(2200, "CDE6D9", 0)}</a:lstStyle>{prompt("Subtitle")}', _place(72, 318, 816, 110)), dark),
        layout("obj", "Title and Content", _bar(8) + title
               + _placeholder(3, "Content Placeholder 2", 'idx="1"', f"<a:bodyPr/><a:lstStyle/>{prompt('Text')}") + number),
        layout("titleOnly", "Title Only", _bar(8) + title + number),
        layout("secHead", "Section Header",
               _placeholder(2, "Title 1", 'type="title"', f'<a:bodyPr anchor="ctr"><a:normAutofit/></a:bodyPr><a:lstStyle>{white(3600, "FFFFFF", 1)}</a:lstStyle>'
                            f"{prompt('Title')}", _place(72, 150, 816, 240)), dark),
    ]


def _notes_master() -> str:
    body = _placeholder(3, "Notes Placeholder 2", 'type="body" sz="quarter" idx="3"', '<a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr dirty="0"/><a:t>Notes</a:t></a:r></a:p>',
                        _place(54, 356, 432, 324))
    picture = ('<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
               f'<p:nvPr><p:ph type="sldImg" idx="2"/></p:nvPr></p:nvSpPr><p:spPr>{_place(54, 90, 432, 243)}<a:noFill/><a:ln w="12700"><a:solidFill>'
               '<a:prstClr val="black"/></a:solidFill></a:ln></p:spPr></p:sp>')
    style = "".join(f'<a:lvl{n + 1}pPr marL="{n * 457200}" algn="l"><a:defRPr sz="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill></a:defRPr></a:lvl{n + 1}pPr>'
                    for n in range(9))
    return (f'{XML}<p:notesMaster {NS}><p:cSld><p:bg><p:bgPr><a:solidFill><a:schemeClr val="bg1"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>{_tree(picture + body)}'
            '</p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" '
            f'accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:notesStyle>{style}</p:notesStyle></p:notesMaster>')


def _notes_xml(notes: list[str]) -> str:
    text = "".join(f"<a:p>{_runs([(line, frozenset())])}</a:p>" for note in notes for line in note.split("\n"))
    picture = ('<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
               '<p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>')
    body = _placeholder(3, "Notes Placeholder 2", 'type="body" idx="1"', f"<a:bodyPr/><a:lstStyle/>{text}")
    return f'{XML}<p:notes {NS}><p:cSld>{_tree(picture + body)}</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>'


# ---- Package -----------------------------------------------------------------------------------
def _rels(targets: list[tuple[str, str]]) -> str:
    items = "".join(f'<Relationship Id="rId{i}" Type="{kind if "://" in kind else f"{REL}/{kind}"}" Target={quoteattr(target)}/>'
                    for i, (kind, target) in enumerate(targets, 1))
    return f'{XML}<Relationships xmlns="{BASE}package/2006/relationships">{items}</Relationships>'


def _types(parts: dict[str, str], more: str = "") -> str:
    overrides = "".join(f'<Override PartName="/{name}" ContentType="{kind}"/>' for name, kind in parts.items())
    return (f'{XML}<Types xmlns="{BASE}package/2006/content-types"><Default Extension="rels" '
            f'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>{more}{overrides}</Types>')


def _zip(files: dict[str, str | bytes]) -> bytes:
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


def _package(slides: list[dict[str, Any]]) -> bytes:
    office = "application/vnd.openxmlformats-officedocument."
    show = office + "presentationml."
    types: dict[str, str] = {}
    files: dict[str, str | bytes] = {}

    def part(name: str, kind: str, xml: str, relations: list[tuple[str, str]] | None = None) -> None:
        types[name] = kind + "+xml"
        files[name] = xml
        if relations:
            folder, _, file = name.rpartition("/")
            files[f"{folder}/_rels/{file}.rels"] = _rels(relations)

    layouts = _layouts()
    kinds = {"title": 1, "section": 4}
    noted = any(slide["notes"] for slide in slides)
    ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{i + 2}"/>' for i in range(len(slides)))
    after = len(slides) + 2
    part("ppt/presentation.xml", show + "presentation.main",
         f'{XML}<p:presentation {NS} saveSubsetFonts="1"><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
         + (f'<p:notesMasterIdLst><p:notesMasterId r:id="rId{after + 1}"/></p:notesMasterIdLst>' if noted else "")
         + f'<p:sldIdLst>{ids}</p:sldIdLst><p:sldSz cx="{WIDTH}" cy="{HEIGHT}"/><p:notesSz cx="6858000" cy="9144000"/>'
         f"<p:defaultTextStyle>{_plain_style()}</p:defaultTextStyle></p:presentation>",
         [("slideMaster", "slideMasters/slideMaster1.xml"), *(("slide", f"slides/slide{i + 1}.xml") for i in range(len(slides))),
          ("theme", "theme/theme1.xml"), *([("notesMaster", "notesMasters/notesMaster1.xml")] if noted else [])])
    part("ppt/slideMasters/slideMaster1.xml", show + "slideMaster", _master(len(layouts)),
         [*(("slideLayout", f"../slideLayouts/slideLayout{i + 1}.xml") for i in range(len(layouts))), ("theme", "../theme/theme1.xml")])
    for i, xml in enumerate(layouts, 1):
        part(f"ppt/slideLayouts/slideLayout{i}.xml", show + "slideLayout", xml, [("slideMaster", "../slideMasters/slideMaster1.xml")])
    part("ppt/theme/theme1.xml", office + "theme", _theme("Cloudfree Studio"))
    if noted:
        part("ppt/notesMasters/notesMaster1.xml", show + "notesMaster", _notes_master(), [("theme", "../theme/theme2.xml")])
        part("ppt/theme/theme2.xml", office + "theme", _theme("Cloudfree Studio Notes"))
    count = shown = 0
    defaults: dict[str, str] = {}
    for i, slide in enumerate(slides, 1):
        layout = kinds.get(slide["kind"]) or (2 if any(box["kind"] == "text" for box in slide["boxes"]) else 3)
        relations = [("slideLayout", f"../slideLayouts/slideLayout{layout}.xml")]
        if slide["notes"]:
            relations.append(("notesSlide", f"../notesSlides/notesSlide{i}.xml"))
            part(f"ppt/notesSlides/notesSlide{i}.xml", show + "notesSlide", _notes_xml(slide["notes"]),
                 [("notesMaster", "../notesMasters/notesMaster1.xml"), ("slide", f"../slides/slide{i}.xml")])
        rids: dict[int, list[str]] = {}
        for n, box in enumerate(slide["boxes"]):
            if box["kind"] == "chart":
                count += 1
                relations.append(("chart", f"../charts/chart{count}.xml"))
                rids[n] = [f"rId{len(relations)}"]
                defaults["xlsx"] = office + "spreadsheetml.sheet"
                part(f"ppt/charts/chart{count}.xml", office + "drawingml.chart", _chart_xml(box["spec"]),
                     [("package", f"../embeddings/Microsoft_Excel_Sheet{count}.xlsx")])
                files[f"ppt/embeddings/Microsoft_Excel_Sheet{count}.xlsx"] = _workbook(box["spec"])
            for block in box.get("pictures", ()):
                shown += 1
                kind = block["picture"].kind
                relations.append(("image", f"../media/image{shown}.{kind}"))
                rids.setdefault(n, []).append(f"rId{len(relations)}")
                defaults[kind] = f"image/{kind}"
                files[f"ppt/media/image{shown}.{kind}"] = block["picture"].data
        part(f"ppt/slides/slide{i}.xml", show + "slide", _slide_xml(slide, rids), relations)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    dates = "".join(f'<dcterms:{key} xsi:type="dcterms:W3CDTF">{now}</dcterms:{key}>' for key in ("created", "modified"))
    files["docProps/core.xml"] = (
        f'{XML}<cp:coreProperties xmlns:cp="{BASE}package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f'<dc:title>{clean(slides[0]["title"])}</dc:title>{dates}</cp:coreProperties>')
    types["docProps/core.xml"] = "application/vnd.openxmlformats-package.core-properties+xml"
    return _zip({
        "[Content_Types].xml": _types(types, "".join(f'<Default Extension="{end}" ContentType="{kind}"/>' for end, kind in defaults.items())),
        "_rels/.rels": _rels([("officeDocument", "ppt/presentation.xml"),
                              (BASE + "package/2006/relationships/metadata/core-properties", "docProps/core.xml")]),
        **files,
    })


# ---- An answer, a chat -------------------------------------------------------------------------
def _picture_block(shown: Picture, name: str) -> dict[str, Any]:
    return {"kind": "picture", "picture": shown, "name": name}


def answer(content: str, title: str, sources: Sequence[str] = (), pictures: Sequence[tuple[Picture, str]] = ()) -> tuple[str, bytes]:
    """One answer (Markdown) as (name, file). A heading of its own level at the start is the title of the presentation.
    `sources`: lines of the last slide; `pictures`: those ordered with the answer, and what they show."""
    parts = outline(blocks(content))
    foot = [parts.pop()] if parts[-1].get("foot") else []
    levels = [p["level"] for p in parts[1:]]
    intro = parts[0]
    subtitle = ""
    notes: list[str] = []
    if levels and levels.count(levels[0]) == 1 and levels[0] == min(levels) and (len(levels) > 1 or not intro["body"]):
        first = parts.pop(1)
        title = plain(first["title"]) or title
        body = first["body"]
        if len(levels) > 1 and all("runs" in b for b in body) and sum(len(plain(b["runs"])) for b in body) <= 160:
            subtitle = "\n".join(plain(b["runs"]) for b in body)
            notes += first["notes"]
        else:
            parts.insert(1, {**first, "level": 1 if len(levels) == 1 else 9})
    if len(parts) > 1 and all("runs" in b for b in intro["body"]) and sum(len(plain(b["runs"])) for b in intro["body"]) <= INTRO_CHARS:
        # "Here is your presentation:" is said to the reader, not to the audience
        notes = [plain(b["runs"]) for b in intro["body"]] + intro["notes"] + notes
        parts = parts[1:]
    elif not intro["body"]:
        notes, parts = intro["notes"] + notes, parts[1:]
    new = {"level": 1, "title": None, "body": [], "notes": [], "own": True}
    if pictures:
        parts = parts or [new]
        parts[-1]["body"] = [*parts[-1]["body"], *(_picture_block(*shown) for shown in pictures)]
    if foot and len(parts) == 1 and parts[0]["title"] is None:
        # with a title of its own it takes the notes onto its slide
        parts[0].update(level=1, title=[(shortened(" ".join(title.split()), TITLE_MOST), frozenset())])
    parts += foot
    if sources:
        lines = [{"kind": "item", "runs": [(line, frozenset())], "depth": 0, "list": 0, "first": True, "n": 1} for line in sources]
        parts = [*parts, {**new, "title": [(msg("office.sources"), frozenset())], "body": lines}]
    title = " ".join(title.split()) or msg("pptx.untitled")
    layout = Layout(shortened(title, TITLE_MOST), subtitle)
    layout.slides[0]["notes"] = notes
    layout._parts(parts)
    return title, _package(layout.slides)


def chat(chat: dict[str, Any], title: str, now: datetime, chat_image: ImageLoader | None = None,
         gallery_image: ImageLoader | None = None) -> bytes:
    """A chat: every question is a slide with its answer; the headings of the answer are slides below it. The loaders
    are those of `chat_html`."""
    left = IMAGE_BUDGET

    def shown(load: ImageLoader | None, key: Any, name: str) -> list[dict[str, Any]]:
        nonlocal left
        loaded = load_image(load, str(key or ""))
        made = picture(loaded[0]) if loaded else None
        if made is None or len(made.data) > left:
            return []
        left -= len(made.data)
        return [_picture_block(made, name)]

    title = " ".join(title.split()) or msg("pptx.untitled")
    layout = Layout(shortened(title, TITLE_MOST), date_text(now))
    if isinstance(chat.get("summary"), str) and chat["summary"].strip():
        layout.text(chat["summary"], msg("pptx.summary"))
    asked: tuple[str, list[str], list[dict[str, Any]]] | None = None
    passages: list[dict[str, Any]] = []  # of the last question
    for m in chat.get("messages") or []:
        text = str(m.get("content") or "").strip()
        notes = []
        names = [document_label(d) for d in m.get("documents") or [] if isinstance(d, dict)]
        if names:
            notes.append(msg("pptx.attached", names=", ".join(names)))
        # the names of the pictures that stand on no slide
        pictures, names = [], []
        for name, load, key in [*((str(i.get("name") or ""), chat_image, i.get("id")) for i in m.get("images") or [] if isinstance(i, dict)),
                                *((str(a.get("prompt") or a.get("sheet") or ""), gallery_image, a.get("image_id"))
                                  for a in m.get("auftraege") or [] if isinstance(a, dict))]:
            found = shown(load, key, name)
            pictures += found
            names += [] if found else [name]
        if any(names):
            notes.append(msg("pptx.images", names="; ".join(filter(None, names))))
        if m.get("role") == "user":
            passages = [p for p in m.get("wissen") or [] if isinstance(p, dict)]
            if asked:
                layout.text("", *asked)
            line = next((line.strip() for line in text.split("\n") if line.strip()), title)
            short = shortened(line, TITLE_CHARS)
            asked = (short, [msg("pptx.question", text=text), *notes] if short != text else notes, pictures)
        elif m.get("role") == "assistant":
            text = numbered(text, passages)[0]
            if passages:
                notes.append(msg("pptx.sources", sources="; ".join(source_label(p) for p in passages)))
            if m.get("interrupted") or m.get("stopped"):
                notes.append(msg("pptx.stopped"))
            elif (m.get("stats") or {}).get("finish_reason") == "length":
                notes.append(msg("pptx.truncated"))
            name, more, above = asked or (title, [], [])
            layout.text(text, name, more + notes, above, pictures)
            asked = None
    if asked:
        layout.text("", *asked)
    return _package(layout.slides)
