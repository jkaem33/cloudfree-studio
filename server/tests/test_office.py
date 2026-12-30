"""Word and Excel files: reading them (attachments, knowledge) and the limits for hostile ones."""

from __future__ import annotations

import asyncio
import io
import re
import zipfile
import zlib

import pytest

from studio_server import documents, office_text
from studio_server.documents import DocumentError, extract, extract_isolated
from studio_server.knowledge import read_file

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def rels(**targets):
    items = "".join(f'<Relationship Id="{i}" Type="{R}/{kind}" Target="{path}"/>' for i, (kind, path) in targets.items())
    return f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{items}</Relationships>'


def pack(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def p(text, props=""):
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}<w:r><w:t>{text}</w:t></w:r></w:p>"


def docx(body, head="") -> bytes:
    return pack({
        "_rels/.rels": rels(r1=("officeDocument", "word/document.xml")),
        "word/_rels/document.xml.rels": rels(r1=("styles", "styles.xml"), r2=("footnotes", "footnotes.xml")),
        "word/styles.xml": f'<w:styles {W}><w:style w:styleId="berschrift1"><w:name w:val="heading 1"/></w:style></w:styles>',
        "word/footnotes.xml": f"<w:footnotes {W}><w:footnote>{p('Siehe Anhang.')}</w:footnote></w:footnotes>",
        "word/document.xml": f"{head}<w:document {W}><w:body>{body}</w:body></w:document>",
    })


LETTER = docx(
    p("Kündigung für Müller", '<w:pStyle w:val="berschrift1"/>')
    + p("Größe zählt", '<w:numPr><w:numId w:val="1"/></w:numPr>')
    + f"<w:tbl><w:tr><w:tc>{p('Posten')}</w:tc><w:tc>{p('Betrag')}</w:tc></w:tr>"
      f"<w:tr><w:tc>{p('Miete')}</w:tc><w:tc>{p('840 €')}</w:tc></w:tr></w:tbl>"
    + "<w:p><w:r><w:t>Alt</w:t></w:r><w:del><w:r><w:delText>gestrichen</w:delText></w:r></w:del></w:p>"
)

BOOK = pack({
    "_rels/.rels": rels(r1=("officeDocument", "xl/workbook.xml")),
    "xl/_rels/workbook.xml.rels": rels(r1=("worksheet", "worksheets/sheet1.xml"), r2=("worksheet", "worksheets/sheet2.xml"),
                                       r3=("sharedStrings", "sharedStrings.xml"), r4=("styles", "/xl/styles.xml")),
    "xl/workbook.xml": f'<workbook {S} xmlns:r="{R}"><sheets><sheet name="Kosten" r:id="r1"/><sheet name="Leer" r:id="r2"/></sheets></workbook>',
    "xl/sharedStrings.xml": f"<sst {S}><si><t>Büro</t></si><si><r><t>Zwei </t></r><r><t>Teile</t></r></si></sst>",
    "xl/styles.xml": f'<styleSheet {S}><numFmts><numFmt numFmtId="170" formatCode="[$-407]dd/mm/yyyy"/>'
                     '<numFmt numFmtId="171" formatCode="0.00 &quot;days&quot;"/></numFmts>'
                     '<cellStyleXfs><xf numFmtId="14"/></cellStyleXfs>'
                     '<cellXfs><xf numFmtId="0"/><xf numFmtId="170"/><xf numFmtId="171"/></cellXfs></styleSheet>',
    "xl/worksheets/sheet1.xml": f'<worksheet {S}><sheetData>'
                                '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
                                '<row r="2"><c r="A2" s="1"><v>45292</v></c><c r="B2" s="2"><v>0.30000000000000004</v></c>'
                                '<c r="C2"><f>SUM(1,2)</f><v>3</v></c><c r="D2" t="b"><v>1</v></c>'
                                '<c r="E2" t="inlineStr"><is><t>direkt</t></is></c></row></sheetData></worksheet>',
    "xl/worksheets/sheet2.xml": f"<worksheet {S}><sheetData/></worksheet>",
})


