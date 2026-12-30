"""A chat, or one answer of it, as a Word (.docx) or Excel (.xlsx) file.

The content is the HTML export (`chat_html.py`): the same title, speakers, summary,
attachments, sources and notes, with the Markdown already parsed. `Blocks` reads that page
into a flat list of headings, paragraphs, list items, code and tables; `word` and `sheet`
write the list with real styles. One answer (`answer`) is a document of its own: only its content,
without speaker, dates and the other lines of the export. Text in a spreadsheet is always literal text or a plain
number, never a formula.
"""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZIP_DEFLATED, ZipFile

from . import i18n
from .i18n import msg
from .markdown_html import render

i18n.register({
    "office.full": {"en": "The rest does not fit into this file. The whole text is in the chat.",
                    "de": "Der Rest passt nicht in diese Datei. Der ganze Text steht im Chat."},
})

XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
BASE = "http://schemas.openxmlformats.org/"
REL = BASE + "officeDocument/2006/relationships"
MIME = "application/vnd.openxmlformats-officedocument."
# Windows and macOS have it, LibreOffice brings one of the same widths. Calibri comes only with Microsoft Office:
# without it a Mac shows Times.
FONT = "Arial"
# Excel allows 32,767 UTF-16 units per cell; an emoji takes two
CELL_CHARS = 16_000
LIST_DEPTH = 9
# characters that fit into a line of text on the sheet of one answer
TEXT_WIDTH = 90
# paragraphs in one file: each takes a few hundred times the memory of a letter
MAX_BLOCKS = 200_000
# lines in one row of merged cells: Excel makes a row at most 409 points high, a line takes 15
ROW_LINES = 26

Run = tuple[str, frozenset[str]]  # text and its formats: "b", "i", "s", "code"


def name_only(_image_id: str) -> tuple[bytes, str]:
    """Image loader for `chat_html`: the files name images and do not embed them."""
    return b"", ""


class _Full(Exception):
    """MAX_BLOCKS reached: the rest is left out, and the file says so."""


