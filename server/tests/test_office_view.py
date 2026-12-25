"""Excel files as the document panel shows them: number formats, look, merged cells, limits."""

from __future__ import annotations

import asyncio
import json
import re

import pytest

from studio_server import i18n, office_view
from studio_server.documents import DocumentError
from studio_server.office_text import OfficeError
from studio_server.office_view import format_number, sheets, sheets_isolated

from test_office import BOOK, ENTITY, LETTER, R, S, exported, pack, rels

ACCOUNTING = '_-* #,##0.00\\ "€"_-;\\-* #,##0.00\\ "€"_-;_-* "-"??\\ "€"_-;_-@_-'


def workbook(*parts: str, styles="", strings="", names=None, book="", extra=None) -> bytes:
    """`parts`: the inside of each <worksheet>; `names`: (name, attributes) of the sheets."""
    names = names or [(f"S{i}", "") for i in range(1, len(parts) + 1)]
    return pack({
        "_rels/.rels": rels(r1=("officeDocument", "xl/workbook.xml")),
        "xl/_rels/workbook.xml.rels": rels(st=("styles", "styles.xml"), ss=("sharedStrings", "sharedStrings.xml"),
                                           th=("theme", "theme/theme1.xml"),
                                           **{f"r{i}": ("worksheet", f"worksheets/sheet{i}.xml") for i in range(1, len(parts) + 1)}),
        "xl/workbook.xml": f'<workbook {S} xmlns:r="{R}">{book}<sheets>'
                           + "".join(f'<sheet name="{name}" r:id="r{i}" {attrs}/>' for i, (name, attrs) in enumerate(names, 1))
                           + "</sheets></workbook>",
        "xl/styles.xml": f"<styleSheet {S}>{styles}</styleSheet>",
        "xl/sharedStrings.xml": f"<sst {S}>{strings}</sst>",
        **{f"xl/worksheets/sheet{i}.xml": f"<worksheet {S}>{part}</worksheet>" for i, part in enumerate(parts, 1)},
        **(extra or {}),
    })


def grid(sheet):
    return {(row["n"], cell["c"]): cell for row in sheet["rows"] for cell in row["cells"]}


@pytest.mark.parametrize(("value", "code", "en", "de"), [
    (0.30000000000000004, "General", "0.3", "0,3"), (1 / 3, "General", "0.333333333", "0,333333333"),
    (1234567.891, "General", "1234567.891", "1234567,891"), (123456789012, "General", "1.23457E+11", "1,23457E+11"),
    (-0.00001234, "General", "-1.234E-05", "-1,234E-05"), (0, "General", "0", "0"), (3, 'General" kg"', "3 kg", "3 kg"),
    (2.5, "0", "3", "3"), (1.005, "0.00", "1.01", "1,01"), (0.5, "#.##", ".5", ",5"), (7, "000", "007", "007"),
    (1234567.5, "#,##0.00", "1,234,567.50", "1.234.567,50"), (999, "#,##0", "999", "999"), (5, "0,000", "0,005", "0.005"),
    (12_345_678, '0.0,,"M"', "12.3M", "12,3M"), (0.1234, "0.0%", "12.3%", "12,3%"),
    (1234.5, "#,##0.00\\ [$€-407]", "1,234.50 €", "1.234,50 €"), (-5, '"$"0.00', "-$5.00", "-$5,00"),
    (-1234.5, "#,##0.00_);[Red](#,##0.00)", "(1,234.50)", "(1.234,50)"),
    (1234.5, ACCOUNTING, "1,234.50 €", "1.234,50 €"), (-2, ACCOUNTING, "- 2.00 €", "- 2,00 €"),
    (5, '_-* #,##0\\ _D_M_-;\\-* #,##0\\ _D_M_-', "5", "5"),  # padding by the width of "DM" is no date
    (0, "0;-0;;@", "", ""), (0, '0;-0;"none"', "none", "none"), (150, '[>100]"much";[<0]"minus";0', "much", "much"),
    (12345, "0.00E+00", "1.23E+04", "1,23E+04"), (9.999, "0.00E+00", "1.00E+01", "1,00E+01"), (0.00012, "0.0E-0", "1.2E-4", "1,2E-4"),
    (12345, "##0.0E+0", "12.3E+3", "12,3E+3"), (0.75, "# ?/?", "0.75", "0,75"), (123456789, "000-00-0000", "123-45-6789", "123-45-6789"),
    (8005551234, "(000) 000-0000", "(800) 555-1234", "(800) 555-1234"),
    (45292, "dd.mm.yyyy", "01.01.2024", "01.01.2024"), (45292, "dd/mm/yy", "01/01/24", "01.01.24"),
    (45355, "ddd, d. mmm yyyy", "Mon, 4. Mar 2024", "Mo, 4. Mrz 2024"), (45355, "[$-407]d/\\ mmmm\\ yyyy", "4. März 2024", "4. März 2024"), (45355, "[$-407]mmmm", "März", "März"),
    (45355, "[$-F800]dddd\\,\\ mmmm\\ dd", "Monday, March 4, 2024", "Montag, 4. März 2024"),
    (45292.5629, "h:mm AM/PM", "1:30 PM", "1:30 PM"), (45292.0026041666, "h:mm:ss", "0:03:45", "0:03:45"),
    (0.0026041666, "mm:ss.0", "03:45.0", "03:45,0"), (1.5208333333, "[h]:mm", "36:30", "36:30"), (-0.25, "[h]:mm", "-6:00", "-6:00"),
    (1, "dd.mm.yyyy", "01.01.1900", "01.01.1900"), (0, "dd.mm.yyyy", "00.01.1900", "00.01.1900"),
    (-1, "dd.mm.yyyy", "########", "########"), (1e300, "yyyy", "########", "########"), (4, "[", "[", "["), (1e308, "General%", "1E+310%", "1E+310%"),
])
def test_number_formats(value, code, en, de):
    shown = [re.sub(r"\s+", " ", format_number(value, code, lang)[0]) for lang in ("en", "de")]
    assert shown == [en, de]


