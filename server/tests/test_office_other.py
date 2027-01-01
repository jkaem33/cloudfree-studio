"""Files of LibreOffice (.odt, .ods, .odp), RTF and Word 97-2003 (.doc): reading them, hostile ones, and what Studio says about the others."""

from __future__ import annotations

import asyncio
import base64
import json
import random
import struct
import tracemalloc
import zlib
from pathlib import Path

import pytest

from studio_server import doc_text, documents, i18n, office_view, open_document, pptx_text
from studio_server.documents import DocumentError, extract, extract_isolated
from studio_server.knowledge import read_file, table_chunks
from studio_server.office_text import OfficeError
from test_office import LETTER, pack

SAMPLES = {kind: zlib.decompress(base64.b85decode(text)) for kind, text in
           json.loads((Path(__file__).parent / "office_samples.json").read_text()).items() if kind != "_"}
NS = " ".join(f'xmlns:{p}="urn:oasis:names:tc:opendocument:xmlns:{u}:1.0"' for p, u in {
    "office": "office", "text": "text", "table": "table", "style": "style", "draw": "drawing", "presentation": "presentation",
    "number": "datastyle"}.items()) + ' xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"'


def odf(kind: str, body: str, styles: str = "", head: str = "", manifest: str = "") -> bytes:
    return pack({
        "mimetype": f"application/vnd.oasis.opendocument.{kind}",
        "META-INF/manifest.xml": f'<m:manifest xmlns:m="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">{manifest}</m:manifest>',
        "content.xml": f"<?xml version='1.0'?>{head}<office:document-content {NS}><office:automatic-styles>{styles}</office:automatic-styles>"
                       f"<office:body><office:{kind}>{body}</office:{kind}></office:body></office:document-content>",
    })


def ods(rows: str, styles: str = "", name: str = "Ausgaben", more: str = "") -> bytes:
    return odf("spreadsheet", f'<table:table table:name="{name}" {more}>{rows}</table:table>', styles)


def text_of(name: str, data: bytes) -> str:
    return asyncio.run(extract_isolated(name, data))["pages"][0]["text"]


LETTER_BODY = (
    '<text:tracked-changes><text:changed-region><text:deletion><text:p>gestrichen</text:p></text:deletion></text:changed-region>'
    '</text:tracked-changes>'
    '<text:p text:style-name="P1">Mietvertrag Gärtnerstraße</text:p>'
    '<text:h text:outline-level="2">§ 1 Mietsache</text:h>'
    '<text:p>Die Wohnung<text:s text:c="2"/>im 3. OG:\n  80<text:tab/>m²<office:annotation><text:p>Kommentar</text:p></office:annotation>'
    '<draw:frame><draw:image/><svg:title xmlns:svg="s">Bild</svg:title></draw:frame>'
    '<text:note><text:note-citation>1</text:note-citation><text:note-body><text:p>Siehe Protokoll.</text:p></text:note-body></text:note></text:p>'
    '<text:list><text:list-item><text:p>Keller</text:p><text:list><text:list-item><text:p>Regal</text:p></text:list-item></text:list>'
    '</text:list-item></text:list>'
    '<table:table><table:table-row><table:table-cell><text:p>Miete</text:p></table:table-cell><table:table-cell><text:p>840,50 €</text:p>'
    '</table:table-cell></table:table-row></table:table>'
    '<text:p>Ort, Datum<text:line-break/>Unterschrift</text:p>')
ODT = odf("text", LETTER_BODY, '<style:style style:name="P1" style:family="paragraph" style:parent-style-name="Title"/>')


# ---- Letters ------------------------------------------------------------------------------------------
def test_a_letter_of_libreoffice_is_read_as_a_word_file_is():
    assert text_of("Vertrag.ODT", ODT) == (
        "# Mietvertrag Gärtnerstraße\n\n## § 1 Mietsache\n\nDie Wohnung  im 3. OG: 80\tm²\n\n- Keller\n\n  - Regal\n\n"
        "| Miete | 840,50 € |\n\nOrt, Datum\nUnterschrift\n\nSiehe Protokoll.")
    assert extract("Vertrag.odt", ODT)["kind"] == "odt"


@pytest.mark.parametrize("kind", ["doc", "rtf"])
def test_a_letter_in_an_old_format_is_read_whole(kind):
    text = text_of(f"Vertrag.{kind}", SAMPLES[kind])
    assert text.removeprefix("# ") == (
        "Mietvertrag Gärtnerstraße\n\n# § 1 Mietsache\n\nDie Wohnung liegt im 3. OG links. Größe: 80 m²\n\n## Zubehör\n\n- Keller\n\n- Regal\n\n"
        "- Stellplatz „12“\n\n| Posten | Betrag |\n| Miete | 840,50 € |\n\nOrt, Datum\nUnterschrift Ελλάδα Привет\n\nSiehe Übergabeprotokoll.")


