"""Documents in the chat: attach a PDF, Word, Excel, PowerPoint, LibreOffice or text file and extract its text locally.

Flow: the interface uploads the file (`POST /api/dokumente?name=…`, raw body). Studio
extracts the text right away (PDF via pypdf, page by page; DOCX/XLSX via office_text.py; PPTX via pptx_text.py, slide by slide;
ODT/ODS/ODP via open_document.py; DOC via doc_text.py; RTF via rtf_text.py;
everything else as plain text in UTF-8, UTF-16 or Windows-1252) and stores the text in `data/documents/<id>.json` (legacy:
`daten/dokumente/`, 0600) and beside it the unchanged file as `<id>.original`. On sending, the
text moves into the own message (`documents`) and `<id>.json` disappears; the original stays as
long as a chat shows the document (also one in the chats' trash folder). Staged documents that
were never sent are removed after `STAGING_MAX_AGE`.

Of a Word file that is too much for the page (`office_text.fits_in_page`) only the text is kept (`text_only`).

An original without its `<id>.json` was therefore sent, and it is no longer needed when no chat
shows it: `forget` (a chat was deleted for good) and `prune_originals` (at start and hourly).

Qwen sees each document before the question, PDFs with page markers ("=== Page 3 ===",
German: "=== Seite 3 ===") and the request to cite pages as "(p. 3)" / "(S. 3)". The slides of a
presentation count as its pages. The markers follow the UI language.

Limits: long PDFs cost a lot of prefill time (on the M5 about 270–760 tokens/s) and
memory. So a question gets at most `MAX_DOC_CHARS` characters per document and `MAX_MESSAGE_DOC_CHARS`
in all. Of a longer document the whole text stays beside the original as `<id>.whole`, and every question
gets the parts of it that fit (long_documents.py). A scanned PDF without text is refused at first. The chat then offers the text recognition of the
workspace (`workflows.scan_answer`), and `from_scan` makes the document from what that found.

Error texts come from the i18n catalog (`docs.*`); `DocumentError.key` keeps the key, so
a stored reason (knowledge index) can be shown again in another language.
"""

from __future__ import annotations

import asyncio
import bisect
import hashlib
import io
import json
import logging
import os
import re
import secrets
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable, Collection
from urllib.parse import quote

from . import i18n, memory_usage, platform_support, text_encoding
from .i18n import msg
from .office_text import MAX_CHARS, fits_in_page
from .storage import now_iso, read_json, write_json

log = logging.getLogger("studio.documents")

