"""PowerPoint files: reading them (chat, knowledge) and writing an answer or a chat as one."""

from __future__ import annotations

import asyncio
import io
import re
import time
import zipfile
from datetime import datetime
from urllib.parse import quote
from xml.etree import ElementTree

import pytest

from studio_server import i18n, pptx_export, pptx_text
from studio_server.chat_search import _entry
from studio_server.documents import DocumentError, extract, render_for_prompt
from studio_server.export import document_label
from studio_server.knowledge import read_file
from test_document_originals import new_chat, send, upload
from test_office import ENTITY, pack, picture_file, rels

NS = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')


def shape(text, kind='type="body"', props=""):
    lines = "".join(f"<a:p>{props}<a:r><a:t>{line}</a:t></a:r></a:p>" for line in text.split("\n"))
    ph = f"<p:ph {kind}/>" if kind else ""
    return f"<p:sp><p:nvSpPr><p:nvPr>{ph}</p:nvPr></p:nvSpPr><p:txBody>{lines}</p:txBody></p:sp>"


TABLE = ("<p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr><a:tc><a:txBody><a:p><a:r><a:t>Posten</a:t></a:r></a:p></a:txBody></a:tc>"
         "<a:tc><a:txBody><a:p><a:r><a:t>Betrag</a:t></a:r></a:p></a:txBody></a:tc></a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>")


def deck(*slides, notes=None, order=None, extra=None, attrs=""):
    """`slides`: the shapes of each slide; `order`: numbers of the slides in the presentation."""
    order = order or range(1, len(slides) + 1)
    return pack({
        "_rels/.rels": rels(r1=("officeDocument", "ppt/presentation.xml")),
        "ppt/presentation.xml": f"<p:presentation {NS}><p:sldIdLst>"
                                + "".join(f'<p:sldId id="{255 + n}" r:id="s{n}"/>' for n in order) + "</p:sldIdLst></p:presentation>",
        "ppt/_rels/presentation.xml.rels": rels(**{f"s{n}": ("slide", f"slides/slide{n}.xml") for n in range(1, len(slides) + 1)}),
        **{f"ppt/slides/slide{n}.xml": f"<p:sld {NS} {attrs}><p:cSld><p:spTree>{body}</p:spTree></p:cSld></p:sld>"
           for n, body in enumerate(slides, 1)},
        **({"ppt/slides/_rels/slide1.xml.rels": rels(n=("notesSlide", "../notesSlides/notesSlide1.xml")),
            "ppt/notesSlides/notesSlide1.xml": f"<p:notes {NS}>{shape(notes)}{shape('7', 'type=' + chr(34) + 'sldNum' + chr(34))}</p:notes>"}
           if notes else {}),
        **(extra or {}),
    })


TWO = deck(shape("Jahresbericht", 'type="ctrTitle"') + shape("Umsatz steigt\nKosten fallen", 'idx="1"') + shape("3", 'type="sldNum"'),
           shape("Zahlen", 'type="title"') + TABLE + shape("Randnotiz", "") + "<p:pic/>", notes="Langsam sprechen.")


# ---- Reading -----------------------------------------------------------------------------------
def test_slides_with_titles_lists_tables_and_notes():
    view = pptx_text.slides(TWO)
    first, second = view["slides"]
    assert view["total"] == 2 and first["title"] == "Jahresbericht" and first["notes"] == "Langsam sprechen."
    assert first["blocks"] == [{"text": "Umsatz steigt", "level": 0, "bullet": True}, {"text": "Kosten fallen", "level": 0, "bullet": True}]
    assert second["blocks"] == [{"rows": [["Posten", "Betrag"]]}, {"text": "Randnotiz", "level": 0, "bullet": False}]
    assert second["pictures"] == 1 and second["notes"] == ""


def test_the_order_is_that_of_the_presentation():
    data = deck(shape("eins", 'type="title"'), shape("zwei", 'type="title"'), order=[2, 1])
    assert [s["title"] for s in pptx_text.slides(data)["slides"]] == ["zwei", "eins"]
    assert pptx_text.slides(deck(shape("x", 'type="title"'), attrs='show="0"'))["slides"][0]["hidden"] is True


