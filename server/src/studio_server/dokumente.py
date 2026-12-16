"""Dokumente im Chat: PDF, TXT oder MD anhängen, den Text lokal herausziehen.

Ablauf: Die Oberfläche lädt die Datei hoch (`POST /api/dokumente?name=…`, roher Body).
Studio zieht den Text sofort heraus (PDF über pypdf, Seite für Seite; TXT/MD als
UTF-8 oder Windows-1252) und legt nur den Text in `daten/dokumente/<id>.json` ab
(0600). Die Datei selbst wird nicht gespeichert. Beim Senden wandert der Text in die
eigene Nachricht (`documents`), die Ablage verschwindet. Nicht gesendete Ablagen
räumt Studio nach `STAGING_MAX_AGE` weg.

Für Qwen steht jedes Dokument vor der Frage, PDFs mit Seitenmarken
(„=== Seite 3 ===“) und der Bitte, Seiten als „(S. 3)“ zu nennen.

Grenzen: Lange PDFs kosten viel Vorrechenzeit (Prefill, auf dem M5 etwa 270–760
Token/s) und Speicher. Deshalb übernimmt Studio höchstens `MAX_DOC_CHARS` Zeichen je
Dokument (ganze Seiten, ab dem Anfang) und `MAX_MESSAGE_DOC_CHARS` je Nachricht und
sagt sichtbar, welche Seiten fehlen. Gescannte PDFs ohne Text werden abgelehnt
(Texterkennung gibt es nicht).
"""

from __future__ import annotations

import asyncio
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
from typing import Any

from .storage import now_iso, write_json

log = logging.getLogger("studio.dokumente")

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
# Seiten darüber hinaus liest Studio gar nicht erst (Zeit und Speicher beim Herausziehen)
MAX_PDF_PAGES = 500
# Text je Dokument im Chat (≈ 19k Token, auf dem M5 etwa 25–70 s Vorrechnen)
MAX_DOC_CHARS = 60_000
# alle Dokumente einer Nachricht zusammen
MAX_MESSAGE_DOC_CHARS = 90_000
MAX_DOCS_PER_MESSAGE = 5
# grobe Schätzung für deutschen Text mit dem Qwen-Tokenizer (eher vorsichtig)
CHARS_PER_TOKEN = 3.2
STAGING_MAX_AGE = 24 * 3600.0
# höchstens so lange darf das Herausziehen dauern (kaputte oder bösartige PDFs)
EXTRACT_TIMEOUT = 60.0
NAME_MAX = 120
ID_RE = re.compile(r"^[a-f0-9]{16}$")
TEXT_EXTENSIONS = {".txt": "txt", ".text": "txt", ".md": "md", ".markdown": "md"}
SCAN_HINT = (
    "In diesem PDF steht kein lesbarer Text, vermutlich ist es ein Scan. "
    "Texterkennung kann Cloudfree Studio nicht; hänge eine PDF mit Text an oder kopiere den Text in die Nachricht."
)


class DocumentError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def estimate_tokens(chars: int) -> int:
    return int(chars / CHARS_PER_TOKEN) + 1 if chars > 0 else 0


def clean_name(name: str | None) -> str:
    """Nur der Dateiname, ohne Pfad und Steuerzeichen, höchstens NAME_MAX Zeichen."""
    raw = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    raw = "".join(ch for ch in raw if unicodedata.category(ch)[0] != "C")
    raw = " ".join(raw.split()).strip(". ")
    if len(raw) > NAME_MAX:
        stem, dot, ext = raw.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            raw = stem[: NAME_MAX - len(ext) - 2].rstrip() + "…." + ext
        else:
            raw = raw[: NAME_MAX - 1] + "…"
    return raw or "Dokument"


def _kind(name: str, data: bytes) -> str:
    if data[:1024].lstrip().startswith(b"%PDF-"):
        return "pdf"
    ext = os.path.splitext(name.lower())[1]
    if ext == ".pdf":
        raise DocumentError(422, "Diese Datei heißt .pdf, ist aber kein PDF.")
    if ext in TEXT_EXTENSIONS:
        return TEXT_EXTENSIONS[ext]
    raise DocumentError(415, "Cloudfree Studio kann PDF, TXT und Markdown (.md) anhängen. Andere Formate gehen nicht.")