def test_emoji_in_an_old_word_file_move_nothing():
    """The file counts each of them as two letters: what is behind one is still a table, a list or a heading."""
    assert text_of("Preise.doc", SAMPLES["emoji"]) == (
        "Hallo Jana 😀😀😀, hier die Preise:\n\n| Kabel 👍 | 12 € |\n| Lampe | 30 € |\n\n- Leiter 🪜\n\n- Zange\n\n# Gruß\n\nBen")


def test_the_file_decides_what_a_doc_is():
    assert extract("alt.doc", SAMPLES["rtf"])["kind"] == "rtf"  # as many programs named it
    assert extract("neu.doc", LETTER)["kind"] == "docx"


def test_rtf_keeps_letters_of_every_code_page_and_leaves_out_what_is_hidden():
    data = (rb"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0\fcharset0 Arial;}{\f1\fcharset204 Arial Cyr;}}{\info{\title Geheim}}"
            rb"\f0 Gr\'f6\'dfe \u8364?5{\f1 \'cf\'f0}{\v versteckt}{\deleted weg}{\*\unknown nichts}{\pict\bin4 }{\\}\par"
            rb"\pard\intbl a\cell b\cell\row\pard Ende\par}")
    assert text_of("a.rtf", data) == "Größe €5Пр\n\n| a | b |\n\nEnde"


# ---- Tables -------------------------------------------------------------------------------------------
STYLES = ('<style:style style:name="ce1" style:family="table-cell"><style:table-cell-properties fo:background-color="#FFEE00"/>'
          '<style:text-properties fo:font-weight="bold"/></style:style>'
          '<style:style style:name="co1" style:family="table-column"><style:table-column-properties style:column-width="2.54cm"/></style:style>')


def value(kind, shown, more=""):
    return f'<table:table-cell office:value-type="{kind}" {more}><text:p>{shown}</text:p></table:table-cell>'


TABLE = ods(
    '<table:table-column table:style-name="co1"/><table:table-column table:visibility="collapse"/><table:table-column table:number-columns-repeated="1022"/>'
    f'<table:table-row>{value("string", "Posten", "table:style-name=" + chr(34) + "ce1" + chr(34))}{value("string", "Konto")}{value("string", "Betrag")}'
    '<table:table-cell table:number-columns-repeated="16381"/></table:table-row>'
    f'<table:table-row table:number-rows-repeated="2">{value("date", "31.12.26", "office:date-value=" + chr(34) + "2026-12-31" + chr(34))}'
    f'{value("string", "7")}{value("float", "840,50 €", "office:value=" + chr(34) + "840.5" + chr(34))}</table:table-row>'
    '<table:table-row table:number-rows-repeated="1048573"><table:table-cell table:number-columns-repeated="16384"/></table:table-row>', STYLES)


def test_a_table_of_libreoffice_gives_its_values():
    doc = asyncio.run(extract_isolated("Liste.ods", TABLE))
    # the kind of Excel: what shows and changes tables looks into the file, and an older Studio opens the chat
    assert doc["kind"] == "xlsx" and "text_only" not in doc
    assert doc["pages"][0]["text"] == "# Ausgaben\n| Posten | Konto | Betrag |\n| 2026-12-31 | 7 | 840.5 |\n| 2026-12-31 | 7 | 840.5 |"


def test_the_panel_shows_the_sheets_of_libreoffice():
    book = office_view.sheets(TABLE)
    [sheet] = book["sheets"]
    assert sheet["name"] == "Ausgaben" and sheet["columns"][0] == 96 and sheet["hidden_columns"] == [1] and not book["truncated"]
    assert [[c["text"] for c in row["cells"]] for row in sheet["rows"]] == [["Posten", "Betrag"], ["31.12.26", "840,50 €"], ["31.12.26", "840,50 €"]]
    assert book["styles"][sheet["rows"][0]["cells"][0]["s"]] == {"fill": "#ffee00", "bold": True}
    assert book["styles"][sheet["rows"][1]["cells"][1]["s"]] == {"align": "right"}