def test_colour_of_a_negative_number_and_dates_from_1904():
    assert format_number(-1, "0;[Red]-0", "en") == ("-1", 10) and format_number(1, "0;[Red]-0", "en") == ("1", None)
    assert format_number(43830, "yyyy-mm-dd", "en", date1904=True)[0] == "2024-01-01"


STYLES = """
<numFmts><numFmt numFmtId="170" formatCode="#,##0.00\\ [$€-407];[Red]\\-#,##0.00\\ [$€-407]"/></numFmts>
<fonts><font><sz val="11"/><color theme="1"/></font>
 <font><b/><i/><u/><strike/><sz val="14"/><color rgb="FFFF8800"/></font><font><b val="0"/><color indexed="12"/></font></fonts>
<fills><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
 <fill><patternFill patternType="solid"><fgColor theme="4" tint="0.5"/><bgColor indexed="64"/></patternFill></fill>
 <fill><patternFill patternType="solid"><fgColor rgb="red;}body{x:url(//x)"/></patternFill></fill>
 <fill><gradientFill><stop position="0"><color rgb="FF00FF00"/></stop><stop position="1"><color rgb="FF000000"/></stop></gradientFill></fill></fills>
<borders><border><left/><right/><top/><bottom/><diagonal/></border>
 <border><left style="thin"><color auto="1"/></left><right style="medium"><color rgb="FF112233"/></right><top style="double"/><bottom style="evil"/></border></borders>
<cellStyleXfs><xf fontId="1"/></cellStyleXfs>
<cellXfs><xf/><xf fontId="1" fillId="2" borderId="1"><alignment horizontal="center" vertical="center" wrapText="1" indent="2"/></xf>
 <xf numFmtId="170" fontId="2"/><xf numFmtId="14"/><xf fillId="3"/><xf fillId="4"/><xf numFmtId="49"/></cellXfs>
<dxfs><dxf><font><b/></font></dxf></dxfs>"""