def test_word_keeps_headings_lists_tables_and_umlauts():
    doc = asyncio.run(extract_isolated("Brief.docx", LETTER))
    assert doc["kind"] == "docx" and not doc["truncated"]
    text = doc["pages"][0]["text"]
    assert text.startswith("# Kündigung für Müller\n\n- Größe zählt\n")
    assert "| Posten | Betrag |\n| Miete | 840 € |" in text
    assert "Siehe Anhang." in text and "Alt" in text and "gestrichen" not in text


def test_excel_gives_values_dates_and_gaps_never_formulas():
    text = asyncio.run(extract_isolated("Liste.xlsx", BOOK))["pages"][0]["text"]
    assert text == "# Kosten\n| Büro |  | Zwei Teile |\n| 2024-01-01 | 0.3 | 3 | TRUE | direkt |"


def test_a_long_file_is_cut_and_says_so():
    doc = extract("lang.docx", docx("".join(p("Zeile " * 20) for _ in range(900))))
    assert doc["truncated"] and doc["chars"] <= documents.MAX_DOC_CHARS


ENTITY = '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'


@pytest.mark.parametrize(("name", "data", "key"), [
    ("a.docx", b"PK\x03\x04 broken", "docs.broken_office"),
    ("a.docx", BOOK.replace(b"xl/workbook.xml", b"xl/workbork.xml"), "docs.broken_office"),
    ("a.docx", docx(p("&a;"), ENTITY), "docs.broken_office"),
    ("a.docx", docx("<w:p>"), "docs.broken_office"),
    ("a.docx", docx(""), None),
    ("a.xlsx", LETTER, "docs.broken_office"),
    ("a.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "docs.office_locked"),
    ("a.docm", LETTER, "docs.unsupported"),
])
def test_unusable_files_are_refused(name, data, key):
    if key is None:
        assert "Siehe Anhang" in extract(name, data)["pages"][0]["text"]
        return
    with pytest.raises(DocumentError) as err:
        asyncio.run(extract_isolated(name, data))
    assert err.value.key == key


def test_zip_bombs_are_refused(monkeypatch):
    monkeypatch.setattr(office_text, "MAX_PART_BYTES", 1_000_000)
    bomb = docx(p("x" * 5_000_000))
    assert len(bomb) < 20_000
    # the size written in the archive may lie: what counts is what comes out
    for data in (bomb, bomb.replace((5_000_000).to_bytes(3, "little"), b"\1\0\0")):
        with pytest.raises(DocumentError) as err:
            extract("bomb.docx", data)
        assert err.value.key == "docs.broken_office"
    monkeypatch.setattr(office_text, "MAX_ENTRIES", 4)
    with pytest.raises(DocumentError):
        extract("viele.docx", LETTER)


def with_picture(size, **changes):
    """A letter with a picture of zeros; `changes`: fields of its entry in the directory of the archive."""
    buf = io.BytesIO(LETTER)
    with zipfile.ZipFile(buf, "a", zipfile.ZIP_DEFLATED) as z:
        with z.open("word/media/image1.png", "w") as part:
            for start in range(0, size, 1_000_000):
                part.write(bytes(min(1_000_000, size - start)))
    data = bytearray(buf.getvalue())
    entry = data.rfind(b"PK\1\2")
    for field, value in changes.items():
        at, length = {"method": (10, 2), "crc": (16, 4), "claimed": (24, 4), "offset": (42, 4)}[field]
        data[entry + at:entry + at + length] = value.to_bytes(length, "little")
    return bytes(data)


def test_the_whole_archive_is_counted_as_the_page_unpacks_it(monkeypatch):
    fits = office_text.fits_in_page
    with zipfile.ZipFile(io.BytesIO(LETTER)) as z:
        letter = sum(info.file_size for info in z.infolist())
        tags = sum(z.read(name).count(b"<") for name in z.namelist())
    stored = io.BytesIO()
    with zipfile.ZipFile(stored, "w") as z:
        z.writestr("a", b"<" * 100_000)
    for data, size in ((LETTER, letter), (with_picture(5_000_000), letter + 5_000_000), (stored.getvalue(), 100_000)):
        monkeypatch.setattr(office_text, "MAX_SHOWN_BYTES", size)
        assert fits(data)
        monkeypatch.setattr(office_text, "MAX_SHOWN_BYTES", size - 1)
        assert not fits(data)
    # the sizes in the archive may lie
    assert not fits(with_picture(50_000_000, claimed=1, crc=zlib.crc32(b"\0")))
    # a second directory that `zipfile` reads and the page does not
    end = LETTER.rfind(b"PK\5\6")
    bad = with_picture(5_000_000)
    hidden = bad[:bad.rfind(b"PK\5\6")] + LETTER[LETTER.find(b"PK\1\2"):]
    for data in (hidden, b"front" + LETTER, with_picture(10, method=12), with_picture(10, offset=0xFFFFFFFF),
                 with_picture(10, offset=2**31), LETTER[:end + 10] + b"\xff\xff" + LETTER[end + 12:], LETTER[:end + 8], b"", b"nichts"):
        assert not fits(data)
    for limit in (tags, tags - 1):
        monkeypatch.setattr(office_text, "MAX_SHOWN_TAGS", limit)
        assert fits(LETTER) is (limit == tags)


def test_a_word_file_too_big_for_the_page_keeps_only_its_text(monkeypatch):
    for data in (with_picture(office_text.MAX_SHOWN_BYTES), docx(p("Größe zählt") + "<w:p/>" * office_text.MAX_SHOWN_TAGS)):
        doc = asyncio.run(extract_isolated("a.docx", data))
        assert doc["text_only"] is True and "Größe zählt" in doc["pages"][0]["text"]
    assert "text_only" not in asyncio.run(extract_isolated("a.docx", with_picture(office_text.MAX_SHOWN_BYTES - 100_000)))
    monkeypatch.setattr(office_text, "MAX_SHOWN_BYTES", 10)
    assert "text_only" not in extract("a.xlsx", BOOK)  # the server reads its cells and never unpacks the rest


def test_deep_nesting_is_refused_before_it_costs_memory():
    def nested(depth):
        return docx("<w:p><w:r><w:t>x</w:t></w:r>" * depth + "</w:p>" * depth)

    assert "x" in extract("a.docx", nested(100))["pages"][0]["text"]
    with pytest.raises(DocumentError) as err:
        extract("a.docx", nested(office_text.MAX_DEPTH + 1))
    assert err.value.key == "docs.broken_office"


def test_the_reader_writes_nothing_of_a_document_to_the_log(monkeypatch, caplog):
    start = asyncio.create_subprocess_exec

    async def crash(program, *_args, **options):  # a hard crash after a line that quotes the document
        return await start(program, "-c", "import os; os.write(2, b'MARKER'); os._exit(3)", **options)

    monkeypatch.setattr(documents.asyncio, "create_subprocess_exec", crash)
    with pytest.raises(DocumentError):
        asyncio.run(extract_isolated("a.docx", docx(p("Text"))))
    assert "ended without a result (code 3)" in caplog.text and "MARKER" not in caplog.text


def sheet(rows, strings="", styles="", book="") -> bytes:
    return pack({
        "_rels/.rels": rels(r1=("officeDocument", "xl/workbook.xml")),
        "xl/_rels/workbook.xml.rels": rels(r1=("worksheet", "worksheets/sheet1.xml"), r3=("sharedStrings", "sharedStrings.xml"),
                                           r4=("styles", "styles.xml")),
        "xl/workbook.xml": f'<workbook {S} xmlns:r="{R}">{book}<sheets><sheet name="S" r:id="r1"/></sheets></workbook>',
        "xl/sharedStrings.xml": f"<sst {S}>{strings}</sst>",
        "xl/styles.xml": f"<styleSheet {S}>{styles}</styleSheet>",
        "xl/worksheets/sheet1.xml": f"<worksheet {S}><sheetData>{rows}</sheetData></worksheet>",
    })


@pytest.mark.parametrize(("length", "cells"), [(200_000, 1_000), (1_000, 400_000), (1, 400_000)])
def test_a_shared_string_in_many_cells_of_one_row_stays_small(length, cells):
    import tracemalloc

    data = sheet("<row>" + '<c t="s"><v>0</v></c>' * cells + "</row>", strings=f"<si><t>Anfang {'x' * length}</t></si>")
    tracemalloc.start()
    try:
        text = office_text.xlsx_text(data)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    # cut at the limit, but what was read before it is there
    assert text.startswith("# S\n| Anfang x") and len(text) < office_text.MAX_CHARS + 100_000
    assert peak < 150_000_000


def test_excel_times_keep_their_seconds():
    styles = '<cellXfs><xf numFmtId="0"/><xf numFmtId="21"/><xf numFmtId="45"/><xf numFmtId="22"/></cellXfs>'
    cells = [("0.0026041666", 1), ("0.0026041666", 2), ("0.3333333333", 1), ("45292.0026041666", 3), ("45292.5", 3)]
    row = "<row>" + "".join(f'<c s="{s}"><v>{v}</v></c>' for v, s in cells) + "</row>"
    text = office_text.xlsx_text(sheet(row, styles=styles)).splitlines()[1]
    assert text == "| 00:03:45 | 00:03:45 | 08:00 | 2024-01-01 00:03:45 | 2024-01-01 12:00 |"


def test_excel_durations_are_hours_not_dates():
    cells = [("1.5208333333", 1), ("1.5208333333", 2), ("2", 1), ("-0.25", 1), ("0.0010416667", 3), ("0.3333333333", 4),
             ("-0.25", 4), ("1.5", 5), ("45292", 6)]
    styles = ('<numFmts><numFmt numFmtId="170" formatCode="[h]:mm"/><numFmt numFmtId="171" formatCode="[Red][mm]:ss"/>'
              '<numFmt numFmtId="172" formatCode="[Red]h:mm"/><numFmt numFmtId="173" formatCode="0.0 &quot;[h]&quot;"/></numFmts>'
              '<cellXfs><xf numFmtId="0"/><xf numFmtId="170"/><xf numFmtId="46"/><xf numFmtId="171"/><xf numFmtId="172"/>'
              '<xf numFmtId="173"/><xf numFmtId="14"/></cellXfs>')
    row = "<row>" + "".join(f'<c s="{s}"><v>{v}</v></c>' for v, s in cells) + "</row>"
    text = office_text.xlsx_text(sheet(row, styles=styles)).splitlines()[1]
    assert text == "| 36:30 | 36:30 | 48:00 | -06:00 | 00:01:30 | 08:00 | -06:00 | 1.5 | 2024-01-01 |"
    # also in workbooks that count from 1904
    text = office_text.xlsx_text(sheet(row, styles=styles, book='<workbookPr date1904="1"/>')).splitlines()[1]
    assert text.startswith("| 36:30 | 36:30 | 48:00 | -06:00 |")


@pytest.mark.parametrize(("code", "kind"), [
    (r"#,##0.00\ _D_M_-", ""), (r"_-* #,##0.00\ _D_M_-;\-* #,##0.00\ _D_M_-", ""), ("_(* 0_h", ""), ("*d0", ""), (r'0\d" Std. h"', ""),
    ("_-dd/mm/yyyy_-", "date"), ("*-[h]:mm_h", "duration"), (r'\"d', "date"), ("0_", ""),
])
def test_padding_in_a_number_format_is_no_date(code, kind):
    assert office_text._time_kind(code) == kind


def test_excel_amounts_in_marks_stay_amounts():
    styles = ('<numFmts><numFmt numFmtId="170" formatCode="#,##0.00\\ _D_M_-"/></numFmts>'
              '<cellXfs><xf numFmtId="0"/><xf numFmtId="170"/></cellXfs>')
    assert office_text.xlsx_text(sheet('<row><c s="1"><v>1234.5</v></c></row>', styles=styles)).splitlines()[1] == "| 1234.5 |"


def test_attach_and_index(make_app, tmp_path):
    from fastapi.testclient import TestClient

    client = TestClient(make_app(), base_url="http://localhost:8790", client=("127.0.0.1", 50000))
    with client:
        r = client.post("/api/dokumente?name=Brief.docx", content=LETTER)
        assert r.status_code == 201 and "Müller" in r.json()["preview"]
    path = tmp_path / "Liste.xlsx"
    path.write_bytes(BOOK)
    chunks = asyncio.run(read_file(path, "xlsx"))
    assert "Büro" in chunks[0]["text"] and chunks[0]["seite"] is None


def test_scan_message_names_text_recognition_only_where_it_exists(monkeypatch):
    from pypdf import PdfWriter

    from studio_server import enterprise, platform_support

    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    writer.write(buf)

    def key():
        with pytest.raises(DocumentError) as err:
            asyncio.run(extract_isolated("scan.pdf", buf.getvalue()))
        return err.value.key

    monkeypatch.setattr(platform_support, "IS_MACOS", True)
    assert key() == "docs.scan_mac"
    monkeypatch.setattr(enterprise, "tool_allowed", lambda name: name != "vision")
    assert key() == "docs.scan"
    monkeypatch.setattr(platform_support, "IS_MACOS", False)
    monkeypatch.setattr(enterprise, "tool_allowed", lambda name: True)
    assert key() == "docs.scan_pc"


# ---- Export ------------------------------------------------------------------------------------
ANSWER = """# Angebot

Das ist **wichtig** und `code`, siehe [Seite](https://example.org/x).

1. Erstens
   - Unterpunkt
2. Zweitens

| Posten | Betrag | Nummer |
|---|---|---|
| Miete | 840 | 007 |
| =1+1 | 12,50 | 1.234 |

```python
x = 1
  y = 2
```

Formel $\\frac{a}{b}$ fertig.
"""

CHAT = {
    "id": "c" * 32, "title": "Büro/Umzug", "created_at": "2026-12-20T08:00:00Z", "summary": "Es ging um **Miete**.",
    "summary_of": {"title": "Alter Chat"},
    "messages": [
        {"id": "q1", "role": "user", "content": "Was kostet es?\x07", "created_at": "2026-12-20T08:01:00Z",
         "documents": [{"name": "Vertrag.docx", "kind": "docx"}], "images": [{"id": "x", "name": "foto.jpg"}],
         "wissen": [{"n": 1, "name": "mietvertrag.md", "rel": "Dokumente/mietvertrag.md"}]},
        {"id": "a1", "role": "assistant", "content": ANSWER, "stopped": True, "stats": {"model": "Qwen"}},
    ],
}


def exported(fmt):
    from studio_server import office_export
    from studio_server.chat_html import chat_html

    page = chat_html(CHAT, lang="de", version="3.0.0", chat_image=office_export.name_only)
    return office_export.export(page, fmt)


def test_word_export_has_real_structure():
    from xml.etree import ElementTree

    data = exported("docx")
    ns = {"w": W[9:-1]}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
        defined = {s.get(f"{{{ns['w']}}}styleId") for s in ElementTree.fromstring(z.read("word/styles.xml")).findall("w:style", ns)}
        for name in z.namelist():
            ElementTree.fromstring(z.read(name))
    text = "\n".join("".join(p.itertext()) for p in root.iter(f"{{{ns['w']}}}p"))
    used = {s.get(f"{{{ns['w']}}}val") for s in root.iter(f"{{{ns['w']}}}pStyle")}
    assert {"Title", "Heading1", "ListParagraph", "Code", "Note"} <= used <= defined
    assert len(root.findall(".//w:tbl/w:tr", ns)) == 3 and root.findall(".//w:numPr", ns)
    bold = ["".join(r.itertext()) for r in root.iter(f"{{{ns['w']}}}r") if r.find("w:rPr/w:b", ns) is not None]
    assert "wichtig" in bold
    for part in ("Büro/Umzug", "Du", "Qwen", "Alter Chat", "Angehängt: Vertrag.docx", "foto.jpg", "mietvertrag.md",
                 "(Abgebrochen)", "Seite (https://example.org/x)", "\\frac{a}{b}"):
        assert part in text, part
    assert not any(raw in text for raw in ("**", "assistant", "|---", "```", "nicht mehr vorhanden"))
    # and what Studio writes, it reads
    again = extract("chat.docx", data)["pages"][0]["text"]
    assert "| Miete | 840 | 007 |" in again and "- Unterpunkt" in again


def test_excel_export_has_table_cells_with_types_and_no_formulas():
    from xml.etree import ElementTree

    data = exported("xlsx")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml"))
    rows = [[(c.get("t"), "".join(c.itertext())) for c in row] for row in root.iter() if row.tag.endswith("}row")]
    cells = [[text for _, text in row[2:]] for row in rows]
    assert ["Posten", "Betrag", "Nummer"] in cells and ["=1+1", "12.50", "1.234"] in cells
    kinds = {text: kind for row in rows for kind, text in row}
    assert kinds["840"] is None and kinds["12.50"] is None  # numbers
    assert kinds["007"] == kinds["1.234"] == kinds["=1+1"] == "inlineStr"
    assert not [e for e in root.iter() if e.tag.endswith("}f")]
    speakers = [row[0][1] for row in rows if row[0][1]]
    assert speakers == ["Du", "Qwen"]
    assert ["1. Erstens"] in cells and ["    • Unterpunkt"] in cells
    assert "| Miete | 840 | 007 |" in extract("chat.xlsx", data)["pages"][0]["text"]


def answer_rows(content, title="Chat"):
    """(name, rows as text, the XML) of one answer as an Excel file."""
    from xml.etree import ElementTree

    from studio_server import office_export

    name, data = office_export.answer(content, title, "xlsx")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("xl/worksheets/sheet1.xml").decode()
    rows = [row for row in ElementTree.fromstring(xml).iter() if row.tag.endswith("}row")]
    return name, [["".join(c.itertext()) for c in row] for row in rows], xml


def test_one_answer_in_word_is_only_its_content():
    from studio_server import office_export

    name, data = office_export.answer(ANSWER, "Büro", "docx")
    text = extract("a.docx", data)["pages"][0]["text"]
    assert name == "Angebot" and text.startswith("# Angebot\n\nDas ist wichtig und code") and text.endswith("Formel \\frac{a}{b} fertig.")
    assert text.count("Angebot") == 1 and "Büro" not in text
    name, data = office_export.answer("Nur **Text**.\n\n```\n# kein Titel\n```", "Büro & Umzug", "docx")
    assert name == "Büro & Umzug" and extract("a.docx", data)["pages"][0]["text"] == "# Büro & Umzug\n\nNur Text.\n\n# kein Titel"
    # a heading further down names only its own part
    name, data = office_export.answer("Kurz: ja.\n\n## Nächste Schritte\n\nLos.", "Wohnung", "docx")
    assert name == "Wohnung" and extract("a.docx", data)["pages"][0]["text"].startswith("# Wohnung\n\nKurz: ja.\n\n## Nächste Schritte")
    assert office_export.answer("", "", "docx")[1] and office_export.answer("", "", "xlsx")[1]


def test_an_answer_that_is_a_table_is_that_table_in_excel():
    table = "| Posten | Betrag |\n|---|---|\n| Miete | 840 |\n| Strom und Wasser | 12,50 |"
    name, rows, xml = answer_rows(table, "Kosten")
    assert name == "Kosten" and rows == [["Posten", "Betrag"], ["Miete", "840"], ["Strom und Wasser", "12.50"]]
    assert "mergeCell" not in xml and 'min="1" max="1" width="18"' in xml and 'min="2" max="2" width="10"' in xml
    # each table is a range of its own
    name, rows, xml = answer_rows(f"## Plan\n\n{table}\n\n{table}\n\nEnde")
    assert name == "Plan" and [len(row) for row in rows] == [1, 0, 2, 2, 2, 0, 2, 2, 2, 0, 1]
    assert '<mergeCell ref="A1:H1"/><mergeCell ref="A11:H11"/>' in xml and xml.index("</sheetData>") < xml.index("<mergeCells") < xml.index("<pageSetup")
    # and a wide one needs no more room than it takes
    name, rows, xml = answer_rows("| " + " | ".join("x" * 60 for _ in range(3)) + " |\n|---|---|---|\n| a |\n\n" + "Wort " * 60)
    assert xml.count("<col ") == 3 and 'ref="A4:B4"' in xml and 'ht="45"' in xml


def test_a_long_paragraph_beside_a_table_is_not_cut_off_in_excel():
    text = " ".join(f"Wort{i}" for i in range(700))  # 6,189 characters
    name, rows, xml = answer_rows(f"| A | B |\n|---|---|\n| 1 | 2 |\n\n{text}\n\n{'x' * 5_000}\n\n## Ende")
    heights = [int(ht) for ht in re.findall(r' ht="([0-9]+)"', xml)]
    parts = [row[0] for row in rows[3:] if row]
    assert name == "Chat" and "".join(parts) == text + "x" * 5_000 + "Ende" and all(part.endswith(" ") for part in parts[:2])
    assert max(heights) <= 409 and all(ht // 15 > len(part) // 92 for ht, part in zip(heights, parts, strict=True))


def test_an_answer_without_a_table_stands_in_column_a():
    name, rows, xml = answer_rows("Erstens\n\n1. Eins\n   - Zwei\n\n```\nx = 1\n\n  y = 2\n```\n\n" + "ä" * 20_000, "Titel")
    assert name == "Titel" and rows[:7] == [["Titel"], ["Erstens"], ["1. Eins"], ["    • Zwei"], ["x = 1"], [""], ["  y = 2"]]
    assert [len(row[0]) for row in rows[7:]] == [16_000, 4_000] and "mergeCell" not in xml and xml.count("<col ") == 1


@pytest.mark.parametrize("fmt, part, font", [("docx", "word/styles.xml", rb'w:(?:ascii|hAnsi|cs)="([^"]*)"'),
                                             ("xlsx", "xl/styles.xml", rb'<name val="([^"]*)"')])
def test_the_letters_are_there_without_microsoft_office(fmt, part, font):
    from studio_server import office_export

    with zipfile.ZipFile(io.BytesIO(office_export.answer("Text", "T", fmt)[1])) as z:
        assert set(re.findall(font, z.read(part))) - {b"Courier New"} == {b"Arial"}


def test_only_plain_digits_become_a_number_in_excel():
    from studio_server.office_export import _cell

    assert "<v>12</v>" in _cell("12") and "<v>1.5</v>" in _cell("1,5")
    assert all("inlineStr" in _cell(text) for text in ("1\u0662", "1.\u0665"))


def test_office_download_is_named_like_the_other_exports(client):
    chat = client.post("/api/chats", json={"title": "Büro Umzug"}).json()["id"]
    r = client.get(f"/api/chats/{chat}/office/docx")
    assert r.status_code == 200
    assert "B%C3%BCro%20Umzug%20" in r.headers["content-disposition"] and r.headers["content-disposition"].endswith(".docx")


def test_a_file_with_too_many_paragraphs_says_so(monkeypatch):
    from studio_server import i18n, office_export

    monkeypatch.setattr(office_export, "MAX_BLOCKS", 100)
    with i18n.use_lang("en"):
        for fmt in ("docx", "xlsx"):
            text = extract(f"a.{fmt}", office_export.answer("1. word\n\nnext\n\n" * 5_000, "T", fmt)[1])["pages"][0]["text"]
            assert text.count("word") == 50 and "The rest does not fit into this file." in text
        assert "does not fit" not in extract("a.docx", office_export.answer("a\n\n" * 100, "T", "docx")[1])["pages"][0]["text"]


def test_a_wide_table_above_a_long_one_takes_no_time_in_excel():
    import time

    start = time.perf_counter()
    name, rows, _ = answer_rows("a|" * 45_000 + "\n" + "-|" * 45_000 + "\n\nb|c\n-|-\n" + "1|2\n" * 50_000)
    assert len(rows[0]) == 45_000 and len(rows) == 50_003
    assert time.perf_counter() - start < 30  # each column looked at each row: 2 billion steps
