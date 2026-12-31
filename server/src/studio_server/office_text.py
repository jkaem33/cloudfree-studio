"""Text from Word (.docx) and Excel (.xlsx) files, with the standard library only.

Both are ZIP archives with XML parts. `documents.py` calls this in its separate process
with a time limit; here the limits for what one file may unpack are added: number of
entries, bytes per part and in total (a small archive can hold gigabytes of zeros), and
characters of text, counted cell by cell (many cells can repeat one long text). XML with
a DOCTYPE is refused, so there are no entities, external or not. Nothing in the file is
executed: macros, formulas, links and embedded objects are not looked at.

Word: headings become "# …", list items "- …", table rows "| a | b |". Excel: one "# Sheet"
heading per sheet, then its rows; a formula cell gives the value Excel saved for it.
"""

from __future__ import annotations

import io
import posixpath
import re
import struct
import zipfile
import zlib
from collections.abc import Callable
from datetime import datetime, timedelta
from xml.parsers import expat

MAX_ENTRIES = 5_000
MAX_PART_BYTES = 60 * 1024 * 1024
MAX_TOTAL_BYTES = 120 * 1024 * 1024
# reading stops here: neither the chat nor the index takes more of one file
MAX_CHARS = 2_000_000
# elements inside each other: Word needs a few dozen, and every open paragraph costs memory
MAX_DEPTH = 1_000
# a Word file the page unpacks to show it: all parts together, pictures included, and the "<" in them.
# Measured in Chromium: 119 MB take 1 GB of memory there, a million empty paragraphs 1.6 GB
MAX_SHOWN_BYTES = 120 * 1024 * 1024
MAX_SHOWN_TAGS = 1_000_000
MAX_CELL_CHARS = 32_767  # Excel's own limit
MAX_FORMATS = 65_536  # Excel's own limit for cell formats, fonts, fills and borders
MAX_TABLE_COLUMNS = 1_000  # of a Word table; Word itself makes 63
# built-in Excel number formats that show a date or a time, and the one for a duration ([h]:mm:ss)
DATE_FORMATS = {*range(14, 23), *range(27, 37), 45, 47, *range(50, 59)}
DURATION_FORMAT = 46


class OfficeError(ValueError):
    """Not a readable .docx or .xlsx, or one that unpacks to far too much."""


class _Full(Exception):
    """MAX_CHARS reached: the rest is left out."""


class Archive:
    def __init__(self, data: bytes) -> None:
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError) as exc:
            raise OfficeError("not a ZIP archive") from exc
        self.names = set(self.zip.namelist())
        if len(self.zip.infolist()) > MAX_ENTRIES:
            raise OfficeError("too many entries")
        self.left = MAX_TOTAL_BYTES

    def read(self, name: str) -> bytes:
        """One part, never more than the limits (the sizes in the archive may lie)."""
        info = self.zip.getinfo(name)
        if info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise OfficeError("encrypted or unknown compression")
        limit = min(MAX_PART_BYTES, self.left)
        try:
            with self.zip.open(info) as part:
                data = part.read(limit + 1)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, NotImplementedError) as exc:
            raise OfficeError("damaged archive") from exc
        if len(data) > limit:
            raise OfficeError("unpacks to too much")
        self.left -= len(data)
        return data

    def parse(self, name: str, start: Callable, end: Callable | None = None, chars: Callable | None = None,
              full: bool = False) -> None:
        """Walk through one XML part; names come without their namespace, with `full` the attributes keep it
        ("namespace name"). A missing part is empty."""
        if name not in self.names:
            return

        def refuse(*_args: object) -> None:
            raise OfficeError("DOCTYPE in XML")

        depth = 0

        def opening(tag: str, attrs: dict[str, str]) -> None:
            nonlocal depth
            depth += 1
            if depth > MAX_DEPTH:
                raise OfficeError("nested too deeply")
            start(tag.rpartition(" ")[2], attributes(attrs))

        def closing(tag: str) -> None:
            nonlocal depth
            depth -= 1
            if end:
                end(tag.rpartition(" ")[2])

        def attributes(attrs: dict[str, str]) -> dict[str, str]:
            return attrs if full else {key.rpartition(" ")[2]: value for key, value in attrs.items()}

        parser = expat.ParserCreate(namespace_separator=" ")
        parser.buffer_text = True
        parser.StartDoctypeDeclHandler = refuse
        parser.StartElementHandler = opening
        parser.EndElementHandler = closing
        if chars:
            parser.CharacterDataHandler = chars
        try:
            parser.Parse(self.read(name), True)
        except expat.ExpatError as exc:
            raise OfficeError("damaged XML") from exc

    def relations(self, part: str) -> dict[str, tuple[str, str]]:
        """Targets of a part: id -> (type, path in the archive)."""
        folder, base = posixpath.split(part)
        out: dict[str, tuple[str, str]] = {}

        def start(tag: str, attrs: dict[str, str]) -> None:
            if tag == "Relationship" and attrs.get("TargetMode") != "External" and len(out) < MAX_FORMATS:
                target = posixpath.normpath(posixpath.join("/" + folder, attrs.get("Target", ""))).lstrip("/")
                out[attrs.get("Id", "")] = (attrs.get("Type", "").rpartition("/")[2], target)

        self.parse(posixpath.join(folder, "_rels", base + ".rels"), start)
        return out

    def main_part(self) -> str:
        part = next((path for kind, path in self.relations("").values() if kind == "officeDocument"), "")
        if part not in self.names:
            raise OfficeError("no document part")
        return part