def test_a_merged_and_styled_sheet():
    data = workbook(
        '<sheetViews><sheetView showGridLines="0"/></sheetViews><sheetFormatPr defaultRowHeight="15"/>'
        '<cols><col min="2" max="2" width="20.7109375"/><col min="3" max="3" width="9" hidden="1"/></cols><sheetData>'
        '<row r="1" ht="30"><c r="A1" s="1" t="s"><v>0</v></c><c r="B1" s="1"/><c r="C1" s="1"/><c r="D1" s="1"/></row>'
        '<row r="2" hidden="1"><c r="A2"><v>1</v></c></row>'
        '<row r="4"><c r="A4" s="2"><v>-1234.5</v></c><c r="B4" s="3"><v>45292</v></c><c r="C4"><v>9</v></c>'
        '<c r="D4" t="b"><v>1</v></c><c r="E4" t="e"><v>#REF!</v></c></row>'
        '<row r="5" ht="6" customHeight="1"/>'
        '<row r="6"><c r="A6" s="4" t="inlineStr"><is><t>direkt</t><rPh><t>x</t></rPh></is></c><c r="B6" s="5"/>'
        '<c r="C6"/><c r="D6" t="str"><f>A1</f><v>a_x000B_b_x005F_x0041_</v></c><c r="E6" s="6"><v>7</v></c></row>'
        '<row r="7"><c r="A7" t="inlineStr"><is><t>A2 bis A3</t></is></c></row></sheetData>'
        '<mergeCells><mergeCell ref="A1:D1"/><mergeCell ref="B1:B9"/><mergeCell ref="A7:A9"/></mergeCells>',
        styles=STYLES, strings="<si><r><t>Zwei\n</t></r><r><t>Zeilen</t></r></si>",
    )
    with i18n.use_lang("de"):
        view = sheets(data)
    assert not view["truncated"] and view["omitted"] == []
    sheet, styles = view["sheets"][0], view["styles"]
    assert sheet["name"] == "S1" and sheet["gridlines"] is False
    assert sheet["columns"] == [64, 145, 64, 64] and sheet["hidden_columns"] == [2] and sheet["hidden_rows"] == [[2, 2]]
    assert [(row["n"], row["height"]) for row in sheet["rows"]] == [(1, 40), (4, None), (5, 8), (6, None), (7, None)]
    cells = grid(sheet)

    title = cells[1, 0]
    assert title["text"] == "Zwei\nZeilen" and title["cs"] == 3 and "rs" not in title and (1, 1) not in cells
    assert styles[title["s"]] == {
        "bold": True, "italic": True, "underline": True, "strike": True, "color": "#ff8800", "fill": "#a2b8e2", "size": 14.0,
        "align": "center", "valign": "middle", "wrap": True, "indent": 2,
        "border": {"l": {"w": 1, "style": "solid", "color": "#000000"}, "r": {"w": 2, "style": "solid", "color": "#112233"},
                   "t": {"w": 3, "style": "double", "color": "#000000"}},
    }
    assert cells[4, 0]["text"] == "-1.234,50 €" and styles[cells[4, 0]["s"]] == {"color": "#ff0000", "align": "right"}
    assert [cells[4, i]["text"] for i in (1, 2, 3)] == ["01.01.2024", "WAHR", "#BEZUG!"]
    assert styles[cells[4, 2]["s"]] == {"align": "center"}
    assert cells[6, 0] == {"c": 0, "text": "direkt", "s": None}  # what is no colour is left out
    assert styles[cells[6, 1]["s"]] == {"fill": "#00ff00"} and cells[6, 2]["text"] == "ab_x0041_" and cells[6, 3]["text"] == "7"
    assert cells[7, 0]["rs"] == 3
    # nothing of the file reaches CSS: only fixed words, numbers and "#rrggbb"
    assert "url" not in json.dumps(styles) and set(re.findall(r'#[^"]*', json.dumps(styles))) == {
        c for c in re.findall(r'#[^"]*', json.dumps(styles)) if re.fullmatch("#[0-9a-f]{6}", c)}