def test_a_presentation_as_a_document_of_the_chat():
    with i18n.use_lang("de"):
        doc = extract("Bericht.pptx", TWO)
        assert doc["kind"] == "pptx" and doc["pages_total"] == 2 and [p["n"] for p in doc["pages"]] == [1, 2]
        assert doc["pages"][0]["text"] == "# Jahresbericht\n- Umsatz steigt\n- Kosten fallen\nNotizen zum Vortrag: Langsam sprechen."
        prompt = render_for_prompt(doc)
        assert "Folie 1" in prompt and "| Posten | Betrag |" in prompt and "(S. 3)" in prompt
        assert document_label(doc) == "Bericht.pptx (2 Folien)"
    with i18n.use_lang("en"):
        assert document_label(doc) == "Bericht.pptx (2 slides)"


@pytest.mark.parametrize("data", [
    b"PK\x03\x04 broken", deck(), deck("", extra={"ppt/slides/slide1.xml": f"{ENTITY}<p:sld {NS}>&a;</p:sld>"}),
])
def test_broken_files_are_refused_with_a_reason(data):
    with pytest.raises(DocumentError) as err:
        extract("a.pptx", data)
    assert err.value.status in (415, 422)


def test_limits_of_one_file(monkeypatch):
    monkeypatch.setattr(pptx_text, "MAX_CHARS", 60)
    data = deck(*(shape("Titel", 'type="title"') + shape("x" * 40) for _ in range(5)))
    view = pptx_text.slides(data)
    assert view["total"] == 5 and 0 < len(view["slides"]) < 5


def test_a_chart_with_a_number_in_each_of_many_series_is_no_huge_table():
    space = "http://schemas.openxmlformats.org/drawingml/2006/chart"

    def chart(count):
        series = "".join(f'<c:ser><c:val><c:pt idx="{n}"><c:v>1</c:v></c:pt></c:val></c:ser>' for n in range(count))
        return pptx_text.slides(deck(f'<p:graphicFrame><c:chart xmlns:c="{space}" r:id="c1"/></p:graphicFrame>', extra={
            "ppt/slides/_rels/slide1.xml.rels": rels(c1=("chart", "../charts/chart1.xml")),
            "ppt/charts/chart1.xml": f'<c:chartSpace xmlns:c="{space}"><c:chart><c:plotArea>{series}</c:plotArea></c:chart></c:chartSpace>'}))
    assert len(chart(40)["slides"][0]["blocks"][0]["rows"]) == 41
    assert chart(2000) == {"slides": [], "total": 1}


def test_the_view_is_read_in_its_own_process():
    assert asyncio.run(pptx_text.slides_isolated(TWO)) == pptx_text.slides(TWO)
    with pytest.raises(DocumentError):
        asyncio.run(pptx_text.slides_isolated(b"PK no"))


def test_knowledge_and_search_know_the_slide(tmp_path):
    path = tmp_path / "Bericht.pptx"
    path.write_bytes(TWO)
    chunks = asyncio.run(read_file(path, "pptx"))
    assert [c["seite"] for c in chunks] == [1, 2] and "Umsatz steigt" in chunks[0]["text"]
    chat = {"id": "a" * 16, "messages": [{"id": "b" * 16, "role": "user", "content": "", "documents": [{**extract("Bericht.pptx", TWO), "id": "c" * 16}]}]}
    assert [p.document["page"] for p in _entry(chat).parts if p.kind == "document"] == [None, 1, 2]