def clean_text(text: str) -> str:
    """Steuerzeichen raus, Zeilenenden vereinheitlichen, Leerzeilen-Läufe kürzen."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc")
    lines = [ln.rstrip() for ln in text.split("\n")]
    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def _decode_text(data: bytes) -> str:
    if b"\x00" in data[:8192]:
        raise DocumentError(422, "Das sieht nicht nach einer Textdatei aus.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _pdf_pages(data: bytes) -> tuple[list[str], int]:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:  # pragma: no cover - pypdf ist eine feste Abhängigkeit
        raise DocumentError(500, "PDF-Unterstützung fehlt (pypdf).") from exc
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception:  # noqa: BLE001 - unbekannte Verschlüsselung
                ok = 0
            if not ok:
                raise DocumentError(422, "Das PDF ist mit einem Passwort geschützt. Speichere es ohne Passwort und hänge es neu an.")
        total = len(reader.pages)
        pages: list[str] = []
        for i in range(min(total, MAX_PDF_PAGES)):
            try:
                pages.append(clean_text(reader.pages[i].extract_text() or ""))
            except DocumentError:
                raise
            except Exception:  # noqa: BLE001 - eine kaputte Seite soll nicht das ganze Dokument kosten
                log.warning("PDF-Seite %d ließ sich nicht lesen", i + 1)
                pages.append("")
        return pages, total
    except DocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise DocumentError(422, "Das PDF ließ sich nicht lesen. Ist es beschädigt?") from exc


def extract(name: str, data: bytes, max_chars: int | None = None) -> dict[str, Any]:
    """Text aus PDF/TXT/MD. Wirft DocumentError mit deutscher Meldung.

    `max_chars`: so viel Text übernimmt Studio (ganze Seiten ab dem Anfang). Für den Chat
    `MAX_DOC_CHARS`; der Index deiner Ordner (wissen.py) liest mehr.
    """
    if max_chars is None:
        max_chars = MAX_DOC_CHARS
    if not data:
        raise DocumentError(422, "Die Datei ist leer.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise DocumentError(413, f"Die Datei ist zu groß (höchstens {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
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
        all_chars = sum(len(p) for p in raw_pages)
        if all_chars < 10:
            raise DocumentError(422, SCAN_HINT)
        pages: list[dict[str, Any]] = []
        used = 0
        for i, text in enumerate(raw_pages):
            if used + len(text) > max_chars:
                if not pages:  # schon die erste Seite ist zu lang: anschneiden
                    cut = text[:max_chars]
                    pages.append({"n": i + 1, "text": cut})
                    used += len(cut)
                break
            pages.append({"n": i + 1, "text": text})
            used += len(text)
        doc.update(
            pages=pages,
            page_count=len(pages),
            pages_total=total,
            chars=used,
            chars_total=all_chars,
            truncated=len(pages) < total or used < all_chars,
        )
    else:
        text = clean_text(_decode_text(data))
        if not text:
            raise DocumentError(422, "In der Datei steht kein Text.")
        total_chars = len(text)
        if total_chars > max_chars:
            cut = text[:max_chars]
            nl = cut.rfind("\n")
            if nl > max_chars // 2:
                cut = cut[:nl]
            text = cut.rstrip()
        doc.update(
            pages=[{"n": 1, "text": text}],
            page_count=None,
            pages_total=None,
            chars=len(text),
            chars_total=total_chars,
            truncated=len(text) < total_chars,
        )
    doc["tokens"] = estimate_tokens(doc["chars"])
    return doc


TIMEOUT_DETAIL = "Das Dokument zu lesen hat zu lange gedauert. Ist das PDF sehr groß oder beschädigt?"
BROKEN_DETAIL = "Das PDF ließ sich nicht lesen. Ist es beschädigt?"


async def extract_isolated(
    name: str, data: bytes, timeout: float = EXTRACT_TIMEOUT, max_chars: int | None = None
) -> dict[str, Any]:
    """Wie `extract`, aber PDFs in einem eigenen Prozess, der nach `timeout` beendet wird.

    pypdf kann an kaputten oder riesigen PDFs sehr lange rechnen. Ein Thread ließe sich
    nicht abbrechen (er hielte einen Kern des lüfterlosen Mac weiter beschäftigt); ein
    Kindprozess schon. Das Ergebnis landet erst nach Erfolg in der Ablage (Aufrufer).
    """
    if not data:
        raise DocumentError(422, "Die Datei ist leer.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise DocumentError(413, f"Die Datei ist zu groß (höchstens {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
    if _kind(clean_name(name), data) != "pdf":
        # Text ist schnell gelesen; ein spätes Ergebnis wird einfach verworfen
        try:
            return await asyncio.wait_for(asyncio.to_thread(extract, name, data, max_chars), timeout)
        except asyncio.TimeoutError:
            raise DocumentError(422, TIMEOUT_DETAIL) from None
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-m",
        "studio_server.dokumente",
        str(int(timeout) + 5),
        str(int(max_chars if max_chars is not None else MAX_DOC_CHARS)),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        header = json.dumps({"name": name}).encode("utf-8") + b"\n"
        try:
            out, err = await asyncio.wait_for(proc.communicate(header + data), timeout)
        except asyncio.TimeoutError:
            raise DocumentError(422, TIMEOUT_DETAIL) from None
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
    try:
        result = json.loads(out.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        tail = err.decode("utf-8", errors="replace")[-400:].strip()
        log.warning("PDF-Leser beendet ohne Ergebnis (Code %s): %s", proc.returncode, tail)
        raise DocumentError(422, BROKEN_DETAIL) from None
    if isinstance(result, dict) and isinstance(result.get("error"), dict):
        e = result["error"]
        raise DocumentError(int(e.get("status") or 422), str(e.get("detail") or BROKEN_DETAIL))
    doc = result.get("doc") if isinstance(result, dict) else None
    if not isinstance(doc, dict) or not isinstance(doc.get("pages"), list):
        raise DocumentError(422, BROKEN_DETAIL)
    return doc


def _child_main(argv: list[str]) -> int:
    """Kindprozess: eine Kopfzeile (JSON mit dem Namen), dann die Datei auf stdin; JSON auf stdout."""
    try:
        import resource

        limit = int(argv[1]) if len(argv) > 1 else int(EXTRACT_TIMEOUT) + 5
        resource.setrlimit(resource.RLIMIT_CPU, (limit, limit + 5))
    except (ImportError, ValueError, OSError):
        pass
    raw = sys.stdin.buffer.read()
    head, _, data = raw.partition(b"\n")
    try:
        name = str(json.loads(head.decode("utf-8")).get("name") or "")
        max_chars = int(argv[2]) if len(argv) > 2 else MAX_DOC_CHARS
        doc = extract(name, data, max(1, max_chars))
        payload: dict[str, Any] = {"doc": doc}
    except DocumentError as exc:
        payload = {"error": {"status": exc.status, "detail": exc.detail}}
    except Exception:  # noqa: BLE001
        payload = {"error": {"status": 422, "detail": BROKEN_DETAIL}}
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.flush()
    return 0


def public(doc: dict[str, Any]) -> dict[str, Any]:
    """Für die Oberfläche: alles außer dem Text der Seiten, dazu ein kurzer Anfang."""
    out = {k: v for k, v in doc.items() if k not in ("pages", "sha256")}
    first = next((p.get("text") or "" for p in doc.get("pages") or [] if p.get("text")), "")
    out["preview"] = " ".join(first.split())[:200]
    return out


def render_for_prompt(doc: dict[str, Any]) -> str:
    """So sieht Qwen ein Dokument: mit Seitenmarken und der Bitte, Seiten zu nennen."""
    name = doc.get("name") or "Dokument"
    pages = doc.get("pages") or []
    if doc.get("kind") == "pdf":
        total = doc.get("pages_total") or len(pages)
        head = [f"[Dokument: {name} · {total} {'Seite' if total == 1 else 'Seiten'}]"]
        head.append("Nenne bei Angaben aus diesem Dokument die Seite in der Form (S. 3).")
        if doc.get("truncated") and pages:
            head.append(
                f"Hinweis: Hier stehen nur die Seiten 1–{pages[-1]['n']} von {total}; "
                "der Rest fehlt, weil das Dokument zu lang ist. Sag das, wenn die Frage den Rest betrifft."
            )
        body = []
        for p in pages:
            body.append(f"=== Seite {p['n']} ===")
            body.append(p.get("text") or "(kein Text auf dieser Seite)")
        return "\n".join([*head, *body, f"[Ende des Dokuments: {name}]"])
    text = pages[0].get("text", "") if pages else ""
    head = [f"[Dokument: {name}]"]
    if doc.get("truncated"):
        head.append("Hinweis: Das Dokument ist zu lang; hier steht nur der Anfang. Sag das, wenn die Frage den Rest betrifft.")
    return "\n".join([*head, text, f"[Ende des Dokuments: {name}]"])


def message_text(message: dict[str, Any]) -> str:
    """Inhalt einer Nachricht für Qwen: angehängte Dokumente vor der Frage."""
    content = message.get("content") or ""
    docs = message.get("documents") or []
    found = message.get("wissen") or []
    if (not docs and not found) or message.get("role") != "user":
        return content
    parts = [render_for_prompt(d) for d in docs if isinstance(d, dict)]
    if found:
        # Fundstellen aus deinen Ordnern (wissen.py), mit Quellen [W1], [W2] …
        from .wissen import render_passages

        block = render_passages(found)
        if block:
            parts.append(block)
    return "\n\n".join([*parts, content]) if parts else content


def prompt_chars(docs: list[dict[str, Any]]) -> int:
    return sum(len(render_for_prompt(d)) for d in docs)


class DocumentStore:
    """Ablage für hochgeladene, noch nicht gesendete Dokumente (nur der Text)."""

    def __init__(self, directory: Path) -> None:
        self.dir = directory

    def _path(self, doc_id: str) -> Path | None:
        if not ID_RE.match(doc_id or ""):
            return None
        return self.dir / f"{doc_id}.json"

    def add(self, name: str, data: bytes) -> dict[str, Any]:
        return self.save(extract(name, data))

    def save(self, extracted: dict[str, Any]) -> dict[str, Any]:
        """Ein fertig gelesenes Dokument ablegen (0600) und mit Kennung zurückgeben."""
        doc = {"id": secrets.token_hex(8), "created_at": now_iso(), **extracted}
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self._path(doc["id"])
        assert path is not None
        write_json(path, doc, mode=0o600)
        return doc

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
        """Dokumente für eine Nachricht holen (Reihenfolge bleibt, doppelte fallen weg)."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for doc_id in ids:
            if doc_id in seen:
                continue
            seen.add(doc_id)
            doc = self.get(doc_id)
            if doc is None:
                raise DocumentError(404, "Ein angehängtes Dokument ist nicht mehr da. Hänge es bitte neu an.")
            out.append(doc)
        if len(out) > MAX_DOCS_PER_MESSAGE:
            raise DocumentError(422, f"Höchstens {MAX_DOCS_PER_MESSAGE} Dokumente pro Nachricht.")
        total = sum(int(d.get("chars") or 0) for d in out)
        if total > MAX_MESSAGE_DOC_CHARS:
            raise DocumentError(
                422,
                f"Zusammen sind die Dokumente zu lang (≈ {estimate_tokens(total) // 1000}k Token, "
                f"höchstens ≈ {estimate_tokens(MAX_MESSAGE_DOC_CHARS) // 1000}k). Schicke sie einzeln.",
            )
        return out

    def discard(self, doc_id: str) -> bool:
        path = self._path(doc_id)
        if path is None:
            return False
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    def prune(self, max_age: float = STAGING_MAX_AGE, now: float | None = None) -> int:
        """Nie gesendete Ablagen nach einer Weile entfernen (nur Text, das Original liegt beim Nutzer)."""
        now = time.time() if now is None else now
        removed = 0
        if not self.dir.is_dir():
            return 0
        for path in self.dir.glob("*.json"):
            if not ID_RE.match(path.stem):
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


def public_message(message: dict[str, Any]) -> dict[str, Any]:
    docs = message.get("documents")
    if not docs:
        return message
    return {**message, "documents": [public(d) for d in docs if isinstance(d, dict)]}


if __name__ == "__main__":
    raise SystemExit(_child_main(sys.argv))