# ---- Slides -------------------------------------------------------------------------------------------
SLIDES = odf(
    "presentation",
    '<draw:page draw:name="page1"><draw:frame presentation:class="title"><draw:text-box><text:p>Umzug</text:p></draw:text-box></draw:frame>'
    '<draw:frame presentation:class="outline"><draw:text-box><text:list><text:list-item><text:p>Kisten</text:p></text:list-item></text:list>'
    '</draw:text-box></draw:frame><draw:frame><draw:image/></draw:frame>'
    '<draw:frame presentation:class="footer"><draw:text-box><text:p>Fuß</text:p></draw:text-box></draw:frame>'
    '<presentation:notes><draw:frame presentation:class="notes"><draw:text-box><text:p>Langsam sprechen</text:p></draw:text-box></draw:frame>'
    '</presentation:notes></draw:page>'
    '<draw:page draw:name="page2" draw:style-name="dp2"><draw:frame><table:table><table:table-row><table:table-cell><text:p>a</text:p>'
    '</table:table-cell><table:table-cell><text:p>b</text:p></table:table-cell></table:table-row></table:table></draw:frame></draw:page>',
    '<style:style style:name="dp2" style:family="drawing-page"><style:drawing-page-properties presentation:visibility="hidden"/></style:style>')


def test_a_presentation_of_libreoffice_is_read_slide_by_slide():
    doc = asyncio.run(extract_isolated("Umzug.odp", SLIDES))
    assert doc["kind"] == "pptx" and doc["pages_total"] == 2
    first = doc["pages"][0]["text"]
    assert "Umzug" in first and "Kisten" in first and "Langsam sprechen" in first and "Fuß" not in first
    shown = pptx_text.slides(SLIDES)
    assert shown["slides"][0]["title"] == "Umzug" and shown["slides"][0]["pictures"] == 1
    assert shown["slides"][0]["blocks"] == [{"text": "Kisten", "level": 0, "bullet": True}]
    assert shown["slides"][1]["hidden"] is True and shown["slides"][1]["blocks"] == [{"rows": [["a", "b"]]}]


# ---- Hostile and unusable files -----------------------------------------------------------------------
def test_repeated_cells_and_rows_stay_small():
    cell = value("string", "x" * 100, 'table:number-columns-repeated="16384"')
    data = ods(f'<table:table-row table:number-rows-repeated="1048576">{cell}</table:table-row>' * 50)
    assert len(open_document.table_text(data)) < 2 * open_document.MAX_CHARS
    book = office_view.sheets(data)
    assert book["truncated"] and sum(len(row["cells"]) for row in book["sheets"][0]["rows"]) <= office_view.MAX_CELLS + office_view.MAX_COLUMNS
    empty = ods('<table:table-row table:number-rows-repeated="99999999999999999999"><table:table-cell table:number-columns-repeated="-3"/></table:table-row>')
    assert open_document.table_text(empty) == ""
    spaces = odf("text", '<text:p>a' + '<text:s text:c="999999999"/>b' * 3 + "</text:p>")
    assert len(open_document.document_text(spaces)) < 4_000


ENTITY = '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
LOCK = '<m:file-entry><m:encryption-data/></m:file-entry>'