i18n.register({
    "docs.default_name": {"en": "Document", "de": "Dokument"},
    "docs.scan": {
        "en": "This PDF contains no readable text; it is probably a scan. Cloudfree Studio cannot "
              "recognize text in images; attach a PDF with text or copy the text into the message.",
        "de": "In diesem PDF steht kein lesbarer Text, vermutlich ist es ein Scan. Texterkennung kann "
              "Cloudfree Studio nicht; hänge ein PDF mit Text an oder kopiere den Text in die Nachricht.",
    },
    "docs.scan_mac": {
        "en": "This PDF contains no readable text; it is probably a scan. Attach it to a chat: "
              "there, “Read the text now” recognizes the text in its pictures.",
        "de": "In diesem PDF steht kein lesbarer Text, vermutlich ist es ein Scan. Häng es in einem Chat an: "
              "Dort erkennt „Text jetzt lesen“ den Text in seinen Bildern.",
    },
    "docs.scan_pc": {
        "en": "This PDF contains no readable text; it is probably a scan. Attach it to a chat: "
              "there, one click recognizes the text in its pictures. The first time, that downloads the text recognition.",
        "de": "In diesem PDF steht kein lesbarer Text, vermutlich ist es ein Scan. Häng es in einem Chat an: "
              "Dort erkennt ein Klick den Text in seinen Bildern. Beim ersten Mal wird dafür die Texterkennung geladen.",
    },
    "docs.not_pdf": {"en": "This file is called .pdf but is not a PDF.", "de": "Diese Datei heißt .pdf, ist aber kein PDF."},
    "docs.unsupported": {
        "en": "Cloudfree Studio can attach PDF, Word (.docx, .doc), Excel (.xlsx), PowerPoint (.pptx), LibreOffice (.odt, .ods, .odp), "
              "RTF, text, tables (CSV) and code. Another file often works as a PDF: open it in its program and save it as a PDF.",
        "de": "Cloudfree Studio kann PDF, Word (.docx, .doc), Excel (.xlsx), PowerPoint (.pptx), LibreOffice (.odt, .ods, .odp), "
              "RTF, Text, Tabellen (CSV) und Code anhängen. Eine andere Datei geht oft als PDF: Öffne sie in ihrem Programm und "
              "speichere sie als PDF.",
    },
    # What helps with a file of a program people know (SAVE_AS)
    "docs.save_word": {
        "en": "Cloudfree Studio cannot read this kind of Word file. Open it in Word or LibreOffice and save it as .docx or PDF, then it works.",
        "de": "Diese Art von Word-Datei kann Cloudfree Studio nicht lesen. Öffne sie in Word oder LibreOffice und speichere sie als .docx "
              "oder PDF, dann geht es.",
    },
    "docs.save_excel": {
        "en": "Cloudfree Studio cannot read this kind of Excel file. Open it in Excel or LibreOffice and save it as .xlsx, then it works.",
        "de": "Diese Art von Excel-Datei kann Cloudfree Studio nicht lesen. Öffne sie in Excel oder LibreOffice und speichere sie als "
              ".xlsx, dann geht es.",
    },
    "docs.save_powerpoint": {
        "en": "Cloudfree Studio cannot read this kind of PowerPoint file. Open it in PowerPoint or LibreOffice and save it as .pptx or PDF, "
              "then it works.",
        "de": "Diese Art von PowerPoint-Datei kann Cloudfree Studio nicht lesen. Öffne sie in PowerPoint oder LibreOffice und speichere "
              "sie als .pptx oder PDF, dann geht es.",
    },
    "docs.save_open": {
        "en": "Cloudfree Studio cannot read this kind of LibreOffice file. Open it in LibreOffice and save it as .odt, .ods, .odp or PDF, "
              "then it works.",
        "de": "Diese Art von LibreOffice-Datei kann Cloudfree Studio nicht lesen. Öffne sie in LibreOffice und speichere sie als .odt, "
              ".ods, .odp oder PDF, dann geht es.",
    },
    "docs.save_pages": {
        "en": "Cloudfree Studio cannot read files from Pages. Open the file in Pages and export it as Word or PDF, then it works.",
        "de": "Dateien aus Pages kann Cloudfree Studio nicht lesen. Öffne die Datei in Pages und exportiere sie als Word oder PDF, dann "
              "geht es.",
    },
    "docs.save_numbers": {
        "en": "Cloudfree Studio cannot read files from Numbers. Open the file in Numbers and export it as Excel or CSV, then it works.",
        "de": "Dateien aus Numbers kann Cloudfree Studio nicht lesen. Öffne die Datei in Numbers und exportiere sie als Excel oder CSV, "
              "dann geht es.",
    },
    "docs.save_keynote": {
        "en": "Cloudfree Studio cannot read files from Keynote. Open the file in Keynote and export it as PowerPoint or PDF, then it works.",
        "de": "Dateien aus Keynote kann Cloudfree Studio nicht lesen. Öffne die Datei in Keynote und exportiere sie als PowerPoint oder "
              "PDF, dann geht es.",
    },
    "docs.locked": {
        "en": "This file has a password. Save it without a password and attach it again.",
        "de": "Diese Datei hat ein Passwort. Speichere sie ohne Passwort und hänge sie neu an.",
    },
    "docs.office_locked": {
        "en": "This Office file has a password or an old format. Save it as .docx, .xlsx or .pptx without a password "
              "and attach it again.",
        "de": "Diese Office-Datei hat ein Passwort oder ein altes Format. Speichere sie ohne Passwort als .docx, "
              ".xlsx oder .pptx und hänge sie neu an.",
    },
    "docs.broken_office": {
        "en": "The Office file could not be read. Is it damaged?",
        "de": "Die Office-Datei ließ sich nicht lesen. Ist sie beschädigt?",
    },
    "docs.not_text": {"en": "This does not look like a text file.", "de": "Das sieht nicht nach einer Textdatei aus."},
    "docs.no_pypdf": {
        "en": "Studio cannot read PDF files at the moment, because a part of its installation is missing. Run the setup again.",
        "de": "Studio kann gerade keine PDF-Dateien lesen, weil ein Teil seiner Installation fehlt. Führ die Einrichtung noch einmal aus.",
    },
    "docs.password": {
        "en": "The PDF is protected by a password. Save it without a password and attach it again.",
        "de": "Das PDF ist mit einem Passwort geschützt. Speichere es ohne Passwort und hänge es neu an.",
    },
    "docs.broken_pdf": {"en": "The PDF could not be read. Is it damaged?", "de": "Das PDF ließ sich nicht lesen. Ist es beschädigt?"},
    "docs.empty_file": {"en": "The file is empty.", "de": "Die Datei ist leer."},
    "docs.too_big": {"en": "The file is too large (at most {mb} MB).", "de": "Die Datei ist zu groß (höchstens {mb} MB)."},
    "docs.no_text": {"en": "The file contains no text.", "de": "In der Datei steht kein Text."},
    "docs.timeout": {
        "en": "Reading the document took too long. Is the file very large or damaged?",
        "de": "Das Dokument zu lesen hat zu lange gedauert. Ist die Datei sehr groß oder beschädigt?",
    },
    "docs.gone": {
        "en": "An attached document is no longer there. Please attach it again.",
        "de": "Ein angehängtes Dokument ist nicht mehr da. Hänge es bitte neu an.",
    },
    "docs.original_missing": {
        "en": "The original file is not there (anymore). Cloudfree Studio only has its text.",
        "de": "Die Originaldatei ist nicht (mehr) da. Cloudfree Studio hat nur ihren Text.",
    },
    "docs.not_xlsx": {
        "en": "Only Excel and LibreOffice tables (.xlsx, .ods) can be shown as sheets.",
        "de": "Nur Tabellen von Excel und LibreOffice (.xlsx, .ods) lassen sich als Tabellen zeigen.",
    },
    "docs.not_pptx": {
        "en": "Only presentations (.pptx, .odp) can be shown as slides.",
        "de": "Nur Präsentationen (.pptx, .odp) lassen sich als Folien zeigen.",
    },
    "docs.too_many": {"en": "At most {max} documents per message.", "de": "Höchstens {max} Dokumente pro Nachricht."},
    # How Qwen sees a document (model-facing; follows the UI language)
    "docs.prompt.head_pdf_one": {"en": "[Document: {name} · 1 page]", "de": "[Dokument: {name} · 1 Seite]"},
    "docs.prompt.head_pdf": {"en": "[Document: {name} · {total} pages]", "de": "[Dokument: {name} · {total} Seiten]"},
    "docs.prompt.cite_pages": {
        "en": "When you use information from this document, give the page in the form (p. 3).",
        "de": "Nenne bei Angaben aus diesem Dokument die Seite in der Form (S. 3).",
    },
    "docs.prompt.truncated_pdf": {
        "en": "Note: only pages 1–{last} of {total} are included here; the rest is missing because the "
              "document is too long. Say so if the question concerns the rest.",
        "de": "Hinweis: Hier stehen nur die Seiten 1–{last} von {total}; der Rest fehlt, weil das Dokument "
              "zu lang ist. Sag das, wenn die Frage den Rest betrifft.",
    },
    # A document that is too long for one question (long_documents.py)
    "docs.prompt.chosen": {
        "en": "Note: this document is too long to be read at once. Only the parts that fit the question best are here; […] stands for "
              "text that is left out. If the answer is not in them, say that you did not find it in the parts you read, and do not "
              "guess. When the user asks about something else in the document, the parts for that come along.",
        "de": "Hinweis: Dieses Dokument ist zu lang, um es auf einmal zu lesen. Hier stehen nur die Teile, die am besten zur Frage "
              "passen; […] steht für ausgelassenen Text. Steht die Antwort nicht darin, sag, dass du sie in den gelesenen Teilen nicht "
              "gefunden hast, und rate nicht. Fragt der Nutzer nach etwas anderem im Dokument, kommen die Teile dafür mit.",
    },
    "docs.prompt.more": {
        "en": "[More from the document {name}, for this question; […] stands for text that is left out]",
        "de": "[Weiteres aus dem Dokument {name}, für diese Frage; […] steht für ausgelassenen Text]",
    },
    # A presentation: its slides are the pages, so that "(p. 3)" leads to slide 3 in the panel
    "docs.prompt.head_slides_one": {"en": "[Presentation: {name} · 1 slide]", "de": "[Präsentation: {name} · 1 Folie]"},
    "docs.prompt.head_slides": {"en": "[Presentation: {name} · {total} slides]", "de": "[Präsentation: {name} · {total} Folien]"},
    "docs.prompt.cite_slides": {
        "en": "When you use information from this presentation, give the number of the slide in the form (p. 3).",
        "de": "Nenne bei Angaben aus dieser Präsentation die Nummer der Folie in der Form (S. 3).",
    },
    "docs.prompt.truncated_slides": {
        "en": "Note: only slides 1–{last} of {total} are included here; the rest is missing because the "
              "presentation is too long. Say so if the question concerns the rest.",
        "de": "Hinweis: Hier stehen nur die Folien 1–{last} von {total}; der Rest fehlt, weil die Präsentation "
              "zu lang ist. Sag das, wenn die Frage den Rest betrifft.",
    },
    "docs.prompt.slide": {"en": "=== Slide {n} ===", "de": "=== Folie {n} ==="},
    "docs.prompt.empty_slide": {"en": "(no text on this slide)", "de": "(kein Text auf dieser Folie)"},
    "docs.prompt.page": {"en": "=== Page {n} ===", "de": "=== Seite {n} ==="},
    "docs.prompt.empty_page": {"en": "(no text on this page)", "de": "(kein Text auf dieser Seite)"},
    "docs.prompt.end": {"en": "[End of document: {name}]", "de": "[Ende des Dokuments: {name}]"},
    "docs.prompt.head_text": {"en": "[Document: {name}]", "de": "[Dokument: {name}]"},
    "docs.prompt.truncated_text": {
        "en": "Note: the document is too long; only its beginning is included here. Say so if the "
              "question concerns the rest.",
        "de": "Hinweis: Das Dokument ist zu lang; hier steht nur der Anfang. Sag das, wenn die Frage den "
              "Rest betrifft.",
    },
})

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
# Studio does not even read pages beyond this (time and memory while extracting)
MAX_PDF_PAGES = 500
# Text per document in the chat (≈ 19k tokens, on the M5 about 25–70 s of prefill)
MAX_DOC_CHARS = 60_000
# The same limit for text with many digits (tables): it leaves room for the longest answer in a new chat
MAX_DOC_TOKENS = 40_000
# all documents of one message together
MAX_MESSAGE_DOC_CHARS = 90_000
MAX_DOCS_PER_MESSAGE = 5
# rough estimate for German text with the Qwen tokenizer (rather cautious)
CHARS_PER_TOKEN = 3.2
STAGING_MAX_AGE = 24 * 3600.0
# The hourly clean-up leaves younger originals alone
ORPHAN_AGE = 3600.0
ORIGINAL = ".original"
# The whole text of a document that is too long for one question
WHOLE = ".whole"
# So much of it is searched
WHOLE_CHARS = MAX_CHARS
# extraction may take at most this long (broken or malicious PDFs)
EXTRACT_TIMEOUT = 60.0
# memory of the reader; a small file can unpack to many gigabytes of objects
EXTRACT_MEMORY = 2 * 1024**3
NAME_MAX = 120
ID_RE = re.compile(r"^[a-f0-9]{16}$")
# Text files of the chat and of the knowledge index (knowledge.py)
TEXT_EXTENSIONS = {".txt": "txt", ".text": "txt", ".md": "md", ".markdown": "md"}
# Only the chat takes these, as "txt": a shared folder can hold thousands of them.
# The same list is in web/src/components/ChatDocuments.tsx.
CHAT_TEXT_EXTENSIONS = frozenset(
    ".csv .tsv .json .log .xml .yaml .yml .ini .toml .html .htm .css .srt .vtt .py .js .ts .tsx .jsx .java "
    ".c .h .cpp .cs .go .rs .rb .php .swift .kt .sql .sh .ps1 .bat .r".split())