class Blocks(HTMLParser):
    """`self.blocks`: {"kind", "runs", …} in reading order; tables have "rows" (cells = runs) instead."""

    FORMATS = {"strong": "b", "b": "b", "th": "b", "em": "i", "i": "i", "del": "s", "s": "s", "code": "code"}

    def __init__(self, page: str) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict[str, Any]] = []
        self.numbered: list[int] = []  # start value of each numbered list
        self._block: dict[str, Any] | None = None
        self._formats: list[str] = []
        self._lists: list[int] = []  # open lists: 0 = bullets, else the number of the numbered list
        self._next: list[int] = []  # number of the next item in each open list
        self._bullet = False  # the next paragraph starts a list item
        self._table: dict[str, Any] | None = None
        self._quotes = self._skip = 0
        self._annotation = self._pre = self._note = self._time = False
        self._href = ""
        try:
            self.feed(page.partition("<main>")[2].partition("</main>")[0])
            self.close()
            self._end()
        except _Full:
            self.blocks.append({"kind": "note", "runs": [(msg("office.full"), frozenset())]})

    def _start(self, kind: str, **more: Any) -> None:
        self._end()
        self._block = {"kind": kind, "runs": [], **more}

    def _end(self) -> None:
        block, self._block = self._block, None
        if block and "".join(text for text, _ in block["runs"]).strip():
            if len(self.blocks) >= MAX_BLOCKS:
                raise _Full
            text, formats = block["runs"][-1]
            block["runs"][-1] = (text.rstrip(), formats)
            self.blocks.append(block)

    def _paragraph(self) -> None:
        if self._lists:
            self._start("item", depth=min(len(self._lists), LIST_DEPTH) - 1, list=self._lists[-1],
                        first=self._bullet, n=self._next[-1] - 1)
            self._bullet = False
        else:
            self._start("note" if self._note else "quote" if self._quotes else "text")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "math":
            self._skip += 1
        elif tag == "annotation":
            self._annotation = True  # the formula as it was written (TeX)
        elif self._skip:
            return
        elif tag in self.FORMATS:
            self._formats.append(tag)
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._start("heading", level=int(tag[1]))
        elif tag == "p":
            self._note = (attr.get("class") or "") in ("note", "meta")
            if self._table is None:
                self._paragraph()
        elif tag == "pre":
            self._start("code")
            self._pre = True
        elif tag in ("ul", "ol"):
            self._end()
            if tag == "ol":
                start = attr.get("start") or "1"
                self.numbered.append(int(start) if start.isdigit() and len(start) < 10 else 1)
            self._lists.append(len(self.numbered) if tag == "ol" else 0)
            self._next.append(self.numbered[-1] if tag == "ol" else 1)
        elif tag == "li" and self._lists:
            self._end()
            self._bullet = True
            self._next[-1] += 1
        elif tag == "input":
            self._text("☑" if "checked" in attr else "☐")
        elif tag == "blockquote":
            self._end()
            self._quotes += 1
        elif tag == "table":
            self._end()
            self._table = {"kind": "table", "rows": []}
        elif tag == "tr" and self._table:
            self._table["rows"].append([])
        elif tag in ("td", "th") and self._table:
            self._table["rows"][-1].append([])
        elif tag == "br":
            self._text("\n")
        elif tag == "a":
            self._href = attr.get("href") or ""
        elif tag == "time":
            self._time = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "math":
            self._skip -= 1
        elif tag == "annotation":
            self._annotation = False
        elif self._skip:
            return
        elif tag in self.FORMATS and tag in self._formats:
            self._formats.remove(tag)
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6", "p"):
            self._note = False
            if self._table is None:
                self._end()
        elif tag == "pre":
            self._pre = False
            self._end()
        elif tag in ("ul", "ol") and self._lists:
            self._end()
            self._lists.pop()
            self._next.pop()
        elif tag == "li":
            self._end()
            self._bullet = False
        elif tag == "blockquote":
            self._end()
            self._quotes -= 1
        elif tag == "table" and self._table:
            self.blocks.append(self._table)
            self._table = None
        elif tag == "a":
            # a printed file cannot be clicked: name the address unless it is the text itself
            runs = self._runs()
            if self._href and runs and runs[-1][0].rstrip("/") not in self._href:
                self._text(f" ({self._href.removeprefix('mailto:')})")
            self._href = ""
        elif tag == "time":
            self._time = False

    def _runs(self) -> list[Run]:
        if self._table is not None:
            row = self._table["rows"][-1] if self._table["rows"] else []
            return row[-1] if row else []
        return self._block["runs"] if self._block else []

    def _text(self, text: str) -> None:
        if self._table is None and self._block is None:
            if not text.strip():
                return
            self._paragraph()
        self._runs().append((text, frozenset(self.FORMATS[tag] for tag in self._formats)))

    def handle_data(self, data: str) -> None:
        if self._skip and not self._annotation:
            return
        if self._time and self._block and self._block["kind"] == "heading":
            self._block["time"] = data
        elif self._pre:
            self._text(data)
        else:
            self._text(re.sub(r"\s+", " ", data))


def clean(value: object) -> str:
    """Text for XML: escaped, without the characters XML does not allow."""
    return escape(re.sub(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(value)))


def plain(runs: list[Run]) -> str:
    return "".join(text for text, _ in runs).strip()


# ---- Word --------------------------------------------------------------------------------------
HEADINGS = {1: "Title", 2: "Heading1", 3: "Heading2", 4: "Heading3", 5: "Heading4", 6: "Heading4"}


def _style(style_id: str, name: str, paragraph: str = "", run: str = "", based: str = "Normal") -> str:
    return (f'<w:style w:type="paragraph" w:styleId="{style_id}"><w:name w:val="{name}"/><w:basedOn w:val="{based}"/>'
            f'<w:next w:val="Normal"/><w:qFormat/><w:pPr>{paragraph}</w:pPr><w:rPr>{run}</w:rPr></w:style>')


def _word_styles() -> str:
    def heading(n: int, size: int) -> str:
        return _style(f"Heading{n}", f"heading {n}",
                      f'<w:keepNext/><w:spacing w:before="240" w:after="80"/><w:outlineLvl w:val="{n - 1}"/>',
                      f'<w:b/><w:sz w:val="{size}"/>')

    borders = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="A0A0A0"/>'
                      for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    return (
        XML + f'<w:styles xmlns:w="{BASE}wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr>'
        f'<w:rFonts w:ascii="{FONT}" w:hAnsi="{FONT}" w:cs="{FONT}"/><w:sz w:val="22"/></w:rPr></w:rPrDefault>'
        '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
        + _style("Title", "Title", '<w:spacing w:after="160"/>', '<w:b/><w:sz w:val="40"/>')
        + heading(1, 28) + heading(2, 25) + heading(3, 23) + heading(4, 22)
        + _style("ListParagraph", "List Paragraph", '<w:spacing w:after="60"/>')
        + _style("Quote", "Quote", '<w:ind w:left="567"/>', '<w:i/><w:color w:val="404040"/>')
        + _style("Note", "Note", "", '<w:i/><w:color w:val="595959"/><w:sz w:val="20"/>')
        + _style("Code", "Code", '<w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/><w:spacing w:line="240" w:lineRule="auto"/>',
                 '<w:rFonts w:ascii="Courier New" w:hAnsi="Courier New" w:cs="Courier New"/><w:noProof/><w:sz w:val="19"/>')
        + '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr><w:tblBorders>'
        + borders + '</w:tblBorders><w:tblCellMar><w:left w:w="100" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar>'
        '</w:tblPr></w:style></w:styles>'
    )


