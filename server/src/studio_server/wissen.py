"""Wissen aus deinen Ordnern: Antworten mit Fundstellen aus eigenen Dateien (RAG), ganz lokal.

- Nur Ordner, die du in den Einstellungen ausdrücklich freigibst (`daten/wissen/ordner.json`),
  und nur unterhalb deines Benutzerordners. Studios eigene Daten (`daten/`, `medien/`,
  `modelle/`, `engine/`) bleiben immer draußen, ebenso versteckte Ordner und Verknüpfungen.
- Gelesen werden PDF (Text, kein Scan), TXT und Markdown. PDFs liest wie im Chat ein
  eigener Prozess mit Zeitlimit (`dokumente.extract_isolated`).
- Der Text wird in Abschnitte von etwa `CHUNK_TARGET` Zeichen geteilt (PDF mit Seite, Text
  mit Zeile) und mit Qwen3-Embedding-0.6B (8 bit, eigener Prozess, ~2,4 GB; Labor
  16.12.2026: 6/6 deutsche Fragen auf Platz 1) zu Vektoren. Der Index liegt in
  `daten/wissen/index/` (je Datei eine .json mit den Abschnitten und eine .npy, 0600).
- Indiziert wird nur im Leerlauf (`leerlauf.py`), Datei für Datei; geänderte Dateien
  (Größe oder Änderungszeit) kommen neu dran, gelöschte fallen heraus.
- Im Chat sucht Studio zur Frage die besten Abschnitte (Kosinus, mindestens `MIN_SCORE`)
  und stellt sie als „[W1] Datei, S. 3“ vor die Frage. Qwen nennt sie als [W1] …; die
  Oberfläche zeigt die Fundstellen unter der Frage.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
import secrets
import stat as stat_mod
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Awaitable, Callable

from .dokumente import (
    EXTRACT_TIMEOUT,
    MAX_UPLOAD_BYTES as PDF_MAX_BYTES,
    TEXT_EXTENSIONS,
    DocumentError,
    _decode_text,
    clean_text,
    extract_isolated,
)
from .helfer import LOAD_TIMEOUT, HelperError, HelperService, SubprocessHelper
from .leerlauf import POLL_SECONDS, IdleGate, Waker, watch
from .storage import now_iso, read_json, write_json

log = logging.getLogger("studio.wissen")

EMBED_MODEL_FOLDER = "Qwen3-Embedding-0.6B-8bit"
EMBED_NAME = "Qwen3 Embedding 0.6B"
# Labor: Footprint 2,4 GB bei Stapeln von 16 × 512 Token; plus Reserve
EMBED_MEMORY_BYTES = int(3.5 * 1024**3)
EMBED_IDLE_SECONDS = 120.0
EMBED_TIMEOUT = 120.0
EMBED_BATCH = 16

SUFFIXES = {".pdf": "pdf", **TEXT_EXTENSIONS}
TEXT_MAX_BYTES = 5 * 1024 * 1024
# So viel Text je Datei kommt in den Index (≈ 300k Token, auf dem M5 etwa 40 s)
FILE_MAX_CHARS = 1_000_000
MAX_FILES_PER_FOLDER = 5000
MAX_FOLDERS = 20
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "site-packages", "Library", "Photos Library.photoslibrary"}
CHUNK_TARGET = 900
CHUNK_MAX = 1400
CHUNK_OVERLAP = 150
TOP_K = 6
# Labor: Treffer lagen bei 0,56–0,79; darunter ist es meist Rauschen (Wert nicht an echten Ordnern gemessen)
# Smoke-Test 16.12. mit dem echten Modell: passende Stelle 0,57, eine unpassende Frage
# („Was steht auf dem Schild?“ zu Notizen über die Wohnung) traf noch mit 0,36. Labor: 0,56–0,79.
MIN_SCORE = 0.45
PASSAGE_MAX_CHARS = 1600
RESCAN_SECONDS = 600.0
BROWSE_MAX = 400
ID_RE = re.compile(r"^o-[0-9a-f]{8}$")
KEY_RE = re.compile(r"^[0-9a-f]{24}$")
ICLOUD = Path("Library/Mobile Documents/com~apple~CloudDocs")
# iCloud-Platzhalter („Mac-Speicher optimieren“): Lesen würde die Datei aus dem Netz laden
SF_DATALESS = getattr(stat_mod, "SF_DATALESS", 0x40000000)
DATALESS_REASON = "nur in iCloud, nicht geladen"
# Suche: so viele Zeilen auf einmal in float32 rechnen (der Index bleibt float16)
SCORE_BLOCK = 8192
# So zeigt der Finder die Standardordner auf Deutsch (auf der Platte heißen sie englisch)
LOCAL_NAMES = {
    "Documents": "Dokumente",
    "Desktop": "Schreibtisch",
    "Downloads": "Downloads",
    "Pictures": "Bilder",
    "Movies": "Filme",
    "Music": "Musik",
    "Public": "Öffentlich",
}


class WissenError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


# ---- Embedding-Modell (eigener Prozess) ------------------------------------------------------
class SubprocessEmbedder(SubprocessHelper):
    """Spricht mit `einbettung_worker`; `embed` gibt eine (n, d)-Matrix (float32, normiert)."""

    def __init__(self, model_dir: Path, argv: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        import sys

        super().__init__(model_dir, argv or [sys.executable, "-m", "studio_server.einbettung_worker", str(model_dir)], env)

    def load(self) -> None:
        if self.loaded:
            return
        if not self.model_dir.is_dir():
            raise HelperError(f"Embedding-Modell fehlt: {self.model_dir.name}")
        self._start()
        answer = self._request({"cmd": "load"}, LOAD_TIMEOUT)
        if not answer.get("ok"):
            self._kill()
            raise HelperError(str(answer.get("error") or "Embedding-Modell ließ sich nicht laden."))
        self._ready = True

    def embed(self, texts: list[str], query: bool = False):
        import numpy as np

        self.load()
        answer = self._request({"cmd": "embed", "texts": list(texts), "query": bool(query)}, EMBED_TIMEOUT)
        if "vectors" not in answer:
            raise HelperError(str(answer.get("error") or "Das Embedding-Modell hat nichts geliefert."))
        n, d = int(answer.get("n") or 0), int(answer.get("dims") or 0)
        raw = base64.b64decode(answer["vectors"])
        arr = np.frombuffer(raw, dtype=np.float16)
        if n * d != arr.size or n != len(texts):
            raise HelperError("Das Embedding-Modell hat eine falsche Antwort geliefert.")
        return arr.reshape(n, d).astype(np.float32)


# ---- Ordner -----------------------------------------------------------------------------------
def _hidden(part: str) -> bool:
    return part.startswith(".")


def _fold(path: Path | str) -> str:
    """Vergleichsschlüssel: APFS unterscheidet Groß/klein und NFC/NFD nicht, `resolve()` behält
    aber die Schreibweise der Eingabe (`~/library` ist dasselbe wie `~/Library`)."""
    return unicodedata.normalize("NFC", str(path)).casefold().rstrip("/") or "/"


def _within(path: Path, base: Path) -> bool:
    """`path` ist `base` oder liegt darin (ohne Rücksicht auf Groß/klein)."""
    p, b = _fold(path), _fold(base)
    return p == b or p.startswith(b if b.endswith("/") else b + "/")


def _rel_parts(path: Path, base: Path) -> tuple[str, ...]:
    """Teile von `path` unterhalb von `base` (nur aufrufen, wenn `_within` gilt)."""
    return tuple(path.parts[len(base.parts):])


class Folders:
    """Freigegebene Ordner (`ordner.json`, 0600). Nur unterhalb von `root` (dein Benutzerordner)."""

    def __init__(self, path: Path, root: Path, excluded: list[Path]) -> None:
        self.path = path
        self.root = root.expanduser()
        self.excluded = [p.expanduser() for p in excluded]
        data = read_json(path, {})
        items = data.get("ordner") if isinstance(data, dict) else None
        self.items: list[dict[str, Any]] = [
            i for i in (items or []) if isinstance(i, dict) and ID_RE.match(str(i.get("id") or "")) and isinstance(i.get("pfad"), str)
        ]

    def _save(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_json(self.path, {"ordner": self.items}, mode=0o600)

    def _root(self) -> Path:
        try:
            return self.root.resolve()
        except OSError:
            return self.root

    def display(self, path: Path) -> str:
        """„~/Dokumente/Verträge“: wie der Finder, relativ zum Benutzerordner."""
        root = self._root()
        path = Path(path)
        if not _within(path, root):
            return str(path)
        parts = list(_rel_parts(path, root))
        if tuple(x.casefold() for x in parts[:3]) == tuple(x.casefold() for x in ICLOUD.parts):
            parts = ["iCloud Drive", *parts[3:]]
        elif parts:
            for name, shown in LOCAL_NAMES.items():
                if parts[0].casefold() == name.casefold():
                    parts[0] = shown
                    break
        return "~/" + "/".join(parts) if parts else "~"

    def label(self, path: Path) -> str:
        """Name eines Ordners, wie der Finder ihn zeigt."""
        shown = self.display(path)
        return shown.rsplit("/", 1)[-1] if shown != "~" else "Benutzerordner"

    def is_excluded(self, path: Path) -> bool:
        """Studios eigene Daten und Modelle sind nie Wissen."""
        for ex in self.excluded:
            try:
                ex = ex.resolve()
            except OSError:
                pass
            if _within(path, ex):
                return True
        return False

    def _is_library(self, path: Path) -> bool:
        """Unter ~/Library, aber nicht in iCloud Drive (dort darf Studio hin)."""
        root = self._root()
        return _within(path, root / "Library") and not _within(path, root / ICLOUD)

    def check(self, raw: str) -> Path:
        """Pfad prüfen: Ordner unterhalb des Benutzerordners, nicht versteckt, nicht Studios Daten."""
        text = (raw or "").strip()
        if not text:
            raise WissenError(422, "Wähle einen Ordner.")
        p = Path(text).expanduser()
        if not p.is_absolute():
            p = self.root / p
        try:
            p = p.resolve(strict=True)
        except (OSError, RuntimeError):
            raise WissenError(404, "Diesen Ordner gibt es nicht.") from None
        if not p.is_dir():
            raise WissenError(422, "Das ist kein Ordner.")
        root = self._root()
        if _fold(p) == _fold(root):
            raise WissenError(422, "Dein ganzer Benutzerordner ist zu viel. Wähle einen Ordner darin, z. B. Dokumente.")
        if not _within(p, root):
            raise WissenError(422, "Nur Ordner in deinem Benutzerordner lassen sich freigeben.")
        if any(_hidden(part) for part in _rel_parts(p, root)):
            raise WissenError(422, "Versteckte Ordner gibt Cloudfree Studio nicht frei.")
        if self._is_library(p):
            raise WissenError(422, "Die Mediathek und Systemdaten unter „Library“ gibt Cloudfree Studio nicht frei (iCloud Drive schon).")
        if self.is_excluded(p):
            raise WissenError(422, "Das sind eigene Daten oder Modelle von Cloudfree Studio. Die gehören nicht ins Wissen.")
        return p

    def add(self, raw: str) -> dict[str, Any]:
        p = self.check(raw)
        if len(self.items) >= MAX_FOLDERS:
            raise WissenError(409, f"Höchstens {MAX_FOLDERS} Ordner.")
        for item in self.items:
            other = Path(item["pfad"])
            if _fold(p) == _fold(other):
                raise WissenError(409, "Diesen Ordner hast du schon freigegeben.")
            if _within(p, other):
                raise WissenError(409, f"Der Ordner liegt schon in „{other.name}“, den du freigegeben hast.")
            if _within(other, p):
                raise WissenError(409, f"In diesem Ordner liegt „{other.name}“, den du schon freigegeben hast. Entferne ihn zuerst.")
        item = {"id": "o-" + secrets.token_hex(4), "pfad": str(p), "name": self.label(p), "hinzugefuegt": now_iso()}
        self.items.append(item)
        self._save()
        return item

    def remove(self, folder_id: str) -> dict[str, Any] | None:
        for i, item in enumerate(self.items):
            if item["id"] == folder_id:
                del self.items[i]
                self._save()
                return item
        return None

    def get(self, folder_id: str) -> dict[str, Any] | None:
        return next((i for i in self.items if i["id"] == folder_id), None)

    # ---- Ordner auswählen (Einstellungen) ---------------------------------------------------
    def browse(self, raw: str | None) -> dict[str, Any]:
        """Unterordner eines Ordners für die Auswahl (nur Namen, keine Dateien)."""
        root = self._root()
        if raw:
            p = Path(raw).expanduser()
            try:
                p = p.resolve(strict=True)
            except (OSError, RuntimeError):
                raise WissenError(404, "Diesen Ordner gibt es nicht.") from None
        else:
            p = root
        at_root = _fold(p) == _fold(root)
        if not at_root and not _within(p, root):
            raise WissenError(422, "Nur Ordner in deinem Benutzerordner.")
        if not at_root:
            # wie beim Freigeben: nichts Verstecktes (~/.ssh), nichts unter Library außer iCloud Drive,
            # nicht Studios eigene Daten
            if any(_hidden(part) for part in _rel_parts(p, root)):
                raise WissenError(422, "Versteckte Ordner zeigt Cloudfree Studio nicht.")
            if self._is_library(p):
                raise WissenError(422, "Unter „Library“ zeigt Cloudfree Studio nur iCloud Drive.")
            if self.is_excluded(p):
                raise WissenError(422, "Das sind eigene Daten oder Modelle von Cloudfree Studio.")
        if not p.is_dir():
            raise WissenError(422, "Das ist kein Ordner.")
        entries: list[dict[str, Any]] = []
        try:
            with os.scandir(p) as it:
                for e in it:
                    if _hidden(e.name) or not e.is_dir(follow_symlinks=False):
                        continue
                    child = Path(e.path)
                    if at_root and e.name.casefold() == "library":
                        continue
                    if self.is_excluded(child):
                        continue
                    entries.append({"name": self.label(child), "pfad": str(child)})
        except PermissionError:
            raise WissenError(403, "Auf diesen Ordner darf Cloudfree Studio nicht zugreifen. Erlaube es in den Systemeinstellungen unter Datenschutz.") from None
        except OSError:
            raise WissenError(422, "Der Ordner ließ sich nicht lesen.") from None
        entries.sort(key=lambda x: x["name"].casefold())
        if at_root:
            parent = None
        elif _fold(p) == _fold(root / ICLOUD):
            # über iCloud Drive liegt nur Library: zurück zum Benutzerordner
            parent = str(root)
        else:
            parent = str(p.parent)
        allowed = True
        try:
            self.check(str(p))
        except WissenError:
            allowed = False
        return {
            "pfad": str(p),
            "name": self.label(p),
            "anzeige": self.display(p),
            "eltern": parent,
            "ordner": entries[:BROWSE_MAX],
            "mehr": max(0, len(entries) - BROWSE_MAX),
            "waehlbar": allowed,
        }

    def shortcuts(self) -> list[dict[str, str]]:
        root = self._root()
        out = []
        for name, rel in (("Dokumente", "Documents"), ("Schreibtisch", "Desktop"), ("Downloads", "Downloads"), ("iCloud Drive", str(ICLOUD))):
            p = root / rel
            if p.is_dir():
                out.append({"name": name, "pfad": str(p)})
        return out


# ---- Text lesen und teilen ----------------------------------------------------------------------
def chunk_text(text: str, seite: int | None = None, track_lines: bool = False) -> list[dict[str, Any]]:
    """Absätze zu Abschnitten von etwa CHUNK_TARGET Zeichen; lange Absätze mit Überlappung teilen."""
    out: list[dict[str, Any]] = []
    buf: list[str] = []
    buf_line: int | None = None
    size = 0

    def flush() -> None:
        nonlocal buf, size, buf_line
        if buf:
            out.append({"text": "\n\n".join(buf), "seite": seite, "zeile": buf_line if track_lines else None})
        buf, size, buf_line = [], 0, None

    # Zeilennummer schrittweise zählen (nicht für jeden Absatz ab Textanfang: bei 1 Mio.
    # Zeichen kurzer Absätze sonst Sekunden mit gehaltenem GIL)
    line = 1
    last_pos = 0
    for m in re.finditer(r"\S[\s\S]*?(?=\n\s*\n|\Z)", text):
        para = m.group(0).strip()
        if not para:
            continue
        line += text.count("\n", last_pos, m.start())
        last_pos = m.start()
        if len(para) > CHUNK_MAX:
            flush()
            start = 0
            while start < len(para):
                end = min(len(para), start + CHUNK_TARGET)
                if end < len(para):
                    # an einem Satz- oder Wortende schneiden
                    cut = max(para.rfind(". ", start, end), para.rfind("\n", start, end))
                    if cut <= start + CHUNK_TARGET // 2:
                        cut = para.rfind(" ", start, end)
                    if cut > start + CHUNK_TARGET // 2:
                        end = cut + 1
                piece = para[start:end].strip()
                if piece:
                    out.append({
                        "text": piece,
                        "seite": seite,
                        "zeile": (line + para.count("\n", 0, start)) if track_lines else None,
                    })
                if end >= len(para):
                    break
                start = max(start + 1, end - CHUNK_OVERLAP)
            continue
        if size and size + len(para) > CHUNK_TARGET:
            flush()
        if buf_line is None:
            buf_line = line
        buf.append(para)
        size += len(para) + 2
    flush()
    return out


def _too_big(kind: str, size: int) -> str | None:
    if kind == "pdf":
        return f"zu groß (über {PDF_MAX_BYTES // (1024 * 1024)} MB)" if size > PDF_MAX_BYTES else None
    return "zu groß (über 5 MB)" if size > TEXT_MAX_BYTES else None


def _check_before_read(path: Path, kind: str) -> None:
    """Vor dem Lesen: nichts aus iCloud nachladen, keine Riesendatei in den Speicher holen."""
    st = path.stat()
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        raise WissenError(422, DATALESS_REASON)
    big = _too_big(kind, st.st_size)
    if big:
        raise WissenError(413, big)


def read_text_file(path: Path) -> list[dict[str, Any]]:
    _check_before_read(path, "text")
    data = path.read_bytes()
    if len(data) > TEXT_MAX_BYTES:
        raise WissenError(413, "zu groß (über 5 MB)")
    try:
        text = clean_text(_decode_text(data))
    except DocumentError as exc:
        raise WissenError(422, exc.detail) from exc
    if not text:
        raise WissenError(422, "kein Text")
    return chunk_text(text[:FILE_MAX_CHARS], None, track_lines=True)


async def read_file(path: Path, kind: str) -> list[dict[str, Any]]:
    """Abschnitte einer Datei; PDFs in einem eigenen Prozess mit Zeitlimit."""
    if kind != "pdf":
        return await asyncio.to_thread(read_text_file, path)
    await asyncio.to_thread(_check_before_read, path, "pdf")
    data = await asyncio.to_thread(path.read_bytes)
    if len(data) > PDF_MAX_BYTES:
        raise WissenError(413, f"zu groß (über {PDF_MAX_BYTES // (1024 * 1024)} MB)")
    try:
        doc = await extract_isolated(path.name, data, EXTRACT_TIMEOUT, FILE_MAX_CHARS)
    except DocumentError as exc:
        raise WissenError(exc.status, exc.detail) from exc
    chunks: list[dict[str, Any]] = []
    for page in doc.get("pages") or []:
        text = str(page.get("text") or "")
        if text.strip():
            chunks.extend(chunk_text(text, int(page.get("n") or 0) or None))
    return chunks


def where(item: dict[str, Any]) -> str:
    """„S. 3“ (PDF) oder „ab Zeile 12“ (Text); leer, wenn unbekannt."""
    if item.get("seite"):
        return f"S. {item['seite']}"
    if item.get("zeile"):
        return f"ab Zeile {item['zeile']}"
    return ""


def render_passages(passages: list[dict[str, Any]]) -> str:
    """Fundstellen für Qwen, vor der Frage. Leer, wenn es keine gibt."""
    rows: list[str] = []
    for p in passages:
        if not isinstance(p, dict) or not p.get("text"):
            continue
        label = str(p.get("rel") or p.get("name") or "Datei")
        at = where(p)
        rows.append(f"[W{p.get('n')}] {label}{', ' + at if at else ''}\n{str(p['text'])[:PASSAGE_MAX_CHARS]}")
    if not rows:
        return ""
    head = "Fundstellen aus deinen Ordnern (Auszüge, für diese Frage gefunden):"
    tail = (
        "Nutze die Fundstellen nur, wenn sie zur Frage passen, und nenne die Quelle dann in eckigen "
        "Klammern als [W1], [W2] … Steht die Antwort nicht darin, sag das. Erfinde keine Quellen."
    )
    return "\n\n".join([head, *rows, tail])


# ---- Index ------------------------------------------------------------------------------------
def file_key(path: Path) -> str:
    return hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:24]


class WissenIndex:
    """Je Datei: <key>.json (Abschnitte, Herkunft) und <key>.npy (Vektoren, float16). Thread-sicher.

    Speicher (Qwen läuft im selben Prozess): Im Speicher liegen nur die Kopfdaten je Datei
    (ohne Abschnittstexte, mit `n_chunks`). Die Vektoren aller Dateien stehen erst bei der
    ersten Suche als eine zusammenhängende float16-Matrix bereit; gerechnet wird blockweise
    in float32. Ändert sich der Index (Indizieren), wird die Matrix verworfen und bei der
    nächsten Suche neu von der Platte gelesen; die Texte der Treffer liest `top` aus den
    .json-Dateien nach.
    """

    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.entries: dict[str, dict[str, Any]] = {}
        self._loaded = False
        self._lock = threading.Lock()
        # (Matrix float16 (n, d), Schlüssel je Zeile, Zeile in der Datei)
        self._matrix: tuple[Any, list[str], Any] | None = None

    @staticmethod
    def _head(meta: dict[str, Any]) -> dict[str, Any]:
        """Kopfdaten ohne die Abschnittstexte (die bleiben auf der Platte)."""
        head = {k: v for k, v in meta.items() if k != "chunks"}
        head["n_chunks"] = len(meta.get("chunks") or [])
        return head

    def ensure_loaded(self) -> None:
        with self._lock:
            if self._loaded:
                return
            if self.dir.is_dir():
                for meta_path in self.dir.glob("*.json"):
                    key = meta_path.stem
                    if not KEY_RE.match(key):
                        continue
                    meta = read_json(meta_path)
                    if not isinstance(meta, dict) or not isinstance(meta.get("chunks"), list):
                        continue
                    if meta["chunks"] and not (self.dir / f"{key}.npy").is_file():
                        continue
                    self.entries[key] = self._head(meta)
            self._loaded = True
            self._matrix = None

    def put(self, key: str, meta: dict[str, Any], vectors: Any | None) -> None:
        import numpy as np

        self.ensure_loaded()
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if vectors is not None and len(meta.get("chunks") or []):
            tmp = self.dir / f".{key}.{secrets.token_hex(4)}.npy"
            with open(tmp, "wb") as f:
                np.save(f, np.asarray(vectors, dtype=np.float16), allow_pickle=False)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.dir / f"{key}.npy")
        else:
            (self.dir / f"{key}.npy").unlink(missing_ok=True)
        write_json(self.dir / f"{key}.json", meta, mode=0o600)
        with self._lock:
            self.entries[key] = self._head(meta)
            self._matrix = None

    def drop(self, keys: list[str]) -> int:
        self.ensure_loaded()
        n = 0
        for key in keys:
            if not KEY_RE.match(key):
                continue
            for suffix in (".json", ".npy"):
                (self.dir / f"{key}{suffix}").unlink(missing_ok=True)
            with self._lock:
                if self.entries.pop(key, None) is not None:
                    n += 1
                self._matrix = None
        return n

    def clean_partial(self) -> int:
        """Halb geschriebene Vektordateien eines abgebrochenen Laufs (`.<key>.<hex>.npy`) entfernen."""
        removed = 0
        if not self.dir.is_dir():
            return 0
        for path in self.dir.glob(".*.npy"):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
        return removed

    def snapshot(self) -> dict[str, dict[str, Any]]:
        self.ensure_loaded()
        with self._lock:
            return dict(self.entries)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            entries = list(self.entries.values())
        ok = [e for e in entries if not e.get("fehler")]
        return {
            "files": len(ok),
            "chunks": sum(int(e.get("n_chunks") or 0) for e in ok),
            "errors": sum(1 for e in entries if e.get("fehler")),
        }

    def _build_matrix(self) -> tuple[Any, list[str], Any] | None:
        """Alle Vektoren als eine float16-Matrix (im Thread, unter der Sperre)."""
        import numpy as np

        parts = []
        keys: list[str] = []
        rows = []
        for key, head in self.entries.items():
            n = int(head.get("n_chunks") or 0)
            if not n or head.get("fehler"):
                continue
            try:
                vec = np.load(self.dir / f"{key}.npy", allow_pickle=False)
            except (OSError, ValueError):
                continue
            if vec.ndim != 2 or vec.shape[0] != n:
                continue
            if parts and vec.shape[1] != parts[0].shape[1]:
                continue
            parts.append(vec.astype(np.float16, copy=False))
            keys.extend([key] * n)
            rows.append(np.arange(n, dtype=np.int32))
        if not parts:
            return None
        mat = np.concatenate(parts, axis=0)
        return mat, keys, np.concatenate(rows)

    def _chunk(self, key: str, i: int, cache: dict[str, Any]) -> dict[str, Any] | None:
        if key not in cache:
            meta = read_json(self.dir / f"{key}.json")
            cache[key] = meta if isinstance(meta, dict) else None
        meta = cache[key]
        chunks = (meta or {}).get("chunks") or []
        return chunks[i] if 0 <= i < len(chunks) and isinstance(chunks[i], dict) else None

    def top(self, query: Any, k: int = TOP_K, min_score: float | None = None) -> list[dict[str, Any]]:
        import numpy as np

        if min_score is None:
            min_score = MIN_SCORE

        self.ensure_loaded()
        with self._lock:
            if self._matrix is None:
                self._matrix = self._build_matrix()
            if self._matrix is None:
                return []
            mat, keys, rows = self._matrix
            entries = dict(self.entries)
        q = np.asarray(query, dtype=np.float32).reshape(-1)
        if mat.shape[1] != q.shape[0]:
            return []
        # blockweise in float32: nie eine zweite volle Matrix im Speicher
        scores = np.empty(mat.shape[0], dtype=np.float32)
        for start in range(0, mat.shape[0], SCORE_BLOCK):
            block = mat[start : start + SCORE_BLOCK]
            scores[start : start + block.shape[0]] = block.astype(np.float32) @ q
        want = max(1, k) * 3
        if scores.shape[0] > want:
            cand = np.argpartition(-scores, want - 1)[:want]
            order = cand[np.argsort(-scores[cand])]
        else:
            order = np.argsort(-scores)
        hits: list[dict[str, Any]] = []
        texts: dict[str, Any] = {}
        for idx in order:
            score = float(scores[idx])
            if score < min_score:
                break
            key, i = keys[int(idx)], int(rows[int(idx)])
            head = entries.get(key)
            if head is None:
                continue
            chunk = self._chunk(key, i, texts)
            if chunk is None:
                continue
            hits.append({
                "name": head.get("name"),
                "rel": head.get("rel") or head.get("name"),
                "pfad": head.get("pfad"),
                "ordner": head.get("ordner"),
                "seite": chunk.get("seite"),
                "zeile": chunk.get("zeile"),
                "text": str(chunk.get("text") or "")[:PASSAGE_MAX_CHARS],
                "score": round(score, 3),
            })
            if len(hits) >= k:
                break
        for n, hit in enumerate(hits, 1):
            hit["n"] = n
        return hits


# ---- Indizieren im Leerlauf -----------------------------------------------------------------------
class Wissen:
    """Ordner, Index, Hintergrund-Indizierung und Suche."""

    def __init__(
        self,
        root_dir: Path,
        *,
        home_root: Path,
        excluded: list[Path],
        service: HelperService | None,
        gate: IdleGate,
        slot: asyncio.Lock,
        enabled: Callable[[], bool],
        memory_gate: Callable[[], str | None] | None = None,
        free_memory: Callable[[], Awaitable[bool]] | None = None,
        on_change: Callable[[], None] | None = None,
        poll_seconds: float = POLL_SECONDS,
        rescan_seconds: float = RESCAN_SECONDS,
    ) -> None:
        root_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.folders = Folders(root_dir / "ordner.json", home_root, excluded)
        self.index = WissenIndex(root_dir / "index")
        self.service = service
        self.gate = gate
        self.slot = slot
        self.enabled = enabled
        self.memory_gate = memory_gate
        # Zu wenig Speicher für die Suche: untätige Leerlauf-Modelle entladen (True, wenn etwas frei wurde)
        self.free_memory = free_memory
        self.on_change = on_change
        self.poll_seconds = poll_seconds
        self.rescan_seconds = rescan_seconds
        self.state = "leer"
        self.reason: str | None = None
        self.current: str | None = None
        self.todo: list[dict[str, Any]] | None = None
        # Neu durchsehen angefordert (Ordner dazu/weg, „Neu durchsehen“). Nur `step` setzt
        # daraufhin `todo` zurück: Ein Schritt, der gerade eine Datei einbettet, arbeitet mit
        # seiner Liste weiter (sonst `todo.pop` auf None).
        self._rescan = False
        self._next_scan = 0.0
        self.waker = Waker()

    @property
    def available(self) -> bool:
        return self.service is not None and self.service.available

    def wake(self, rescan: bool = False) -> None:
        if rescan:
            self._rescan = True
        self.waker.wake()

    def _folder_ids(self) -> set[str]:
        return {i["id"] for i in self.folders.items}

    def _set(self, state: str, reason: str | None = None, current: str | None = None) -> None:
        if (state, reason, current) != (self.state, self.reason, self.current):
            self.state, self.reason, self.current = state, reason, current
            if self.on_change:
                try:
                    self.on_change()
                except Exception:  # noqa: BLE001
                    log.exception("Statusmeldung des Wissens fehlgeschlagen")

    def view(self) -> dict[str, Any]:
        stats = self.index.stats() if self.index._loaded else {"files": 0, "chunks": 0, "errors": 0}
        return {
            "available": self.available,
            "enabled": bool(self.enabled()),
            "state": self.state,
            "reason": self.reason,
            "current": self.current,
            "folders": len(self.folders.items),
            "pending": len(self.todo) if self.todo is not None else None,
            **stats,
            "model": self.service.name if self.service is not None else None,
        }

    def folders_view(self) -> list[dict[str, Any]]:
        # Zählen in einem Durchgang über den Index (nicht je Ordner alles filtern)
        counts: dict[str, list[int]] = {}
        for e in self.index.snapshot().values():
            c = counts.setdefault(str(e.get("ordner")), [0, 0, 0])
            if e.get("fehler"):
                c[2] += 1
            else:
                c[0] += 1
                c[1] += int(e.get("n_chunks") or 0)
        out = []
        for item in self.folders.items:
            files, chunks, errors = counts.get(item["id"], (0, 0, 0))
            out.append({
                **item,
                "anzeige": self.folders.display(Path(item["pfad"])),
                "dateien": files,
                "abschnitte": chunks,
                "fehler": errors,
                "fehlt": not Path(item["pfad"]).is_dir(),
            })
        return out

    def errors_view(self, limit: int = 20) -> list[dict[str, Any]]:
        bad = [e for e in self.index.snapshot().values() if e.get("fehler")]
        bad.sort(key=lambda e: str(e.get("indexed_at") or ""), reverse=True)
        return [{"name": e.get("name"), "rel": e.get("rel"), "grund": e.get("fehler")} for e in bad[:limit]]

    # ---- Ordner ----------------------------------------------------------------------------
    def add_folder(self, raw: str) -> dict[str, Any]:
        item = self.folders.add(raw)
        self.wake(rescan=True)
        return item

    def remove_folder(self, folder_id: str) -> bool:
        item = self.folders.remove(folder_id)
        if item is None:
            return False
        keys = [k for k, e in self.index.snapshot().items() if e.get("ordner") == folder_id]
        self.index.drop(keys)
        self.wake(rescan=True)
        return True

    # ---- Durchsuchen der Ordner (im Thread) ----------------------------------------------------
    def scan(self) -> tuple[list[dict[str, Any]], list[str]]:
        """(zu indizierende Dateien, zu entfernende Schlüssel)."""
        entries = self.index.snapshot()
        seen: set[str] = set()
        todo: list[dict[str, Any]] = []
        configured = {i["id"] for i in self.folders.items}
        for item in list(self.folders.items):
            base = Path(item["pfad"])
            if not base.is_dir():
                # Ordner gerade nicht da (z. B. externe Platte): Index behalten
                seen.update(k for k, e in entries.items() if e.get("ordner") == item["id"])
                continue
            count = 0
            for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
                d = Path(dirpath)
                dirnames[:] = sorted(
                    n for n in dirnames
                    if not _hidden(n) and n not in SKIP_DIRS and not n.endswith((".app", ".photoslibrary", ".bundle"))
                    and not self.folders.is_excluded(d / n)
                )
                for name in sorted(filenames):
                    if _hidden(name):
                        continue
                    kind = SUFFIXES.get(os.path.splitext(name)[1].lower())
                    if kind is None:
                        continue
                    path = d / name
                    try:
                        st = path.lstat()
                    except OSError:
                        continue
                    if not os.path.isfile(path) or os.path.islink(path):
                        continue
                    count += 1
                    if count > MAX_FILES_PER_FOLDER:
                        break
                    key = file_key(path)
                    seen.add(key)
                    # iCloud-Platzhalter nie lesen (das lüde die Datei aus dem Netz nach)
                    dataless = bool(getattr(st, "st_flags", 0) & SF_DATALESS)
                    old = entries.get(key)
                    if (
                        old
                        and old.get("mtime_ns") == st.st_mtime_ns
                        and old.get("size") == st.st_size
                        and old.get("ordner") == item["id"]
                        and bool(old.get("dataless")) == dataless
                    ):
                        continue
                    todo.append({
                        "key": key,
                        "pfad": str(path),
                        "name": name,
                        "rel": str(Path(item.get("name") or base.name) / path.relative_to(base)),
                        "ordner": item["id"],
                        "kind": kind,
                        "mtime_ns": st.st_mtime_ns,
                        "size": st.st_size,
                        "dataless": dataless,
                    })
                if count > MAX_FILES_PER_FOLDER:
                    log.warning("Ordner %s: mehr als %d Dateien, der Rest wird ausgelassen", base.name, MAX_FILES_PER_FOLDER)
                    break
        gone = [k for k, e in entries.items() if k not in seen or e.get("ordner") not in configured]
        # kleine Dateien zuerst: schnell ein brauchbarer Index
        todo.sort(key=lambda t: t["size"])
        return todo, gone

    # ---- Schleife ----------------------------------------------------------------------------
    async def run(self) -> None:
        await asyncio.to_thread(self.index.ensure_loaded)
        self.publish()
        while True:
            pause = await self.step()
            # None: bis jemand weckt (Einstellung, neuer Ordner …); 0: gleich weiter
            await self.waker.wait(pause)

    def publish(self) -> None:
        if self.on_change:
            try:
                self.on_change()
            except Exception:  # noqa: BLE001
                log.exception("Statusmeldung des Wissens fehlgeschlagen")

    async def step(self) -> float | None:
        if self._rescan:
            self._rescan = False
            self.todo = None
        if not self.folders.items:
            self.todo = None
            if self.index.snapshot():
                await asyncio.to_thread(self.index.drop, list(self.index.snapshot()))
            self._set("leer")
            return None
        if not self.available:
            self._set("fehlt")
            return None
        if not self.enabled():
            self._set("aus")
            return None
        reason = self.gate.reason()
        if reason:
            self._set("wartet", reason)
            return self.poll_seconds
        now = time.monotonic()
        if self.todo is None or (not self.todo and now >= self._next_scan):
            self._set("prueft", None, None)
            todo, gone = await asyncio.to_thread(self.scan)
            if gone:
                await asyncio.to_thread(self.index.drop, gone)
            self.todo = todo
            self._next_scan = time.monotonic() + self.rescan_seconds
            self.publish()
        if not self.todo:
            self._set("fertig")
            return max(1.0, self._next_scan - time.monotonic())
        if self.slot.locked():
            # die andere Leerlauf-Arbeit (Bildbeschreibung) rechnet gerade: danach
            self._set("wartet", "Bildbeschreibung läuft")
            return self.poll_seconds
        async with self.slot:
            if self.memory_gate is not None and not self.service.loaded:  # type: ignore[union-attr]
                blocked = await asyncio.to_thread(self.memory_gate)
                if blocked:
                    self._set("wartet", blocked)
                    return self.poll_seconds
            if self.gate.busy_reason():
                return 0.0
            todo = self.todo
            item = todo[0]
            self._set("arbeitet", None, item["rel"])
            started = time.monotonic()
            try:
                done = await self.index_file(item)
            except asyncio.CancelledError:
                raise
            except HelperError as exc:
                # Modell kam nicht in Gang: später erneut, Datei bleibt in der Liste
                log.warning("Embedding-Modell nicht verfügbar: %s", exc)
                self._set("wartet", "Das Embedding-Modell ließ sich nicht starten")
                return self.poll_seconds * 6
            except Exception:  # noqa: BLE001 - eine kaputte Datei darf die Schleife nicht anhalten
                log.exception("Datei ließ sich nicht indizieren: %s", item["rel"])
                item.pop("_progress", None)
                base = {k: item[k] for k in ("pfad", "name", "rel", "ordner", "kind", "mtime_ns", "size")}
                await asyncio.to_thread(
                    self.index.put, item["key"], {**base, "chunks": [], "fehler": "Fehler beim Indizieren", "indexed_at": now_iso()}, None
                )
                done = True
            finally:
                # Leerlauf-Takt: nach einer Minute GPU-Arbeit eine kurze Pause (lüfterloser Air)
                self.gate.worked(time.monotonic() - started)
            if item["ordner"] not in self._folder_ids():
                # Ordner wurde währenddessen entfernt: nichts davon im Index lassen
                await asyncio.to_thread(self.index.drop, [item["key"]])
            if done:
                # Nur die eigene Liste kürzen (ein „Neu durchsehen“ kann sie inzwischen ersetzt haben)
                if self.todo is todo and todo and todo[0] is item:
                    todo.pop(0)
                self.publish()
                return 0.0
            self._set("wartet", self.gate.busy_reason() or "Kurze Pause nach der letzten Arbeit")
            return self.poll_seconds

    async def index_file(self, item: dict[str, Any]) -> bool:
        """Eine Datei lesen, teilen, einbetten, speichern. False = gestoppt (später erneut)."""
        base = {k: item[k] for k in ("pfad", "name", "rel", "ordner", "kind", "mtime_ns", "size")}
        if item.get("dataless"):
            base["dataless"] = True
        path = Path(item["pfad"])
        progress = item.get("_progress")
        if progress is not None:
            # Fortsetzen: nur, wenn die Datei seither unverändert ist
            try:
                st = path.stat()
                same = st.st_mtime_ns == item["mtime_ns"] and st.st_size == item["size"]
            except OSError:
                same = False
            if not same:
                item.pop("_progress", None)
                progress = None
        if item.get("dataless"):
            await asyncio.to_thread(self.index.put, item["key"], {**base, "chunks": [], "fehler": DATALESS_REASON, "indexed_at": now_iso()}, None)
            return True
        big = _too_big(item["kind"], int(item.get("size") or 0))
        if big:
            await asyncio.to_thread(self.index.put, item["key"], {**base, "chunks": [], "fehler": big, "indexed_at": now_iso()}, None)
            return True
        try:
            chunks = progress["chunks"] if progress is not None else await read_file(path, item["kind"])
        except WissenError as exc:
            await asyncio.to_thread(self.index.put, item["key"], {**base, "chunks": [], "fehler": exc.detail, "indexed_at": now_iso()}, None)
            return True
        except OSError:
            await asyncio.to_thread(self.index.put, item["key"], {**base, "chunks": [], "fehler": "nicht lesbar", "indexed_at": now_iso()}, None)
            return True
        if not chunks:
            await asyncio.to_thread(self.index.put, item["key"], {**base, "chunks": [], "fehler": "kein Text", "indexed_at": now_iso()}, None)
            return True
        import numpy as np

        assert self.service is not None
        stop = threading.Event()
        # Schon eingebettete Stapel bleiben am Eintrag: Nach einem Stopp geht es dort weiter,
        # statt eine große Datei in jeder Leerlauf-Lücke von vorn zu rechnen.
        if progress is None:
            progress = {"chunks": chunks, "parts": []}
            item["_progress"] = progress
        parts: list[Any] = progress["parts"]
        async with watch(self.gate, stop):
            for i in range(len(parts) * EMBED_BATCH, len(chunks), EMBED_BATCH):
                if stop.is_set():
                    return False
                batch = chunks[i : i + EMBED_BATCH]
                texts = [f"{item['name']}{', ' + where(c) if where(c) else ''}:\n{c['text']}" for c in batch]
                parts.append(await self.service.call("embed", texts, False))
        if len(parts) * EMBED_BATCH < len(chunks):
            return False
        item.pop("_progress", None)
        vectors = np.concatenate(parts, axis=0)
        meta = {**base, "chunks": chunks, "model": EMBED_NAME, "dims": int(vectors.shape[1]), "indexed_at": now_iso()}
        await asyncio.to_thread(self.index.put, item["key"], meta, vectors)
        return True

    # ---- Suche ------------------------------------------------------------------------------
    @property
    def ready(self) -> bool:
        """Gibt es etwas zu durchsuchen?"""
        return self.available and bool(self.folders.items) and self.index.stats()["chunks"] > 0

    async def search(self, question: str, k: int = TOP_K) -> list[dict[str, Any]]:
        """Beste Abschnitte zur Frage. Wirft WissenError (503), wenn das Modell gerade nicht darf."""
        q = " ".join((question or "").split())[:2000]
        if not q:
            return []
        await asyncio.to_thread(self.index.ensure_loaded)
        if self.index.stats()["chunks"] == 0:
            return []
        if self.service is None or not self.service.available:
            raise WissenError(409, "Das Embedding-Modell fehlt.")
        if self.memory_gate is not None and not self.service.loaded:
            blocked = await asyncio.to_thread(self.memory_gate)
            if blocked and self.free_memory is not None and await self.free_memory():
                # untätige Leerlauf-Modelle sind entladen: neu messen
                blocked = await asyncio.to_thread(self.memory_gate)
            if blocked:
                raise WissenError(503, f"Gerade keine Suche in deinen Ordnern möglich: {blocked}.")
        try:
            vec = await self.service.call("embed", [q], True)
        except HelperError as exc:
            raise WissenError(503, f"Die Suche in deinen Ordnern ging nicht: {exc}") from exc
        hits = await asyncio.to_thread(self.index.top, vec[0], k)
        return hits


def public_passage(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p.get(k) for k in ("n", "name", "rel", "pfad", "seite", "zeile", "text", "score")}

