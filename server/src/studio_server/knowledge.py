"""Knowledge from your folders: answers with passages from your own files (RAG), fully local.

- Only folders you explicitly share in the settings (`data/knowledge/ordner.json`, legacy
  `daten/wissen/`), and only below your home folder. Studio's own data (`data/`, `media/`,
  `models/`, `engine/` and the legacy German names) always stays out, as do hidden folders
  and symbolic links.
- PDF (text, no scans), Word, Excel, PowerPoint, TXT and Markdown are read. As in the chat, they are read by a
  separate process with a time limit (`dokumente.extract_isolated`).
- The text is split into chunks of about `CHUNK_TARGET` characters (PDF with page, text
  with line) and turned into vectors with Qwen3-Embedding-0.6B: the GGUF Q8_0 on its own
  `llama-server --embedding` (`embedding_llamacpp`, ~1.5 GB), on every OS (Metal on the
  Mac). `create_embed_backend` creates it (`STUDIO_EMBED_BACKEND=auto|llamacpp`; the old
  value `mlx` counts as auto). The index lives in `<knowledge>/index/` (per file a .json
  with the chunks and a .npy, 0600); each file records the model that embedded it
  (`model`), and a file of another model is embedded again at the next scan. Indexes of
  the former MLX worker (Mac, up to 2.1.0; `mlx-embeddings` is GPL-3.0 and was dropped)
  carry another model name, so they are embedded again once, by themselves.
- Indexing only happens when idle (`idle.py`), file by file; changed files (size or
  modification time) are indexed again, deleted ones drop out. A folder that was just shared
  and "Read now" (`asked`) do not wait for idle time.
- In the chat Studio searches the best chunks for the question (cosine, at least
  `MIN_SCORE`) and puts them before the question as "[W1] file, p. 3". Qwen cites them as
  [W1] …; the interface shows the passages under the question.

Texts for the person come from the catalog (`wissen.*`). Index errors (`fehler` in the
index files) are stored as text in the language of the moment and shown in the current
language again when they are known catalog texts (`reason_text`).
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import logging
import os
import re
import secrets
import stat as stat_mod
import threading
import time
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from fastapi import HTTPException

from .documents import (
    EXTRACT_TIMEOUT,
    MAX_UPLOAD_BYTES as PDF_MAX_BYTES,
    OFFICE_EXTENSIONS,
    PAGED,
    SAVE_AS,
    TEXT_EXTENSIONS,
    DocumentError,
    _decode_text,
    clean_text,
    extract_isolated,
    from_scan,
)
from . import enterprise, i18n, platform_support
from .folder_drives import AGAIN_SECONDS, Drives, is_backup, is_foreign, note
from .helper import HelperError, HelperService
from .i18n import msg
from .idle import POLL_SECONDS, IdleGate, Waker, watch
from .platform_support import Drive
from .storage import now_iso, read_json, write_json

log = logging.getLogger("studio.knowledge")

i18n.register({
    # Embedding model (own llama-server, embedding_llamacpp)
    "embedding.not_running": {"en": "The model for the knowledge search is not running.", "de": "Das Modell für die Wissenssuche läuft nicht."},
    "embedding.timeout": {
        "en": "The model for the knowledge search did not answer in time.",
        "de": "Das Modell für die Wissenssuche hat nicht rechtzeitig geantwortet.",
    },
    "embedding.missing": {
        "en": "Model for the knowledge search missing: {name}",
        "de": "Modell für die Wissenssuche fehlt: {name}",
    },
    # Folders
    "wissen.choose_folder": {"en": "Choose a folder.", "de": "Wähle einen Ordner."},
    "wissen.folder_missing": {"en": "This folder does not exist.", "de": "Diesen Ordner gibt es nicht."},
    "wissen.folder_name": {
        "en": "The name of this folder has characters Studio cannot read. Rename it first.",
        "de": "Im Namen dieses Ordners stehen Zeichen, die Studio nicht lesen kann. Benenne ihn zuerst um.",
    },
    "wissen.not_a_folder": {"en": "This is not a folder.", "de": "Das ist kein Ordner."},
    "wissen.whole_home": {
        "en": "Your whole home folder is too much. Choose a folder inside it, such as Documents.",
        "de": "Dein ganzer Benutzerordner ist zu viel. Wähle einen Ordner darin, z. B. Dokumente.",
    },
    "wissen.outside_home": {
        "en": "Only folders in your home folder or on another drive can be shared.",
        "de": "Nur Ordner in deinem Benutzerordner oder auf einer weiteren Platte lassen sich freigeben.",
    },
    "wissen.whole_drive": {
        "en": "A whole drive is too much. Open a folder on it. Put loose files into a folder first.",
        "de": "Eine ganze Platte ist zu viel. Öffne einen Ordner darauf. Leg lose Dateien vorher in einen Ordner.",
    },
    "wissen.network": {
        "en": "“{name}” is a network drive. Studio only shares folders on drives that are connected to this computer itself.",
        "de": "„{name}“ ist ein Netzlaufwerk. Freigeben lassen sich nur Ordner auf Platten, die direkt an diesem Computer hängen.",
    },
    "wissen.foreign": {
        "en": "This folder belongs to a system or to somebody else. Copy what you need into a folder of your own.",
        "de": "Dieser Ordner gehört zu einem System oder zu jemand anderem. Kopiere, was du brauchst, in einen eigenen Ordner.",
    },
    # A shared folder that is not there right now
    "wissen.away.drive": {
        "en": "The drive “{name}” is not connected. Connect it, and Studio goes on. What it has already read can still be found.",
        "de": "Die Platte „{name}“ ist nicht angeschlossen. Schließ sie an, dann macht Studio weiter. Was es schon gelesen hat, "
              "findest du trotzdem.",
    },
    "wissen.away.other": {
        "en": "Another drive is connected in place of “{name}”. Studio does not read it. Connect “{name}”, or choose the new place of this folder.",
        "de": "Statt „{name}“ ist gerade eine andere Platte angeschlossen. Studio liest sie nicht. Schließ „{name}“ an, oder wähle den "
              "neuen Ort dieses Ordners.",
    },
    "wissen.away.folder": {
        "en": "This folder is no longer in its place. If you moved or renamed it, choose its new place. What Studio has already read can "
              "still be found.",
        "de": "Dieser Ordner liegt nicht mehr an seinem Platz. Wenn du ihn verschoben oder umbenannt hast, wähle seinen neuen Ort. "
              "Was Studio schon gelesen hat, findest du trotzdem.",
    },
    "wissen.hidden": {
        "en": "Cloudfree Studio does not share hidden folders.",
        "de": "Versteckte Ordner gibt Cloudfree Studio nicht frei.",
    },
    "wissen.library": {
        "en": "Cloudfree Studio does not share the media library and system data under “Library” (iCloud Drive it does).",
        "de": "Die Mediathek und Systemdaten unter „Library“ gibt Cloudfree Studio nicht frei (iCloud Drive schon).",
    },
    "wissen.appdata": {
        "en": "Cloudfree Studio does not share program data under “AppData”.",
        "de": "Programmdaten unter „AppData“ gibt Cloudfree Studio nicht frei.",
    },
    "wissen.own_data": {
        "en": "These are Cloudfree Studio's own data or models. They do not belong in the knowledge.",
        "de": "Das sind eigene Daten oder Modelle von Cloudfree Studio. Die gehören nicht ins Wissen.",
    },
    "wissen.too_many_folders": {"en": "At most {max} folders.", "de": "Höchstens {max} Ordner."},
    "wissen.already_shared": {"en": "You have already shared this folder.", "de": "Diesen Ordner hast du schon freigegeben."},
    "wissen.inside_shared": {
        "en": "This folder is already inside “{name}”, which you have shared.",
        "de": "Der Ordner liegt schon in „{name}“, den du freigegeben hast.",
    },
    "wissen.contains_shared": {
        "en": "This folder contains “{name}”, which you have already shared. Remove that one first.",
        "de": "In diesem Ordner liegt „{name}“, den du schon freigegeben hast. Entferne ihn zuerst.",
    },
    "wissen.browse_outside_home": {
        "en": "Only folders in your home folder or on another drive.",
        "de": "Nur Ordner in deinem Benutzerordner oder auf einer weiteren Platte.",
    },
    "wissen.browse_hidden": {
        "en": "Cloudfree Studio does not show hidden folders.",
        "de": "Versteckte Ordner zeigt Cloudfree Studio nicht.",
    },
    "wissen.browse_library": {
        "en": "Under “Library” Cloudfree Studio only shows iCloud Drive.",
        "de": "Unter „Library“ zeigt Cloudfree Studio nur iCloud Drive.",
    },
    "wissen.browse_appdata": {
        "en": "Cloudfree Studio does not show program data under “AppData”.",
        "de": "Programmdaten unter „AppData“ zeigt Cloudfree Studio nicht.",
    },
    "wissen.browse_own_data": {
        "en": "These are Cloudfree Studio's own data or models.",
        "de": "Das sind eigene Daten oder Modelle von Cloudfree Studio.",
    },
    "wissen.no_access": {
        "en": "Cloudfree Studio may not access this folder. Allow it in System Settings under Privacy & Security.",
        "de": "Auf diesen Ordner darf Cloudfree Studio nicht zugreifen. Erlaube es in den Systemeinstellungen unter Datenschutz.",
    },
    "wissen.no_access_other": {
        "en": "Cloudfree Studio may not access this folder: your user account has no permission to read it.",
        "de": "Auf diesen Ordner darf Cloudfree Studio nicht zugreifen: Dein Benutzerkonto darf ihn nicht lesen.",
    },
    "wissen.unreadable_folder": {"en": "The folder could not be read.", "de": "Der Ordner ließ sich nicht lesen."},
    "wissen.home_folder": {"en": "Home folder", "de": "Benutzerordner"},
    "wissen.shortcut.documents": {"en": "Documents", "de": "Dokumente"},
    "wissen.shortcut.desktop": {"en": "Desktop", "de": "Schreibtisch"},
    # Reasons per file (stored in the index as text; see reason_text)
    "wissen.file.dataless": {"en": "only in the cloud, not downloaded", "de": "nur in der Cloud, nicht geladen"},
    "wissen.file.too_big": {"en": "too large (over {mb} MB)", "de": "zu groß (über {mb} MB)"},
    "wissen.file.no_text": {"en": "no text", "de": "kein Text"},
    "wissen.file.unreadable": {"en": "not readable", "de": "nicht lesbar"},
    "wissen.file.index_error": {"en": "could not be read in", "de": "ließ sich nicht einlesen"},
    "wissen.file.scan": {
        "en": "Probably a scan: its pages are pictures without text.",
        "de": "Vermutlich ein Scan: Die Seiten sind Bilder ohne Text.",
    },
    "wissen.file.password": {
        "en": "This PDF has a password. Save it here without one, then Studio reads it.",
        "de": "Dieses PDF hat ein Passwort. Speichere es hier ohne Passwort, dann liest Studio es.",
    },
    "wissen.file.office_locked": {
        "en": "This Office file has a password or an old format. Save it here without a password as .docx, .xlsx or .pptx, then Studio reads it.",
        "de": "Diese Office-Datei hat ein Passwort oder ein altes Format. Speichere sie hier ohne Passwort als .docx, .xlsx oder .pptx, "
              "dann liest Studio sie.",
    },
    "wissen.file.locked": {
        "en": "This file has a password. Save it here without one, then Studio reads it.",
        "de": "Diese Datei hat ein Passwort. Speichere sie hier ohne Passwort, dann liest Studio sie.",
    },
    "wissen.file.name": {
        "en": "The file name has characters Studio cannot read. Rename the file, then it is read.",
        "de": "Im Dateinamen stehen Zeichen, die Studio nicht lesen kann. Benenne die Datei um, dann wird sie gelesen.",
    },
    "wissen.file.folder_full": {
        "en": "not searched: this folder has reached the limit of {max} sections",
        "de": "wird nicht durchsucht: Dieser Ordner hat die Grenze von {max} Abschnitten erreicht",
    },
    "wissen.file.index_full": {
        "en": "not searched: your folders together have reached the limit of {max} sections",
        "de": "wird nicht durchsucht: Deine Ordner zusammen haben die Grenze von {max} Abschnitten erreicht",
    },
    # Status reasons
    "wissen.status.describing": {"en": "Image descriptions running", "de": "Bildbeschreibung läuft"},
    "wissen.status.embed_failed": {
        "en": "The model for the knowledge search could not be started",
        "de": "Das Modell für die Wissenssuche ließ sich nicht starten",
    },
    # Search
    "wissen.no_embed_model": {
        "en": "The model for the knowledge search is missing.",
        "de": "Das Modell für die Wissenssuche fehlt.",
    },
    "wissen.search_blocked": {
        "en": "Searching your folders is not possible right now: {reason}.",
        "de": "Gerade keine Suche in deinen Ordnern möglich: {reason}.",
    },
    "wissen.search_failed": {
        "en": "Searching your folders did not work: {error}",
        "de": "Die Suche in deinen Ordnern ging nicht: {error}",
    },
    "wissen.search_broken": {
        "en": "Searching your folders did not work, so the answer comes without them.",
        "de": "Die Suche in deinen Ordnern hat nicht geklappt, die Antwort kommt deshalb ohne sie.",
    },
    "wissen.folders_gone": {
        "en": "The chosen folders are no longer shared, so nothing was searched. "
              "Choose others, or share them again under Settings › Knowledge.",
        "de": "Die gewählten Ordner sind nicht mehr freigegeben, deshalb wurde nichts durchsucht. "
              "Wähle andere oder gib sie unter Einstellungen › Wissen wieder frei.",
    },
    # Passages for Qwen (model-facing; [W1] stays the same in every language)
    "wissen.where.page": {"en": "p. {n}", "de": "S. {n}"},
    "wissen.where.line": {"en": "from line {n}", "de": "ab Zeile {n}"},
    "wissen.prompt.file": {"en": "File", "de": "Datei"},
    "wissen.prompt.head": {
        "en": "Passages from your folders (excerpts, found for this question):",
        "de": "Fundstellen aus deinen Ordnern (Auszüge, für diese Frage gefunden):",
    },
    "wissen.prompt.chats": {
        "en": "Passages from earlier chats of the user (excerpts, found for this question; “User” and “Assistant” say who wrote it):",
        "de": "Fundstellen aus früheren Chats des Nutzers (Auszüge, für diese Frage gefunden; „Nutzer“ und „Assistent“ sagen, wer es schrieb):",
    },
    "wissen.prompt.chat": {"en": "Chat “{title}”, {date}", "de": "Chat „{title}“, {date}"},
    "wissen.prompt.tail": {
        "en": "Use the passages only if they fit the question, and then cite the source in square brackets "
              "as [W1], [W2] … If the answer is not in them, say so. Do not invent sources.",
        "de": "Nutze die Fundstellen nur, wenn sie zur Frage passen, und nenne die Quelle dann in eckigen "
              "Klammern als [W1], [W2] … Steht die Antwort nicht darin, sag das. Erfinde keine Quellen.",
    },
})

# GGUF on llama.cpp (every OS): its own folder and name. Index entries store the name.
EMBED_GGUF_FOLDER = "Qwen3-Embedding-0.6B-GGUF"
EMBED_GGUF_NAME = "Qwen3 Embedding 0.6B (GGUF)"
EMBED_NAME = EMBED_GGUF_NAME
# Name the MLX worker (Mac, up to 2.1.0) stored in the index; entries without a `model` key
# are from it too. Its vectors differ from the GGUF ones, so these files are embedded again.
LEGACY_MLX_EMBED_NAME = "Qwen3 Embedding 0.6B"
EMBED_BACKEND_ENV = "STUDIO_EMBED_BACKEND"
EMBED_BACKENDS = ("auto", "llamacpp")
# Values that were valid once and now mean "auto" (with a log warning)
EMBED_BACKENDS_REMOVED = ("mlx",)
# embedding_support() stats files: answers are reused this long (it runs on every /api/status)
SUPPORT_CACHE_SECONDS = 5.0
# memory gate fallback for a backend that names no `memory_bytes` (llama.cpp: its own value)
EMBED_MEMORY_BYTES = int(3.5 * 1024**3)
EMBED_IDLE_SECONDS = 120.0
EMBED_TIMEOUT = 120.0
EMBED_BATCH = 16

# tables as text, but no other files of the chat (CHAT_TEXT_EXTENSIONS): a folder can hold thousands of code and data files
TABLES = (".csv", ".tsv")
SUFFIXES = {".pdf": "pdf", **OFFICE_EXTENSIONS, **TEXT_EXTENSIONS, **dict.fromkeys(TABLES, "txt")}
# read in a separate process (extract_isolated); everything else is plain text
ISOLATED = {"pdf", *OFFICE_EXTENSIONS.values()}
TEXT_MAX_BYTES = 5 * 1024 * 1024
# What the person asked for looks this often whether it may go on
ASKED_POLL_SECONDS = 1.0
# this much text per file goes into the index (≈ 300k tokens, on the M5 about 40 s)
FILE_MAX_CHARS = 1_000_000
MAX_FILES_PER_FOLDER = 5000
# files beyond that are still counted (so the page can say how many are missing), up to here
COUNT_MAX = 200_000
MAX_FOLDERS = 20
DISKS_KEPT = 200  # drives of folders that schedules and the agent use, also of places a shared folder had before
# A small file can unpack to a thousand sections. Every section costs 2 KB of memory at a search, so a million costs 2 GB;
# a folder of 5000 long papers stays below its half
MAX_CHUNKS = 1_000_000
MAX_CHUNKS_PER_FOLDER = 500_000
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "site-packages", "Library", "Photos Library.photoslibrary"}
# Windows: program data in the home folder (like ~/Library on the Mac)
APPDATA = "AppData"
# Windows file attributes: hidden or system files and folders are left out like dot files
_WIN_HIDDEN = 0x2 | 0x4
CHUNK_TARGET = 900
CHUNK_MAX = 1400
CHUNK_OVERLAP = 150
TABLE_HEAD = 300  # so much of the first row of a table stands in each of its chunks
TOP_K = 6
# lab: hits were at 0.56–0.79; below that it is mostly noise (not measured on real folders).
# Smoke test 2026-12-16 with the real model: a fitting passage 0.57, an unrelated question
# ("What is on the sign?" about notes on the flat) still hit with 0.36. Lab: 0.56–0.79.
MIN_SCORE = 0.45
PASSAGE_MAX_CHARS = 1600
RESCAN_SECONDS = 600.0
AWAY_SECONDS = 60.0  # is the drive of a missing folder connected again?
BROWSE_MAX = 400
ID_RE = re.compile(r"^o-[0-9a-f]{8}$")
KEY_RE = re.compile(r"^[0-9a-f]{24}$")
ICLOUD = Path("Library/Mobile Documents/com~apple~CloudDocs")
# German text (kept for callers that import it); see wissen.file.dataless
DATALESS_REASON = msg("wissen.file.dataless", "de")
# search: compute this many rows at once in float32 (the index stays float16)
SCORE_BLOCK = 8192
_MB = PDF_MAX_BYTES // (1024 * 1024)
_TEXT_MB = 5
# how Finder shows the standard folders in German (on disk they have English names);
# in English Finder shows the names on disk
LOCAL_NAMES = {
    "Documents": "Dokumente",
    "Desktop": "Schreibtisch",
    "Downloads": "Downloads",
    "Pictures": "Bilder",
    "Movies": "Filme",
    "Music": "Musik",
    "Public": "Öffentlich",
}
# … and how the German Windows Explorer shows them (Linux keeps the table above, as before 2.0;
# XDG user folders of a German Linux already have German names on disk, e.g. ~/Dokumente).
LOCAL_NAMES_WINDOWS = {
    "Documents": "Dokumente",
    "Desktop": "Desktop",
    "Downloads": "Downloads",
    "Pictures": "Bilder",
    "Videos": "Videos",
    "Music": "Musik",
}


class WissenError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _err(status: int, key: str, **values: Any) -> WissenError:
    return WissenError(status, msg(key, **values))


def _limit(number: int) -> str:
    return f"{number:,}".replace(",", "\u202f")  # a narrow space is right in every language


# Stored index reasons that can be shown in another language (with their fixed values)
_REASON_KEYS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("wissen.file.dataless", {}),
    ("wissen.file.too_big", {"mb": _MB}),
    ("wissen.file.too_big", {"mb": _TEXT_MB}),
    ("wissen.file.no_text", {}),
    ("wissen.file.unreadable", {}),
    ("wissen.file.index_error", {}),
    ("wissen.file.name", {}),
    ("wissen.file.folder_full", {"max": _limit(MAX_CHUNKS_PER_FOLDER)}),
    ("wissen.file.index_full", {"max": _limit(MAX_CHUNKS)}),
    ("wissen.file.scan", {}),
    ("docs.office_locked", {}),
    ("docs.locked", {}),
    ("docs.save_word", {}),
    ("docs.broken_office", {}),
    ("docs.not_pdf", {}),
    ("docs.not_text", {}),
    ("docs.password", {}),
    ("docs.broken_pdf", {}),
    ("docs.empty_file", {}),
    ("docs.no_text", {}),
    ("docs.timeout", {}),
    ("docs.too_big", {"mb": _MB}),
)


# What these reasons were called before
_OLD_REASONS = {
    "only in iCloud, not downloaded": "wissen.file.dataless", "nur in iCloud, nicht geladen": "wissen.file.dataless",
    "Error while indexing": "wissen.file.index_error", "Fehler beim Indizieren": "wissen.file.index_error",
}
_SCANS_BEFORE = ("This PDF contains no readable text", "In diesem PDF steht kein lesbarer Text")
# Reasons written for attaching a file, and what they are called in a folder
_IN_FOLDER = {"docs.password": "wissen.file.password", "docs.office_locked": "wissen.file.office_locked",
              "docs.locked": "wissen.file.locked"}


def _is_scan(stored: Any) -> bool:
    return isinstance(stored, str) and stored.startswith(_SCANS_BEFORE)


def reason_text(stored: Any) -> Any:
    """A reason stored in the index, in the current language if it is a known catalog text."""
    if not isinstance(stored, str):
        return stored
    if stored in _OLD_REASONS:
        return msg(_OLD_REASONS[stored])
    if _is_scan(stored):
        return msg("wissen.file.scan")
    for key, values in _REASON_KEYS:
        if stored in i18n.all_langs(key, **values):
            return msg(_IN_FOLDER.get(key, key), **values)
    return stored


# ---- Embedding model (own process) ----------------------------------------------------------
class EmbeddingBackend(Protocol):
    """What `HelperService.call("embed", ...)` and the index use (`embedding_llamacpp.LlamaCppEmbedder`)."""

    backend_id: str  # "llamacpp"
    model_name: str  # stored in the index ("model"); another name = embed again
    model_dir: Path
    memory_bytes: int  # for the "small may run in parallel" memory gate

    @property
    def loaded(self) -> bool: ...
    def load(self) -> None: ...
    def embed(self, texts: list[str], query: bool = False) -> Any: ...  # (n, d) float32, L2-normalised
    def unload(self) -> None: ...
    def pids(self) -> list[int]: ...


_CHOICE_WARNED: set[str] = set()


def embed_backend_choice() -> str:
    """`STUDIO_EMBED_BACKEND`: "auto" (default) or "llamacpp" (both: llama.cpp).

    "mlx" was removed after 2.1.0 (`mlx-embeddings` is GPL-3.0) and, like any unknown
    value, means auto with a warning in the log.
    """
    raw = (os.environ.get(EMBED_BACKEND_ENV) or "").strip().lower()
    if raw and raw not in EMBED_BACKENDS:
        if raw not in _CHOICE_WARNED:  # once per value (this runs on every /api/status)
            _CHOICE_WARNED.add(raw)
            if raw in EMBED_BACKENDS_REMOVED:
                log.warning("%s=%r is no longer supported (knowledge runs on llama.cpp); using auto",
                            EMBED_BACKEND_ENV, raw)
            else:
                log.warning("%s=%r is unknown; using auto", EMBED_BACKEND_ENV, raw)
        return "auto"
    return raw or "auto"


def _gguf_file(path: Path) -> Path | None:
    from .llm_llamacpp import find_gguf

    try:
        return find_gguf(path)[0]
    except OSError:
        return None


def _llama_server_finder(settings: Any) -> Callable[[], Path | None]:
    from .llm_llamacpp import find_llama_server

    def find() -> Path | None:
        return find_llama_server(settings.engine_root, os.environ.get("STUDIO_LLAMA_SERVER") or None)

    return find


def gguf_model_name(model_file: Path) -> str:
    """Name of a GGUF embedding model in the index: the catalog model by name, others by file."""
    if model_file.name.lower().startswith("qwen3-embedding-0.6b"):
        return EMBED_GGUF_NAME
    return f"{model_file.stem} (GGUF)"


def create_embed_backend(settings: Any, folder: Path | None = None) -> EmbeddingBackend | None:
    """The embedding backend for this computer, or None (no model installed).

    A GGUF folder (`folder`, else `<models>/Qwen3-Embedding-0.6B-GGUF`) gives an own
    llama-server, on every OS. The server binary is looked up again at loading, so an
    engine installed later works without a restart. A folder without a GGUF file (such as
    the former MLX model `Qwen3-Embedding-0.6B-8bit`) gives None.
    """
    embed_backend_choice()  # logs a removed or unknown value; every choice is llama.cpp
    gguf_dir = Path(folder) if folder is not None else Path(settings.models_dir) / EMBED_GGUF_FOLDER
    model_file = _gguf_file(gguf_dir)
    if model_file is None:
        return None
    from .embedding_llamacpp import LlamaCppEmbedder
    from .llm_llamacpp import gpu_layers_setting

    finder = _llama_server_finder(settings)
    return LlamaCppEmbedder(
        gguf_dir,
        server_bin=finder(),
        server_finder=finder,
        run_dir=Path(settings.work_dir),
        gpu_layers=gpu_layers_setting("STUDIO_EMBED_GPU_LAYERS", "STUDIO_LLAMA_GPU_LAYERS"),
        model_name=gguf_model_name(model_file),
    )


_SUPPORT_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_SUPPORT_LOCK = threading.Lock()


def embedding_support(settings: Any, max_age: float = SUPPORT_CACHE_SECONDS) -> dict[str, Any]:
    """Can this computer have knowledge, and what is missing? Only stats files (no subprocess).

    {"supported", "backend": "llamacpp"|None, "model_installed", "engine_installed",
     "reason": None|"platform"|"model_missing"|"engine_missing"}. The same choice as
    `create_embed_backend`: llama.cpp on every OS.
    """
    choice = embed_backend_choice()
    key = (
        str(settings.models_dir), str(settings.engine_root), choice, os.environ.get("STUDIO_LLAMA_SERVER") or "",
        platform_support.os_name(),
    )
    now = time.monotonic()
    with _SUPPORT_LOCK:
        hit = _SUPPORT_CACHE.get(key)
        if hit is not None and now - hit[0] < max_age:
            return dict(hit[1])
    result = _embedding_support(settings, choice)
    with _SUPPORT_LOCK:
        _SUPPORT_CACHE.clear()
        _SUPPORT_CACHE[key] = (now, result)
    return dict(result)


def _embedding_support(settings: Any, choice: str) -> dict[str, Any]:
    models_dir = Path(settings.models_dir)
    gguf_installed = _gguf_file(models_dir / EMBED_GGUF_FOLDER) is not None
    if platform_support.os_name() not in ("macos", "linux", "windows"):
        return {"supported": False, "backend": None, "model_installed": gguf_installed,
                "engine_installed": False, "reason": "platform"}
    try:
        engine_installed = _llama_server_finder(settings)() is not None
    except OSError:
        engine_installed = False
    reason = None if gguf_installed and engine_installed else ("model_missing" if not gguf_installed else "engine_missing")
    return {"supported": True, "backend": "llamacpp", "model_installed": gguf_installed,
            "engine_installed": engine_installed, "reason": reason}


# ---- Folders ----------------------------------------------------------------------------------
def _hidden(part: str) -> bool:
    return part.startswith(".")


def _win_hidden(path: Path | str) -> bool:
    """Windows: a file or folder with the "hidden" or "system" attribute, or a junction
    (the old `Application Data` links in the home folder). Always False elsewhere."""
    if not platform_support.IS_WINDOWS:
        return False
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return False
    if getattr(st, "st_file_attributes", 0) & _WIN_HIDDEN:
        return True
    try:
        return bool(os.path.isjunction(path))
    except (AttributeError, OSError):
        return False


def _fold(path: Path | str) -> str:
    """Comparison key: APFS and NTFS ignore case and NFC/NFD, but `resolve()` keeps the
    spelling of the input (`~/library` is the same as `~/Library`). Windows paths are
    compared with "/" as the separator (`C:\\Users\\x` -> `c:/users/x`)."""
    text = str(path)
    if os.sep != "/":
        text = text.replace(os.sep, "/")
    return unicodedata.normalize("NFC", text).casefold().rstrip("/") or "/"


def _shown_path(folder_name: str, path: Path, base: Path) -> str:
    """Path of a file as people see it ("Documents/Contracts/lease.md"): the folder's
    name, then the path inside it, with "/" on every OS (index records, citations)."""
    rel = platform_support.relative_key(path, base)
    return f"{folder_name}/{rel}" if rel not in (None, ".") else folder_name


def _within(path: Path, base: Path) -> bool:
    """`path` is `base` or inside it (ignoring case)."""
    p, b = _fold(path), _fold(base)
    return p == b or p.startswith(b if b.endswith("/") else b + "/")


def _rel_parts(path: Path, base: Path) -> tuple[str, ...]:
    """Parts of `path` below `base` (only call when `_within` holds)."""
    return tuple(path.parts[len(base.parts):])


# On Linux a file name can be any bytes. Python marks those that are no UTF-8 with these characters, and Windows allows
# them in a name; no file and no answer of Studio can hold them
_NO_TEXT = re.compile("[\ud800-\udfff]")


def has_text_name(path: Path | str) -> bool:
    """Can the path be written down?"""
    return not _NO_TEXT.search(str(path))


def printable(path: Path | str) -> str:
    return _NO_TEXT.sub("\ufffd", str(path))


def left_out(path: Path) -> bool:
    """A file no search looks at. "~$Letter.docx": lock file of Word or Excel while the document is open."""
    return _hidden(path.name) or path.name.startswith("~$") or _win_hidden(path)


class Folders:
    """Shared folders (`ordner.json`, 0600). Only below `root` (your home folder) or on another drive of this computer.

    The folders on drives stand in a list of their own: 4.0.1 would take them out of the first one. It also writes the file
    without that list, so a copy of it lies in `drives.json`, for the time after that. `disks`: the drive a chosen folder lies
    on, by the path of the folder, also for the folders of schedules and of the agent."""

    def __init__(self, path: Path, root: Path, excluded: list[Path]) -> None:
        self.path = path
        self.root = root.expanduser()
        self.excluded = [p.expanduser() for p in excluded]
        self.drives = Drives()
        self._writing = threading.Lock()
        data = read_json(path, {})
        data = data if isinstance(data, dict) else {}
        more = data if "drives" in data else read_json(self._copy(), {})
        more = more if isinstance(more, dict) else {}
        rows = [row for part in (data.get("ordner"), more.get("drives")) if isinstance(part, list) for row in part]
        disks = more.get("disks")
        self.disks: dict[str, dict[str, Any]] = {
            key: disk for key, disk in (disks if isinstance(disks, dict) else {}).items() if isinstance(disk, dict)
            and isinstance(disk.get("path"), str) and isinstance(disk.get("name"), str) and isinstance(disk.get("id"), str | None)}
        # Enterprise shares no folders; a list on the volume was not made with Studio
        self.items: list[dict[str, Any]] = [] if enterprise.managed() else [i for i in rows if self._shared(i)]
        self.items.sort(key=lambda item: str(item.get("hinzugefuegt") or ""))
        if len(self.items) < len(rows):
            log.warning("%d shared folders in the list are not allowed and stay out", len(rows) - len(self.items))

    def _copy(self) -> Path:
        return self.path.with_name("drives.json")

    def _shared(self, row: Any) -> bool:
        """May this row of the file stay? The same rule as for a new folder: the list can come from a backup."""
        if not (isinstance(row, dict) and isinstance(row.get("id"), str) and ID_RE.match(row["id"])
                and isinstance(row.get("pfad"), str) and isinstance(row.get("name", ""), str)):
            return False
        if self.away(row) is not None:
            return True
        try:
            self.check(str(self._now(row["pfad"])))
        except WissenError:
            return False
        return True

    def allowed(self, item: dict[str, Any]) -> Path | None:
        """The folder of an entry as it is now, or None: not there, or not (any more) the one that was shared. A link in
        its place could lead to any other folder of the person."""
        now = self._now(item["pfad"])
        try:
            path = self.check(str(now)) if now else None
        except WissenError:
            return None
        return path if path and _fold(path) == _fold(now) else None

    # ---- Drives ------------------------------------------------------------------------------
    def _on_drive(self, path: Path) -> bool:
        """Does this folder belong on another drive, connected or not?"""
        return not _within(path, self._root()) and (_fold(path) in self.disks or platform_support.drive_place(path) is not None)

    def _now(self, raw: str) -> Path | None:
        """Where a chosen folder is now: its drive can have another letter today. None: another drive is in its place."""
        path = Path(raw)
        return self.drives.place_of(path, self.disks.get(_fold(path))) if self._on_drive(path) else path

    def current(self, path: Path) -> Path:
        """The same folder under the letter or name its drive has today."""
        return self._now(str(path)) or path

    def unplugged(self, raw: str) -> str | None:
        """The name of the drive a chosen folder lies on, if this drive is not connected. None: it is, or there is none."""
        path = Path(raw)
        if not self._on_drive(path):
            return None
        now = self._now(raw)
        return None if now is not None and self.drives.of(now) is not None else self._drive_name(path)[1]

    def away(self, item: dict[str, Any]) -> str | None:
        """Why the folder of an entry is not there right now, as a sentence. None: it is there, whether allowed or not."""
        name = self.unplugged(item["pfad"])
        if name is not None:
            return msg("wissen.away.other" if self.drives.of(Path(item["pfad"])) else "wissen.away.drive", name=name)
        now = self._now(item["pfad"])
        return None if now and os.path.isdir(now) else msg("wissen.away.folder")

    def moved(self, item: dict[str, Any]) -> Path | None:
        """The new path of a shared folder whose drive has another letter or name now."""
        now = self._now(item["pfad"])
        return now if now and _fold(now) != _fold(item["pfad"]) and os.path.isdir(now) else None

    def remember(self, path: Path) -> None:
        """The person chose this folder: from now on Studio knows its drive again, also for a schedule or the agent."""
        if self._note(path):
            self._save()

    def _note(self, path: Path) -> bool:
        drive = None if _within(path, self._root()) else self.drives.of(path)
        key = _fold(path)
        known = self.disks.get(key)
        if drive is None or known == note(drive) or known and known["id"] and not drive.id:  # this time it does not say one
            return False
        self.disks = {**{k: v for k, v in self.disks.items() if k != key}, key: note(drive)}
        return True

    def _save(self) -> None:
        with self._writing:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shared = {_fold(item["pfad"]) for item in self.items}
            old = [key for key in self.disks if key not in shared][:-DISKS_KEPT]
            disks = self.disks = {key: disk for key, disk in self.disks.items() if key not in old}
            far = [item for item in self.items if self._on_drive(Path(item["pfad"]))]
            more = {"drives": far, "disks": disks} if far or disks else {}
            if more or self._copy().exists():
                write_json(self._copy(), more, mode=0o600)
            write_json(self.path, {"ordner": [item for item in self.items if item not in far], **more}, mode=0o600)

    def _root(self) -> Path:
        try:
            return self.root.resolve()
        except OSError:
            return self.root

    def display(self, path: Path) -> str:
        """"~/Documents/Contracts": like Finder, relative to the home folder (German names in German)."""
        root = self._root()
        path = Path(path)
        if not _within(path, root):
            place, name = self._drive_name(path)
            return "/".join([name, *_rel_parts(path, place)]) if place else str(path)
        parts = list(_rel_parts(path, root))
        local = LOCAL_NAMES_WINDOWS if platform_support.IS_WINDOWS else LOCAL_NAMES
        if tuple(x.casefold() for x in parts[:3]) == tuple(x.casefold() for x in ICLOUD.parts):
            parts = ["iCloud Drive", *parts[3:]]
        elif parts and i18n.current_lang() == "de":
            for name, shown in local.items():
                if parts[0].casefold() == name.casefold():
                    parts[0] = shown
                    break
        return "~/" + "/".join(parts) if parts else "~"

    def _drive_name(self, path: Path) -> tuple[Path | None, str]:
        """The place and the name of the drive that holds a folder, also while it is not connected."""
        drive = self.drives.of(path)
        known = next(filter(None, (self.disks.get(_fold(folder)) for folder in (path, *path.parents))), None)
        if drive and (not known or not known["id"] or drive.id in (known["id"], None)):
            return drive.path, drive.name
        if known:  # its drive is not connected, or another one is in its place
            return Path(known["path"]), known["name"]
        place = platform_support.drive_place(path)
        return place, "" if place is None else place.name or str(place)[:2]

    def label(self, path: Path) -> str:
        """Name of a folder as Finder shows it."""
        path = Path(path)
        if not _within(path, self._root()):
            place, name = self._drive_name(path)
            return name if place and _fold(place) == _fold(path) else path.name or str(path)
        shown = self.display(path)
        return shown.rsplit("/", 1)[-1] if shown != "~" else msg("wissen.home_folder")

    def is_excluded(self, path: Path) -> bool:
        """Studio's own data and models are never knowledge."""
        for ex in self.excluded:
            try:
                ex = ex.resolve()
            except OSError:
                pass
            if _within(path, ex):
                return True
        return is_backup(path)

    def opens(self, path: Path) -> bool:
        """Does Studio look into this folder inside a shared one? The index and the list behind @ ask here."""
        name = path.name
        return not (_hidden(name) or name in SKIP_DIRS or name.endswith((".app", ".photoslibrary", ".bundle"))
                    or self.is_excluded(path) or _win_hidden(path) or self.is_foreign(path))

    def is_foreign(self, path: Path) -> bool:
        """On another drive: a folder of a system, or the home folder of somebody else."""
        return not _within(path, self._root()) and is_foreign(path)

    def _is_library(self, path: Path) -> bool:
        """Below ~/Library, but not in iCloud Drive (Studio may go there)."""
        root = self._root()
        return _within(path, root / "Library") and not _within(path, root / ICLOUD)

    def _is_appdata(self, path: Path) -> bool:
        """Windows: below ~/AppData (program data, the sibling of ~/Library)."""
        return platform_support.IS_WINDOWS and _within(path, self._root() / APPDATA)

    def _is_hidden_below(self, path: Path, root: Path) -> bool:
        """A hidden part between the home folder and `path` (dot names; on Windows also the attribute)."""
        parts = _rel_parts(path, root)
        if any(_hidden(part) for part in parts):
            return True
        if platform_support.IS_WINDOWS:
            current = root
            for part in parts:
                current = current / part
                if _win_hidden(current):
                    return True
        return False

    def _check_drive(self, path: Path) -> Drive:
        """Outside the home folder: only on another drive of this computer, and there nothing hidden and nothing that
        belongs to a system or to somebody else. The drive itself may only be looked at."""
        drive = self.drives.of(path)
        if drive is None:
            raise _err(422, "wissen.outside_home")
        if drive.network:
            raise _err(422, "wissen.network", name=drive.name)
        if self._is_hidden_below(path, drive.path):
            raise _err(422, "wissen.hidden")
        folder = drive.path
        for n, part in enumerate(_rel_parts(path, drive.path)):
            folder = folder / part
            if is_foreign(folder, top=n == 0):
                raise _err(422, "wissen.foreign")
            if is_backup(folder):
                raise _err(422, "wissen.own_data")
        return drive

    def check(self, raw: str) -> Path:
        """Check a path: a folder below the home folder or on another drive, not hidden, not Studio's data."""
        text = (raw or "").strip()
        if not text:
            raise _err(422, "wissen.choose_folder")
        try:
            p = Path(text).expanduser()
            if not p.is_absolute():
                p = self.root / p
            p = p.resolve(strict=True)
        except (OSError, RuntimeError, ValueError):  # "~somebody" who is not there; ValueError: a zero byte in the path
            raise _err(404, "wissen.folder_missing") from None
        if not p.is_dir():
            raise _err(422, "wissen.not_a_folder")
        if not has_text_name(p):
            raise _err(422, "wissen.folder_name")
        root = self._root()
        if _fold(p) == _fold(root):
            raise _err(422, "wissen.whole_home")
        if not _within(p, root):
            drive = self._check_drive(p)
            if _fold(p) == _fold(drive.path):
                raise _err(422, "wissen.whole_drive")
            if _within(root, p):
                raise _err(422, "wissen.whole_home")
            if self.is_excluded(p):
                raise _err(422, "wissen.own_data")
            return p
        if self._is_hidden_below(p, root):
            raise _err(422, "wissen.hidden")
        if self._is_library(p):
            raise _err(422, "wissen.library")
        if self._is_appdata(p):
            raise _err(422, "wissen.appdata")
        if self.is_excluded(p):
            raise _err(422, "wissen.own_data")
        return p

    def add(self, raw: str) -> dict[str, Any]:
        p = self.check(raw)
        if len(self.items) >= MAX_FOLDERS:
            raise _err(409, "wissen.too_many_folders", max=MAX_FOLDERS)
        self._apart(p)
        # the same folder gets the same id again: saved collections and schedules keep it
        folder_id = "o-" + hashlib.sha256(_fold(p).encode("utf-8")).hexdigest()[:8]
        if self.get(folder_id) is not None:
            folder_id = "o-" + secrets.token_hex(4)
        item = {"id": folder_id, "pfad": str(p), "name": self.label(p), "hinzugefuegt": now_iso()}
        self.items.append(item)
        self._note(p)
        self._save()
        return item

    def _apart(self, p: Path, but: dict[str, Any] | None = None) -> None:
        """No shared folder (`but`: except this one) is `p`, lies in it or around it."""
        for item in self.items:
            if item is but:
                continue
            other = Path(item["pfad"])
            if _fold(p) == _fold(other):
                raise _err(409, "wissen.already_shared")
            if _within(p, other):
                raise _err(409, "wissen.inside_shared", name=other.name)
            if _within(other, p):
                raise _err(409, "wissen.contains_shared", name=other.name)

    def move(self, item: dict[str, Any], raw: str) -> None:
        """A shared folder has a new place. It keeps its id, so collections, schedules and old answers still know it."""
        p = self.check(raw)
        self._apart(p, item)
        old = _fold(item["pfad"])
        self._note(p)
        if old in self.disks:  # a schedule can still name the old place: it needs to know its drive, and is now the newest here
            self.disks = {**{key: disk for key, disk in self.disks.items() if key != old}, old: self.disks[old]}
        item.update(pfad=str(p), name=self.label(p))
        self._save()

    def remove(self, folder_id: str) -> dict[str, Any] | None:
        for i, item in enumerate(self.items):
            if item["id"] == folder_id:
                del self.items[i]
                self._save()
                return item
        return None

    def get(self, folder_id: str) -> dict[str, Any] | None:
        return next((i for i in self.items if i["id"] == folder_id), None)

    # ---- Choosing folders (settings) --------------------------------------------------------
    def browse(self, raw: str | None) -> dict[str, Any]:
        """Subfolders of a folder for the picker (names only, no files)."""
        root = self._root()
        if raw:
            p = Path(raw).expanduser()
            try:
                p = p.resolve(strict=True)
            except (OSError, RuntimeError, ValueError):
                raise _err(404, "wissen.folder_missing") from None
        else:
            p = root
        at_root = _fold(p) == _fold(root)
        drive = None
        if not _within(p, root):
            if self.drives.of(p) is None:
                raise _err(422, "wissen.browse_outside_home")
            drive = self._check_drive(p)
            if self.is_excluded(p):
                raise _err(422, "wissen.browse_own_data")
        elif not at_root:
            # as when sharing: nothing hidden (~/.ssh), nothing under Library except iCloud Drive,
            # not Studio's own data
            if self._is_hidden_below(p, root):
                raise _err(422, "wissen.browse_hidden")
            if self._is_library(p):
                raise _err(422, "wissen.browse_library")
            if self._is_appdata(p):
                raise _err(422, "wissen.browse_appdata")
            if self.is_excluded(p):
                raise _err(422, "wissen.browse_own_data")
        if not p.is_dir():
            raise _err(422, "wissen.not_a_folder")
        entries: list[dict[str, Any]] = []
        try:
            with os.scandir(p) as it:
                for e in it:
                    if _hidden(e.name) or not has_text_name(e.name) or not e.is_dir(follow_symlinks=False):
                        continue
                    child = Path(e.path)
                    if at_root and e.name.casefold() == "library":
                        continue
                    if platform_support.IS_WINDOWS and (
                        (at_root and e.name.casefold() == APPDATA.casefold()) or _win_hidden(child)
                    ):
                        continue
                    if self.is_excluded(child) or drive and is_foreign(child, top=_fold(p) == _fold(drive.path)):
                        continue
                    entries.append({"name": self.label(child), "pfad": str(child)})
        except PermissionError:
            raise _err(403, "wissen.no_access" if platform_support.IS_MACOS else "wissen.no_access_other") from None
        except OSError:
            raise _err(422, "wissen.unreadable_folder") from None
        entries.sort(key=lambda x: x["name"].casefold())
        if at_root or drive and _fold(p) == _fold(drive.path):
            parent = None
        elif _fold(p) == _fold(root / ICLOUD):
            # above iCloud Drive there is only Library: back to the home folder
            parent = str(root)
        else:
            parent = str(p.parent)
        why = None
        try:
            self.check(str(p))
        except WissenError as exc:
            why = exc.detail
        return {
            "pfad": str(p),
            "name": self.label(p),
            "anzeige": "/".join([drive.name, *_rel_parts(p, drive.path)]) if drive else self.display(p),
            "eltern": parent,
            "ordner": entries[:BROWSE_MAX],
            "mehr": max(0, len(entries) - BROWSE_MAX),
            "waehlbar": why is None,
            # why this folder itself cannot be shared
            "grund": why,
            "laufwerke": [{"name": d.name, "pfad": str(d.path), "netz": d.network} for d in self.drives.all(AGAIN_SECONDS)
                          if not _within(d.path, root)],
        }

    def shortcuts(self) -> list[dict[str, str]]:
        root = self._root()
        out = []
        if not platform_support.IS_MACOS:
            # Windows: the standard folders (Explorer names); Linux: the XDG user folders
            # (`~/.config/user-dirs.dirs`, already localised on disk, e.g. ~/Dokumente)
            folders = _linux_user_dirs(root) if platform_support.IS_LINUX else {}
            for key, rel in (("DOCUMENTS", "Documents"), ("DESKTOP", "Desktop"), ("DOWNLOAD", "Downloads")):
                p = folders.get(key) or root / rel
                if p.is_dir() and _within(p, root) and _fold(p) != _fold(root):
                    out.append({"name": self.label(p), "pfad": str(p)})
            return out
        for name, rel in (
            (msg("wissen.shortcut.documents"), "Documents"),
            (msg("wissen.shortcut.desktop"), "Desktop"),
            ("Downloads", "Downloads"),
            ("iCloud Drive", str(ICLOUD)),
        ):
            p = root / rel
            if p.is_dir():
                out.append({"name": name, "pfad": str(p)})
        return out


