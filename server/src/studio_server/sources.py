"""Particular files and earlier chats for one question, chosen with @ in the message field.

- `GET /api/sources/search?q=&chat_id=`: files of the shared folders and earlier chats whose path or
  title holds every word of `q`; without words the latest ones. The files come from a list of the
  folders (names, sizes and dates only, nothing is opened), so one that is not indexed yet is there too.
- `POST /api/sources/files` `{folder, path, scan?, id?}`: the server reads the file itself and stages it
  like an upload (`POST /api/dokumente`). `path` is relative to the shared folder; every part is checked
  with the rules of the index (`Folders.allowed`, `Folders.opens`, `left_out`), links are not followed
  and a file that is only in iCloud is not downloaded. `scan`: read the text in the pictures of a
  scanned PDF (`workflows.read_scan`).

The chosen chats go along with the question (`MessageIn.chat_sources`, chat_sources.py). Enterprise shares
no folders, so there are no files there; chats work.
"""

from __future__ import annotations

import asyncio
import os
import stat as stat_mod
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import documents, enterprise, i18n, platform_support, workflows
from .chat_search import fold_plain
from .chat_sources import find_chats
from .i18n import msg
from .knowledge import SF_DATALESS, Folders, _fold, _shown_path, _within, left_out

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio

i18n.register({
    "sources.file_gone": {
        "en": "“{name}” is not in the shared folder any more.",
        "de": "„{name}“ liegt nicht mehr im freigegebenen Ordner.",
    },
    "sources.folder_blocked": {
        "en": "This folder cannot be read right now. Look under Settings › Knowledge from your folders.",
        "de": "Dieser Ordner lässt sich gerade nicht lesen. Sieh unter Einstellungen › Wissen aus deinen Ordnern nach.",
    },
    "sources.only_cloud": {
        "en": "“{name}” is only in iCloud. Open it once in Finder, then it is on this Mac and can be read.",
        "de": "„{name}“ liegt nur in iCloud. Öffne die Datei einmal im Finder, dann ist sie auf diesem Mac und lässt sich lesen.",
    },
    "sources.no_access": {
        "en": "Cloudfree Studio has no permission to read “{name}”.",
        "de": "Cloudfree Studio darf „{name}“ nicht lesen.",
    },
})

FILES_SHOWN = 12
QUERY_MAX = 200
# The list of the folders: this many files, this long, and looked through again after this time
FILES_MAX = 50_000
WALK_SECONDS = 20.0
FRESH_SECONDS = 15.0
# A search waits this long for the first list (a slow or huge folder: what is there so far), then for a newer one
WAIT_FIRST = 1.5
WAIT_AGAIN = 0.3


# ---- Files ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class File:
    folder: str
    path: str  # inside the folder, with "/" on every system
    name: str
    rel: str  # as people see it: name of the folder, then the path
    size: int
    mtime: float
    cloud: bool
    folded: str  # `rel` for the search

    def view(self) -> dict[str, Any]:
        return {"folder": self.folder, "path": self.path, "name": self.name, "rel": self.rel, "size": self.size,
                "cloud": self.cloud}


def _chat_reads(name: str) -> bool:
    """Would the chat take this file as an attachment? (documents._kind)"""
    ext = os.path.splitext(name)[1].lower()
    return (ext == ".pdf" or ext in documents.TEXT_EXTENSIONS or ext in documents.CHAT_TEXT_EXTENSIONS
            or ext in documents.OFFICE_EXTENSIONS)


def _walk(folders: Folders, items: list[dict[str, Any]], out: list[File]) -> None:
    """Names, sizes and dates of the files, straight into `out`: a search may look at it meanwhile."""
    until = time.monotonic() + WALK_SECONDS
    for item in items:
        base = folders.allowed(item)
        if base is None:
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            d = Path(dirpath)
            dirnames[:] = [n for n in dirnames if folders.opens(d / n)]
            for name in filenames:
                path = d / name
                if not _chat_reads(name) or left_out(path):
                    continue
                try:
                    st = path.lstat()
                except OSError:
                    continue
                if not stat_mod.S_ISREG(st.st_mode):
                    continue
                rel = _shown_path(str(item.get("name") or base.name), path, base)
                out.append(File(item["id"], path.relative_to(base).as_posix(), name, rel, st.st_size, st.st_mtime,
                                bool(getattr(st, "st_flags", 0) & SF_DATALESS), fold_plain(rel)))
            if len(out) >= FILES_MAX or time.monotonic() > until:
                return


class FileList:
    """The files of the shared folders, kept for a few seconds so that not every key press walks through them."""

    def __init__(self, folders: Folders) -> None:
        self.folders = folders
        self._files: list[File] = []
        self._key: tuple[str, ...] | None = None
        self._at = 0.0
        self._task: asyncio.Task[None] | None = None
        self._reading: list[File] = []

    async def _read(self, key: tuple[str, ...], items: list[dict[str, Any]]) -> None:
        found = self._reading = []
        await asyncio.to_thread(_walk, self.folders, items, found)
        self._files, self._key, self._at = found, key, time.monotonic()

    async def get(self) -> tuple[list[File], bool]:
        """(files, still reading)"""
        items = list(self.folders.items)
        key = tuple(i["id"] for i in items)
        if not items:
            return [], False
        known = self._key == key
        if not known or time.monotonic() - self._at > FRESH_SECONDS:
            if self._task is None or self._task.done():
                self._task = asyncio.create_task(self._read(key, items))
            await asyncio.wait({self._task}, timeout=WAIT_AGAIN if known else WAIT_FIRST)
            known = self._key == key
        files = self._files if known else list(self._reading)
        shared = set(key)
        return [f for f in files if f.folder in shared], not known