def _word_numbering(starts: list[int]) -> str:
    """List 1 = bullets; every numbered list gets its own number, so that each one counts from its start."""
    def levels(numbered: bool) -> str:
        return "".join(
            f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="{"decimal" if numbered else "bullet"}"/>'
            f'<w:lvlText w:val="{f"%{i + 1}." if numbered else "•"}"/><w:lvlJc w:val="left"/>'
            f'<w:pPr><w:ind w:left="{(i + 1) * 425}" w:hanging="425"/></w:pPr></w:lvl>'
            for i in range(LIST_DEPTH)
        )

    lists = "".join(
        f'<w:num w:numId="{n}"><w:abstractNumId w:val="1"/>'
        + "".join(f'<w:lvlOverride w:ilvl="{i}"><w:startOverride w:val="{start}"/></w:lvlOverride>' for i in range(LIST_DEPTH))
        + "</w:num>"
        for n, start in enumerate(starts, 2)
    )
    return (XML + f'<w:numbering xmlns:w="{BASE}wordprocessingml/2006/main">'
            f'<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>{levels(False)}</w:abstractNum>'
            f'<w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>{levels(True)}</w:abstractNum>'
            f'<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>{lists}</w:numbering>')


def _word_runs(runs: list[Run], code: bool = False) -> str:
    out = []
    for text, formats in runs:
        props = "".join((
            '<w:rFonts w:ascii="Courier New" w:hAnsi="Courier New" w:cs="Courier New"/>' if "code" in formats and not code else "",
            "<w:b/>" if "b" in formats else "", "<w:i/>" if "i" in formats else "", "<w:strike/>" if "s" in formats else "",
        ))
        body = clean(text).replace("\n", '</w:t><w:br/><w:t xml:space="preserve">') \
            .replace("\t", '</w:t><w:tab/><w:t xml:space="preserve">')
        out.append(f'<w:r>{f"<w:rPr>{props}</w:rPr>" if props else ""}<w:t xml:space="preserve">{body}</w:t></w:r>')
    return "".join(out)


def _word_block(block: dict[str, Any]) -> str:
    kind = block["kind"]
    if kind == "table":
        columns = max(len(row) for row in block["rows"])
        rows = "".join(
            "<w:tr>" + ('<w:trPr><w:tblHeader/></w:trPr>' if i == 0 else "")
            + "".join(f'<w:tc><w:tcPr><w:tcW w:w="0" w:type="auto"/></w:tcPr><w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
                      f'{_word_runs(cell)}</w:p></w:tc>' for cell in row + [[]] * (columns - len(row)))
            + "</w:tr>"
            for i, row in enumerate(block["rows"])
        )
        # Word needs a paragraph after a table, or two tables become one
        return ('<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/></w:tblPr>'
                f'<w:tblGrid>{"<w:gridCol/>" * columns}</w:tblGrid>{rows}</w:tbl><w:p/>')
    runs = block["runs"]
    if kind == "heading":
        style = HEADINGS[block["level"]]
        if block.get("time"):
            runs = [*runs, (" · " + block["time"], frozenset())]
    else:
        style = {"item": "ListParagraph", "quote": "Quote", "note": "Note", "code": "Code"}.get(kind, "Normal")
    props = f'<w:pStyle w:val="{style}"/>'
    if kind == "item":
        if block["first"]:
            props += f'<w:numPr><w:ilvl w:val="{block["depth"]}"/><w:numId w:val="{block["list"] + 1}"/></w:numPr>'
        else:
            props += f'<w:ind w:left="{(block["depth"] + 1) * 425}"/>'
    return f"<w:p><w:pPr>{props}</w:pPr>{_word_runs(runs, kind == 'code')}</w:p>"


