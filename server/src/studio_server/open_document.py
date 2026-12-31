"""OpenDocument files, as LibreOffice and Google Docs write them (.odt, .ods, .odp), with the standard library only.

They are ZIP archives with XML parts like the files of Office; the archive and XML rules, and the limits for what one
file may unpack, are those of office_text.py. Nothing in the file is executed, and links are not followed.

What comes out is what the readers for Office files give, so everything behind them (chat, folders, document panel)
takes both: `document_text` as `office_text.docx_text`, `table_text` as `office_text.xlsx_text`, `sheets` as
`office_view.sheets` and `slides` as `pptx_text.slides`. Deleted text of the change tracking, comments and descriptions
of pictures are left out.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .office_text import MAX_CELL_CHARS, MAX_CHARS, MAX_FORMATS, MAX_TABLE_COLUMNS, Archive, OfficeError, _Full, _Lines, _number

MAX_SLIDES = 2_000
MAX_COLUMNS = 16_384
CELL = 8  # characters an empty cell or row counts, as in pptx_text.py
SPACES = 1_000  # of one <text:s/>
# text that is not part of the document as people read it
_LEFT_OUT = {"tracked-changes", "annotation", "annotation-end", "note-citation", "forms", "sequence-decls", "table-source", "event-listeners",
             "ruby-text"}
# "title" and "desc" describe a drawing; elsewhere "title" is a field with the title of the document
_DRAWN = {"frame", "custom-shape", "rect", "line", "ellipse", "circle", "polygon", "polyline", "path", "g", "connector", "a", "caption", "control"}


class Locked(OfficeError):
    """The file has a password."""


class _File(Archive):
    """Unpacks content.xml, which is read several times, only once."""

    main: bytes | None = None

    def read(self, name: str) -> bytes:
        if name != "content.xml":
            return super().read(name)
        if self.main is None:
            self.main = super().read(name)
        return self.main


def _content(data: bytes, kind: str) -> Archive:
    """The archive, if it holds a document of this kind ("text", "spreadsheet", "presentation")."""
    archive = _File(data)
    locked = False

    def manifest(tag: str, _attrs: dict[str, str]) -> None:
        nonlocal locked
        locked = locked or tag == "encryption-data"

    archive.parse("META-INF/manifest.xml", manifest)
    if locked:
        raise Locked("encrypted")
    if "content.xml" not in archive.names:
        raise OfficeError("no document part")
    mime = archive.read("mimetype").decode("ascii", "replace") if "mimetype" in archive.names else ""
    if mime and f"opendocument.{kind}" not in mime:
        raise OfficeError("another kind of document")
    return archive


def is_open_document(data: bytes) -> bool:
    """An archive that says so. Broken ones are for the caller to refuse."""
    try:
        archive = Archive(data)
        return "mimetype" in archive.names and b"opendocument" in archive.read("mimetype")[:200]
    except OfficeError:
        return False


def _count(attrs: dict[str, str], name: str, most: int) -> int:
    value = attrs.get(name, "1")
    return min(max(int(value), 1), most) if value.isdigit() and len(value) < 12 else 1


class _Words:
    """Collects the text of the open paragraphs. A text box or a footnote inside a paragraph has paragraphs of its own."""

    def __init__(self) -> None:
        self.open: list[list[str]] = []

    def start(self, tag: str, attrs: dict[str, str]) -> bool:
        """True: a paragraph begins, or something of a line in it."""
        if tag in ("p", "h"):
            self.open.append([])
        elif not self.open:
            return False
        elif tag == "s":
            self.open[-1].append(" " * _count(attrs, "c", SPACES))
        elif tag == "tab":
            self.open[-1].append("\t")
        elif tag == "line-break":
            self.open[-1].append("\n")
        else:
            return False
        return True

    def text(self, text: str) -> None:
        if self.open:
            # line ends of the XML are spaces, and several count as one
            self.open[-1].append(re.sub(r"[ \t\r\n]+", " ", text))

    def end(self) -> str:
        return "\n".join(line.strip(" ") for line in "".join(self.open.pop()).split("\n")).strip()


def _walk(archive: Archive, start: Callable[[str, dict[str, str]], None], end: Callable[[str], None], words: _Words) -> None:
    """content.xml without the parts nobody reads as text."""
    skipped = 0
    inside = [""]

    def opening(tag: str, attrs: dict[str, str]) -> None:
        nonlocal skipped
        if skipped or tag in _LEFT_OUT or tag in ("title", "desc") and inside[-1] in _DRAWN:
            skipped += 1
        else:
            inside.append(tag)
            start(tag, attrs)

    def closing(tag: str) -> None:
        nonlocal skipped
        if skipped:
            skipped -= 1
        else:
            inside.pop()
            end(tag)

    archive.parse("content.xml", opening, closing, lambda text: None if skipped else words.text(text))


def _titles(archive: Archive) -> dict[str, int]:
    """Styles that make a paragraph a title, also under the names the file gives them ("P1")."""
    found = {"Title": 1, "Subtitle": 2}

    def start(tag: str, attrs: dict[str, str]) -> None:
        if tag == "style" and attrs.get("parent-style-name") in ("Title", "Subtitle") and len(found) < MAX_FORMATS:
            found[attrs.get("name", "")] = found[attrs["parent-style-name"]]

    archive.parse("content.xml", start)
    return found


def document_text(data: bytes) -> str:
    """The text of an .odt: "# Heading", "- item", "| a | b |"."""
    archive = _content(data, "text")
    titles = _titles(archive)
    out, words = _Lines(), _Words()
    prefixes: list[str] = []
    notes: list[str] = []
    row: list[list[str]] = []
    tables = lists = in_note = 0
    item = False  # the next paragraph begins an item of a list

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal tables, lists, in_note, item
        if tag == "h":
            level = attrs.get("outline-level", "1")
            prefixes.append("#" * min(max(int(level) if level.isdigit() else 1, 1), 6) + " ")
        elif tag == "p":
            title = titles.get(attrs.get("style-name", ""))
            prefixes.append("#" * title + " " if title else "  " * min(lists - 1, 8) + "- " if item else "")
            item = False
        if words.start(tag, attrs):
            return
        if tag == "table":
            tables += 1
        elif tag == "table-row" and tables == 1:
            row.clear()
        elif tag == "table-cell" and tables == 1 and len(row) < MAX_TABLE_COLUMNS:
            row.append([])
        elif tag == "list":
            lists += 1
        elif tag in ("list-item", "list-header") and not tables:
            item = tag == "list-item"
        elif tag == "note-body":
            in_note += 1

    def end(tag: str) -> None:
        nonlocal tables, lists, in_note
        if tag in ("p", "h") and words.open:
            text, prefix = words.end(), prefixes.pop()
            if not text:
                return
            if in_note:
                notes.append(text)
                out.size += len(text)
            elif tables and row:
                row[-1].append(text)
            else:
                out.add(prefix + text)
                out.add("")
        elif tag == "table-row" and tables == 1:
            out.row([" ".join(cell) for cell in row])
            row.clear()
        elif tag == "table":
            tables -= 1
            if not tables:
                out.add("")
        elif tag == "list":
            lists -= 1
        elif tag == "note-body":
            in_note -= 1

    try:
        _walk(archive, start, end, words)
        for note in notes:
            out.size -= len(note)
            out.add(note)
            out.add("")
    except _Full:
        pass
    return "\n".join(out.lines)


# ---- Tables -----------------------------------------------------------------------------------------
def _value(attrs: dict[str, str], shown: str) -> str:
    """A cell for the chat model: numbers as they are, not as they are rounded; days as 2026-12-31."""
    kind = attrs.get("value-type", "")
    if kind == "float" and attrs.get("value"):
        return _number(attrs["value"], "", None)  # type: ignore[arg-type]
    if kind == "date" and attrs.get("date-value"):
        return attrs["date-value"].removesuffix("T00:00:00").replace("T", " ")
    if kind == "boolean":
        return attrs.get("boolean-value", "").upper() or shown
    return shown or attrs.get("string-value", "") or attrs.get("value", "")


class _Table:
    """Walks through the sheets of an .ods and hands over each cell and row that is there."""

    def __init__(self, archive: Archive) -> None:
        self.archive = archive

    def walk(
        self,
        sheet: Callable[[dict[str, str]], None],
        cell: Callable[[int, int, dict[str, str], str], None],
        row: Callable[[int, dict[str, str]], None],
        other: Callable[[str, dict[str, str]], None] = lambda tag, attrs: None,
        sheet_end: Callable[[], None] = lambda: None,
    ) -> None:
        """`cell(column, how often it is repeated to the right, attributes, shown text)`; `row(how often, attributes)` behind its cells."""
        words = _Words()
        lines: list[str] = []
        size = column = tables = 0
        open_cell: dict[str, str] | None = None
        open_row: dict[str, str] = {}

        def start(tag: str, attrs: dict[str, str]) -> None:
            nonlocal size, column, tables, open_cell, open_row
            if tag == "table":
                tables += 1
                if tables == 1:
                    sheet(attrs)
            elif tables != 1:  # a table inside a cell is not possible, a chart in one brings its own
                return
            elif tag == "table-row":
                open_row, column = attrs, 0
            elif tag in ("table-cell", "covered-table-cell"):
                open_cell = {**attrs, "covered": "1"} if tag == "covered-table-cell" else attrs
                lines.clear()
                size = 0
            elif open_cell is not None and words.start(tag, attrs):
                return
            else:
                other(tag, attrs)

        def end(tag: str) -> None:
            nonlocal size, column, tables, open_cell
            if tag == "table":
                tables -= 1
                if not tables:
                    sheet_end()
            elif tables != 1:
                return
            elif tag in ("p", "h") and words.open:
                text = words.end()
                if size < MAX_CELL_CHARS:
                    lines.append(text[:MAX_CELL_CHARS - size])
                    size += len(text) + 1
            elif tag in ("table-cell", "covered-table-cell") and open_cell is not None:
                times = _count(open_cell, "number-columns-repeated", MAX_COLUMNS)
                if column < MAX_COLUMNS:
                    cell(column, min(times, MAX_COLUMNS - column), open_cell, "\n".join(lines).strip())
                column += times
                open_cell = None
            elif tag == "table-row":
                row(_count(open_row, "number-rows-repeated", 2**31), open_row)

        _walk(self.archive, start, end, words)


def table_text(data: bytes) -> str:
    """The text of an .ods: "# Sheet", then its rows."""
    table = _Table(_content(data, "spreadsheet"))
    out = _Lines()
    line: list[str] = []
    size = before = sheets = 0

    def sheet(attrs: dict[str, str]) -> None:
        nonlocal before, sheets
        sheets += 1
        out.add(f"# {attrs.get('name', '')}")
        before = len(out.lines)

    def cell(column: int, times: int, attrs: dict[str, str], shown: str) -> None:
        nonlocal size
        text = "" if "covered" in attrs else _value(attrs, shown)
        if not text:
            return  # an empty cell at the end of a row can stand for sixteen thousand
        gap = column - len(line)
        size += (len(text) + 3) * times + 3 * gap
        if out.size + size > MAX_CHARS:  # do not wait for the end of the row
            out.row([*line, text])
            raise _Full
        line.extend([""] * gap)
        line.extend([text] * times)

    def row(times: int, _attrs: dict[str, str]) -> None:
        nonlocal size
        if line:
            for _ in range(times):  # `out` stops it
                out.row(line)
        line.clear()
        size = 0

    def sheet_end() -> None:
        if len(out.lines) == before:
            out.lines.pop()  # an empty sheet needs no heading
        else:
            out.add("")

    try:
        table.walk(sheet, cell, row, sheet_end=sheet_end)
    except _Full:
        pass
    if not sheets:
        raise OfficeError("no sheets")
    return "\n".join(out.lines)


_UNITS = {"cm": 96 / 2.54, "mm": 96 / 25.4, "in": 96.0, "pt": 96 / 72, "pc": 16.0, "px": 1.0}


def _pixels(length: str, default: int | None, most: int) -> int | None:
    match = re.fullmatch(r"(\d{1,6}(?:\.\d{1,8})?)(cm|mm|in|pt|pc|px)", length)
    return min(max(round(float(match[1]) * _UNITS[match[2]]), 0), most) if match else default


def _looks(archive: Archive) -> tuple[dict[str, dict[str, Any]], dict[str, int], dict[str, int], set[str]]:
    """(look of the cell styles, width of the column styles, height of the row styles, styles of hidden sheets)."""
    looks: dict[str, dict[str, Any]] = {}
    parents: dict[str, str] = {}
    widths: dict[str, int] = {}
    heights: dict[str, int] = {}
    hidden: set[str] = set()
    name = family = ""
    by_value = False  # numbers to the right, words to the left, whatever the paragraph says

    def colour(value: str) -> str | None:
        return value.lower() if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else None

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal name, family, by_value
        if tag == "style":
            name, family, by_value = attrs.get("name", ""), attrs.get("family", ""), False
            if family == "table-cell" and len(looks) < MAX_FORMATS:
                looks[name] = {}
                parents[name] = attrs.get("parent-style-name", "")
        elif tag == "table-column-properties" and family == "table-column" and len(widths) < MAX_FORMATS:
            if (width := _pixels(attrs.get("column-width", ""), None, 1_000)) is not None:
                widths[name] = width
        elif tag == "table-row-properties" and family == "table-row" and len(heights) < MAX_FORMATS:
            if attrs.get("use-optimal-row-height") != "true" and (height := _pixels(attrs.get("row-height", ""), None, 1_000)):
                heights[name] = height
        elif tag == "table-properties" and family == "table" and attrs.get("display") == "false":
            hidden.add(name)
        elif family != "table-cell" or name not in looks:
            return
        elif tag == "table-cell-properties":
            look = looks[name]
            by_value = attrs.get("text-align-source") == "value-type"
            if fill := colour(attrs.get("background-color", "")):
                look["fill"] = fill
            if attrs.get("wrap-option") == "wrap":
                look["wrap"] = True
            if (at := attrs.get("vertical-align")) in ("top", "middle"):
                look["valign"] = at
        elif tag == "paragraph-properties" and not by_value:
            if at := {"center": "center", "end": "right", "right": "right", "start": "left", "left": "left"}.get(attrs.get("text-align", "")):
                looks[name]["align"] = at
        elif tag == "text-properties":
            look = looks[name]
            if attrs.get("font-weight") in ("bold", "600", "700", "800", "900"):
                look["bold"] = True
            if attrs.get("font-style") == "italic":
                look["italic"] = True
            if attrs.get("text-underline-style", "none") != "none":
                look["underline"] = True
            if ink := colour(attrs.get("color", "")):
                look["color"] = ink
            if match := re.fullmatch(r"(\d{1,3}(?:\.\d+)?)pt", attrs.get("font-size", "")):
                look["size"] = min(max(float(match[1]), 1), 200)

    def end(tag: str) -> None:
        nonlocal name, family
        if tag == "style":
            name = family = ""

    for part in ("styles.xml", "content.xml"):
        archive.parse(part, start, end)

    def whole(style: str, deep: int = 0) -> dict[str, Any]:
        return {**(whole(parents[style], deep + 1) if parents.get(style) in looks and deep < 8 else {}), **looks[style]}

    return {style: whole(style) for style in looks}, widths, heights, hidden


def sheets(data: bytes) -> dict[str, Any]:
    """An .ods for the document panel, in the form of `office_view.sheets`, with the text LibreOffice shows in each cell."""
    from .office_view import MAX_CELLS, MAX_COLUMNS as COLUMNS, MAX_ROWS, MAX_SHEETS, _ranges

    archive = _content(data, "spreadsheet")
    looks, widths, heights, hidden = _looks(archive)
    found: list[dict[str, Any]] = []
    styles: list[dict[str, Any]] = []
    index: dict[str, int] = {}
    omitted = {"charts": False, "images": False, "conditional": False}
    defaults: list[str] = []  # the cell style of each column
    cells: list[dict[str, Any]] = []
    number = 1
    chars = count = 0
    more = False  # beyond the limits of the page

    def style(name: str, right: bool) -> int | None:
        look = dict(looks.get(name, {}))
        if right:
            look.setdefault("align", "right")
        if not look:
            return None
        key = repr(sorted(look.items()))
        if key not in index:
            index[key] = len(styles)
            styles.append(look)
        return index[key]

    def sheet(attrs: dict[str, str]) -> None:
        nonlocal number
        defaults.clear()
        number = 1
        found.append({"name": attrs.get("name", ""), "columns": [], "rows": [], "truncated": False, "gridlines": True, "used": 0,
                      "gone": set(), "gone_rows": [], "hidden": attrs.get("style-name") in hidden})

    def cell(column: int, times: int, attrs: dict[str, str], shown: str) -> None:
        nonlocal chars, count
        name = attrs.get("style-name") or (defaults[column] if column < len(defaults) else "")
        painted = "fill" in looks.get(name, {})
        if "covered" in attrs or not (shown or painted):
            return
        if times > 1 and not shown:
            times = min(times, max(found[-1]["used"] - column, 1))
        for at in range(column, min(column + times, COLUMNS)):
            if count >= MAX_CELLS or chars > MAX_CHARS:
                found[-1]["truncated"] = True
                return
            entry: dict[str, Any] = {"c": at, "text": shown,
                                     "s": style(name, attrs.get("value-type", "string") not in ("string", ""))}
            for key, spanned, most in (("cs", "number-columns-spanned", COLUMNS), ("rs", "number-rows-spanned", MAX_ROWS)):
                if (span := _count(attrs, spanned, most)) > 1:
                    entry[key] = span
            cells.append(entry)
            count += 1
            chars += len(shown) + CELL
            if shown:
                found[-1]["used"] = max(found[-1]["used"], at + entry.get("cs", 1))
        if column + times > COLUMNS and shown:
            found[-1]["truncated"] = True

    def row(times: int, attrs: dict[str, str]) -> None:
        nonlocal number
        if attrs.get("visibility") in ("collapse", "filter"):
            found[-1]["gone_rows"] += range(number, number + min(times, MAX_ROWS))
        elif cells:
            if not any(c["text"] for c in cells):
                times = min(times, 1)  # an empty painted row; LibreOffice repeats it to the end of the sheet
            for n in range(number, number + times):
                if len(found[-1]["rows"]) >= MAX_ROWS or n > number and (count + len(cells) > MAX_CELLS or chars > MAX_CHARS):
                    found[-1]["truncated"] = True
                    break
                found[-1]["rows"].append({"n": n, "height": heights.get(attrs.get("style-name", "")), "cells": [dict(c) for c in cells]})
                add(n > number)
        number += _count(attrs, "number-rows-repeated", 2**31)
        cells.clear()

    def add(again: bool) -> None:
        nonlocal chars, count
        if again:
            count += len(cells)
            chars += sum(len(c["text"]) + CELL for c in cells)

    def other(tag: str, attrs: dict[str, str]) -> None:
        if tag == "table-column" and found:
            times = min(_count(attrs, "number-columns-repeated", MAX_COLUMNS), COLUMNS - len(defaults))
            if attrs.get("visibility") in ("collapse", "filter"):
                found[-1]["gone"].update(range(len(defaults), len(defaults) + times))
            defaults.extend([attrs.get("default-cell-style-name", "")] * times)
            found[-1]["columns"] += [widths.get(attrs.get("style-name", ""), 85)] * times
        elif tag == "object":
            omitted["charts"] = True
        elif tag == "image":
            omitted["images"] = True
        elif tag == "conditional-format":
            omitted["conditional"] = True

    try:
        _Table(archive).walk(sheet, cell, row, other)
    except _Full:  # pragma: no cover - the limits above come first
        more = True
    if not found:
        raise OfficeError("no sheets")
    shown = [one for one in found if not one.pop("hidden")]
    more = more or len(shown) > MAX_SHEETS
    for one in shown:
        used, gone, gone_rows = min(one.pop("used"), COLUMNS), one.pop("gone"), one.pop("gone_rows")
        place = {c: i for i, c in enumerate(c for c in range(used) if c not in gone)}
        wide = (one["columns"] + [85] * used)[:used]
        one["columns"] = [wide[c] for c in place]
        for line in one["rows"]:
            line["cells"] = [{**c, "c": place[c["c"]]} for c in line["cells"] if c["c"] in place]
        while one["rows"] and not one["rows"][-1]["cells"]:
            one["rows"].pop()
        last = one["rows"][-1]["n"] if one["rows"] else 0
        if rows := _ranges([n for n in gone_rows if n <= last]):
            one["hidden_rows"] = rows
        if columns := sorted(c for c in gone if c < used):
            one["hidden_columns"] = columns
        more = more or one["truncated"]
    return {"sheets": shown[:MAX_SHEETS], "styles": styles, "truncated": more, "omitted": [key for key, there in omitted.items() if there]}


# ---- Presentations -----------------------------------------------------------------------------------
_REPEATED = {"page-number", "date-time", "footer", "header"}


def slides(data: bytes) -> dict[str, Any]:
    """All slides of an .odp, in the form of `pptx_text.slides`."""
    archive = _content(data, "presentation")
    words = _Words()
    hidden: set[str] = set()
    found: list[dict[str, Any]] = []
    frames: list[str] = []  # what the open frames are for: "title", "notes", ""
    table: list[list[str]] | None = None
    notes: list[str] = []
    total = size = lists = 0
    in_notes = in_cell = item = False

    def room(chars: int) -> None:
        nonlocal size
        size += chars
        if size > MAX_CHARS:
            raise _Full

    def styles(tag: str, attrs: dict[str, str]) -> None:
        nonlocal name
        if tag == "style":
            name = attrs.get("name", "")
        elif tag == "drawing-page-properties" and attrs.get("visibility") == "hidden":
            hidden.add(name)

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal total, table, in_notes, in_cell, lists, item
        if tag == "page":
            total += 1
            if total > MAX_SLIDES:
                raise _Full
            found.append({"n": total, "title": "", "blocks": [], "pictures": 0, "notes": "",
                          **({"hidden": True} if attrs.get("style-name") in hidden else {})})
        elif not found:
            return
        elif tag == "notes":
            in_notes = True
        elif tag in ("frame", "custom-shape", "rect", "ellipse", "g"):
            frames.append(attrs.get("class", ""))
        elif frames and frames[-1] in _REPEATED:
            return
        elif tag == "image" and not in_notes and frames and table is None:
            found[-1]["pictures"] += 1
        elif tag == "table":
            table = []
        elif tag == "table-row" and table is not None:
            room(CELL)
            table.append([])
        elif tag == "table-cell" and table:
            room(CELL)
            table[-1].append("")
            in_cell = True
        elif tag == "list":
            lists += 1
        elif tag == "list-item":
            item = True
        else:
            words.start(tag, attrs)

    def end(tag: str) -> None:
        nonlocal table, in_notes, in_cell, lists, item
        if tag in ("p", "h") and words.open:
            text = words.end()
            room(len(text) + 1)
            if not text:
                return
            if in_cell and table:
                table[-1][-1] = f"{table[-1][-1]} {' '.join(text.split())}".strip()
            elif in_notes:
                notes.append(text)
            elif frames and frames[-1] == "title":
                found[-1]["title"] = f"{found[-1]['title']} {' '.join(text.split())}".strip()
            else:
                found[-1]["blocks"].append({"text": text, "level": min(max(lists - 1, 0), 8), "bullet": item})
        elif tag == "page" and found:
            found[-1]["notes"] = "\n".join(notes)
            notes.clear()
        elif tag == "notes":
            in_notes = False
        elif tag in ("frame", "custom-shape", "rect", "ellipse", "g") and frames:
            frames.pop()
        elif tag == "table" and table is not None:
            if any(any(row) for row in table):
                found[-1]["blocks"].append({"rows": table})
            table = None
        elif tag == "table-cell":
            in_cell = False
        elif tag == "list":
            lists = max(lists - 1, 0)
        elif tag == "list-item":
            item = False

    name = ""
    archive.parse("content.xml", styles)
    try:
        _walk(archive, start, end, words)
    except _Full:
        if size > MAX_CHARS:
            found.pop()  # only a part of it
    if not total:
        raise OfficeError("no slides")
    pages = 0

    def count(tag: str, _attrs: dict[str, str]) -> None:
        nonlocal pages
        pages += tag == "page"

    if len(found) < total or total > MAX_SLIDES:
        archive.parse("content.xml", count)
        total = pages
    return {"slides": found, "total": total}