# A table and a presentation of LibreOffice have the kind of their sisters in Office: whatever reads or shows them
# looks into the file (open_document.py), and a chat with one opens in an older Studio too.
OFFICE_EXTENSIONS = {".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx", ".odt": "odt", ".ods": "xlsx", ".odp": "pptx", ".rtf": "rtf",
                     ".doc": "doc"}
# Files of programs people know that Studio cannot read -> what to do with them. The same endings are in
# web/src/lib/readFiles.ts, so that the page asks here instead of refusing them itself.
SAVE_AS = {
    **dict.fromkeys((".dot", ".docm", ".dotx", ".dotm", ".wps", ".wpd"), "docs.save_word"),
    **dict.fromkeys((".xls", ".xlt", ".xlsm", ".xlsb", ".xltx", ".xltm"), "docs.save_excel"),
    **dict.fromkeys((".ppt", ".pps", ".pot", ".pptm", ".ppsx", ".potx"), "docs.save_powerpoint"),
    **dict.fromkeys((".ott", ".ots", ".otp", ".fodt", ".fods", ".fodp", ".sxw", ".sxc", ".sxi"), "docs.save_open"),
    ".pages": "docs.save_pages", ".numbers": "docs.save_numbers", ".key": "docs.save_keynote",
}
# Kinds whose text comes page by page; the slides of a presentation are its pages
PAGED = ("pdf", "pptx")
_MB = MAX_UPLOAD_BYTES // (1024 * 1024)
# German texts (kept for callers that import them); the errors use the catalog
SCAN_HINT = msg("docs.scan", "de")