def word(page: Blocks) -> str:
    return (XML + f'<w:document xmlns:w="{BASE}wordprocessingml/2006/main"><w:body>'
            + "".join(_word_block(block) for block in page.blocks)
            + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" '
              'w:header="709" w:footer="709" w:gutter="0"/></w:sectPr></w:body></w:document>')


# ---- Excel -------------------------------------------------------------------------------------
# cell styles, in the order of `_sheet_styles`
TEXT, BOLD, INTEGER, ONE_DECIMAL, TWO_DECIMALS = range(5)


def _sheet_styles() -> str:
    def cell(font: int, number: int) -> str:
        return (f'<xf numFmtId="{number}" fontId="{font}" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" '
                'applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>')

    return (XML + f'<styleSheet xmlns="{BASE}spreadsheetml/2006/main">'
            '<numFmts count="1"><numFmt numFmtId="164" formatCode="0.0"/></numFmts>'
            f'<fonts count="2"><font><sz val="11"/><name val="{FONT}"/></font><font><b/><sz val="11"/><name val="{FONT}"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="5">{cell(0, 0)}{cell(1, 0)}{cell(0, 1)}{cell(0, 164)}{cell(0, 2)}</cellXfs></styleSheet>')


def _cell(value: str, bold: bool = False) -> str:
    """A number only if it reads the same in every language ("1.234" is a thousand in German); else text."""
    number = re.fullmatch(r"-?(?:0|[1-9][0-9]{0,14})(?:[.,]([0-9]{1,2}))?", value)
    if number and not bold:
        style = (INTEGER, ONE_DECIMAL, TWO_DECIMALS)[len(number[1] or "")]
        return f'<c s="{style}"><v>{value.replace(",", ".")}</v></c>'
    text = re.sub(r"_([xX][0-9a-fA-F]{4}_)", r"_x005F_\1", clean(value))
    return f'<c s="{BOLD if bold else TEXT}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _line(block: dict[str, Any]) -> str:
    text = plain(block["runs"])
    if block["kind"] == "item":
        mark = (f"{block['n']}. " if block["list"] else "• ") if block["first"] else ""
        text = "    " * block["depth"] + mark + text
    return text


def sheet(page: Blocks) -> str:
    """Columns: speaker, time, text. A table starts in the text column and takes one cell per value."""
    rows: list[str] = []
    who = when = ""

    def row(*cells: str) -> None:
        nonlocal who, when
        rows.append("<row>" + _cell(who, True) + _cell(when) + "".join(cells) + "</row>")
        who = when = ""  # only in the first row of a message

    for block in page.blocks:
        if block["kind"] == "table":
            for i, cells in enumerate(block["rows"]):
                row(*(_cell(plain(cell)[:CELL_CHARS], bold=i == 0) for cell in cells))
            continue
        text = _line(block)
        if block["kind"] == "heading" and block["level"] == 2:
            who, when = text, block.get("time", "")
            continue
        for start in range(0, len(text), CELL_CHARS):
            # long text goes on in the next row
            row(_cell(text[start:start + CELL_CHARS], bold=block["kind"] == "heading"))
    return _worksheet([18, 18, 80] + [24] * 17, rows)


def _worksheet(widths: list[int], rows: list[str], merged: str = "") -> str:
    columns = "".join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>' for i, width in enumerate(widths, 1))
    return (XML + f'<worksheet xmlns="{BASE}spreadsheetml/2006/main"><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>'
            f'<cols>{columns}</cols><sheetData>{"".join(rows)}</sheetData>{merged}'
            '<pageSetup orientation="landscape" fitToHeight="0"/></worksheet>')