def _linux_user_dirs(root: Path) -> dict[str, Path]:
    """XDG user folders from `~/.config/user-dirs.dirs` (`XDG_DOCUMENTS_DIR="$HOME/Dokumente"`)."""
    out: dict[str, Path] = {}
    try:
        text = (root / ".config" / "user-dirs.dirs").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return out
    for line in text.splitlines():
        m = re.match(r'^\s*XDG_([A-Z]+)_DIR\s*=\s*"(.*)"\s*$', line)
        if not m:
            continue
        value = m.group(2)
        if value.startswith("$HOME/"):
            path = root / value[len("$HOME/"):]
        elif value.startswith("/"):
            path = Path(value)
        else:
            continue
        out[m.group(1)] = path
    return out


# ---- Reading and splitting text -----------------------------------------------------------------
def chunk_text(text: str, seite: int | None = None, track_lines: bool = False) -> list[dict[str, Any]]:
    """Paragraphs into chunks of about CHUNK_TARGET characters; long paragraphs split with overlap."""
    out: list[dict[str, Any]] = []
    buf: list[str] = []
    buf_line: int | None = None
    size = 0

    def flush() -> None:
        nonlocal buf, size, buf_line
        if buf:
            out.append({"text": "\n\n".join(buf), "seite": seite, "zeile": buf_line if track_lines else None})
        buf, size, buf_line = [], 0, None

    # count line numbers step by step (not from the start for every paragraph: with 1 million
    # characters of short paragraphs that would take seconds holding the GIL)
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
                    # cut at the end of a sentence or word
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