# Media types of documents, uploaded or made from a chat; every other kind is only a download
DOC_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
_TYPES_BY_NAME = {
    ".odt": "application/vnd.oasis.opendocument.text", ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
}


class DocumentError(Exception):
    """`detail`: text in the current language; `key`: its catalog key (None for foreign text);
    `scan`: the number of pages of a PDF without text."""

    def __init__(self, status: int, detail: str, key: str | None = None, scan: int | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.key = key
        self.scan = scan


def _error(status: int, key: str, *, scan: int | None = None, **values: Any) -> DocumentError:
    return DocumentError(status, msg(key, **values), key, scan)


def default_doc_name(lang: str | None = None) -> str:
    return msg("docs.default_name", lang)


def estimate_tokens(chars: int) -> int:
    return int(chars / CHARS_PER_TOKEN) + 1 if chars > 0 else 0


# The Qwen tokenizer makes every digit a token of its own, and mostly the separator after it too
_DIGITS = re.compile(r"\d\W?")


def text_tokens(text: str) -> int:
    """Like `estimate_tokens`, for a text at hand: a table of numbers has about three times the tokens of prose."""
    single = sum(map(len, _DIGITS.findall(text)))
    return single + estimate_tokens(len(text) - single)


def _start_of(text: str, max_chars: int, max_tokens: int | None) -> str:
    """The beginning of `text` within both limits."""
    cut = text[:max_chars]
    if max_tokens is None or text_tokens(cut) <= max_tokens:
        return cut
    return cut[: bisect.bisect_right(range(len(cut)), max_tokens, key=lambda n: text_tokens(cut[:n])) - 1]


def clean_name(name: str | None) -> str:
    """Only the file name, without path and control characters, at most NAME_MAX characters."""
    raw = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    raw = "".join(ch for ch in raw if unicodedata.category(ch)[0] != "C")
    raw = " ".join(raw.split()).strip(". ")
    if len(raw) > NAME_MAX:
        stem, dot, ext = raw.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            raw = stem[: NAME_MAX - len(ext) - 2].rstrip() + "…." + ext
        else:
            raw = raw[: NAME_MAX - 1] + "…"
    return raw or default_doc_name()


def download_headers(names: tuple[str, str]) -> dict[str, str]:
    """`names`: for old programs only with ASCII, and as it is."""
    ascii_name, utf8_name = names
    return {
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(utf8_name, safe='')}",
        "Cache-Control": "no-store",
    }


def as_download(name: str, kind: str) -> dict[str, Any]:
    """How a person's file is sent: media type and headers of a response that a browser only saves."""
    name = clean_name(name)
    media_type = _TYPES_BY_NAME.get(os.path.splitext(name)[1].lower()) or DOC_TYPES.get(kind, "application/octet-stream")
    return {"media_type": media_type,
            "headers": download_headers((re.sub(r'[^ -~]|["\\%]', "_", name), name))}


def kind_of_name(name: str) -> str | None:
    """The kind of document a file name promises, or None if the chat takes no such file."""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".pdf":
        return "pdf"
    return OFFICE_EXTENSIONS.get(ext) or TEXT_EXTENSIONS.get(ext) or ("txt" if ext in CHAT_TEXT_EXTENSIONS else None)


def _kind(name: str, data: bytes) -> str:
    if data[:1024].lstrip().startswith(b"%PDF-"):
        return "pdf"
    ext = os.path.splitext(name.lower())[1]
    if ext == ".pdf":
        raise _error(422, "docs.not_pdf")
    if ext in TEXT_EXTENSIONS:
        return TEXT_EXTENSIONS[ext]
    if ext in CHAT_TEXT_EXTENSIONS:
        return "txt"
    if ext in (".doc", ".rtf"):  # many old programs wrote RTF under the name .doc, newer ones a .docx
        if data[:64].lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"{\\rtf"):
            return "rtf"
        if data.startswith(b"PK\3\4"):
            return "docx"
    if ext in OFFICE_EXTENSIONS:
        kind = OFFICE_EXTENSIONS[ext]
        if kind != "doc" and data.startswith(b"\xd0\xcf\x11\xe0"):  # an encrypted .docx is an old-style Office file outside
            raise _error(422, "docs.locked" if "EncryptedPackage".encode("utf-16-le") in data else "docs.office_locked")
        return kind
    if ext in SAVE_AS:
        raise _error(415, SAVE_AS[ext])
    raise _error(415, "docs.unsupported")