@pytest.mark.parametrize(("name", "data", "key"), [
    ("a.odt", odf("text", "<text:p>&a;</text:p>", head=ENTITY), "docs.broken_office"),
    ("a.odt", odf("text", "<text:p>"), "docs.broken_office"),
    ("a.odt", b"PK\3\4 broken", "docs.broken_office"),
    ("a.odt", TABLE, "docs.broken_office"),
    ("a.ods", ODT, "docs.broken_office"),
    ("a.odt", odf("text", "", manifest=LOCK), "docs.locked"),
    ("a.ods", odf("spreadsheet", "", manifest=LOCK), "docs.locked"),
    ("a.odp", odf("presentation", "", manifest=LOCK), "docs.locked"),
    ("a.doc", b"Hallo, ich bin nur Text.", "docs.save_word"),
    ("a.rtf", b"Hallo", "docs.broken_office"),
    ("a.rtf", b"{\\rtf1 " + b"{" * 100_000, "docs.broken_office"),
    ("a.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600 + "EncryptedPackage".encode("utf-16-le"), "docs.locked"),
])
def test_unusable_files_say_what_is_wrong(name, data, key):
    with pytest.raises(DocumentError) as err:
        asyncio.run(extract_isolated(name, data))
    assert err.value.key == key


def test_a_word_file_with_a_password_says_so():
    data = bytearray(SAMPLES["doc"])
    at = data.index(b"\xec\xa5")  # the header of the text
    data[at + 0x0B] |= 1
    with pytest.raises(DocumentError) as err:
        extract("a.doc", bytes(data))
    assert err.value.key == "docs.locked"
    data[at + 2:at + 4] = b"\x65\0"  # Word 95
    with pytest.raises(DocumentError) as err:
        extract("a.doc", bytes(data))
    assert err.value.key == "docs.save_word"


def test_a_damaged_word_file_never_hangs_or_crashes():
    """Every number of the file system and of the tables may be wrong: text or a refusal, nothing else."""
    whole = SAMPLES["doc"]
    dice = random.Random(7)
    for _ in range(400):
        data = bytearray(whole)
        for _ in range(dice.choice((1, 3, 20))):
            struct.pack_into("<I", data, dice.randrange(0, len(data) // 4) * 4, dice.choice((0, 1, 7, 0xFFFFFFFF, dice.getrandbits(32))))
        try:
            doc_text.doc_text(bytes(data))
        except OfficeError:
            pass
    for cut in range(0, len(whole), 512):
        try:
            doc_text.doc_text(whole[:cut])
        except OfficeError:
            pass


def test_a_sector_table_that_names_itself_again_and_again_stays_small():
    size = 2_000_000
    data = bytearray(doc_text.OLE + b"\0" * (size - 8))
    struct.pack_into("<2H", data, 0x1E, 9, 6)
    struct.pack_into("<7I", data, 0x30, 0, 0, 4096, 0xFFFFFFFE, 0, 1, 0)
    struct.pack_into("<109I", data, 0x4C, *([0] * 109))
    data[1024:1536] = struct.pack("<128I", *([0] * 127), 1)  # sector 1 of the chain names itself as the next one
    tracemalloc.start()
    try:
        with pytest.raises(OfficeError):
            doc_text.doc_text(bytes(data))
        assert tracemalloc.get_traced_memory()[1] < 60_000_000
    finally:
        tracemalloc.stop()


# ---- What to do with the others ----------------------------------------------------------------------
@pytest.mark.parametrize(("name", "en", "de"), [
    ("Brief.docm", "save it as .docx or PDF", "speichere sie als .docx oder PDF"),
    ("Kasse.xls", "save it as .xlsx", "speichere sie als .xlsx"),
    ("Vortrag.PPT", "save it as .pptx or PDF", "speichere sie als .pptx oder PDF"),
    ("Brief.pages", "export it as Word or PDF", "exportiere sie als Word oder PDF"),
    ("Kasse.numbers", "export it as Excel or CSV", "exportiere sie als Excel oder CSV"),
    ("Vortrag.key", "export it as PowerPoint or PDF", "exportiere sie als PowerPoint oder PDF"),
    ("Buch.epub", "save it as a PDF", "speichere sie als PDF"),
])
def test_other_files_say_what_helps(name, en, de):
    for lang, words in (("en", en), ("de", de)):
        with i18n.use_lang(lang), pytest.raises(DocumentError) as err:
            extract(name, b"PK\3\4")
        assert err.value.status == 415 and words in err.value.detail


def test_a_download_says_what_the_file_is():
    assert documents.as_download("a.ods", "xlsx")["media_type"] == "application/vnd.oasis.opendocument.spreadsheet"
    assert "spreadsheetml" in documents.as_download("a.xlsx", "xlsx")["media_type"]


# ---- In folders ---------------------------------------------------------------------------------------
def test_a_folder_reads_them_too(tmp_path):
    for name, data, words in (("v.odt", ODT, "Gärtnerstraße"), ("l.ods", TABLE, "840.5"), ("u.odp", SLIDES, "Kisten"),
                              ("b.doc", SAMPLES["doc"], "Stellplatz"), ("b.rtf", SAMPLES["rtf"], "Stellplatz")):
        (tmp_path / name).write_bytes(data)
        kind = {"v.odt": "odt", "l.ods": "xlsx", "u.odp": "pptx", "b.doc": "doc", "b.rtf": "rtf"}[name]
        assert words in "\n".join(c["text"] for c in asyncio.run(read_file(tmp_path / name, kind)))


def test_each_part_of_a_csv_file_says_what_its_columns_are():
    rows = [f"2026-01-{n % 28 + 1:02};Bäckerei {n};{n},50" for n in range(200)]
    chunks = table_chunks("Datum;Laden;Betrag\n\n" + "\n".join(rows))
    assert len(chunks) > 5 and all(c["text"].startswith("Datum;Laden;Betrag\n2026-01-") for c in chunks)
    lines = ("Datum;Laden;Betrag\n\n" + "\n".join(rows)).split("\n")
    assert chunks[0]["zeile"] == 1 and all(lines[c["zeile"] - 1] == c["text"].split("\n")[1] for c in chunks[1:])
    assert sum(c["text"].count("Bäckerei") for c in chunks) == 200  # nothing lost, nothing twice
    assert all(len(c["text"]) <= 1_800 for c in table_chunks("a;b\n" + "x" * 100_000))
    assert table_chunks("\n \n") == []