def table_chunks(text: str) -> list[dict[str, Any]]:
    """The rows of a CSV file in chunks. Each begins with the first row, which says what the columns are; `zeile` is its first own row."""
    out: list[dict[str, Any]] = []
    rows: list[str] = []
    head = ""
    size = at = 0

    def flush() -> None:
        if rows:
            out.append({"text": "\n".join([head[:TABLE_HEAD], *rows] if out else rows), "seite": None, "zeile": at})
        rows.clear()

    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        head = head or line
        for i in range(0, len(line), CHUNK_MAX):  # one endless row
            piece = line[i:i + CHUNK_MAX]
            if rows and size + len(piece) > CHUNK_TARGET:
                flush()
            if not rows:
                at, size = n, 0
            rows.append(piece)
            size += len(piece) + 1
    flush()
    return out


def _too_big(kind: str, size: int) -> str | None:
    if kind in ISOLATED:
        return msg("wissen.file.too_big", mb=_MB) if size > PDF_MAX_BYTES else None
    return msg("wissen.file.too_big", mb=_TEXT_MB) if size > TEXT_MAX_BYTES else None


class _Scan(Exception):
    """A scanned PDF whose text cannot be recognized here (yet)."""

    def __init__(self, pages: int) -> None:
        super().__init__(pages)
        self.pages = pages


