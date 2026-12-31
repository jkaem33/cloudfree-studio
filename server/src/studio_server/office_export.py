"""A chat, or one answer of it, as a Word (.docx) or Excel (.xlsx) file.

The content is the HTML export (`chat_html.py`): the same title, speakers, summary,
attachments, sources and notes, with the Markdown already parsed. `Blocks` reads that page
into a flat list of headings, paragraphs, list items, code and tables; `word` and `sheet`
write the list with real styles. One answer (`answer`) is a document of its own: only its content and the
sources it names, without speaker, dates and the other lines of the export. Formulas are real ones in Word and text
everywhere else (`office_math.py`). A spreadsheet holds literal text or a number (`office_amounts.py`), never a formula
of Excel. Pictures stand in the Word file; Excel has their names.
"""

from __future__ import annotations

import base64
import binascii
import io
import logging
import re
from collections.abc import Callable, Sequence
from html.parser import HTMLParser
from typing import Any, NamedTuple
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from PIL import Image

from . import i18n, office_amounts, office_math
from .export import source_label
from .i18n import msg
from .markdown_html import render

log = logging.getLogger("studio.office_export")

i18n.register({
    "office.sources": {"en": "Sources", "de": "Quellen"},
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

Run = tuple[str, frozenset[str]]  # text and its formats: "b", "i", "s", "code", "sup"
RAISED = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
# longer side of an embedded picture in pixels: sharp on a printed page, small enough to send
PICTURE_SIZE = 1600


class Formula(str):
    """A formula as readable text, with what Word needs to set it."""

    node: office_math.Node
    display: bool

    @classmethod
    def of(cls, node: office_math.Node) -> Formula:
        self = cls(office_math.readable(node))
        self.node, self.display = node, node.attrs.get("display") == "block"
        return self


def name_only(_image_id: str) -> tuple[bytes, str]:
    """Image loader for `chat_html`: an Excel file names images and does not embed them."""
    return b"", ""


class Picture(NamedTuple):
    data: bytes
    kind: str  # "png", "jpeg" or "gif": what Word and PowerPoint draw everywhere
    width: int
    height: int


def picture(data: bytes, original: bool = False) -> Picture | None:
    """A picture for an Office file. `original`: a file of the gallery, which may be large. None: it cannot be read."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            kind = (image.format or "").lower()
            if kind in ("png", "jpeg", "gif") and not (original and max(image.size) > PICTURE_SIZE) and not (original and kind == "png"):
                return Picture(data, kind, *image.size)
            image.load()
            clear = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
            shown = image.convert("RGBA" if clear else "RGB")
            shown.thumbnail((PICTURE_SIZE, PICTURE_SIZE))
            out = io.BytesIO()
            shown.save(out, "PNG" if clear else "JPEG", **({} if clear else {"quality": 88}))
            return Picture(out.getvalue(), "png" if clear else "jpeg", *shown.size)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        log.warning("Picture for an Office file not readable", exc_info=True)
        return None


class _Full(Exception):
    """MAX_BLOCKS reached: the rest is left out, and the file says so."""


class Blocks(HTMLParser):
    """`self.blocks`: {"kind", "runs", …} in reading order; tables have "rows" (cells = runs) instead. The heading of the
    footnotes has "foot", a picture with a line below it "caption"."""

    FORMATS = {"strong": "b", "b": "b", "th": "b", "em": "i", "i": "i", "del": "s", "s": "s", "code": "code", "sup": "sup"}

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
        self._quotes = 0
        self._math: list[office_math.Node] = []  # open elements of a formula
        self._tex: list[str] | None = None  # a formula nobody could read, as it was written
        self._pre = self._note = self._time = self._foot = False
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
            if not isinstance(text, Formula):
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
        if tag == "math" or self._math:
            node = office_math.Node(tag, attr)
            if self._math:
                self._math[-1].children.append(node)
            self._math.append(node)
            return
        if tag == "code" and "math" in (attr.get("class") or "").split():
            self._tex = []
        elif tag in self.FORMATS:
            self._formats.append(tag)
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._start("heading", level=int(tag[1]), foot=self._foot)
        elif tag == "section":
            self._foot = attr.get("class") == "footnotes"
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
            value = attr.get("value") or ""
            if self._lists[-1] and value.isdigit() and int(value) != self._next[-1]:  # goes on with another number
                self.numbered.append(int(value))
                self._lists[-1], self._next[-1] = len(self.numbered), int(value)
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
        elif tag == "figure":
            self._end()
        elif tag == "img":
            self._picture(attr.get("src") or "", attr.get("alt") or "")
        elif tag == "figcaption":
            if self.blocks and self.blocks[-1]["kind"] == "picture":
                self.blocks[-1]["caption"] = True
            self._start("note")

    def handle_endtag(self, tag: str) -> None:
        if self._math:
            node = self._math.pop()
            if not self._math:
                self._formula(Formula.of(node))
            return
        if tag == "code" and self._tex is not None:
            tex, self._tex = "".join(self._tex), None
            self._text(office_math.source_text(tex))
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
            if self._href and not self._href.startswith("#") and runs and runs[-1][0].rstrip("/") not in self._href:
                self._text(f" ({self._href.removeprefix('mailto:')})")
            self._href = ""
        elif tag == "time":
            self._time = False
        elif tag == "section":
            self._foot = False
        elif tag == "figcaption":
            self._end()

    def _picture(self, src: str, alt: str) -> None:
        self._end()
        try:
            shown = picture(base64.b64decode(src.partition(";base64,")[2]))
        except binascii.Error:
            shown = None
        if shown:
            self.blocks.append({"kind": "picture", "runs": [(alt, frozenset())], "picture": shown})

    def _formula(self, formula: Formula) -> None:
        alone = formula.display and self._table is None
        if alone:
            self._end()
        self._text(formula)
        if alone:
            self._end()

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
        if self._math:
            self._math[-1].data += data
        elif self._tex is not None:
            self._tex.append(data)
        elif self._time and self._block and self._block["kind"] == "heading":
            self._block["time"] = data
        elif self._pre:
            self._text(data)
        else:
            self._text(re.sub(r"\s+", " ", data))


def clean(value: object) -> str:
    """Text for XML: escaped, without the characters XML does not allow."""
    return escape(re.sub(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(value)))


def plain(runs: Sequence[Run]) -> str:
    return "".join(text.translate(RAISED) if "sup" in formats else text for text, formats in runs).strip()


# ---- Measuring ---------------------------------------------------------------------------------
def em(char: str) -> float:
    """Width in Arial, with a little to spare for bold words."""
    if char in "iljt.,;:'’|!()[]{} fI-":
        return 0.29
    if char in "mwMW@%—":
        return 0.85
    if char.isupper() or char in "&€":
        return 0.7
    return 1.0 if ord(char) > 0x2E7F else 0.54


class Paper(NamedTuple):
    """How a table stands in Word: on a page that lies on its side or not, and in which size of letters."""

    wide: bool
    size: int  # half points


# the text on an A4 page is as wide as this, in twentieths of a point; the page has 2 cm of margin
TEXT_ROOM = {False: 11906 - 2 * 1134, True: 16838 - 2 * 1134}
PAPERS = [Paper(False, 22), Paper(False, 20), Paper(False, 18), Paper(True, 20), Paper(True, 18), Paper(True, 16), Paper(True, 14)]
CELL_ROOM = 200 + 40  # margins of a cell, and a little for letters that are wider than expected
EASY = 16  # characters in a line of a cell that can be read without effort
SHORT = 14  # lines that go along to the other page


def _columns(rows: list[list[list[Run]]]) -> list[tuple[float, float]]:
    """For each column how wide the longest word and the longest line are, in widths of a letter's height."""
    out = [(0.0, 0.0)] * max(len(row) for row in rows)
    for row in rows:
        for i, cell in enumerate(row):
            text = plain(cell)
            bold = 1.08 if any("b" in f for _, f in cell) else 1.0
            word = max((sum(map(em, w)) for w in re.findall(r"[^\s\-]+-?|-", text)), default=0.0)
            line = max((sum(map(em, part)) for part in text.split("\n")), default=0.0)
            out[i] = (max(out[i][0], word * bold), max(out[i][1], line * bold))
    return out


def table_layout(rows: list[list[list[Run]]]) -> tuple[Paper, list[int]]:
    """The page and the widths of the columns so that no word is broken: first smaller letters, then a page on its side."""
    columns = _columns(rows)

    def needs(paper: Paper, easy: float) -> list[int]:
        return [round(max(word, min(line, easy)) * paper.size * 10) + CELL_ROOM for word, line in columns]

    paper = next((p for p in PAPERS if sum(needs(p, EASY * 0.54)) <= TEXT_ROOM[p.wide]),
                 next((p for p in PAPERS if sum(needs(p, 0)) <= TEXT_ROOM[p.wide]), PAPERS[-1]))
    room = TEXT_ROOM[paper.wide]
    least = needs(paper, 0)
    if sum(least) > room:  # words are longer than any page has room for
        return paper, [max(1, int(w * room / sum(least))) for w in least]
    want = needs(paper, 1e9)
    if sum(want) <= room:
        return paper, want
    # columns with long text get more of what is left, but not in proportion: short ones must stay readable
    more = [(w - low) ** 0.75 for w, low in zip(want, least, strict=True)]
    spare = room - sum(least)
    return paper, [min(w, low + int(spare * m / sum(more))) for w, low, m in zip(want, least, more, strict=True)]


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


def _word_runs(runs: list[Run], code: bool = False, size: int = 0) -> str:
    out = []
    for text, formats in runs:
        if isinstance(text, Formula):
            out.append(office_math.omml(text.node, text.display and len(runs) == 1))
            continue
        props = "".join((
            '<w:rFonts w:ascii="Courier New" w:hAnsi="Courier New" w:cs="Courier New"/>' if "code" in formats and not code else "",
            "<w:b/>" if "b" in formats else "", "<w:i/>" if "i" in formats else "", "<w:strike/>" if "s" in formats else "",
            f'<w:sz w:val="{size}"/>' if size else "", '<w:vertAlign w:val="superscript"/>' if "sup" in formats else "",
        ))
        body = clean(text).replace("\n", '</w:t><w:br/><w:t xml:space="preserve">') \
            .replace("\t", '</w:t><w:tab/><w:t xml:space="preserve">')
        out.append(f'<w:r>{f"<w:rPr>{props}</w:rPr>" if props else ""}<w:t xml:space="preserve">{body}</w:t></w:r>')
    return "".join(out)


def _word_table(rows: list[list[list[Run]]]) -> str:
    paper, widths = table_layout(rows)
    size = 0 if paper.size == PAPERS[0].size else paper.size
    body = "".join(
        "<w:tr>" + ('<w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>' if i == 0 else "")
        + "".join(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr><w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
                  f'{_word_runs(cell, size=size)}</w:p></w:tc>' for cell, width in zip(row + [[]] * (len(widths) - len(row)), widths, strict=True))
        + "</w:tr>"
        for i, row in enumerate(rows)
    )
    return (f'<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="{sum(widths)}" w:type="dxa"/></w:tblPr>'
            f'<w:tblGrid>{"".join(f"""<w:gridCol w:w="{width}"/>""" for width in widths)}</w:tblGrid>{body}</w:tbl>')


# a picture takes at most this much of the page, in EMU (360,000 are a centimeter)
PICTURE_ROOM = (5_040_000, 4_320_000)


def _word_picture(n: int, shown: Picture, alt: str, caption: bool) -> str:
    scale = min(9525, PICTURE_ROOM[0] / shown.width, PICTURE_ROOM[1] / shown.height)
    wide, high = round(shown.width * scale), round(shown.height * scale)
    name = quoteattr(clean(alt).replace("\n", " ") or f"Picture {n}")
    return (f'<w:p><w:pPr>{"<w:keepNext/>" if caption else ""}<w:spacing w:after="{60 if caption else 120}"/></w:pPr>'
            '<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{wide}" cy="{high}"/><wp:docPr id="{n}" name="Picture {n}" descr={name}/>'
            f'<a:graphic xmlns:a="{BASE}drawingml/2006/main"><a:graphicData uri="{BASE}drawingml/2006/picture"><pic:pic xmlns:pic="{BASE}drawingml/2006/picture">'
            f'<pic:nvPicPr><pic:cNvPr id="{n}" name="Picture {n}"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="picture{n}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{wide}" cy="{high}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
            '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')


def _word_block(block: dict[str, Any]) -> str:
    kind = block["kind"]
    if kind == "table":
        # Word needs a paragraph after a table, or two tables become one
        return _word_table(block["rows"]) + "<w:p><w:pPr></w:pPr></w:p>"
    if kind == "picture":
        return _word_picture(block["n"], block["picture"], plain(block["runs"]), bool(block.get("caption")))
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


def _lines(block: dict[str, Any]) -> int:
    if block["kind"] == "table":
        return 2 * len(block["rows"])
    if block["kind"] == "picture":
        return SHORT
    return sum(len(line) // 90 + 1 for line in plain(block["runs"]).split("\n"))


def _on_its_side(blocks: list[dict[str, Any]]) -> list[bool]:
    """Which blocks stand on a page that lies on its side: the wide tables, the lines that lead to one, and what is too
    short to stand on a page of its own."""
    side = [block["kind"] == "table" and table_layout(block["rows"])[0].wide for block in blocks]
    if True not in side:
        return side
    for i in range(len(side) - 1, 0, -1):
        before = blocks[i - 1]
        if side[i] and "runs" in before and before["kind"] != "picture" and (before["kind"] == "heading" or plain(before["runs"]).endswith(":")):
            side[i - 1] = True
    start = 0
    while start < len(side):
        end = start
        while end < len(side) and side[end] == side[start]:
            end += 1
        if not side[start] and sum(map(_lines, blocks[start:end])) <= SHORT:
            side[start:end] = [True] * (end - start)
        start = end
    return side


def _section(wide: bool) -> str:
    size = 'w:w="16838" w:h="11906" w:orient="landscape"' if wide else 'w:w="11906" w:h="16838"'
    return (f'<w:sectPr><w:pgSz {size}/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" '
            'w:header="709" w:footer="709" w:gutter="0"/></w:sectPr>')


def word(page: Blocks) -> str:
    side = _on_its_side(page.blocks)
    body = []
    for i, block in enumerate(page.blocks):
        text = _word_block(block)
        if i + 1 < len(side) and side[i + 1] != side[i]:
            # the last paragraph before another kind of page says how the pages up to it are
            before, _, after = text.rpartition("</w:pPr>") if block["kind"] == "table" else text.partition("</w:pPr>")
            text = f"{before}{_section(side[i])}</w:pPr>{after}"
        body.append(text)
    return (XML + f'<w:document xmlns:w="{BASE}wordprocessingml/2006/main" xmlns:m="{BASE}officeDocument/2006/math" xmlns:r="{REL}" '
            f'xmlns:wp="{BASE}drawingml/2006/wordprocessingDrawing"><w:body>{"".join(body)}{_section(bool(side) and side[-1])}</w:body></w:document>')


# ---- Excel -------------------------------------------------------------------------------------
class Styles:
    """The looks of the cells, numbered in the order in which they come up."""

    def __init__(self) -> None:
        self.looks: dict[tuple[bool, str], int] = {}
        self.at(False)

    def at(self, bold: bool, code: str = "") -> int:
        return self.looks.setdefault((bold, code), len(self.looks))

    def xml(self) -> str:
        codes = {code: n for n, code in enumerate(dict.fromkeys(code for _, code in self.looks if code), 164)}
        cells = "".join(
            f'<xf numFmtId="{codes.get(code, 0)}" fontId="{int(bold)}" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" '
            'applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>' for bold, code in self.looks)
        formats = "".join(f'<numFmt numFmtId="{n}" formatCode={quoteattr(code)}/>' for code, n in codes.items())
        return (XML + f'<styleSheet xmlns="{BASE}spreadsheetml/2006/main">'
                + (f'<numFmts count="{len(codes)}">{formats}</numFmts>' if codes else "")
                + f'<fonts count="2"><font><sz val="11"/><name val="{FONT}"/></font><font><b/><sz val="11"/><name val="{FONT}"/></font></fonts>'
                '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
                '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
                '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                f'<cellXfs count="{len(self.looks)}">{cells}</cellXfs></styleSheet>')


def _cell(styles: Styles, value: str, bold: bool = False, number: office_amounts.Number | None = None) -> str:
    if number:
        return f'<c s="{styles.at(bold, number.code)}"><v>{number.value:f}</v></c>'
    text = re.sub(r"_([xX][0-9a-fA-F]{4}_)", r"_x005F_\1", clean(value))
    return f'<c s="{styles.at(bold)}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _table_rows(styles: Styles, rows: list[list[list[Run]]]) -> list[list[str]]:
    """The cells of a table. The heading stays text: a year in it is no amount."""
    texts = [[plain(cell)[:CELL_CHARS] for cell in row] for row in rows]
    near = [office_amounts.column([row[i] for row in texts if i < len(row)], i18n.current_lang()) for i in range(max(map(len, texts), default=0))]
    return [[_cell(styles, text, bold=i == 0 or bool(text) and all("b" in f for t, f in cell if t.strip()),
                   number=office_amounts.number(text, near[n]) if i else None)
             for n, (text, cell) in enumerate(zip(line, row, strict=True))]
            for i, (line, row) in enumerate(zip(texts, rows, strict=True))]


def _line(block: dict[str, Any]) -> str:
    text = plain(block["runs"])
    if block["kind"] == "item":
        mark = (f"{block['n']}. " if block["list"] else "• ") if block["first"] else ""
        text = "    " * block["depth"] + mark + text
    return text


def sheet(page: Blocks, styles: Styles) -> str:
    """Columns: speaker, time, text. A table starts in the text column and takes one cell per value."""
    rows: list[str] = []
    who = when = ""

    def row(*cells: str) -> None:
        nonlocal who, when
        rows.append("<row>" + _cell(styles, who, True) + _cell(styles, when) + "".join(cells) + "</row>")
        who = when = ""  # only in the first row of a message

    for block in page.blocks:
        if block["kind"] == "table":
            for cells in _table_rows(styles, block["rows"]):
                row(*cells)
            continue
        text = _line(block)
        if block["kind"] == "heading" and block["level"] == 2:
            who, when = text, block.get("time", "")
            continue
        for start in range(0, len(text), CELL_CHARS):
            # long text goes on in the next row
            row(_cell(styles, text[start:start + CELL_CHARS], bold=block["kind"] == "heading"))
    return _worksheet([18, 18, 80] + [24] * 17, rows)


def _worksheet(widths: list[int], rows: list[str], merged: str = "") -> str:
    columns = "".join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>' for i, width in enumerate(widths, 1))
    return (XML + f'<worksheet xmlns="{BASE}spreadsheetml/2006/main"><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>'
            f'<cols>{columns}</cols><sheetData>{"".join(rows)}</sheetData>{merged}'
            '<pageSetup orientation="landscape" fitToHeight="0"/></worksheet>')


def answer_sheet(page: Blocks, styles: Styles) -> str:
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
            rows += [f"<row>{''.join(cells)}</row>" for cells in _table_rows(styles, block["rows"])]
            continue
        for line in _line(block).split("\n"):
            while True:  # long text goes on in the next row
                end = len(line) if len(line) <= most else line.rfind(" ", 0, most) + 1 or most
                part, line = line[:end], line[end:]
                height = ""
                if span > 1:  # Excel does not fit the height of merged cells
                    merged.append(f'<mergeCell ref="A{len(rows) + 1}:{chr(64 + span)}{len(rows) + 1}"/>')
                    height = f' ht="{15 * (len(part) // line_chars + 1)}" customHeight="1"'
                rows.append(f"<row{height}>{_cell(styles, part, bold=block['kind'] == 'heading')}</row>")
                if not line:
                    break
    rows = [f'<row r="{n}"{row[4:]}' for n, row in enumerate(rows, 1)]  # what is merged is named by number
    return _worksheet(widths, rows, f'<mergeCells count="{len(merged)}">{"".join(merged)}</mergeCells>' if merged else "")


# ---- Package -----------------------------------------------------------------------------------
def _relationships(*targets: tuple[str, str], pictures: Sequence[tuple[str, str]] = ()) -> str:
    items = "".join(f'<Relationship Id="{name}" Type="{REL}/{kind}" Target={quoteattr(target)}/>'
                    for name, kind, target in [*((f"rId{i}", *target) for i, target in enumerate(targets, 1)),
                                               *((name, "image", target) for name, target in pictures)])
    return XML + f'<Relationships xmlns="{BASE}package/2006/relationships">{items}</Relationships>'


def export(page_html: str, fmt: str) -> bytes:
    page = Blocks(page_html)
    return _package(page, fmt, sheet)


_CITED = re.compile(r"\[\s*(W\d{1,3}(?:\s*[,;]\s*W?\d{1,3})*)\s*\]")


def cited(content: str, passages: list[dict[str, Any]]) -> list[str]:
    """The sources an answer names ("[W1, W3]"), one line each: "[W1] Contracts/lease.pdf, p. 3"."""
    named = {int(n) for marks in _CITED.findall(content) for n in re.findall(r"\d+", marks)}
    out = []
    for passage in passages:
        if passage.get("n") in named:
            mark, _, place = source_label(passage).partition(" ")
            out.append(f"[{mark}] {place}")
    return out


def answer(content: str, title: str, fmt: str, sources: Sequence[str] = (), pictures: Sequence[tuple[Picture, str]] = (),
           lines: bool = False) -> tuple[str, bytes]:
    """One answer (Markdown) as (name, file). The name is the heading it starts with, or else `title`, which then
    stands above the text unless it is empty; not in Excel when the answer has a table, which can start in the first row then. Below the
    text: `pictures` that were ordered with it, each with what it shows, and the list of `sources`. `lines`: no Markdown,
    every sign means itself."""
    page = Blocks("" if lines else f"<main>{render(content)}</main>")
    if lines:
        page.blocks.append({"kind": "text", "runs": [(content.replace("\r\n", "\n"), frozenset())]})
    for block in page.blocks:
        if block["kind"] == "heading":
            block["level"] -= 1  # `render` starts at 3, below title and speaker
    if page.blocks and page.blocks[0]["kind"] == "heading":
        title = plain(page.blocks[0]["runs"])
    elif title and (fmt == "docx" or not any(block["kind"] == "table" for block in page.blocks)):
        page.blocks.insert(0, {"kind": "heading", "level": 1, "runs": [(title, frozenset())]})
    if fmt == "docx":
        page.blocks += [{"kind": "picture", "runs": [(name, frozenset())], "picture": shown} for shown, name in pictures]
    if sources:
        page.blocks.append({"kind": "heading", "level": 3, "runs": [(msg("office.sources"), frozenset())]})
        page.blocks += [{"kind": "item", "runs": [(line, frozenset())], "depth": 0, "list": 0, "first": True, "n": 1} for line in sources]
    return title, _package(page, fmt, answer_sheet)


class _Lines(Blocks):
    """A line break inside a paragraph stays one: a text file has no other way to show lines."""

    def handle_data(self, data: str) -> None:
        for i, line in enumerate([data] if self._pre or self._math or self._tex is not None else data.split("\n")):
            runs = self._runs()
            if i and runs and not runs[-1][0].endswith("\n"):  # after a <br> there is one already
                self._text("\n")
            if line:
                super().handle_data(line)


def text(content: str) -> str:
    """An answer (Markdown) as plain text, without its signs: a dot before each point of a list, tabs in a table."""
    out: list[str] = []
    last = None
    for block in _Lines(f"<main>{render(content)}</main>").blocks:
        lines = "\n".join("\t".join(plain(cell) for cell in row) for row in block["rows"]) if block["kind"] == "table" \
            else _line(block)
        out += ["\n" if last == block["kind"] == "item" else "\n\n"] * bool(out) + [lines]
        last = block["kind"]
    return "".join(out) + "\n"


def _package(page: Blocks, fmt: str, sheet: Callable[[Blocks, Styles], str]) -> bytes:
    pictures: list[tuple[str, Picture]] = []  # name in the file
    if fmt == "docx":
        for block in page.blocks:
            if block["kind"] == "picture":
                block["n"] = len(pictures) + 1
                pictures.append((f"media/image{block['n']}.{block['picture'].kind}", block["picture"]))
        main = "word/document.xml"
        parts = {
            main: ("wordprocessingml.document.main", word(page)),
            "word/styles.xml": ("wordprocessingml.styles", _word_styles()),
            "word/numbering.xml": ("wordprocessingml.numbering", _word_numbering(page.numbered)),
        }
        relations = ("word/_rels/document.xml.rels", _relationships(
            ("styles", "styles.xml"), ("numbering", "numbering.xml"), pictures=[(f"picture{n}", name) for n, (name, _) in enumerate(pictures, 1)]))
    else:
        main = "xl/workbook.xml"
        styles = Styles()
        parts = {
            main: ("spreadsheetml.sheet.main", XML + f'<workbook xmlns="{BASE}spreadsheetml/2006/main" xmlns:r="{REL}">'
                   '<sheets><sheet name="Chat" sheetId="1" r:id="rId1"/></sheets></workbook>'),
            "xl/worksheets/sheet1.xml": ("spreadsheetml.worksheet", sheet(page, styles)),
            "xl/styles.xml": ("spreadsheetml.styles", styles.xml()),
        }
        relations = ("xl/_rels/workbook.xml.rels", _relationships(("worksheet", "worksheets/sheet1.xml"), ("styles", "styles.xml")))
    overrides = "".join(f'<Override PartName="/{name}" ContentType="{MIME}{kind}+xml"/>' for name, (kind, _) in parts.items())
    kinds = "".join(f'<Default Extension="{kind}" ContentType="image/{kind}"/>' for kind in dict.fromkeys(shown.kind for _, shown in pictures))
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", XML + f'<Types xmlns="{BASE}package/2006/content-types">'
                         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         f'<Default Extension="xml" ContentType="application/xml"/>{kinds}{overrides}</Types>')
        archive.writestr("_rels/.rels", _relationships(("officeDocument", main)))
        archive.writestr(*relations)
        for name, (_, text) in parts.items():
            archive.writestr(name, text)
        for name, shown in pictures:
            archive.writestr(f"word/{name}", shown.data, ZIP_STORED)
    return output.getvalue()