# ---- Writing -----------------------------------------------------------------------------------
def package(data: bytes) -> dict[str, bytes]:
    """The parts of the file, after the checks PowerPoint makes when it opens one."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        files = {name: z.read(name) for name in names}
    assert len(names) == len(set(names)) and names[0] == "[Content_Types].xml"
    types = ElementTree.fromstring(files["[Content_Types].xml"])
    named = {t.get("PartName").lstrip("/") for t in types if t.get("PartName")}
    endings = {t.get("Extension") for t in types if t.get("Extension")}
    targets = set()
    for name, body in files.items():
        if name.endswith((".xml", ".rels")):
            ElementTree.fromstring(body)
        assert name == "[Content_Types].xml" or name in named or name.rsplit(".", 1)[1] in endings - {"xml"}, name
        if name.endswith(".rels"):
            folder = name.partition("_rels/")[0]
            ids = [r.get("Id") for r in ElementTree.fromstring(body)]
            assert len(ids) == len(set(ids))
            used = set(re.findall(rb'r:(?:id|embed)="(rId\d+)"', files.get(folder + name.rpartition("/")[2].removesuffix(".rels"), b"")))
            assert used <= {i.encode() for i in ids}
            for r in ElementTree.fromstring(body):
                path = re.sub(r"[^/]+/\.\./", "", folder + r.get("Target"))
                assert path in files, (name, path)
                targets.add(path)
    assert named <= set(files) and set(files) - targets <= {"[Content_Types].xml"} | {n for n in files if n.endswith(".rels")}
    for name, body in files.items():
        if name.startswith("ppt/slides/slide"):
            ids = re.findall(rb'<p:cNvPr id="(\d+)"', body)
            assert len(ids) == len(set(ids)), name
    return files


def made(markdown, title="Chat"):
    name, data = pptx_export.answer(markdown, title)
    package(data)
    return name, pptx_text.slides(data)["slides"]


def test_every_heading_is_a_slide():
    name, slides = made(
        "Hier ist sie:\n\n# Umzug\n\nFür das Team\n\n## Folie 1: Warum\n- **Miete** sinkt\n  - um 28 %\n- Platz\n\n> Notizen: Kurz halten.\n\n"
        "## Kosten\n\nSo viel:\n\n| Posten | Neu |\n|---|---|\n| Miete | 840 € |\n\n---\n\nSoll ich noch etwas ergänzen?")
    assert name == "Umzug" and [s["title"] for s in slides] == ["Umzug", "Warum", "Kosten"]
    assert slides[0]["blocks"][0]["text"] == "Für das Team" and slides[0]["notes"] == "Hier ist sie:"
    assert [(b["text"], b["level"], b["bullet"]) for b in slides[1]["blocks"]] == [("Miete sinkt", 0, True), ("um 28 %", 1, True), ("Platz", 0, True)]
    assert slides[1]["notes"] == "Kurz halten."
    assert slides[2]["blocks"] == [{"text": "So viel:", "level": 0, "bullet": False}, {"rows": [["Posten", "Neu"], ["Miete", "840 €"]]}]
    assert slides[2]["notes"] == "Soll ich noch etwas ergänzen?"


def test_other_ways_models_write_slides():
    name, slides = made("**Slide 1: Start**\n- a\n\n**Slide 2**\nTitle: Ende\n\nText\n\n**Speaker notes:**\n- sag das", "Mein Chat")
    assert name == "Mein Chat" and [s["title"] for s in slides] == ["Mein Chat", "Start", "Ende"] and slides[2]["notes"] == "sag das"
    # one heading for everything is the title, and no heading at all is one slide
    assert [s["title"] for s in made("# Alles\n\nText")[1]] == ["Alles", "Alles"]
    assert [s["title"] for s in made("Nur Text.", "")[1]] == ["Präsentation", "Präsentation"]
    # two chapters with slides below them: a chapter is a slide of its own
    assert [s["title"] for s in made("# A\n## A1\nx\n# B\n## B1\ny", "T")[1]] == ["T", "A", "A1", "B", "B1"]
    # small headings share the slide of the one above while there is room
    slide = made("## Eins\nx\n## Vergleich\n### Gut\n- a\n### Schlecht\n- b", "T")[1][-1]
    assert [b["text"] for b in slide["blocks"]] == ["Gut", "a", "Schlecht", "b"]


def test_long_content_goes_on_on_the_next_slide_and_nothing_is_lost():
    text = " ".join(f"Satz {i} über den Umzug nach Leipzig und seine Folgen." for i in range(120))
    rows = "\n".join(f"| {i} | Aufgabe{i} {'lang ' * (i % 30)} |" for i in range(60))
    code = "\n".join(f"line{i} = {i}" for i in range(70))
    _, slides = made(f"## Text\n\n{text}\n\n## Tabelle\n\n| Nr | Was |\n|---|---|\n{rows}\n\n## Code\n\n```py\n{code}\n```")
    titles = [s["title"] for s in slides]
    assert titles[1:4] == ["Text", "Text (2)", "Text (3)"] and "Tabelle (3)" in titles and "Code (2)" in titles
    everything = "\n".join(pptx_text.slide_text(s) for s in slides)
    for i in range(120):
        assert f"Satz {i} " in everything
    for i in range(60):
        assert f"Aufgabe{i} " in everything
    for i in range(70):
        assert f"line{i} = {i}" in everything
    assert all(s["blocks"][0]["rows"][0] == ["Nr", "Was"] for s in slides if s["title"].startswith("Tabelle"))
    long = "Eine sehr lange Überschrift " * 30
    _, slides = made(f"## {long}\n\nText\n\n## Zwei\n\nx")
    assert slides[1]["title"].endswith("…") and " ".join(long.split()) in slides[1]["blocks"][0]["text"]
    assert slides[1]["blocks"][1]["text"] == "Text"


def test_the_letters_are_there_on_every_system_and_measured_with_their_widths():
    """Calibri comes with Microsoft Office only. Arial is wider: text measured too narrow would leave the slide."""
    _, data = pptx_export.answer("## " + "Die Nebenkosten der Wohnungen im Vergleich " * 3 + "\n\nText\n\n## Kurz\n\nText", "Chat")
    files = package(data)
    fonts = set(re.findall(rb'<a:latin typeface="([^+"]*)"', b"".join(files.values())))
    assert fonts == {b"Arial"}
    assert b'sz="2200"' in files["ppt/slides/slide2.xml"] and b'sz="2200"' not in files["ppt/slides/slide3.xml"]
    arial = dict(zip("abcdefghijklmnopqrstuvwxyz ä.", (556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556,
                                                       556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 278, 556, 278), strict=True))
    arial |= dict(zip("ABDEGHIKLMNRSTUVW", (667, 667, 722, 667, 778, 722, 278, 667, 556, 833, 722, 722, 667, 611, 722, 667, 944), strict=True))
    for text in ("Die Nebenkosten der neuen Wohnung haben sich gegenüber dem Vorjahr kaum geändert.".replace("ü", "ue"),
                 "The rent of the new house has hardly changed compared with the year before and nobody knows why.", "NEUE REGELN BEI DER ANMELDUNG"):
        assert sum(map(pptx_export._em, text)) >= sum(arial[c] for c in text) / 1000, text


def test_a_wide_table_repeats_its_first_column():
    head = "|" + "|".join(["Name"] + [f"M{i}" for i in range(1, 20)]) + "|"
    _, slides = made(f"## Jahr\n\n{head}\n{'|---' * 20}|\n|Süd{'|1' * 19}|", "T")
    tables = [b["rows"] for s in slides for b in s["blocks"]]
    assert [t[0][0] for t in tables] == ["Name"] * 3 and sum(len(t[0]) - 1 for t in tables) == 19


def test_a_chart_is_a_real_chart_with_its_numbers():
    block = '```chart\n{"type": "%s", "title": "Miete", "unit": "€", "labels": ["2025", "2026"], "series": [%s]}\n```'
    one = '{"name": "Alt", "values": [800, "1.200,5"]}'
    for kind, tag in (("bar", b"barChart"), ("line", b"lineChart"), ("area", b"areaChart"), ("donut", b"pieChart")):
        _, data = pptx_export.answer("## Kosten\n\n" + block % (kind, one) + "\n\nEin Satz dazu.", "T")
        files = package(data)
        assert b"<c:" + tag in files["ppt/charts/chart1.xml"]
        workbook = extract("a.xlsx", files["ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"])["pages"][0]["text"]
        assert "Alt" in workbook and "2026" in workbook and "1200.5" in workbook.replace(",", ".")
        slide = pptx_text.slides(data)["slides"][1]
        assert [["", "Alt"], ["2025", "800"], ["2026", "1200.5"]] in [b.get("rows") for b in slide["blocks"]]
        assert slide["blocks"][-1]["text"] == "Ein Satz dazu."
        assert b"2025: 800" in files["ppt/slides/slide2.xml"]  # said by a screen reader
    # what the page shows as a table stays a table, and a broken block stays code
    many = ",".join(f'{{"name": "S{i}", "values": [1, 2]}}' for i in range(8))
    _, slides = made("## A\n\n" + block % ("bar", many))
    assert slides[1]["blocks"][1]["rows"][0][-1] == "S7"
    assert "kaputt" in made("## A\n\n```chart\nkaputt\n```")[1][1]["blocks"][0]["text"]


def test_text_cannot_break_the_file():
    _, slides = made('## <a:p> & "x"\n\n- `</a:t>` \x00\x0b & <b>\n\n| & | "<" |\n|---|---|\n| > | 😀 |\n\n[Link](https://a.de/?a=1&b=2)')
    assert slides[1]["title"] == '<a:p> & "x"' and "</a:t>" in slides[1]["blocks"][0]["text"]
    assert slides[1]["blocks"][1]["rows"] == [["&", '"<"'], [">", "😀"]]


def test_a_chat_as_a_presentation():
    question = "Was kostet eine Woche in Rom für zwei Personen im Mai, " + "wenn wir Museen mögen, " * 10
    chat = {"messages": [
        {"role": "user", "content": question, "documents": [{"name": "a.pdf", "kind": "pdf", "pages_total": 3}],
         "wissen": [{"n": 1, "name": "r.pdf", "seite": 2}]},
        {"role": "assistant", "content": "Grob 1.900 € [W1].\n\n## Anreise\n- Flug", "interrupted": True},
        {"role": "user", "content": "Danke"},
        {"role": "assistant", "content": "", "auftraege": [{"prompt": "Kolosseum"}]},
        {"role": "user", "content": "Noch offen"},
    ]}
    with i18n.use_lang("de"):
        data = pptx_export.chat(chat, "Rom", datetime(2026, 5, 4))
    package(data)
    slides = pptx_text.slides(data)["slides"]
    assert slides[0]["title"] == "Rom" and slides[0]["blocks"][0]["text"] == "04.05.2026"
    assert slides[1]["title"].endswith("…") and slides[1]["blocks"][0]["text"] == "Grob 1.900 € [1]."
    assert question.strip() in slides[1]["notes"] and "a.pdf (3 Seiten)" in slides[1]["notes"] and "abgebrochen" in slides[1]["notes"]
    assert "Fundstellen: [1] r.pdf, S. 2" in slides[1]["notes"]
    assert [s["title"] for s in slides[2:]] == ["Anreise", "Danke", "Noch offen"] and "Kolosseum" in slides[3]["notes"]


def test_pictures_of_a_chat_stand_on_its_slides():
    sizes = {"wide": (3000, 500), "tall": (400, 2000), "small": (60, 40)}

    def load(key):
        return (picture_file(sizes[key]), "image/png") if key in sizes else None

    chat = {"messages": [
        {"role": "user", "content": "Was siehst du?", "images": [{"id": key, "name": f"{key}.jpg"} for key in (*sizes, "tall", "gone")]},
        {"role": "assistant", "content": "Drei Bilder.\n\n" + "Dazu ist viel zu sagen. " * 30 + "\n\n## Mehr\n\nText", "auftraege": [{"image_id": "small", "prompt": "Ein Punkt"}]},
    ]}
    with i18n.use_lang("de"):
        data = pptx_export.chat(chat, "Bilder", datetime(2026, 5, 4), load, load)
    files = package(data)
    assert len([name for name in files if name.startswith("ppt/media/")]) == 5
    slides = pptx_text.slides(data)["slides"]
    assert sum(s["pictures"] for s in slides) == 5 and slides[1]["title"] == "Was siehst du?" and slides[1]["pictures"] == 3
    assert "gone.jpg" in slides[1]["notes"] and "tall.jpg" not in slides[1]["notes"]
    for body in (body.decode() for name, body in files.items() if name.startswith("ppt/slides/slide")):
        for shape in re.findall(r"<p:pic>.*?</p:pic>", body):
            x, y, wide, high = map(int, re.search(r'<a:off x="(\d+)" y="(\d+)"/><a:ext cx="(\d+)" cy="(\d+)"/>', shape).groups())
            assert x + wide <= pptx_export.WIDTH and pptx_export.TOP * 12700 <= y + 1 and y + high <= pptx_export.HEIGHT and wide > 100 and high > 100
        assert 'descr="wide.jpg"' in body or "wide.jpg" not in body


def test_footnotes_and_sources_on_slides():
    with i18n.use_lang("de"):
        data = pptx_export.answer("## Kosten\n\nMiete[^1] und $\\frac{1}{2}$\n\n## Mehr\n\nText\n\n[^1]: Ohne Strom.", "T", ["[1] a.pdf, S. 3"])[1]
    package(data)
    slides = pptx_text.slides(data)["slides"]
    text = "\n".join(pptx_text.slide_text(s) for s in slides)
    assert "1 / 2" in text and "Ohne Strom." in text and "[^" not in text and "\\frac" not in text
    assert slides[-1]["title"] == "Quellen" and slides[-1]["blocks"][0]["text"] == "[1] a.pdf, S. 3"
    assert any(b'baseline="30000"' in body for body in package(data).values())


@pytest.mark.parametrize("before", ["", "# Kaution\n\n", "## Kaution\n\n- Punkt\n\n"])
@pytest.mark.parametrize("sources", [[], ["[1] a.pdf, S. 3"]])
def test_a_short_answer_with_a_footnote_keeps_its_text_on_a_slide(before, sources):
    with i18n.use_lang("de"):
        data = pptx_export.answer(f"{before}Die Kaution darf höchstens drei Monatsmieten betragen.[^1]\n\n[^1]: § 551 BGB.", "Kaution", sources)[1]
    slides = pptx_text.slides(data)["slides"]
    assert [s["title"] for s in slides] == ["Kaution", "Kaution", *(["Quellen"] if sources else [])]
    text = pptx_text.slide_text(slides[1])
    assert "drei Monatsmieten betragen.¹" in text and text.index("Fußnoten") < text.index("§ 551 BGB.") and not any(s["notes"] for s in slides)


def test_footnotes_change_nothing_on_the_other_slides():
    note = "\n\n[^1]: Ohne Strom."
    for text in ("Hier ist deine Präsentation:\n\n## A\n\nMiete[^1]\n\n## B\n\nText\n\n---\n\nSoll ich kürzen?",
                 "**Erstens**\n\nMiete[^1]\n\n**Zweitens**\n\nText", "# T\n\nKurz.[^1]\n\n## A\n\nText\n\n## B\n\nText"):
        with i18n.use_lang("de"):
            bare, noted = (pptx_text.slides(pptx_export.answer(one, "T")[1])["slides"] for one in (text.replace("[^1]", ""), text + note))
        assert [(s["title"], s["notes"]) for s in bare] == [(s["title"], s["notes"]) for s in noted]
        assert "Ohne Strom." in pptx_text.slide_text(noted[-1])


# ---- Routes ------------------------------------------------------------------------------------
def test_the_routes_for_the_panel_and_the_download(client, fake_llm):
    doc, text = upload(client, "Bericht.pptx", TWO), upload(client)
    assert [s["title"] for s in client.get(f"/api/dokumente/{doc}/slides").json()["slides"]] == ["Jahresbericht", "Zahlen"]
    assert client.get(f"/api/dokumente/{text}/slides").status_code == 409
    fake_llm.script = ["## Plan & Kosten\n\n- eins\n\n## Zwei\n\n- zwei"]
    cid = new_chat(client, doc)
    assert client.get(f"/api/chats/{cid}/dokumente/{doc}/slides").json()["total"] == 2
    original = client.get(f"/api/chats/{cid}/dokumente/{doc}/original")
    assert original.content == TWO and original.headers["content-type"].endswith("presentationml.presentation")
    send(client, cid, "Mach eine Präsentation")
    answer = client.get(f"/api/chats/{cid}").json()["messages"][-1]["id"]
    r = client.get(f"/api/chats/{cid}/messages/{answer}/office/pptx", params={"lang": "de"})
    assert r.status_code == 200 and quote(".pptx") in r.headers["content-disposition"]
    package(r.content)
    slides = client.get(f"/api/chats/{cid}/messages/{answer}/office/pptx/slides").json()["slides"]
    assert [s["title"] for s in slides][1:] == ["Plan & Kosten", "Zwei"]
    whole = client.get(f"/api/chats/{cid}/office/pptx/slides", params={"lang": "de"}).json()["slides"]
    assert "Mach eine Präsentation" in [s["title"] for s in whole]


def test_a_presentation_has_a_last_slide(monkeypatch):
    monkeypatch.setattr(pptx_export, "MAX_SLIDES", 20)
    with i18n.use_lang("en"):
        for text in ("## a\n" * 5_000, "## a\n\n" + "word " * 50_000, "## a\n\n" + "- item\n" * 5_000 + "\na|b\n-|-\n1|2",
                     "## a\n\na|b\n-|-\n" + "1|2\n" * 5_000):
            _, slides = made(text)
            assert len(slides) == 20 and slides[-1]["title"].startswith("The rest does not fit: a presentation holds 20 slides"), text[:20]
        assert len(made("## a\n" * 19)[1]) == 20 and made("## a\n" * 19)[1][-1]["title"] == "a"
        chat = {"messages": [{"role": "user", "content": "Q"}, {"role": "assistant", "content": "A"}] * 500}
        slides = pptx_text.slides(pptx_export.chat(chat, "T", datetime(2026, 5, 4)))["slides"]
    assert len(slides) == 20 and [s["title"] for s in slides].count("Q") == 18


def test_lines_that_announce_the_next_one_do_not_wander_on():
    _, slides = made("## a\n\n" + "a line:\n\n" * 400)
    assert len(slides) < 60  # one line for each slide before


def test_a_chart_stands_where_it_was_written_and_only_there():
    block = '```chart\n{"type": "bar", "title": "%s", "labels": ["a"], "series": [{"values": [1]}]}\n```'
    marker = "\ue0f0chart0\ue0f1"
    _, data = pptx_export.answer("## A\n\n" + f"{marker}\n\n" * 50 + block % "Miete" + f"\n\n{marker}\n\n\ue0f0break\ue0f1\n\nchart{'9' * 5_000}", "T")
    files = package(data)
    assert [n for n in files if n.startswith("ppt/charts/chart")] == ["ppt/charts/chart1.xml"]
    assert "break" in "".join(pptx_text.slide_text(s) for s in pptx_text.slides(data)["slides"])


def test_a_line_that_never_ends_does_not_stop_the_server():
    start = time.perf_counter()
    for line in ("~" * 20_000 + "`", "~~~" + "a" * 100_000 + "`", "**Slide 1" + " " * 100_000 + "x**"):
        assert pptx_export.blocks(line)
    assert time.perf_counter() - start < 15


def test_a_table_that_would_fill_the_memory_stays_text_on_the_slides():
    huge = "a|" * 5_000 + "\n" + "-|" * 5_000 + "\n" + "|\n" * 20_000
    assert [b["kind"] for b in pptx_export.blocks(huge)] == ["code"]