def test_theme_and_own_palette():
    theme = ('<a:theme xmlns:a="x"><a:clrScheme><a:dk1><a:sysClr val="windowText" lastClr="010101"/></a:dk1>'
             '<a:accent1><a:srgbClr val="ABCDEF"/></a:accent1></a:clrScheme></a:theme>')
    fonts = '<font><color theme="4"/></font><font><color theme="1"/></font><font><color indexed="1"/></font>'
    styles = (f"<fonts>{fonts}</fonts><cellXfs><xf/><xf fontId=\"1\"/><xf fontId=\"2\"/></cellXfs>"
              '<colors><indexedColors><rgbColor rgb="00000000"/><rgbColor rgb="00123456"/></indexedColors></colors>')
    row = "".join(f'<c s="{i}" t="str"><v>x</v></c>' for i in range(3))
    view = sheets(workbook(f"<sheetData><row>{row}</row></sheetData>", styles=styles, extra={"xl/theme/theme1.xml": theme}))
    assert [style["color"] for style in view["styles"]] == ["#abcdef", "#010101", "#123456"]


def test_the_fill_of_a_whole_row_or_column_is_shown():
    styles = ('<fills><fill/><fill><patternFill patternType="solid"><fgColor rgb="FFFFFF00"/></patternFill></fill></fills>'
              '<cellXfs><xf/><xf fillId="1"/></cellXfs>')
    part = ('<cols><col min="2" max="2" width="9" style="1"/></cols><sheetData>'
            '<row r="1" s="1" customFormat="1"><c r="C1" t="str"><v>a</v></c></row><row r="3"><c r="B3" s="0"/><c r="A3"><v>1</v></c></row></sheetData>')
    cells = grid(sheets(workbook(part, styles=styles))["sheets"][0])
    assert set(cells) == {(1, 0), (1, 1), (1, 2), (2, 1), (3, 0)}


def table_book(style, sheet, ref="A1:C4", totals=0, options="showRowStripes", **more) -> bytes:
    """A workbook whose first sheet has one table."""
    flags = "".join(f' {name}="1"' for name in options.split())
    return workbook(sheet, extra={
        "xl/worksheets/_rels/sheet1.xml.rels": rels(t=("table", "../tables/table1.xml")),
        "xl/tables/table1.xml": f'<table {S} id="1" ref="{ref}" totalsRowCount="{totals}">'
                                f'<tableStyleInfo name="{style}"{flags}/></table>'}, **more)


def text_rows(*rows, columns="ABC"):
    return "<sheetData>" + "".join(f'<row r="{n}">' + "".join(f'<c r="{c}{n}" t="str"><v>x</v></c>' for c in columns) + "</row>"
                                   for n in rows) + "</sheetData>"


def looks(data) -> dict:
    view = sheets(data)
    return {at: view["styles"][cell["s"]] if cell["s"] is not None else {} for at, cell in grid(view["sheets"][0]).items()}


def test_format_as_table():
    thin, double = {"w": 1, "style": "solid", "color": "#8faadc"}, {"w": 3, "style": "double", "color": "#4472c4"}
    data = table_book("TableStyleMedium2", text_rows(1, 2, 4), totals=1, options="showRowStripes showFirstColumn")
    assert looks(data) == {
        (1, 0): {"bold": True, "color": "#ffffff", "fill": "#4472c4", "border": {"t": thin, "l": thin, "b": thin}},
        (1, 1): {"bold": True, "color": "#ffffff", "fill": "#4472c4", "border": {"t": thin, "b": thin}},
        (1, 2): {"bold": True, "color": "#ffffff", "fill": "#4472c4", "border": {"t": thin, "r": thin, "b": thin}},
        (2, 0): {"bold": True, "fill": "#dae3f3", "border": {"l": thin, "b": thin}},
        (2, 1): {"fill": "#dae3f3", "border": {"b": thin}},
        (2, 2): {"fill": "#dae3f3", "border": {"r": thin, "b": thin}},
        # an empty row of the table; the line above the totals is drawn once, by them
        (3, 0): {"bold": True, "border": {"l": thin}}, (3, 2): {"border": {"r": thin}},
        (4, 0): {"bold": True, "border": {"t": double, "l": thin, "b": thin}},
        (4, 1): {"bold": True, "border": {"t": double, "b": thin}},
        (4, 2): {"bold": True, "border": {"t": double, "r": thin, "b": thin}},
    }
    assert set(looks(table_book("None", text_rows(1), ref="A1:C2"))) == {(1, 0), (1, 1), (1, 2)}
    assert all(look == {} for look in looks(table_book("TableStyleLight22", text_rows(1, 2))).values())