def clean_text(text: str) -> str:
    """Remove control characters, unify line ends, shorten runs of empty lines."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc")
    lines = [ln.rstrip() for ln in text.split("\n")]
    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip("\n")  # a tab at the start is the empty first cell of a table


def _decode_text(data: bytes, searched: int = 8192) -> str:
    """The text of a file (text_encoding.py).

    `searched`: a NUL byte in this many bytes from the start means that this is no text."""
    try:
        text, encoding = text_encoding.decode(data)
    except ValueError:
        raise _error(422, "docs.not_text") from None
    if "\x00" in (text if encoding.startswith("utf-16") else text[:searched]):
        raise _error(422, "docs.not_text")
    return text


def _pdf_pages(data: bytes) -> tuple[list[str], int]:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:  # pragma: no cover - pypdf is a fixed dependency
        raise _error(500, "docs.no_pypdf") from exc
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception:  # noqa: BLE001 - unknown encryption
                ok = 0
            if not ok:
                raise _error(422, "docs.password")
        total = len(reader.pages)
        pages: list[str] = []
        size = 0
        for i in range(min(total, MAX_PDF_PAGES)):
            if size > MAX_CHARS:  # as with Office files: nobody takes more of one file
                break
            try:
                pages.append(clean_text(reader.pages[i].extract_text() or ""))
            except DocumentError:
                raise
            except Exception:  # noqa: BLE001 - one broken page must not cost the whole document
                log.warning("PDF page %d could not be read", i + 1)
                pages.append("")
            size += len(pages[-1])
        return pages, total
    except DocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise _error(422, "docs.broken_pdf") from exc


def _broken_key(kind: str) -> str:
    return "docs.broken_office" if kind in OFFICE_EXTENSIONS.values() else "docs.broken_pdf"


def _scan_error(pages: int | None = None) -> DocumentError:
    """A scan: the workspace can recognize its text (workflows.py, unless a policy forbids it).
    For the chat, `workflows.scan_answer` offers that at once."""
    from .enterprise import tool_allowed

    if not tool_allowed("vision"):
        return _error(422, "docs.scan", scan=pages)
    return _error(422, "docs.scan_mac" if platform_support.IS_MACOS else "docs.scan_pc", scan=pages)


def _plain_text(kind: str, data: bytes) -> str:
    if kind not in OFFICE_EXTENSIONS.values():
        return _decode_text(data, len(data))  # an installer can be a script with an archive behind it
    from . import doc_text
    from .office_text import OfficeError, docx_text, xlsx_text
    from .open_document import Locked, document_text, is_open_document, table_text
    from .rtf_text import rtf_text

    try:
        if kind == "rtf":
            return rtf_text(data)
        if kind == "odt":
            return document_text(data)
        if kind == "doc":
            return doc_text.doc_text(data)
        if kind == "docx":
            return docx_text(data)
        return table_text(data) if is_open_document(data) else xlsx_text(data)
    except (Locked, doc_text.Locked) as exc:
        raise _error(422, "docs.locked") from exc
    except doc_text.OldWord as exc:
        raise _error(422, "docs.save_word") from exc
    except OfficeError as exc:
        raise _error(422, "docs.broken_office") from exc


def _slides(data: bytes) -> tuple[list[str], int]:
    from .office_text import OfficeError
    from .open_document import Locked
    from .pptx_text import slide_texts

    try:
        texts, total = slide_texts(data)
    except Locked as exc:
        raise _error(422, "docs.locked") from exc
    except OfficeError as exc:
        raise _error(422, "docs.broken_office") from exc
    return [clean_text(text) for text in texts], total


def _token_limit(max_chars: int) -> int | None:
    """Only for the chat: a longer text (knowledge, comparing) never goes to the model as a whole."""
    return MAX_DOC_TOKENS if max_chars <= MAX_DOC_CHARS else None


def _whole_pages(texts: list[str], total: int, max_chars: int) -> dict[str, Any]:
    """What of a PDF is taken: whole pages from the start, up to `max_chars`."""
    all_chars = sum(len(p) for p in texts)
    max_tokens = _token_limit(max_chars)
    pages: list[dict[str, Any]] = []
    used = tokens = 0
    for i, text in enumerate(texts):
        more = text_tokens(text)
        if used + len(text) > max_chars or max_tokens is not None and tokens + more > max_tokens:
            if not pages:  # the first page alone is too long: cut it
                cut = _start_of(text, max_chars, max_tokens)
                pages.append({"n": i + 1, "text": cut})
                used, tokens = len(cut), text_tokens(cut)
            break
        pages.append({"n": i + 1, "text": text})
        used += len(text)
        tokens += more
    return {
        "pages": pages,
        "page_count": len(pages),
        "pages_total": total,
        "chars": used,
        "chars_total": all_chars,
        "truncated": len(pages) < total or used < all_chars,
        "tokens": tokens,
    }


def _whole_lines(text: str, max_chars: int) -> dict[str, Any]:
    """What of a text without pages is taken: the beginning, up to `max_chars`."""
    total_chars = len(text)
    cut = _start_of(text, max_chars, _token_limit(max_chars))
    if len(cut) < total_chars:
        nl = cut.rfind("\n")
        if nl > len(cut) // 2:
            cut = cut[:nl]
        text = cut.rstrip()
    return {
        "pages": [{"n": 1, "text": text}],
        "page_count": None,
        "pages_total": None,
        "chars": len(text),
        "chars_total": total_chars,
        "truncated": len(text) < total_chars,
        "tokens": text_tokens(text),
    }


def cut_to_fit(doc: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
    """(what one question takes of a document read up to `WHOLE_CHARS`, all its pages if that is not everything)."""
    if doc["chars"] <= MAX_DOC_CHARS and doc["tokens"] <= MAX_DOC_TOKENS:
        return doc, None
    pages = doc["pages"]
    if doc["kind"] in PAGED:
        cut = _whole_pages([p["text"] for p in pages], doc["pages_total"], MAX_DOC_CHARS)
    else:
        cut = _whole_lines(pages[0]["text"], MAX_DOC_CHARS)
    # beyond that nothing is searched: Studio reads no more of one file
    end = {"searched": len(pages) if doc["kind"] in PAGED else 0} if doc["truncated"] else {}
    return {**doc, **cut, "chars_total": doc["chars_total"], "truncated": True, "by_question": True, **end}, pages


def from_scan(name: str, data: bytes, text: str, total: int, max_chars: int = MAX_DOC_CHARS) -> dict[str, Any]:
    """Like `extract`, for a scanned PDF with `total` pages. `text`: what the text recognition found,
    with "[3]" on a line of its own before page 3 (vision.swift, onnx_vision_worker.py)."""
    marks: list[re.Match[str]] = []
    for mark in re.finditer(r"(?:\A|\n\n)\[(\d{1,3})\]\n", text):
        # any other number is a line of the page itself, such as a footnote
        if (int(marks[-1][1]) if marks else 0) < int(mark[1]) <= total:
            marks.append(mark)
    texts = [""] * total
    for mark, following in zip(marks, [*marks[1:], None]):
        texts[int(mark[1]) - 1] = clean_text(text[mark.end() : following.start() if following else None])
    if not marks:
        texts[0] = clean_text(text)
    return {
        "name": clean_name(name),
        "kind": "pdf",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        **_whole_pages(texts, total, max_chars),
    }


def extract(name: str, data: bytes, max_chars: int | None = None) -> dict[str, Any]:
    """Text from PDF and Office files and plain text files. Raises DocumentError with a message in the current language.

    `max_chars`: this much text is taken (whole pages from the start). For the chat
    `MAX_DOC_CHARS`, and at most `MAX_DOC_TOKENS`; the index of your folders (knowledge.py) reads more.
    """
    if max_chars is None:
        max_chars = MAX_DOC_CHARS
    if not data:
        raise _error(422, "docs.empty_file")
    if len(data) > MAX_UPLOAD_BYTES:
        raise _error(413, "docs.too_big", mb=_MB)
    name = clean_name(name)
    kind = _kind(name, data)
    doc: dict[str, Any] = {
        "name": name,
        "kind": kind,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    if kind == "pdf":
        raw_pages, total = _pdf_pages(data)
        if sum(len(p) for p in raw_pages) < 10:
            raise _error(422, "docs.scan", scan=total or None)
        doc.update(_whole_pages(raw_pages, total, max_chars))
    elif kind == "pptx":
        slides, total = _slides(data)
        if not any(slides):
            raise _error(422, "docs.no_text")
        doc.update(_whole_pages(slides, total, max_chars))
    else:
        text = clean_text(_plain_text(kind, data))
        if not text:
            raise _error(422, "docs.no_text")
        doc.update(_whole_lines(text, max_chars))
        if kind == "docx" and not fits_in_page(data):
            doc["text_only"] = True
    return doc


# German texts (kept for callers that import them)
TIMEOUT_DETAIL = msg("docs.timeout", "de")
BROKEN_DETAIL = msg("docs.broken_pdf", "de")


async def read_apart(module: str, args: list[str], data: bytes, timeout: float) -> tuple[bytes, int | None]:
    """What `python -m studio_server.<module>` makes of `data`, and its exit code. A process of its own, because a file can
    be made to compute or to grow without end: it goes after `timeout` and above EXTRACT_MEMORY (see `limit_reader`)."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-IB", "-X", "utf8", "-m", f"studio_server.{module}", str(int(timeout) + 5), *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,  # one line per defect, without an end; can quote the document
        **platform_support.no_window_kwargs(),
    )
    try:
        async with memory_usage.held(proc, EXTRACT_MEMORY):
            out, _ = await asyncio.wait_for(proc.communicate(data), timeout)
    except asyncio.TimeoutError:
        raise _error(422, "docs.timeout") from None
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
    return out, proc.returncode