def find_files(files: list[File], query: str, limit: int = FILES_SHOWN) -> tuple[list[File], int]:
    """(best hits, number of all): every word in the path; the start of the name counts most, then the latest."""
    words = fold_plain(query).split()
    if not words:
        hits = sorted(files, key=lambda f: f.mtime, reverse=True)
        return hits[:limit], len(hits)

    def rank(f: File) -> tuple[int, float]:
        name = f.folded.rsplit("/", 1)[-1]
        if name.startswith(words[0]):
            place = 0
        elif all(w in name for w in words):
            place = 1
        else:
            place = 2
        return place, -f.mtime

    hits = sorted((f for f in files if all(w in f.folded for w in words)), key=rank)
    return hits[:limit], len(hits)


def locate(folders: Folders, folder_id: str, rel: str) -> Path:
    """The file behind `rel` in a shared folder, or an HTTPException. The rules are those of the index."""
    item = folders.get(folder_id)
    if item is None:
        raise HTTPException(404, msg("wissen_api.folder_gone"))
    base = folders.allowed(item)
    if base is None:
        raise HTTPException(409, msg("sources.folder_blocked"))
    parts = rel.split("/")
    gone = HTTPException(404, msg("sources.file_gone", name=parts[-1][:120]))
    path = base
    for i, part in enumerate(parts):
        if part in ("", ".", "..") or any(c in part for c in "\0\\") or (platform_support.IS_WINDOWS and ":" in part):
            raise gone
        path = path / part
        if left_out(path) if i == len(parts) - 1 else not folders.opens(path):
            raise gone
    try:
        real = path.resolve(strict=True)
        regular = stat_mod.S_ISREG(path.lstat().st_mode)
    except (OSError, RuntimeError, ValueError):
        raise gone from None
    # a link anywhere on the way leads to another path
    if not regular or _fold(real) != _fold(path) or not _within(real, base) or not _chat_reads(path.name):
        raise gone
    return path


def read_file(path: Path) -> bytes:
    """The bytes of a file found by `locate`. Checked again on the open file: it may have been swapped."""
    st = path.lstat()
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        raise HTTPException(409, msg("sources.only_cloud", name=path.name))
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat_mod.S_ISREG(st.st_mode):
            raise FileNotFoundError(path)
        if st.st_size > documents.MAX_UPLOAD_BYTES:
            raise HTTPException(413, msg("docs.too_big", mb=documents.MAX_UPLOAD_BYTES // (1024 * 1024)))
        return f.read(documents.MAX_UPLOAD_BYTES + 1)


# ---- Routes -----------------------------------------------------------------------------------
class FileIn(BaseModel):
    folder: str = Field(min_length=1, max_length=20)
    path: str = Field(min_length=1, max_length=4096)
    # Read the text in the pictures of a scanned PDF; `id` comes back in the events about the progress
    scan: bool = False
    id: str = Field(default="", max_length=64)


def register(app: FastAPI, studio: "Studio") -> None:
    files = FileList(studio.wissen.folders)

    @app.get("/api/sources/search")
    async def search_sources(q: str = Query("", max_length=QUERY_MAX), chat_id: str | None = Query(None, max_length=64)):
        """`folders`: is any folder shared at all; `more`: hits that are not shown; `reading`: still looking."""
        chats, all_chats = await asyncio.to_thread(find_chats, studio.chats, q, chat_id)
        listed, reading = await files.get()
        found, all_files = await asyncio.to_thread(find_files, listed, q)
        return {
            "files": [f.view() for f in found], "chats": chats, "folders": bool(studio.wissen.folders.items),
            "more": {"files": all_files - len(found), "chats": all_chats - len(chats)}, "reading": reading,
            "available": not enterprise.managed(),
        }

    @app.post("/api/sources/files", status_code=201)
    async def attach_file(body: FileIn, request: Request):
        path = await asyncio.to_thread(locate, studio.wissen.folders, body.folder, body.path)
        try:
            data = await asyncio.to_thread(read_file, path)
        except FileNotFoundError:
            raise HTTPException(404, msg("sources.file_gone", name=path.name)) from None
        except OSError:
            raise HTTPException(403, msg("sources.no_access", name=path.name)) from None
        if body.scan:
            return await workflows.read_scan(request, studio, path.name, data, body.id)
        await asyncio.to_thread(studio.prune_documents)
        try:
            extracted = await documents.extract_isolated(path.name, data)
        except documents.DocumentError as exc:
            if exc.scan is None:
                raise
            return JSONResponse(workflows.scan_answer(studio.models, exc.scan, len(data)), status_code=422)
        doc = await asyncio.to_thread(studio.documents.save, extracted, data)
        return documents.public(doc, studio.documents.has_original(doc["id"]))