class OnlyOnline(OSError):
    """The file is only in the cloud: reading it would download it."""


_READ = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)


def _open_inside(path: Path, base: Path) -> int:
    """Opens a file below `base` for reading, without following a link anywhere below it. FileNotFoundError: there is one."""
    if os.open in os.supports_dir_fd:
        at = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        parts = path.relative_to(base).parts
        for n, part in enumerate(parts, 1):
            try:
                inside = os.open(part, _READ if n == len(parts) else os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise FileNotFoundError(errno.ENOENT, "a link", str(path)) from exc
                raise
            finally:
                os.close(at)
            at = inside
        return at
    # Windows: open it, then see whether the same file is there without any link
    fd = os.open(path, _READ)
    try:
        real = path.resolve(strict=True)
        with open(real, "rb") as there:
            if _fold(real) == _fold(path) and _within(real, base) and os.path.sameopenfile(fd, there.fileno()):
                return fd
        raise FileNotFoundError(errno.ENOENT, "a link", str(path))
    except BaseException:
        os.close(fd)
        raise


def read_shared(path: Path, base: Path, most: int) -> bytes:
    """At most `most` + 1 bytes of a file in the shared folder `base` (from `Folders.allowed`), for the index and for @.

    The list of the files can be hours old, and somebody else may write in the folder (a synced or a common one). So the
    question is what is there now: a regular file on this computer, reached without a link. FileNotFoundError: it is not."""
    if platform_support.only_online(path.lstat()):
        raise OnlyOnline(str(path))
    fd = _open_inside(path, base)
    try:
        st = os.fstat(fd)
        if not stat_mod.S_ISREG(st.st_mode):  # before `fdopen`: it refuses a folder and leaves it open
            raise FileNotFoundError(errno.ENOENT, "not a file", str(path))
        if platform_support.only_online(st):
            raise OnlyOnline(str(path))
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as file:
        return file.read(most + 1)


def _bytes(path: Path, kind: str, base: Path | None) -> bytes:
    try:
        data = read_shared(path, base or path.parent, PDF_MAX_BYTES if kind in ISOLATED else TEXT_MAX_BYTES)
    except OnlyOnline:
        raise _err(422, "wissen.file.dataless") from None
    big = _too_big(kind, len(data))
    if big:
        raise WissenError(413, big)
    return data


def read_text_file(path: Path, base: Path | None = None) -> list[dict[str, Any]]:
    data = _bytes(path, "text", base)
    try:
        text = clean_text(_decode_text(data))
    except DocumentError as exc:
        raise WissenError(422, exc.detail) from exc
    if not text:
        raise _err(422, "wissen.file.no_text")
    if path.suffix.lower() in TABLES:
        return table_chunks(text[:FILE_MAX_CHARS])
    return chunk_text(text[:FILE_MAX_CHARS], None, track_lines=True)


async def read_file(
    path: Path, kind: str, base: Path | None = None, recognize: Callable[[bytes, int], Awaitable[str]] | None = None
) -> list[dict[str, Any]]:
    """Chunks of a file in the shared folder `base`; PDF and Office files in a separate process with a time limit.

    `recognize(data, pages)`: the text in the pictures of a scanned PDF."""
    if kind not in ISOLATED:
        return await asyncio.to_thread(read_text_file, path, base)
    data = await asyncio.to_thread(_bytes, path, kind, base)
    try:
        doc = await extract_isolated(path.name, data, EXTRACT_TIMEOUT, FILE_MAX_CHARS)
    except DocumentError as exc:
        if exc.scan is None or recognize is None:
            raise WissenError(exc.status, msg("wissen.file.scan") if _is_scan(exc.detail) else exc.detail) from exc
        doc = from_scan(path.name, data, await recognize(data, exc.scan), exc.scan, FILE_MAX_CHARS)
    chunks: list[dict[str, Any]] = []
    for page in doc.get("pages") or []:
        text = str(page.get("text") or "")
        if text.strip():
            # Word and Excel files name no pages; the page of a presentation is its slide
            chunks.extend(chunk_text(text, (int(page.get("n") or 0) or None) if kind in PAGED else None))
    return chunks


def where(item: dict[str, Any]) -> str:
    """"p. 3" (PDF) or "from line 12" (text) in the UI language; empty if unknown."""
    if item.get("seite"):
        return msg("wissen.where.page", n=str(item["seite"]))
    if item.get("zeile"):
        return msg("wissen.where.line", n=str(item["zeile"]))
    return ""


def render_passages(passages: list[dict[str, Any]]) -> str:
    """Passages for Qwen, before the question (UI language): from the folders, then from earlier
    chats (`chat_id`, chat_search.recall). Empty if there are none."""
    rows: list[str] = []
    chats: list[str] = []
    for p in passages:
        if not isinstance(p, dict) or not p.get("text"):
            continue
        if p.get("chat_id"):
            label = msg("wissen.prompt.chat", title=str(p.get("name") or ""), date=str(p.get("date") or "")[:10])
            chats.append(f"[W{p.get('n')}] {label}\n{str(p['text'])[:PASSAGE_MAX_CHARS]}")
            continue
        label = str(p.get("rel") or p.get("name") or msg("wissen.prompt.file"))
        at = where(p)
        rows.append(f"[W{p.get('n')}] {label}{', ' + at if at else ''}\n{str(p['text'])[:PASSAGE_MAX_CHARS]}")
    if not rows and not chats:
        return ""
    return "\n\n".join([
        *([msg("wissen.prompt.head"), *rows] if rows else []),
        *([msg("wissen.prompt.chats"), *chats] if chats else []),
        msg("wissen.prompt.tail"),
    ])


# ---- Index ------------------------------------------------------------------------------------
def index_model(head: dict[str, Any]) -> str:
    """Model that embedded an index entry (entries without the key are from the old MLX model)."""
    return str(head.get("model") or LEGACY_MLX_EMBED_NAME)


def file_key(path: Path) -> str:
    return hashlib.sha1(str(path).encode("utf-8", "surrogatepass")).hexdigest()[:24]


class WissenIndex:
    """Per file: <key>.json (chunks, origin) and <key>.npy (vectors, float16). Thread-safe.

    Memory (Qwen runs in the same process): only the header data per file is kept in memory
    (without chunk texts, with `n_chunks`). The vectors of all files become one contiguous
    float16 matrix at the first search; computing happens block by block in float32. When
    the index changes (indexing), the matrix is dropped and read from disk again at the next
    search; `top` reads the texts of the hits from the .json files.
    """

    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.entries: dict[str, dict[str, Any]] = {}
        self._loaded = False
        self._lock = threading.Lock()
        # (matrix float16 (n, d), key per row, row in the file) for the model in _matrix_model
        self._matrix: tuple[Any, list[str], Any] | None = None
        self._matrix_model: str | None = None
        # a search found damaged vectors: their files must be scanned and embedded again
        self.damaged = False

    @staticmethod
    def _head(meta: dict[str, Any]) -> dict[str, Any]:
        """Header data without the chunk texts (they stay on disk)."""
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
                    if meta["chunks"] and not self._complete(key, meta):
                        continue  # not in the index: the next scan embeds the file again
                    self.entries[key] = self._head(meta)
            self._loaded = True
            self._matrix = None

    def _complete(self, key: str, meta: dict[str, Any]) -> bool:
        """The vector file is there and not cut off (float16 = 2 bytes per number)."""
        try:
            size = (self.dir / f"{key}.npy").stat().st_size
        except OSError:
            return False
        dims = meta.get("dims")
        return size > len(meta["chunks"]) * 2 * (dims if isinstance(dims, int) else 1)

    def put(self, key: str, meta: dict[str, Any], vectors: Any | None) -> None:
        import numpy as np

        self.ensure_loaded()
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if vectors is not None and len(meta.get("chunks") or []):
            tmp = self.dir / f".{key}.{secrets.token_hex(4)}.npy"
            with open(tmp, "wb") as f:
                np.save(f, np.asarray(vectors, dtype=np.float16), allow_pickle=False)
                f.flush()
                os.fsync(f.fileno())  # as in storage.write_json: else a power cut can leave an empty file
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

    def rename(self, key: str, new_key: str, changes: dict[str, Any]) -> None:
        """The same file under another path: its passages and vectors stay."""
        meta = read_json(self.dir / f"{key}.json")
        if not isinstance(meta, dict) or not KEY_RE.match(new_key):
            return
        meta.update(changes)
        with self._lock:
            if new_key != key:  # half of it after a power cut is no entry: the file is read again then
                (self.dir / f"{new_key}.npy").unlink(missing_ok=True)
                if (self.dir / f"{key}.npy").exists():
                    os.replace(self.dir / f"{key}.npy", self.dir / f"{new_key}.npy")
            write_json(self.dir / f"{new_key}.json", meta, mode=0o600)
            if new_key != key:
                (self.dir / f"{key}.json").unlink(missing_ok=True)
            self.entries.pop(key, None)
            self.entries[new_key] = self._head(meta)
            self._matrix = None

    def clean_partial(self) -> int:
        """Remove half-written vector files of an interrupted run (`.<key>.<hex>.npy`)."""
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

    def room(self, folder: str, key: str = "") -> tuple[int, int]:
        """How many chunks there is room for, besides those of the file `key`: (in the folder, in the whole index)."""
        own = everything = 0
        for other, head in self.snapshot().items():
            if other != key and not head.get("fehler"):
                n = int(head.get("n_chunks") or 0)
                everything += n
                own += n if head.get("ordner") == folder else 0
        return MAX_CHUNKS_PER_FOLDER - own, MAX_CHUNKS - everything

    def _build_matrix(self, model: str | None = None) -> tuple[Any, list[str], Any] | None:
        """All vectors (of `model`, if given) as one float16 matrix (in the thread, under the lock)."""
        import numpy as np

        wanted = [(key, int(head["n_chunks"]), head) for key, head in self.entries.items()
                  if head.get("n_chunks") and not head.get("fehler")
                  # vectors of another model are not comparable (embedded again soon)
                  and (model is None or index_model(head) == model)]
        # filled in place: the vectors of all files are never there twice
        mat: Any = None
        at = 0
        keys: list[str] = []
        rows = []
        bad: list[str] = []
        for key, n, head in wanted:
            try:
                vec = np.load(self.dir / f"{key}.npy", allow_pickle=False)
            except Exception:  # noqa: BLE001 - a damaged file can raise nearly anything
                bad.append(key)
                continue
            if vec.ndim != 2 or vec.shape != (n, head.get("dims", vec.shape[-1])):
                bad.append(key)
                continue
            if mat is None:
                mat = np.empty((sum(n for _, n, _ in wanted), vec.shape[1]), dtype=np.float16)
            if vec.shape[1] != mat.shape[1]:
                continue
            mat[at : at + n] = vec
            at += n
            keys.extend([key] * n)
            rows.append(np.arange(n, dtype=np.int32))
        if bad:
            log.warning("Knowledge: %d damaged vector file(s), indexing them again", len(bad))
            for key in bad:
                del self.entries[key]
            self.damaged = True
        if mat is None:
            return None
        return mat[:at], keys, np.concatenate(rows)

    def _chunk(self, key: str, i: int, cache: dict[str, Any]) -> dict[str, Any] | None:
        if key not in cache:
            meta = read_json(self.dir / f"{key}.json")
            cache[key] = meta if isinstance(meta, dict) else None
        meta = cache[key]
        chunks = (meta or {}).get("chunks") or []
        return chunks[i] if 0 <= i < len(chunks) and isinstance(chunks[i], dict) else None

    def top(self, query: Any, k: int = TOP_K, min_score: float | None = None, model: str | None = None,
            folder: str | list[str] | None = None) -> list[dict[str, Any]]:
        """Best chunks for a query vector; with `model` only files embedded by that model."""
        import numpy as np

        if min_score is None:
            min_score = MIN_SCORE

        self.ensure_loaded()
        with self._lock:
            if self._matrix is None or self._matrix_model != model:
                self._matrix = self._build_matrix(model)
                self._matrix_model = model
            if self._matrix is None:
                return []
            mat, keys, rows = self._matrix
            entries = dict(self.entries)
        q = np.asarray(query, dtype=np.float32).reshape(-1)
        if mat.shape[1] != q.shape[0]:
            return []
        # block by block in float32: never a second full matrix in memory
        scores = np.empty(mat.shape[0], dtype=np.float32)
        for start in range(0, mat.shape[0], SCORE_BLOCK):
            block = mat[start : start + SCORE_BLOCK]
            scores[start : start + block.shape[0]] = block.astype(np.float32) @ q
        if folder is not None:
            allowed = {folder} if isinstance(folder, str) else set(folder)
            for index, key in enumerate(keys):
                if entries.get(key, {}).get("ordner") not in allowed:
                    scores[index] = -np.inf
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


# ---- Indexing when idle ---------------------------------------------------------------------------
class Wissen:
    """Folders, index, background indexing and search."""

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
        scan_way: Callable[[int, int], tuple[dict[str, Any] | None, str]] = lambda pages, size: (None, ""),
        scan_text: Callable[[bytes, threading.Event], Awaitable[str]] | None = None,
    ) -> None:
        """`scan_way(pages, size)` and `scan_text(data, stop)`: the text recognition for scanned PDFs (workflows.py)."""
        self.scan_way = scan_way
        self.scan_text = scan_text
        root_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.folders = Folders(root_dir / "ordner.json", home_root, excluded)
        self.index = WissenIndex(root_dir / "index")
        self.service = service
        self.gate = gate
        self.slot = slot
        self.enabled = enabled
        self.memory_gate = memory_gate
        # too little memory for the search: unload idle models (True if something was freed)
        self.free_memory = free_memory
        self.on_change = on_change
        self.poll_seconds = poll_seconds
        self.rescan_seconds = rescan_seconds
        self.state = "leer"
        self.reason: str | None = None
        self.current: str | None = None
        self.todo: list[dict[str, Any]] | None = None
        # rescan requested (folder added/removed, "Rescan"). Only `step` then resets `todo`:
        # a step that is embedding a file right now keeps working with its list (otherwise
        # `todo.pop` on None).
        self._rescan = False
        # "Look through again": also try the files that failed before
        self._retry = False
        # the person waits for it (a new folder, "Read now"), until everything is read
        self.asked = False
        # only the image descriptions are in the way
        self._queued = False
        # last scan per folder: files over the limit, files in other formats, no access
        self.scanned: dict[str, dict[str, Any]] = {}
        self._next_scan = 0.0
        # folders that were not there at the last scan (a drive that is not connected)
        self._away: set[str] = set()
        self._moving = threading.Lock()
        # model of the last scan: another backend (model installed, removed) means a new scan
        self._scanned_model: str | None = None
        self.waker = Waker()

    @property
    def available(self) -> bool:
        return self.service is not None and self.service.available

    @property
    def embed_backend(self) -> Any:
        return getattr(self.service, "backend", None) if self.service is not None else None

    @property
    def embed_model_name(self) -> str:
        """Name the index stores per file (`model`); `EMBED_NAME` if the backend tells none."""
        return str(getattr(self.embed_backend, "model_name", None) or EMBED_NAME)

    def wake(self, rescan: bool = False, retry: bool = False, asked: bool = False) -> None:
        if rescan:
            self._rescan = True
        if retry:
            self._retry = True
        if asked:
            self.asked = True
        self.waker.wake()

    def goes_first(self, at_once: bool = False) -> bool:
        """Do the image descriptions wait for the folders? `at_once`: also the one that is being written."""
        return (self.asked or not at_once) and (self._queued or self.state in ("prueft", "arbeitet"))

    def _busy(self) -> str | None:
        return self.gate.busy_reason(self.asked)

    def unread(self, folders: list[str] | None = None) -> int | None:
        """Files of the shared folders (of `folders`) that are not read yet. None: Studio has not looked yet."""
        if self.todo is None or self._rescan:
            return None
        return sum(1 for t in self.todo if folders is None or t["ordner"] in folders)

    def new_folders(self, folders: list[str] | None = None) -> int:
        """Shared folders (of `folders`) Studio has not looked into and knows nothing of."""
        new = {i for i in self._folder_ids() if folders is None or i in folders} - self.scanned.keys() - self._away
        return len(new - {e.get("ordner") for e in self.index.snapshot().values()}) if new else 0

    def _folder_ids(self) -> set[str]:
        return {i["id"] for i in self.folders.items}

    def _set(self, state: str, reason: str | None = None, current: str | None = None) -> None:
        if (state, reason, current) != (self.state, self.reason, self.current):
            self.state, self.reason, self.current = state, reason, current
            if self.on_change:
                try:
                    self.on_change()
                except Exception:  # noqa: BLE001
                    log.exception("Status update of the knowledge failed")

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
            "asked": self.asked,
            **stats,
            "model": (getattr(self.embed_backend, "model_name", None) or self.service.name) if self.service is not None else None,
            "backend": getattr(self.embed_backend, "backend_id", None),
        }

    def back(self) -> bool:
        """Is a folder there again that was missing at the last scan?"""
        return any(item["id"] in self._away and self.folders.away(item) is None for item in list(self.folders.items))

    def folders_view(self) -> list[dict[str, Any]]:
        if self.follow() or self.back():
            self.wake(rescan=True)
        # count in one pass over the index (do not filter everything per folder)
        counts: dict[str, list[int]] = {}
        looked = self.todo is not None and not self._rescan
        todo = {t["key"]: t["ordner"] for t in self.todo or []}
        waiting, done = Counter(todo.values()), Counter()
        for key, e in self.index.snapshot().items():
            c = counts.setdefault(str(e.get("ordner")), [0, 0, 0, 0])
            done[str(e.get("ordner"))] += key not in todo
            if e.get("braucht"):  # over the limit: not broken, only left out
                c[3] += 1
            elif e.get("fehler"):
                c[2] += 1
            else:
                c[0] += 1
                c[1] += int(e.get("n_chunks") or 0)
        out = []
        for item in self.folders.items:
            files, chunks, errors, full = counts.get(item["id"], (0, 0, 0, 0))
            scanned = {"uebersprungen": 0, "andere": 0, "other_office": 0, "gesperrt": False, **self.scanned.get(item["id"], {})}
            scanned["uebersprungen"] += full
            away = self.folders.away(item)
            out.append({
                **item,
                "anzeige": self.folders.display(Path(item["pfad"])),
                "dateien": files,
                "abschnitte": chunks,
                "fehler": errors,
                # how far reading is; "offen" is None while Studio has not looked into the folder
                "gelesen": done[item["id"]],
                "offen": waiting[item["id"]] if looked else None,
                "fehlt": away is not None,
                "warum": away,
                **scanned,
            })
        return out

    def errors_view(self, limit: int = 20) -> list[dict[str, Any]]:
        bad = [e for e in self.index.snapshot().values() if e.get("fehler")]
        bad.sort(key=lambda e: str(e.get("indexed_at") or ""), reverse=True)
        return [{"name": e.get("name"), "rel": e.get("rel"), "grund": self._reason(e)} for e in bad[:limit]]

    def _reason(self, entry: dict[str, Any]) -> Any:
        why = self.scan_way(entry["scan"], int(entry.get("size") or 0))[1] if entry.get("scan") else ""
        return " ".join(filter(None, (reason_text(entry.get("fehler")), why)))

    def scans_view(self) -> dict[str, Any] | None:
        """Scanned PDFs that could be read after a download: how many, and which model (`{id, size_bytes}`)."""
        ways = [self.scan_way(e["scan"], int(e.get("size") or 0))[0] for e in self.index.snapshot().values() if e.get("scan")]
        waiting = [way["model"] for way in ways if way and way["model"]]
        return {"count": len(waiting), "model": waiting[0]} if waiting else None

    # ---- Folders ---------------------------------------------------------------------------
    def add_folder(self, raw: str) -> dict[str, Any]:
        item = self.folders.add(raw)
        self.wake(rescan=True, asked=True)
        return item

    def remove_folder(self, folder_id: str) -> bool:
        item = self.folders.remove(folder_id)
        if item is None:
            return False
        keys = [k for k, e in self.index.snapshot().items() if e.get("ordner") == folder_id]
        self.index.drop(keys)
        self.wake(rescan=True)
        return True

    def move_folder(self, folder_id: str, raw: str) -> dict[str, Any] | None:
        """The person says where a shared folder is now."""
        item = self._move(folder_id, raw)
        if item is not None:
            self.wake(rescan=True, asked=True)
        return item

    def _move(self, folder_id: str, raw: str) -> dict[str, Any] | None:
        """A shared folder has a new place. What Studio has read of it stays, also under the new paths."""
        with self._moving:
            item = self.folders.get(folder_id)
            if item is None:
                return None
            old = Path(item["pfad"])
            self.folders.move(item, raw)
            base = Path(item["pfad"])
            for key, head in self.index.snapshot().items():
                path = Path(str(head.get("pfad")))
                if head.get("ordner") != folder_id or not _within(path, old):
                    continue
                now = base.joinpath(*_rel_parts(path, old))
                try:
                    st = now.lstat()
                except OSError:
                    continue  # not there any more: the next scan takes it out
                # a copy on another kind of drive can lose parts of a second
                if st.st_size == head.get("size") and abs(st.st_mtime_ns - int(head.get("mtime_ns") or 0)) < 2_000_000_000:
                    self.index.rename(key, file_key(now), {
                        "pfad": str(now), "name": now.name, "rel": _shown_path(item["name"], now, base), "mtime_ns": st.st_mtime_ns})
        return item

    def follow(self) -> bool:
        """The drive of a shared folder has another letter or name now: the folder is the same one."""
        found = False
        for item in list(self.folders.items):
            now = self.folders.moved(item)
            if now:
                try:
                    found = self._move(item["id"], str(now)) is not None or found
                except WissenError as exc:
                    log.warning("Shared folder %s is on a drive with a new name and stays out: %s", item["id"], exc.detail)
        return found

    # ---- Scanning the folders (in a thread) -----------------------------------------------------
    def _again(self, old: dict[str, Any], retry: bool) -> bool:
        """Read an unchanged file that failed before? One without permission on every scan, a scanned PDF as soon as
        its text can be recognized, the rest on request."""
        if not old.get("fehler") or old.get("dataless") or old.get("braucht"):
            return False
        if _is_scan(old["fehler"]):  # from a version that recognized nothing in folders
            return True
        if old.get("scan"):
            way = self.scan_way(old["scan"], int(old.get("size") or 0))[0]
            return way is not None and not way["model"]
        return retry or old["fehler"] in i18n.all_langs("wissen.file.unreadable")

    def scan(self, retry: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
        """(files to index, keys to remove). Files embedded by another model are indexed again."""
        self.follow()
        model = self.embed_model_name
        entries = self.index.snapshot()
        seen: set[str] = set()
        away: set[str] = set()

        def keep(item: dict[str, Any]) -> None:
            """The folder is not there right now, for example on a drive: what the index has of it stays."""
            away.add(item["id"])
            seen.update(k for k, e in entries.items() if e.get("ordner") == item["id"])

        todo: list[dict[str, Any]] = []
        configured = {i["id"] for i in self.folders.items}
        for item in list(self.folders.items):
            if self.folders.away(item) is not None:
                keep(item)
                continue
            base = self.folders.allowed(item)
            if base is None:
                # hidden meanwhile, or a link to another place: nothing of it is read, its passages go
                log.warning("Shared folder %s may not be read any more", item["id"])
                self.scanned[item["id"]] = {"uebersprungen": 0, "andere": 0, "other_office": 0, "gesperrt": True, "ersetzt": True}
                continue
            count = other = 0
            other_office = 0  # files of programs people know that Studio could read in another format
            space = min(self.index.room(item["id"]))
            blocked: list[Path] = []

            def no_access(exc: OSError) -> None:
                if not isinstance(exc, FileNotFoundError):
                    blocked.append(Path(exc.filename or base))  # noqa: B023 - used within this round

            for dirpath, dirnames, filenames in os.walk(base, followlinks=False, onerror=no_access):
                d = Path(dirpath)
                dirnames[:] = sorted(n for n in dirnames if self.folders.opens(d / n))
                for name in sorted(filenames):
                    path = d / name
                    try:
                        if left_out(path):
                            continue
                        kind = SUFFIXES.get(os.path.splitext(name)[1].lower())
                        if kind is None:
                            other += 1
                            other_office += os.path.splitext(name)[1].lower() in SAVE_AS
                            continue
                        st = path.lstat()
                        if not stat_mod.S_ISREG(st.st_mode):
                            continue
                        count += 1
                        if count > MAX_FILES_PER_FOLDER:
                            continue
                        key = file_key(path)
                        seen.add(key)
                        dataless = platform_support.only_online(st)
                        old = entries.get(key)
                        if (
                            old
                            and old.get("mtime_ns") == st.st_mtime_ns
                            and old.get("size") == st.st_size
                            and old.get("ordner") == item["id"]
                            and bool(old.get("dataless")) == dataless
                            and not self._again(old, retry)
                            and (old.get("fehler") or not old.get("n_chunks") or index_model(old) == model)
                        ):
                            needs = int(old.get("braucht") or 0)
                            if not 0 < needs <= space:
                                continue
                            space -= needs  # it was too much, and now there is room for it
                        shown = Path(printable(path))
                        todo.append({
                            "key": key,
                            "pfad": str(shown),
                            "name": shown.name,
                            "rel": _shown_path(item.get("name") or base.name, shown, base),
                            "ordner": item["id"],
                            "kind": kind,
                            "mtime_ns": st.st_mtime_ns,
                            "size": st.st_size,
                            "dataless": dataless,
                            "bad_name": shown != path,
                        })
                    except OSError as exc:
                        no_access(exc)
                    except Exception:  # noqa: BLE001 - one odd file must not stop the scan
                        log.exception("Could not look at a file: %s", printable(path))
                if count + other > COUNT_MAX:
                    break
            if self.folders.away(item) is not None:  # the drive was unplugged while Studio looked
                keep(item)
                todo = [t for t in todo if t["ordner"] != item["id"]]
                continue
            if count > MAX_FILES_PER_FOLDER:
                log.warning("Folder %s: more than %d files, the rest is skipped", base.name, MAX_FILES_PER_FOLDER)
            if blocked:
                # not readable right now (permission withdrawn): keep what the index has of it
                seen.update(
                    k for k, e in entries.items()
                    if e.get("ordner") == item["id"] and any(_within(Path(str(e.get("pfad"))), b) for b in blocked)
                )
            self.scanned[item["id"]] = {
                "uebersprungen": max(0, count - MAX_FILES_PER_FOLDER), "andere": other, "other_office": other_office, "gesperrt": bool(blocked),
            }
        self._away = away
        gone = [k for k, e in entries.items() if k not in seen or e.get("ordner") not in configured]
        # small files first: a usable index quickly
        todo.sort(key=lambda t: t["size"])
        return todo, gone

    # ---- Loop ------------------------------------------------------------------------------
    async def run(self) -> None:
        await asyncio.to_thread(self.index.ensure_loaded)
        self.publish()
        while True:
            pause = await self.step()
            # None: until someone wakes us (setting, new folder …); 0: go on right away
            await self.waker.wait(pause)

    def publish(self) -> None:
        if self.on_change:
            try:
                self.on_change()
            except Exception:  # noqa: BLE001
                log.exception("Status update of the knowledge failed")

    async def step(self) -> float | None:
        self._queued = False
        poll = min(self.poll_seconds, ASKED_POLL_SECONDS) if self.asked else self.poll_seconds
        if self._rescan:
            self._rescan = False
            self.todo = None
        if not self.folders.items:
            self.todo = None
            self.asked = False
            if self.index.snapshot():
                await asyncio.to_thread(self.index.drop, list(self.index.snapshot()))
            self._set("leer")
            return None
        if not self.available:
            self._set("fehlt")
            return None
        if not self.enabled() and not self.asked:
            self._set("aus")
            return None
        reason = self.gate.reason(self.asked)
        if reason:
            self._set("wartet", reason)
            return poll
        model = self.embed_model_name
        if model != self._scanned_model:
            # another embedding model: files of the old one are embedded again (scan)
            self.todo = None
        now = time.monotonic()
        if self.todo is None or (not self.todo and now >= self._next_scan):
            self._scanned_model = model
            self._set("prueft", None, None)
            retry, self._retry = self._retry, False
            todo, gone = await asyncio.to_thread(self.scan, retry)
            if gone:
                await asyncio.to_thread(self.index.drop, gone)
            self.todo = todo
            self._next_scan = time.monotonic() + self.rescan_seconds
            self.publish()
        if not self.todo:
            if self._rescan:  # meanwhile: a folder more
                return 0.0
            self.asked = False
            if not self.enabled():
                self._set("aus")
                return None
            self._set("fertig")
            if self._away and await asyncio.to_thread(self.back):
                self._rescan = True
                return 0.0
            pause = max(1.0, self._next_scan - time.monotonic())
            return min(pause, AWAY_SECONDS) if self._away else pause
        if self.slot.locked():
            # the other idle work (image descriptions) is computing right now: afterwards
            self._queued = True
            self._set("wartet", msg("wissen.status.describing"))
            return poll
        async with self.slot:
            blocked = await self._no_memory(self.asked)
            if blocked:
                self._set("wartet", blocked)
                return self.poll_seconds
            if self._busy():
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
                # the model did not start: again later, the file stays in the list
                log.warning("Embedding model not available: %s", exc)
                if self.todo is todo:  # behind the others: one file it cannot take must not hold them up
                    todo.append(todo.pop(0))
                self._set("wartet", msg("wissen.status.embed_failed"))
                return self.poll_seconds * 6
            except Exception:  # noqa: BLE001 - one broken file must not stop the loop
                log.exception("Could not index file: %s", item["rel"])
                item.pop("_progress", None)
                base = {k: item[k] for k in ("pfad", "name", "rel", "ordner", "kind", "mtime_ns", "size")}
                if not await asyncio.to_thread(self._unplugged, item):
                    await asyncio.to_thread(
                        self.index.put, item["key"], {**base, "chunks": [], "fehler": msg("wissen.file.index_error"), "indexed_at": now_iso()}, None
                    )
                done = True
            finally:
                # idle duty cycle: a short pause after a minute of GPU work (fanless Air)
                self.gate.worked(time.monotonic() - started)
            if item["ordner"] not in self._folder_ids():
                # the folder was removed meanwhile: leave nothing of it in the index
                await asyncio.to_thread(self.index.drop, [item["key"]])
            if done:
                # only shorten our own list (a "Rescan" may have replaced it meanwhile)
                if self.todo is todo and todo and todo[0] is item:
                    todo.pop(0)
                self.publish()
                return 0.0
            waits = item.pop("_waits", None)
            if waits and self.todo is todo:
                todo.append(todo.pop(0))
            self._set("wartet", self._busy() or waits or msg("idle.short_pause"))
            return self.poll_seconds if waits else poll

    async def _no_memory(self, make_room: bool) -> str | None:
        """Why the search model cannot be loaded now. `make_room`: the person waits, idle models are unloaded for it."""
        if self.memory_gate is None or self.service is None or self.service.loaded:
            return None
        blocked = await asyncio.to_thread(self.memory_gate)
        if blocked and make_room and self.free_memory is not None and await self.free_memory():
            blocked = await asyncio.to_thread(self.memory_gate)
        return blocked

    def _unplugged(self, item: dict[str, Any]) -> bool:
        """The folder of a file is not there any more since the scan, for example its drive."""
        folder = self.folders.get(item["ordner"])
        if folder is None or self.folders.away(folder) is None:
            return False
        self._away = self._away | {folder["id"]}
        return True

    async def index_file(self, item: dict[str, Any]) -> bool:
        """Read, split, embed and store one file. False = stopped (again later)."""
        base = {k: item[k] for k in ("pfad", "name", "rel", "ordner", "kind", "mtime_ns", "size")}
        if item.get("dataless"):
            base["dataless"] = True

        async def failed(reason: str, **more: Any) -> bool:
            if await asyncio.to_thread(self._unplugged, item):
                return True  # nothing is wrong with the file: what the index has of it stays
            entry = {**base, **more, "chunks": [], "fehler": reason, "indexed_at": now_iso()}
            await asyncio.to_thread(self.index.put, item["key"], entry, None)
            return True

        if item.get("bad_name"):
            return await failed(msg("wissen.file.name"))
        path = Path(item["pfad"])
        progress = item.get("_progress")
        if progress is not None:
            # continue: only if the file is unchanged since
            try:
                st = path.lstat()
                same = st.st_mtime_ns == item["mtime_ns"] and st.st_size == item["size"]
            except OSError:
                same = False
            if not same:
                item.pop("_progress", None)
                progress = None
        if item.get("dataless"):
            return await failed(msg("wissen.file.dataless"))
        big = _too_big(item["kind"], int(item.get("size") or 0))
        if big:
            return await failed(big)
        stop = threading.Event()
        if progress is not None:
            chunks = progress["chunks"]
        else:
            folder = self.folders.get(item["ordner"])
            shared = await asyncio.to_thread(self.folders.allowed, folder) if folder else None
            if shared is None:  # removed or replaced since the scan
                return await failed(msg("wissen.file.unreadable"))
            async def recognize(data: bytes, pages: int) -> str:
                way = self.scan_way(pages, len(data))[0]
                if way is None or way["model"]:
                    raise _Scan(pages)
                async with watch(self._busy, stop):
                    return await self.scan_text(data, stop)

            try:
                chunks = await read_file(path, item["kind"], shared, recognize)
            except _Scan as exc:
                return await failed(msg("wissen.file.scan"), scan=exc.pages)
            except WissenError as exc:
                return await failed(exc.detail)
            except HTTPException as exc:  # the recognition
                if stop.is_set():
                    return False
                if exc.status_code == 409:  # not now, for example too little memory: the other files first
                    item["_waits"] = exc.detail
                    return False
                return await failed(str(exc.detail))
            except OSError:
                return await failed(msg("wissen.file.unreadable"))
            own, everything = self.index.room(item["ordner"], item["key"])
            if len(chunks) > min(own, everything):
                full = ("folder_full", MAX_CHUNKS_PER_FOLDER) if own < everything else ("index_full", MAX_CHUNKS)
                return await failed(msg(f"wissen.file.{full[0]}", max=_limit(full[1])), braucht=len(chunks))
        if not chunks:
            return await failed(msg("wissen.file.no_text"))
        import numpy as np

        assert self.service is not None
        model = self.embed_model_name
        # batches already embedded stay on the entry: after a stop it continues there instead
        # of computing a large file from the start in every idle gap.
        if progress is None:
            progress = {"chunks": chunks, "parts": []}
            item["_progress"] = progress
        parts: list[Any] = progress["parts"]
        async with watch(self._busy, stop):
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
        meta = {**base, "chunks": chunks, "model": model, "dims": int(vectors.shape[1]), "indexed_at": now_iso()}
        await asyncio.to_thread(self.index.put, item["key"], meta, vectors)
        return True

    # ---- Search ----------------------------------------------------------------------------
    @property
    def ready(self) -> bool:
        """Is there anything to search?"""
        return self.available and bool(self.folders.items) and self.index.stats()["chunks"] > 0

    async def search(self, question: str, k: int = TOP_K, folder: str | list[str] | None = None) -> list[dict[str, Any]]:
        """Best chunks for the question. Raises WissenError (503) if the model may not run right now."""
        q = " ".join((question or "").split())[:2000]
        if not q:
            return []
        await asyncio.to_thread(self.index.ensure_loaded)
        if self.index.stats()["chunks"] == 0:
            return []
        if self.service is None or not self.service.available:
            raise _err(409, "wissen.no_embed_model")
        blocked = await self._no_memory(True)
        if blocked:
            raise _err(503, "wissen.search_blocked", reason=blocked)
        try:
            vec = await self.service.call("embed", [q], True)
        except HelperError as exc:
            raise _err(503, "wissen.search_failed", error=str(exc)) from exc
        hits = await asyncio.to_thread(self.index.top, vec[0], k * 3, None, self.embed_model_name, folder)
        if self.index.damaged:
            self.index.damaged = False
            self.wake(rescan=True)
        # Re-rank only semantically relevant chunks, including exact terms in the filename.
        terms = set(re.findall(r"\w{4,}", q.casefold()))
        if terms:
            def relevance(hit):
                words = set(re.findall(r"\w+", (hit["rel"] + " " + hit["text"]).casefold()))
                return hit["score"] + 0.12 * len(words & terms) / len(terms)

            hits.sort(key=relevance, reverse=True)
        for n, hit in enumerate(hits[:k], 1):
            hit["n"] = n
            self._place(hit)
        return hits[:k]

    def _place(self, hit: dict[str, Any]) -> None:
        """Which file it is, so that it can be opened: the shared folder and the path inside it (sources.py)."""
        item = self.folders.get(str(hit.get("ordner")))
        path = Path(str(hit.get("pfad")))
        if item is not None and _within(path, Path(item["pfad"])):
            hit["folder"], hit["path"] = item["id"], "/".join(_rel_parts(path, Path(item["pfad"])))


def public_passage(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p.get(k) for k in ("n", "name", "rel", "pfad", "folder", "path", "seite", "zeile", "text", "score")}