def fits_in_page(data: bytes) -> bool:
    """Whether the page can take a Word file: it unpacks all of it with JSZip and has no limits of its own.

    Counts what really comes out, in the parts JSZip sees; `zipfile` can be led to another list of them. What is
    unusual (ZIP64, data before or behind the parts, unknown compression, damage) does not fit."""
    size = tags = 0
    end = data.rfind(b"PK\5\6")
    try:
        *numbers, length, at = struct.unpack_from("<4H2L", data, end + 4)
        if end < 0 or 0xFFFF in numbers or at + length != end:
            return False
        while data[at:at + 4] == b"PK\1\2":
            method, packed, claimed, *lengths, offset = struct.unpack_from("<10xH8x2L3H8xL", data, at)
            if 0xFFFFFFFF in (packed, claimed, offset) or method not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                return False
            at += 46 + sum(lengths)
            start = offset + 30 + sum(struct.unpack_from("<2H", data, offset + 26))
            inflate = zlib.decompressobj(-zlib.MAX_WBITS)
            for i in range(start, start + packed, 65_536):
                chunk = data[i:min(i + 65_536, start + packed)]
                while chunk and not inflate.eof:
                    out = chunk if method == zipfile.ZIP_STORED else inflate.decompress(chunk, 1024 * 1024)
                    chunk = b"" if method == zipfile.ZIP_STORED else inflate.unconsumed_tail
                    size += len(out)
                    tags += out.count(b"<")
                    if size > MAX_SHOWN_BYTES or tags > MAX_SHOWN_TAGS:
                        return False
    except (struct.error, zlib.error):
        return False
    return True