def limit_reader(argv: list[str]) -> None:
    """In the process of `read_apart`, before it reads anything. argv: [prog, seconds, …]"""
    platform_support.limit_self(int(argv[1]), EXTRACT_MEMORY)


async def extract_isolated(
    name: str, data: bytes, timeout: float = EXTRACT_TIMEOUT, max_chars: int | None = None
) -> dict[str, Any]:
    """Like `extract`, but PDF and Office files in a separate process that is killed after `timeout`.

    pypdf can compute for a very long time on broken or huge PDFs, and an Office file is an archive
    that can unpack to a lot. A thread could not be
    cancelled (it would keep a core of the fanless Mac busy); a child process can. The
    result only reaches the staging area after success (caller).
    """
    if not data:
        raise _error(422, "docs.empty_file")
    if len(data) > MAX_UPLOAD_BYTES:
        raise _error(413, "docs.too_big", mb=_MB)
    kind = _kind(clean_name(name), data)
    if kind not in ("pdf", *OFFICE_EXTENSIONS.values()):
        # text is read quickly; a late result is simply discarded
        try:
            return await asyncio.wait_for(asyncio.to_thread(extract, name, data, max_chars), timeout)
        except asyncio.TimeoutError:
            raise _error(422, "docs.timeout") from None
    header = json.dumps({"name": name}).encode("utf-8") + b"\n"
    limit = str(int(max_chars if max_chars is not None else MAX_DOC_CHARS))
    out, code = await read_apart("documents", [limit, i18n.current_lang()], header + data, timeout)
    try:
        result = json.loads(out.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        log.warning("Document reader ended without a result (code %s)", code)
        raise _error(422, _broken_key(kind)) from None
    if isinstance(result, dict) and isinstance(result.get("error"), dict):
        e = result["error"]
        key = e.get("key") if isinstance(e.get("key"), str) and i18n.has(e["key"]) else None
        if key == "docs.scan":
            raise _scan_error(e.get("scan"))
        if not e.get("detail"):
            raise _error(int(e.get("status") or 422), _broken_key(kind))
        raise DocumentError(int(e.get("status") or 422), str(e["detail"]), key)
    doc = result.get("doc") if isinstance(result, dict) else None
    if not isinstance(doc, dict) or not isinstance(doc.get("pages"), list):
        raise _error(422, _broken_key(kind))
    return doc


def _child_main(argv: list[str]) -> int:
    """Child process: one header line (JSON with the name), then the file on stdin; JSON on stdout.

    argv: [prog, cpu_limit, max_chars, lang]. Messages use `lang` (the caller's language).
    """
    limit_reader(argv)
    raw = sys.stdin.buffer.read()
    head, _, data = raw.partition(b"\n")
    name = ""
    with i18n.use_lang(argv[3]):
        try:
            name = str(json.loads(head.decode("utf-8")).get("name") or "")
            max_chars = int(argv[2])
            doc = extract(name, data, max(1, max_chars))
            payload: dict[str, Any] = {"doc": doc}
        except DocumentError as exc:
            payload = {"error": {"status": exc.status, "detail": exc.detail, "key": exc.key, "scan": exc.scan}}
        except Exception:  # noqa: BLE001
            key = _broken_key(OFFICE_EXTENSIONS.get(os.path.splitext(name.lower())[1], ""))
            payload = {"error": {"status": 422, "detail": msg(key), "key": key}}
    # Bytes, not text: with -I the child ignores PYTHONUTF8, and on Windows a text stdout
    # would use the ANSI code page while the parent decodes UTF-8.
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


def public(doc: dict[str, Any], original: bool = False) -> dict[str, Any]:
    """For the interface: everything except the page texts, plus a short beginning.

    `original`: the file itself is there (`DocumentStore.has_original`)."""
    out = {k: v for k, v in doc.items() if k not in ("pages", "sha256")}
    first = next((p.get("text") or "" for p in doc.get("pages") or [] if p.get("text")), "")
    out["preview"] = " ".join(first.split())[:200]
    out["original"] = original
    return out


def render_for_prompt(doc: dict[str, Any]) -> str:
    """How Qwen sees a document: with page markers and the request to cite pages (UI language)."""
    name = doc.get("name") or default_doc_name()
    pages = doc.get("pages") or []
    if doc.get("kind") in PAGED:
        total = doc.get("pages_total") or len(pages)
        slides = doc["kind"] == "pptx"
        head_key = "docs.prompt.head_slides" if slides else "docs.prompt.head_pdf"
        head = [msg(head_key + "_one" if total == 1 else head_key, name=name, total=str(total)),
                msg("docs.prompt.cite_slides" if slides else "docs.prompt.cite_pages")]
        if doc.get("by_question"):
            head.append(msg("docs.prompt.chosen"))
        elif doc.get("truncated") and pages:
            head.append(msg("docs.prompt.truncated_slides" if slides else "docs.prompt.truncated_pdf",
                            last=str(pages[-1]["n"]), total=str(total)))
        return "\n".join([*head, *_render_pages(pages, slides), msg("docs.prompt.end", name=name)])
    text = pages[0].get("text", "") if pages else ""
    head = [msg("docs.prompt.head_text", name=name)]
    if doc.get("truncated"):
        head.append(msg("docs.prompt.chosen" if doc.get("by_question") else "docs.prompt.truncated_text"))
    return "\n".join([*head, text, msg("docs.prompt.end", name=name)])


def _render_pages(pages: list[dict[str, Any]], slides: bool) -> list[str]:
    body = []
    for p in pages:
        body.append(msg("docs.prompt.slide" if slides else "docs.prompt.page", n=str(p["n"])))
        body.append(p.get("text") or msg("docs.prompt.empty_slide" if slides else "docs.prompt.empty_page"))
    return body


def render_parts(found: Any) -> str:
    """More parts of long documents from earlier in the chat, for this question (`document_parts`, long_documents.py)."""
    out = []
    for part in found if isinstance(found, list) else []:
        if not isinstance(part, dict) or not part.get("pages"):
            continue
        name, kind = part.get("name") or default_doc_name(), part.get("kind")
        body = _render_pages(part["pages"], kind == "pptx") if kind in PAGED else [str(part["pages"][0].get("text") or "")]
        out.append("\n".join([msg("docs.prompt.more", name=name), *body, msg("docs.prompt.end", name=name)]))
    return "\n\n".join(out)


def message_text(message: dict[str, Any]) -> str:
    """Content of a message for Qwen: attached documents before the question."""
    content = message.get("content") or ""
    docs = message.get("documents") or []
    found = message.get("wissen") or []
    skill = message.get("skill")
    chats = message.get("chat_sources")
    more = message.get("document_parts")
    from .talk import style

    spoken = style(message)
    if (not docs and not more and not found and not skill and not chats and not spoken and not message.get("research")) \
            or message.get("role") != "user":
        return content
    parts = [render_for_prompt(d) for d in docs if isinstance(d, dict)]
    parts += filter(None, [render_parts(more)])
    if chats:
        # earlier chats chosen with @
        from .chat_sources import render_chats

        parts += filter(None, [render_chats(chats)])
    if found:
        # passages from your folders (knowledge.py), with sources [W1], [W2] …
        from .knowledge import render_passages

        block = render_passages(found)
        if block:
            parts.append(block)
    if message.get("research"):
        from .research import render

        parts += filter(None, [render(message)])
    if skill:
        from .skills import by_hand

        parts.append(by_hand(skill))
    if spoken:
        parts.append(spoken)
    return "\n\n".join([*parts, content]) if parts else content


def prompt_tokens(docs: list[dict[str, Any]]) -> int:
    return sum(text_tokens(render_for_prompt(d)) for d in docs)


class DocumentStore:
    """Uploaded documents not sent yet (text), and the original files of these and of sent ones."""

    def __init__(self, directory: Path) -> None:
        self.dir = directory

    def _path(self, doc_id: str, suffix: str = ".json") -> Path | None:
        if not ID_RE.match(doc_id or ""):
            return None
        return self.dir / f"{doc_id}{suffix}"

    def add(self, name: str, data: bytes) -> dict[str, Any]:
        return self.save(extract(name, data, WHOLE_CHARS), data)

    def save(self, extracted: dict[str, Any], data: bytes | None = None) -> dict[str, Any]:
        """Store a document extracted up to `WHOLE_CHARS` and its file `data` (both 0600), return it with its id, cut to what one
        question takes. Of a `text_only` document the file is not kept.

        The file and the whole text come last: without `<id>.json` they always mean "sent". Nobody knows the
        id before all are complete."""
        cut, whole = cut_to_fit(extracted)
        doc = {"id": secrets.token_hex(8), "created_at": now_iso(), **cut}
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self._path(doc["id"])
        assert path is not None
        write_json(path, doc, mode=0o600)
        original = path.with_suffix(ORIGINAL)
        try:
            if whole is not None:
                self.keep_whole(doc["id"], whole)
            if data is not None and not doc.get("text_only"):
                fd = os.open(original, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
        except BaseException:  # full disk: none of them stays
            for made in (original, path.with_suffix(WHOLE), path):
                made.unlink(missing_ok=True)
            raise
        return doc

    def keep_whole(self, doc_id: str, pages: list[dict[str, Any]]) -> None:
        path = self._path(doc_id, WHOLE)
        if path is not None:
            write_json(path, {"pages": pages}, mode=0o600)

    def whole(self, doc_id: Any) -> list[dict[str, Any]] | None:
        """All pages of a document that is too long for one question; None for any other."""
        path = self._path(str(doc_id or ""), WHOLE)
        data = read_json(path) if path is not None and path.is_file() else None
        pages = data.get("pages") if isinstance(data, dict) else None
        if not isinstance(pages, list):
            return None
        return [p for p in pages if isinstance(p, dict) and isinstance(p.get("n"), int) and isinstance(p.get("text"), str)] or None

    def get(self, doc_id: str) -> dict[str, Any] | None:
        path = self._path(doc_id)
        if path is None:
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("id") != doc_id or not isinstance(data.get("pages"), list):
            return None
        return data

    def take(self, ids: list[str]) -> list[dict[str, Any]]:
        """Take the documents for a message (order kept, duplicates dropped)."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for doc_id in ids:
            if doc_id in seen:
                continue
            seen.add(doc_id)
            doc = self.get(doc_id)
            if doc is None:
                raise _error(404, "docs.gone")
            out.append(doc)
        if len(out) > MAX_DOCS_PER_MESSAGE:
            raise _error(422, "docs.too_many", max=MAX_DOCS_PER_MESSAGE)
        return out

    def has_original(self, doc_id: Any) -> bool:
        return self.original(str(doc_id or "")) is not None

    def original(self, doc_id: str) -> Path | None:
        path = self._path(doc_id, ORIGINAL)
        return path if path is not None and path.is_file() else None

    def read_original(self, doc_id: str) -> bytes:
        """The uploaded file, unchanged. 404 for documents from before Studio kept it."""
        path = self._path(doc_id, ORIGINAL)
        try:
            if path is not None:
                return path.read_bytes()
        except FileNotFoundError:
            pass
        raise _error(404, "docs.original_missing")

    def sent(self, now: float | None = None, min_age: float = 0.0) -> set[str]:
        """Ids of the files (at least `min_age` old) whose document is not staged any more."""
        now = time.time() if now is None else now
        ids = set()
        for path in [p for suffix in (ORIGINAL, WHOLE) for p in self.dir.glob(f"*{suffix}")]:
            try:
                if ID_RE.match(path.stem) and not path.with_suffix(".json").exists() and now - path.stat().st_mtime >= min_age:
                    ids.add(path.stem)
            except OSError:
                continue
        return ids

    def forget(self, ids: Collection[str]) -> int:
        """Remove the originals and whole texts no chat shows. Those of staged documents stay."""
        removed = 0
        for doc_id in ids:
            staged = self._path(doc_id)
            if staged is None or staged.exists():
                continue
            files = [p for p in (staged.with_suffix(ORIGINAL), staged.with_suffix(WHOLE)) if p.is_file()]
            for path in files:
                path.unlink(missing_ok=True)
            removed += bool(files)
        return removed

    def prune_originals(self, in_use: Callable[[], set[str]], now: float | None = None, min_age: float = ORPHAN_AGE) -> int:
        """Remove originals of sent documents that no chat shows any more. `in_use` reads the chats, after
        this looked for the originals: a document sent in between is staged for the one or shown for the other."""
        ids = self.sent(now, min_age)
        return self.forget(ids - in_use()) if ids else 0

    def discard(self, doc_id: str) -> bool:
        """Sent, or taken off the message: not staged any more. The original stays (`forget`)."""
        path = self._path(doc_id)
        if path is None:
            return False
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    def prune(self, max_age: float = STAGING_MAX_AGE, now: float | None = None, keep: Collection[str] = ()) -> int:
        """Remove staged documents never sent after a while, except `keep`. Their originals: `prune_originals`."""
        now = time.time() if now is None else now
        removed = 0
        if not self.dir.is_dir():
            return 0
        for path in self.dir.glob("*.json"):
            if not ID_RE.match(path.stem) or path.stem in keep:
                continue
            try:
                if now - path.stat().st_mtime > max_age:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        return removed


def find_in_chat(chat: dict[str, Any], doc_id: str) -> dict[str, Any] | None:
    for m in chat.get("messages") or []:
        for d in m.get("documents") or []:
            if isinstance(d, dict) and d.get("id") == doc_id:
                return d
    return None


def public_message(message: dict[str, Any], has_original: Callable[[Any], bool]) -> dict[str, Any]:
    chats = message.get("chat_sources")
    if chats:  # the page shows which chats, never their text
        message = {**message, "chat_sources": [{k: v for k, v in c.items() if k != "text"} for c in chats if isinstance(c, dict)]}
    parts = message.get("document_parts")
    if parts:
        message = {**message, "document_parts": [
            {**{k: v for k, v in p.items() if k != "pages"}, "original": has_original(p.get("id"))} for p in parts if isinstance(p, dict)]}
    docs = message.get("documents")
    if not docs:
        return message
    return {**message, "documents": [public(d, has_original(d.get("id"))) for d in docs if isinstance(d, dict)]}


if __name__ == "__main__":
    raise SystemExit(_child_main(sys.argv))
