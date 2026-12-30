"""Programs that read a file from outside: how much memory they may take, on every system."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from studio_server import (chat_import, chat_import_api, documents, memory_usage, office_text, office_view, platform_support, pptx_text,
                           workflows)
from studio_server.documents import DocumentError
from test_chat_import import PLAIN, upload
from test_office import LETTER, docx, p, pack, sheet
from test_pptx import TABLE, TWO, deck

MB = 1024**2
GROW = "import time; kept = [b'x' * (16 << 20) for _ in range(40)]; print('grown', flush=True); time.sleep(60)"
# On Windows python.exe of a venv only starts the real one, so there the process limits itself
watched = pytest.mark.skipif(platform_support.IS_WINDOWS, reason="the process limits itself")


@pytest.mark.skipif(platform_support.IS_MACOS, reason="macOS has no such limit: the parent looks")
def test_a_reader_limits_itself():
    code = ("from studio_server import platform_support\n"
            f"print(platform_support.limit_self(60, {512 * MB}))\n"
            f"try:\n    kept = [b'x' * {64 * MB} for _ in range(32)]\n"
            "except MemoryError:\n    print('refused')\n")
    result = subprocess.run([sys.executable, "-IB", "-c", code], capture_output=True, text=True, timeout=60)
    assert result.stdout.split() == ["True", "refused"], result.stderr


def test_which_limit_a_system_has(monkeypatch):
    asked = []
    monkeypatch.setattr(platform_support, "_winapi", lambda: SimpleNamespace(limit_memory=lambda most: asked.append(most) or True))
    with platform_support.simulate_os("windows"):
        assert platform_support.limit_self(60, 5) and asked == [5]

    def refused():
        raise OSError("no")

    monkeypatch.setattr(platform_support, "_winapi", refused)
    with platform_support.simulate_os("windows"):  # the time limit is still there, so the file is read
        assert platform_support.limit_self(60, 5) is False


@watched
def test_the_parent_ends_a_process_that_takes_too_much():
    async def run(most):
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", GROW, stdout=asyncio.subprocess.PIPE)
        try:
            async with memory_usage.held(proc, most):
                line = await asyncio.wait_for(proc.stdout.readline(), 30)
                if line:
                    await asyncio.sleep(3 * memory_usage.LOOK_SECONDS)
                    return proc.returncode
                return await asyncio.wait_for(proc.wait(), 30)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()

    assert asyncio.run(run(200 * MB)) not in (0, None)
    assert asyncio.run(run(4096 * MB)) is None


@watched
def test_the_vision_of_a_mac_ends_when_it_takes_too_much(client, monkeypatch):
    began = time.monotonic()
    with pytest.raises(subprocess.CalledProcessError):
        workflows.output([sys.executable, "-c", GROW], b"", memory=200 * MB)
    assert time.monotonic() - began < 30
    # and the page says that the file is the reason
    monkeypatch.setattr(workflows.platform_support, "IS_MACOS", True)
    whole = workflows.output
    monkeypatch.setattr(workflows, "output", lambda command, data, cancel: whole([sys.executable, "-c", GROW], data, cancel, memory=200 * MB))
    assert client.post("/api/workspace/vision/ocr", content=b"%PDF").status_code == 422


def test_every_reader_is_watched(client, monkeypatch):
    limits = []
    monkeypatch.setattr(memory_usage, "too_much", lambda pid, most: limits.append(most) or True)
    for reading in (documents.extract_isolated("a.docx", LETTER), office_view.sheets_isolated(sheet("<row/>")), pptx_text.slides_isolated(TWO)):
        with pytest.raises(DocumentError) as err:
            asyncio.run(reading)
        assert err.value.status == 422
    assert set(limits) == {documents.EXTRACT_MEMORY}
    limits.clear()
    assert upload(client, [PLAIN])["state"] == "failed"
    assert set(limits) == {chat_import.MEMORY} and chat_import_api.MEMORY == chat_import.MEMORY


# ---- Less to keep in the first place -----------------------------------------------------------
def test_the_text_of_a_pdf_is_not_collected_without_end(monkeypatch):
    import pypdf

    read = []

    class Reader:
        is_encrypted = False

        def __init__(self, *_args, **_more):
            self.pages = [SimpleNamespace(extract_text=lambda n=n: read.append(n) or "x" * 400) for n in range(300)]

    monkeypatch.setattr(pypdf, "PdfReader", Reader)
    monkeypatch.setattr(documents, "MAX_CHARS", 1000)
    pages, total = documents._pdf_pages(b"%PDF-")
    assert len(read) == len(pages) == 3 and total == 300


def test_countless_cell_formats_and_links_of_an_office_file(monkeypatch):
    many = office_text.MAX_FORMATS + 5000
    archive = office_text.Archive(sheet("", styles="<numFmts>" + "".join(f'<numFmt numFmtId="{n}" formatCode="h:mm"/>' for n in range(many))
                                              + "</numFmts><cellXfs>" + '<xf numFmtId="1"/>' * many + "</cellXfs>"))
    assert len(office_text._time_styles(archive, "xl/styles.xml")) == office_text.MAX_FORMATS
    links = "".join(f'<Relationship Id="i{n}" Type="x/y" Target="z"/>' for n in range(many))
    archive = office_text.Archive(pack({"a/_rels/b.xml.rels": f"<Relationships>{links}</Relationships>"}))
    assert len(archive.relations("a/b.xml")) == office_text.MAX_FORMATS
    # the formats behind the limit of a file like this one do no harm
    assert "| 1 |" in office_text.xlsx_text(sheet(f'<row><c s="{many - 1}"><v>1</v></c></row>', styles="<cellXfs>" + "<xf/>" * many + "</cellXfs>"))
    view = office_view.sheets(pack_formats(many))
    assert view["sheets"][0]["rows"]


def pack_formats(many):
    formats = "".join(f'<numFmt numFmtId="{n}" formatCode="0.0"/>' for n in range(200, 200 + many))
    return sheet('<row r="1"><c r="A1" s="1"><v>1</v></c></row>', styles=f'<numFmts>{formats}</numFmts><cellXfs><xf/><xf numFmtId="200"/></cellXfs>')


def test_a_word_table_with_countless_cells_keeps_its_text():
    cells = f"<w:tc>{p('Anfang')}</w:tc>" + "<w:tc/>" * 200_000 + f"<w:tc>{p('Ende')}</w:tc>"
    text = office_text.docx_text(docx(f"<w:tbl><w:tr>{cells}</w:tr></w:tbl>"))
    assert "Anfang" in text and "Ende" in text and text.count("|") < 5000


def test_empty_cells_of_a_slide_count():
    filled = "<a:tc><a:txBody><a:p><a:r><a:t>Posten</a:t></a:r></a:p></a:txBody></a:tc>"
    for empty in ("<a:tc/>" * 400_000, "</a:tr><a:tr>" * 400_000):
        body = f"<p:graphicFrame><a:tbl><a:tr>{filled}{empty}</a:tr></a:tbl></p:graphicFrame>"
        assert pptx_text.slides(deck(TABLE, body))["slides"] == pptx_text.slides(deck(TABLE))["slides"]