def test_the_format_of_a_cell_wins_over_its_table():
    fills = "".join(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{rgb}"/></patternFill></fill>' for rgb in ("FFFF00", "000080"))
    styles = (f'<fonts><font><color theme="1"/></font><font><color rgb="FFFF0000"/></font></fonts><fills><fill/>{fills}</fills>'
              '<borders><border/><border><bottom style="thick"><color rgb="FF00FF00"/></bottom><horizontal style="thin"/></border></borders>'
              '<cellXfs><xf/><xf fontId="1"/><xf fillId="1"/><xf fillId="2"/><xf borderId="1"/></cellXfs>')
    cells = "".join(f'<c s="{i}" t="str"><v>x</v></c>' for i in range(5))
    header = looks(table_book("TableStyleMedium9", f"<sheetData><row>{cells}</row></sheetData>", ref="A1:E3", styles=styles))
    assert [header[1, i].get("color") for i in range(5)] == ["#ffffff", "#ff0000", None, "#ffffff", "#ffffff"]  # no white on yellow
    assert [header[1, i]["fill"] for i in range(5)] == ["#4472c4", "#4472c4", "#ffff00", "#000080", "#4472c4"]
    assert header[1, 0]["border"]["b"] == {"w": 3, "style": "solid", "color": "#ffffff"} and set(header[1, 4]["border"]) == {"b"}
    assert header[1, 4]["border"]["b"] == {"w": 3, "style": "solid", "color": "#00ff00"} and all(look["bold"] for n, look in header.items() if n[0] == 1)


@pytest.mark.parametrize(("style", "header", "first", "second"), [
    ("Light1", None, "#d9d9d9", None), ("Light11", "#a5a5a5", None, None), ("Light21", None, "#e2f0d9", None),
    ("Medium8", "#000000", "#a6a6a6", "#d9d9d9"), ("Medium14", "#70ad47", "#c6e0b4", "#e2f0d9"), ("Medium16", "#4472c4", "#d9d9d9", None),
    ("Medium28", "#e2f0d9", "#c6e0b4", "#e2f0d9"), ("Dark1", "#000000", "#404040", "#737373"), ("Dark2", "#000000", "#2f5597", "#4472c4"),
    ("Dark8", "#000000", "#a6a6a6", "#d9d9d9"), ("Dark11", "#70ad47", "#bdd7ee", "#deebf7"),
])
def test_built_in_table_styles(style, header, first, second):
    found = looks(table_book(f"TableStyle{style}", text_rows(1, 2, 3)))
    for row, fill in ((1, header), (2, first), (3, second)):
        got = found[row, 1].get("fill")
        assert got == fill or max(abs(int(got[i:i + 2], 16) - int(fill[i:i + 2], 16)) for i in (1, 3, 5)) <= 2


def test_every_built_in_table_style_can_be_read():
    names = [f"TableStyle{kind}{n}" for kind, count in (("Light", 21), ("Medium", 28), ("Dark", 11)) for n in range(1, count + 1)]
    everything = "showRowStripes showColumnStripes showFirstColumn showLastColumn"
    for name in names:
        found = looks(table_book(name, text_rows(1, 2, 3, 4), totals=1, options=everything))
        assert found[1, 1] != found[2, 1] and found[4, 1] != found[3, 1]
        for (row, _), look in found.items():
            # white on a light accent is what Excel shows in a header; dark text on dark or light on light is nowhere else
            limit = 1.5 if look.get("color") == "#ffffff" else 2.2
            assert office_view._contrast(look.get("color", "#000000"), look.get("fill", "#ffffff")) >= limit, (name, row, look)


def test_a_table_style_of_the_file():
    styles = """<cellXfs><xf/></cellXfs><dxfs>
<dxf><font><i/><color rgb="FF112233"/><sz val="40"/></font><border><left style="thin"/><vertical style="dotted"><color rgb="FF00FF00"/></vertical></border></dxf>
<dxf><fill><patternFill><bgColor rgb="FFAABBCC"/></patternFill></fill></dxf>
<dxf><fill><patternFill patternType="solid"><fgColor rgb="FF000001"/><bgColor rgb="red"/></patternFill></fill></dxf></dxfs>
<tableStyles><tableStyle name="Mine &lt;1&gt;"><tableStyleElement type="wholeTable" dxfId="0"/><tableStyleElement type="firstRowStripe" size="2" dxfId="1"/>
<tableStyleElement type="secondRowStripe" dxfId="2"/><tableStyleElement type="headerRow" dxfId="77"/><tableStyleElement type="evil" dxfId="1"/></tableStyle></tableStyles>"""
    found = looks(table_book("Mine &lt;1&gt;", text_rows(*range(1, 6)), ref="A1:C5", styles=styles))
    assert found[1, 0] == {"italic": True, "color": "#112233", "border": {
        "l": {"w": 1, "style": "solid", "color": "#000000"}, "r": {"w": 1, "style": "dotted", "color": "#00ff00"}}}
    assert [found[n, 1].get("fill") for n in range(1, 6)] == [None, "#aabbcc", "#aabbcc", None, "#aabbcc"]
    broken = "<dxfs><font><b/></font></dxfs><tableStyles><tableStyleElement/></tableStyles>"
    assert looks(table_book("TableStyleLight1", text_rows(1), styles=broken))


def test_stripes_go_on_after_rows_a_filter_hides():
    sheet = text_rows(*range(1, 7)).replace('<row r="3">', '<row r="3" hidden="1">')
    found = looks(table_book("TableStyleMedium9", sheet, ref="A1:C6"))
    assert [found[n, 0]["fill"] == found[2, 0]["fill"] for n in (2, 4, 5, 6)] == [True, False, True, False]


def test_a_table_far_below_its_content_or_far_too_large():
    view = sheets(table_book("TableStyleMedium9", text_rows(1, 2), ref="A1:C1048576"))
    assert view["sheets"][0]["rows"][-1]["n"] == 2 + office_view.EMPTY_ROWS and not view["truncated"]
    # many tables over each other, which Excel does not make
    count = 2_000
    extra = {f"xl/tables/t{i}.xml": f'<table {S} ref="A1:GR5000"><tableStyleInfo name="TableStyleDark1" showRowStripes="1"/></table>'
             for i in range(count)}
    extra["xl/worksheets/_rels/sheet1.xml.rels"] = rels(**{f"t{i}": ("table", f"../tables/t{i}.xml") for i in range(count)})
    view = sheets(workbook(text_rows(1, 5000), extra=extra))
    assert sum(len(row["cells"]) for row in view["sheets"][0]["rows"]) <= office_view.MAX_CELLS // 4 + 6


def test_empty_stripes_do_not_push_out_text(monkeypatch):
    monkeypatch.setattr(office_view, "MAX_CELLS", 40)
    table = f'<table {S} ref="A1:J9"><tableStyleInfo name="TableStyleMedium9"/></table>'
    view = sheets(workbook(text_rows(1), text_rows(*range(1, 10)), extra={
        "xl/worksheets/_rels/sheet1.xml.rels": rels(t=("table", "../tables/table1.xml")), "xl/tables/table1.xml": table}))
    assert sum(len(row["cells"]) for row in view["sheets"][0]["rows"]) == 13 and not view["truncated"]
    assert len(grid(view["sheets"][1])) == 27


def test_hidden_sheets_are_left_out_and_missing_parts_named():
    part = '<sheetData><row><c><v>1</v></c></row></sheetData>'
    view = sheets(workbook(part, part, part, names=[("A", ""), ("B", 'state="hidden"'), ("C", 'state="veryHidden"')],
                           extra={"xl/charts/chart1.xml": "<c/>", "xl/media/image1.png": b"x"}))
    assert [sheet["name"] for sheet in view["sheets"]] == ["A"] and view["omitted"] == ["charts", "images"]
    rule = '<conditionalFormatting sqref="A1"><cfRule type="cellIs" dxfId="0" priority="1"/></conditionalFormatting>'
    assert sheets(workbook(part + rule))["omitted"] == ["conditional"]
    assert sheets(workbook(part, part + rule, names=[("A", ""), ("B", 'state="hidden"')]))["omitted"] == []


def test_merge_that_starts_in_a_hidden_column_keeps_its_text():
    part = ('<cols><col min="1" max="1" width="9" hidden="1"/></cols><sheetData><row r="1"><c r="A1"><v>5</v></c></row></sheetData>'
            '<mergeCells><mergeCell ref="A1:C2"/></mergeCells>')
    cell = grid(sheets(workbook(part))["sheets"][0])[1, 0]
    assert (cell["text"], cell["cs"], cell["rs"]) == ("5", 2, 2)


def test_what_studio_exports_it_shows():
    with i18n.use_lang("de"):
        view = sheets(exported("xlsx"))
    sheet = view["sheets"][0]
    texts = [[cell["text"] for cell in row["cells"] if cell["c"] >= 2] for row in sheet["rows"]]
    assert ["Miete", "840", "007"] in texts and ["=1+1", "12,50", "1.234"] in texts
    assert sheet["columns"][:4] == [126, 126, 560, 168] and sheet["gridlines"]
    header = next(cell for cell in grid(sheet).values() if cell["text"] == "Posten")
    assert view["styles"][header["s"]] == {"bold": True, "valign": "top", "wrap": True}


def test_limits_cut_and_say_so(monkeypatch):
    def cells(*refs):
        rows = "".join(f'<row r="{re.sub("[A-Z]", "", ref)}"><c r="{ref}"><v>1</v></c></row>' for ref in refs)
        return f"<sheetData>{rows}</sheetData>"

    view = sheets(workbook(cells("A1", "A5000", "A5001"), cells("GR1", "GS2"), cells("A1")))
    assert [sheet["truncated"] for sheet in view["sheets"]] == [True, True, False] and view["truncated"]
    assert set(grid(view["sheets"][0])) == {(1, 0), (5000, 0)} and len(view["sheets"][1]["columns"]) == 200
    # a format without content far below is no reason to say that something is missing
    assert not sheets(workbook('<sheetData><row r="1"><c><v>1</v></c></row><row r="9999"><c r="A9999" s="1"/></row></sheetData>'))["truncated"]

    monkeypatch.setattr(office_view, "MAX_CELLS", 2)
    view = sheets(workbook(cells("A1", "A2", "A3"), cells("A1")))
    assert [len(sheet["rows"]) for sheet in view["sheets"]] == [2, 0] and view["sheets"][1]["truncated"]
    monkeypatch.setattr(office_view, "MAX_CELLS", 100)
    monkeypatch.setattr(office_view, "MAX_CHARS", 50_000)
    row = "<row>" + '<c t="s"><v>0</v></c>' * 3 + "</row>"
    view = sheets(workbook(f"<sheetData>{row}</sheetData>", strings=f"<si><t>{'x' * 40_000}</t></si>"))
    assert [len(cell["text"]) for cell in view["sheets"][0]["rows"][0]["cells"]] == [32_767] and view["truncated"]


def test_countless_merges_end_early():
    part = "<sheetData/><mergeCells>" + '<mergeCell ref="A1:GR5000"/>' * 50_000 + "</mergeCells>"
    assert sheets(workbook(part))["truncated"]


@pytest.mark.parametrize("data", [b"", b"PK\x03\x04 broken", LETTER, BOOK.replace(b"xl/workbook.xml", b"xl/workbork.xml"),
                                  workbook("<sheetData><row>"), workbook("<sheetData/>", extra={"xl/styles.xml": f"{ENTITY}<x/>"})])
def test_broken_files_are_refused(data):
    with pytest.raises(OfficeError):
        sheets(data)
    with pytest.raises(DocumentError) as err:
        asyncio.run(sheets_isolated(data))
    assert err.value.key == "docs.broken_office"


def test_isolated_gives_the_same_in_the_language_of_the_caller():
    with i18n.use_lang("de"):
        view = asyncio.run(sheets_isolated(BOOK))
        assert view == sheets(BOOK)
    assert [cell["text"] for cell in view["sheets"][0]["rows"][1]["cells"]] == ["01.01.2024", "0,30 days", "3", "WAHR", "direkt"]


def test_isolated_is_stopped_after_the_time_limit():
    with pytest.raises(DocumentError) as err:
        asyncio.run(sheets_isolated(BOOK, timeout=0.001))
    assert err.value.key == "docs.timeout"