def answer_sheet(page: Blocks) -> str:
    """Everything starts in column A. A table has an empty row above and below, so Excel sorts and filters it as
    one range; text runs over merged cells and leaves the columns as wide as the tables need them."""
    widths: list[int] = []
    for row in (row for block in page.blocks if block["kind"] == "table" for row in block["rows"]):
        widths += [10] * (len(row) - len(widths))
        for i, cell in enumerate(row):
            widths[i] = min(50, max(widths[i], len(plain(cell)) + 2))
    filler = 12 if widths else TEXT_WIDTH
    while sum(widths) < TEXT_WIDTH:
        widths.append(filler)
    span = next(n for n in range(1, len(widths) + 1) if sum(widths[:n]) >= TEXT_WIDTH)
    line_chars = sum(widths[:span])
    most = ROW_LINES * line_chars if span > 1 else CELL_CHARS
    rows: list[str] = []
    merged: list[str] = []
    after_table = False
    for block in page.blocks:
        table = block["kind"] == "table"
        if rows and (table or after_table):
            rows.append("<row/>")
        after_table = table
        if table:
            rows += ["<row>" + "".join(_cell(plain(cell)[:CELL_CHARS], bold=i == 0) for cell in cells) + "</row>"
                     for i, cells in enumerate(block["rows"])]
            continue
        for line in _line(block).split("\n"):
            while True:  # long text goes on in the next row
                end = len(line) if len(line) <= most else line.rfind(" ", 0, most) + 1 or most
                part, line = line[:end], line[end:]
                height = ""
                if span > 1:  # Excel does not fit the height of merged cells
                    merged.append(f'<mergeCell ref="A{len(rows) + 1}:{chr(64 + span)}{len(rows) + 1}"/>')
                    height = f' ht="{15 * (len(part) // line_chars + 1)}" customHeight="1"'
                rows.append(f"<row{height}>{_cell(part, bold=block['kind'] == 'heading')}</row>")
                if not line:
                    break
    rows = [f'<row r="{n}"{row[4:]}' for n, row in enumerate(rows, 1)]  # what is merged is named by number
    return _worksheet(widths, rows, f'<mergeCells count="{len(merged)}">{"".join(merged)}</mergeCells>' if merged else "")


# ---- Package -----------------------------------------------------------------------------------
def _relationships(*targets: tuple[str, str]) -> str:
    items = "".join(f'<Relationship Id="rId{i}" Type="{REL}/{kind}" Target={quoteattr(target)}/>'
                    for i, (kind, target) in enumerate(targets, 1))
    return XML + f'<Relationships xmlns="{BASE}package/2006/relationships">{items}</Relationships>'


def export(page_html: str, fmt: str) -> bytes:
    page = Blocks(page_html)
    return _package(page, fmt, sheet)


def answer(content: str, title: str, fmt: str) -> tuple[str, bytes]:
    """One answer (Markdown) as (name, file). The name is the heading it starts with, or else `title`, which then
    stands above the text; not in Excel when the answer has a table, which can start in the first row then."""
    page = Blocks(f"<main>{render(content)}</main>")
    for block in page.blocks:
        if block["kind"] == "heading":
            block["level"] -= 1  # `render` starts at 3, below title and speaker
    if page.blocks and page.blocks[0]["kind"] == "heading":
        title = plain(page.blocks[0]["runs"])
    elif fmt == "docx" or not any(block["kind"] == "table" for block in page.blocks):
        page.blocks.insert(0, {"kind": "heading", "level": 1, "runs": [(title, frozenset())]})
    return title, _package(page, fmt, answer_sheet)


def _package(page: Blocks, fmt: str, sheet: Callable[[Blocks], str]) -> bytes:
    if fmt == "docx":
        main = "word/document.xml"
        parts = {
            main: ("wordprocessingml.document.main", word(page)),
            "word/styles.xml": ("wordprocessingml.styles", _word_styles()),
            "word/numbering.xml": ("wordprocessingml.numbering", _word_numbering(page.numbered)),
        }
        relations = ("word/_rels/document.xml.rels", _relationships(("styles", "styles.xml"), ("numbering", "numbering.xml")))
    else:
        main = "xl/workbook.xml"
        parts = {
            main: ("spreadsheetml.sheet.main", XML + f'<workbook xmlns="{BASE}spreadsheetml/2006/main" xmlns:r="{REL}">'
                   '<sheets><sheet name="Chat" sheetId="1" r:id="rId1"/></sheets></workbook>'),
            "xl/worksheets/sheet1.xml": ("spreadsheetml.worksheet", sheet(page)),
            "xl/styles.xml": ("spreadsheetml.styles", _sheet_styles()),
        }
        relations = ("xl/_rels/workbook.xml.rels", _relationships(("worksheet", "worksheets/sheet1.xml"), ("styles", "styles.xml")))
    overrides = "".join(f'<Override PartName="/{name}" ContentType="{MIME}{kind}+xml"/>' for name, (kind, _) in parts.items())
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", XML + f'<Types xmlns="{BASE}package/2006/content-types">'
                         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         '<Default Extension="xml" ContentType="application/xml"/>' + overrides + "</Types>")
        archive.writestr("_rels/.rels", _relationships(("officeDocument", main)))
        archive.writestr(*relations)
        for name, (_, text) in parts.items():
            archive.writestr(name, text)
    return output.getvalue()