class _Lines:
    """Collects lines up to MAX_CHARS."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.size = 0

    def add(self, line: str) -> None:
        self.lines.append(line)
        self.size += len(line) + 1
        if self.size > MAX_CHARS:
            raise _Full

    def row(self, cells: list[str]) -> None:
        cells = [" ".join(cell.split()) for cell in cells]
        while cells and not cells[-1]:
            cells.pop()
        if cells:
            self.add("| " + " | ".join(cells) + " |")


def _heading_styles(archive: Archive, part: str) -> dict[str, int]:
    """Style id -> heading level. The ids are translated ("berschrift1"), the names are not."""
    levels: dict[str, int] = {}
    current = ""

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal current
        if tag == "style":
            current = attrs.get("styleId", "")
        elif tag == "name" and current:
            match = re.fullmatch(r"heading ([1-9])", attrs.get("val", "").lower())
            if match or attrs.get("val", "").lower() == "title":
                levels[current] = min(int(match[1]), 6) if match else 1

    archive.parse(part, start)
    return levels


# parts of a formula in one line: "(a + b)/(2)", "x^(2)"
_FORMULA_START = {"num": "(", "den": "(", "sup": "^(", "sub": "_(", "rad": "√("}
_FORMULA_END = {"num": ")/", "den": ")", "sup": ")", "sub": ")", "rad": ")"}


def docx_text(data: bytes) -> str:
    archive = Archive(data)
    main = archive.main_part()
    related = list(archive.relations(main).values())
    levels = _heading_styles(archive, next((p for kind, p in related if kind == "styles"), ""))
    out = _Lines()
    paragraphs: list[dict] = []  # a text box inside a paragraph holds paragraphs of its own
    row: list[list[str]] = []
    tables = skipped = 0
    in_text = False

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal tables, skipped, in_text
        if tag == "Fallback":  # the same text box once more, for old programs
            skipped += 1
        if skipped:
            return
        if tag == "tbl":
            tables += 1
        elif tag == "tr" and tables == 1:
            row.clear()
        elif tag == "tc" and tables == 1 and len(row) < MAX_TABLE_COLUMNS:  # the text of further cells goes into the last one
            row.append([])
        elif tag == "p":
            paragraphs.append({"text": [], "prefix": ""})
        elif not paragraphs:
            return
        elif tag == "pStyle" and attrs.get("val") in levels:
            paragraphs[-1]["prefix"] = "#" * levels[attrs["val"]] + " "
        elif tag == "numPr" and not paragraphs[-1]["prefix"]:
            paragraphs[-1]["prefix"] = "- "
        elif tag == "t":
            in_text = True
        elif tag == "tab":
            paragraphs[-1]["text"].append("\t")
        elif tag in ("br", "cr"):
            paragraphs[-1]["text"].append("\n")
        elif tag == "noBreakHyphen":
            paragraphs[-1]["text"].append("-")
        elif tag in _FORMULA_START:
            paragraphs[-1]["text"].append(_FORMULA_START[tag])
        elif tag == "chr" and attrs.get("val", "") in "∑∏∫∬∭∮⋃⋂":
            paragraphs[-1]["text"].append(attrs.get("val", ""))

    def end(tag: str) -> None:
        nonlocal tables, skipped, in_text
        if tag == "Fallback":
            skipped -= 1
        elif skipped:
            return
        elif tag == "t":
            in_text = False
        elif tag in _FORMULA_END and paragraphs:
            text = paragraphs[-1]["text"]
            if text and text[-1] == _FORMULA_START[tag]:
                text.pop()  # a sum without limits
            else:
                text.append(_FORMULA_END[tag])
        elif tag == "p" and paragraphs:
            paragraph = paragraphs.pop()
            text = "".join(paragraph["text"]).strip()
            if tables and row:
                row[-1].append(text)  # a table inside a cell becomes text of that cell
            elif text:
                out.add(paragraph["prefix"] + text)
                out.add("")
        elif tag == "tr" and tables == 1:
            out.row([" ".join(cell) for cell in row])
            row.clear()
        elif tag == "tbl":
            tables -= 1
            if not tables:
                out.add("")

    def chars(text: str) -> None:
        if in_text and paragraphs:
            paragraphs[-1]["text"].append(text)

    try:
        for part in (main, *(p for kind, p in related if kind in ("footnotes", "endnotes"))):
            archive.parse(part, start, end, chars)
    except _Full:
        pass
    return "\n".join(out.lines)


def _shared_strings(archive: Archive, part: str, lines: bool = False) -> list[str]:
    """`lines`: keep the line breaks and spaces inside a cell (office_view.py)."""
    strings: list[str] = []
    parts: list[str] = []
    in_text = phonetic = False

    def start(tag: str, _attrs: dict[str, str]) -> None:
        nonlocal in_text, phonetic
        if tag == "si":
            parts.clear()
        elif tag == "rPh":  # reading aid for Japanese names, not part of the text
            phonetic = True
        elif tag == "t":
            in_text = not phonetic

    def end(tag: str) -> None:
        nonlocal in_text, phonetic
        if tag == "si":
            # one line, as in a row; done once here, because any number of cells may show it
            text = "".join(parts)[:MAX_CELL_CHARS]
            strings.append(text if lines else " ".join(text.split()))
        elif tag == "rPh":
            phonetic = False
        elif tag == "t":
            in_text = False

    archive.parse(part, start, end, lambda text: parts.append(text) if in_text else None)
    return strings


def _time_kind(code: str) -> str:
    """"duration", "date" (or a time of day) or "" for a custom number format."""
    # without "quoted text", \escaped characters, _x (as wide as x) and *x (filled with x)
    code = re.sub(r'"[^"]*"|[\\_*].', "", code)
    if re.search(r"\[(h+|m+|s+)\]", code, re.I):  # [h]:mm goes on after 24 hours
        return "duration"
    code = re.sub(r"\[[^\]]*\]", "", code)  # without [colour] and [$-407]
    return "date" if re.search("[dmyhs]", code, re.I) and "general" not in code.lower() else ""


def _time_styles(archive: Archive, part: str) -> dict[str, str]:
    """Cell styles that show a number as a date, time or duration: style -> kind."""
    custom: dict[str, str] = {}
    kinds: dict[str, str] = {}
    builtin = {str(n): "date" for n in DATE_FORMATS} | {str(DURATION_FORMAT): "duration"}
    in_cells = False
    index = 0

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal in_cells, index
        if tag == "numFmt" and len(custom) < MAX_FORMATS:
            custom[attrs.get("numFmtId", "")] = _time_kind(attrs.get("formatCode", ""))
        elif tag == "cellXfs":
            in_cells = True
        elif tag == "xf" and in_cells and index < MAX_FORMATS:
            fmt = attrs.get("numFmtId", "0")
            kinds[str(index)] = custom.get(fmt, builtin.get(fmt, ""))
            index += 1

    def end(tag: str) -> None:
        nonlocal in_cells
        if tag == "cellXfs":
            in_cells = False

    archive.parse(part, start, end)
    return kinds


def _number(raw: str, kind: str, epoch: datetime) -> str:
    try:
        value = float(raw)
        if kind == "duration" or (kind and value < 0):  # a time before zero is no time of day
            minutes, seconds = divmod(round(abs(value) * 86400), 60)
            text = f"{'-' if value < 0 else ''}{minutes // 60:02}:{minutes % 60:02}"
            return f"{text}:{seconds:02}" if seconds else text
        if kind:
            moment = epoch + timedelta(seconds=round(value * 86400))
            clock = "%H:%M:%S" if moment.second else "%H:%M"
            if value < 1:
                return moment.strftime(clock)
            return moment.strftime("%Y-%m-%d" if value == int(value) else f"%Y-%m-%d {clock}")
    except (ValueError, OverflowError):
        return raw
    # 0.1 + 0.2 is stored as 0.30000000000000004; Excel shows 15 digits
    return raw if raw.lstrip("-").isdigit() else f"{value:.15g}"


def _column(ref: str) -> int:
    """"C7" -> 2 (counted from 0), -1 if there is no usable reference."""
    letters = re.match(r"[A-Z]{1,3}", ref)
    n = 0
    for ch in letters[0] if letters else "":
        n = n * 26 + ord(ch) - 64
    return n - 1


def xlsx_text(data: bytes) -> str:
    archive = Archive(data)
    main = archive.main_part()
    related = archive.relations(main)
    sheets: list[tuple[str, str]] = []
    epoch = datetime(1899, 12, 30)

    def book(tag: str, attrs: dict[str, str]) -> None:
        nonlocal epoch
        if tag == "workbookPr" and attrs.get("date1904") in ("1", "true"):
            epoch = datetime(1904, 1, 1)
        elif tag == "sheet":
            kind, path = related.get(attrs.get("id", ""), ("", ""))
            if kind == "worksheet":
                sheets.append((attrs.get("name", ""), path))

    archive.parse(main, book)
    if not sheets:
        raise OfficeError("no sheets")
    kinds = dict(related.values())
    strings = _shared_strings(archive, kinds.get("sharedStrings", ""))
    styles = _time_styles(archive, kinds.get("styles", ""))
    out = _Lines()
    row: list[str] = []
    row_size = 0
    cell: dict[str, str] = {}
    value: list[str] = []
    in_value = False

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal in_value, cell, row_size
        if tag == "row":
            row.clear()
            row_size = 0
        elif tag == "c":
            cell = attrs
            value.clear()
        elif tag in ("v", "t"):
            in_value = True

    def end(tag: str) -> None:
        nonlocal in_value, row_size
        if tag in ("v", "t"):
            in_value = False
        elif tag == "c" and value:
            text = "".join(value)[:MAX_CELL_CHARS]
            kind = cell.get("t", "n")
            if kind == "s":
                text = strings[int(text)] if text.isdigit() and int(text) < len(strings) else ""
            elif kind == "b":
                text = "TRUE" if text == "1" else "FALSE"
            elif kind == "n":
                text = _number(text, styles.get(cell.get("s", ""), ""), epoch)
            gap = max(0, _column(cell.get("r", "")) - len(row))  # empty cells are not stored
            row.extend([""] * gap)
            row.append(text)
            row_size += len(text) + 3 * (gap + 1)
            if out.size + row_size > MAX_CHARS:  # do not wait for the end of the row: it can be endless
                out.row(row)
                raise _Full
        elif tag == "row":
            out.row(row)

    try:
        for name, path in sheets:
            out.add(f"# {name}")
            before = len(out.lines)
            archive.parse(path, start, end, lambda text: value.append(text) if in_value else None)
            if len(out.lines) == before:
                out.lines.pop()  # an empty sheet needs no heading
            else:
                out.add("")
    except _Full:
        pass
    return "\n".join(out.lines)
