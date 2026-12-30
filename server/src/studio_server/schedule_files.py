"""Files of the scheduled workflows: a result saved in a folder, and a run for each new file in a folder.

Both folders pass the same check as a folder shared with the knowledge (`knowledge.Folders.check`), at every use.
Nothing here changes or deletes a file of the person: a result always gets a new name, and a watched file is only read.
Studio looks at names, sizes and dates now and then; it does not listen to the file system, so it needs no
extra package and works on every system.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from . import choices, documents, i18n, knowledge, office_export
from .knowledge import SF_DATALESS, WissenError
from .storage import read_json, write_json

log = logging.getLogger(__name__)

i18n.register({
    "schedule.save.gone": {"en": "Not saved: the folder {folder} is no longer there or no longer allowed.",
                           "de": "Nicht gespeichert: Der Ordner {folder} ist nicht mehr da oder nicht mehr erlaubt."},
    "schedule.save.full": {"en": "Not saved: the drive of the folder {folder} is full.",
                           "de": "Nicht gespeichert: Das Laufwerk des Ordners {folder} ist voll."},
    "schedule.save.denied": {"en": "Not saved: Studio may not write in the folder {folder}.",
                             "de": "Nicht gespeichert: Studio darf im Ordner {folder} nicht schreiben."},
    "schedule.save.many": {"en": "Not saved: the folder {folder} has too many files with this name.",
                           "de": "Nicht gespeichert: Im Ordner {folder} liegen zu viele Dateien mit diesem Namen."},
    "schedule.watch.gone": {"en": "The folder {folder} is no longer there or no longer allowed.",
                            "de": "Der Ordner {folder} ist nicht mehr da oder nicht mehr erlaubt."},
    "schedule.watch.many": {"en": "The folder {folder} has more than {max} files of these types. Choose a folder of its own "
                                  "for new files.",
                            "de": "Im Ordner {folder} liegen mehr als {max} Dateien dieser Arten. Nimm für neue Dateien einen "
                                  "eigenen Ordner."},
    "schedule.watch.vanished": {"en": "The file was gone before Studio could read it.",
                                "de": "Die Datei war weg, bevor Studio sie lesen konnte."},
})

# Free space a drive keeps when a result is saved
SPARE_BYTES = 200 * 1024**2
MAX_SAME = 200  # files with the same name and minute
LOOK_SECONDS = 60
SETTLE_SECONDS = 3  # between the two looks after "Look now"
MAX_FILES = 5000  # a folder with more is no inbox
FILE_CHARS = 50_000
EXTENSIONS = {
    "pdf": (".pdf",), "word": (".docx",), "excel": (".xlsx",), "powerpoint": (".pptx",),
    "text": tuple(documents.TEXT_EXTENSIONS), "csv": (".csv", ".tsv"),
}

FolderPath = Annotated[str, Field(min_length=1, max_length=2000)]


class SaveTo(BaseModel, extra="forbid"):
    folder: FolderPath
    format: Literal["md", "txt", "docx"] = "md"


class Watch(BaseModel, extra="forbid"):
    folder: FolderPath
    types: list[Literal["pdf", "word", "excel", "powerpoint", "text", "csv"]] = Field(min_length=1, max_length=6)


def folder_of(folders: knowledge.Folders, raw: str) -> Path | None:
    return folders.allowed({"pfad": raw})


def save(folders: knowledge.Folders, target: dict[str, str], name: str, text: str) -> Path:
    """Write a result as a new file and return its path. WissenError: why not."""
    shown = folders.display(Path(target["folder"]))
    folder = folder_of(folders, target["folder"])
    if folder is None:
        raise WissenError(404, i18n.msg("schedule.save.gone", folder=shown))
    fmt = target["format"]
    data = office_export.answer(text, name, "docx")[1] if fmt == "docx" else (choices.plain(text).rstrip() + "\n").encode("utf-8")
    # Characters no file name may have on Windows, for every system: the folder may be shared with one
    base = " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name).split()).strip(". ")[:80] or "Studio"
    stem = f"{base} {datetime.now():%Y-%m-%d %H-%M}"
    try:
        if shutil.disk_usage(folder).free < SPARE_BYTES + len(data):
            raise WissenError(507, i18n.msg("schedule.save.full", folder=shown))
        for n in range(1, MAX_SAME + 1):
            path = folder / (f"{stem}.{fmt}" if n == 1 else f"{stem} ({n}).{fmt}")
            try:
                with path.open("xb") as file:  # "x": never over a file that is there
                    try:
                        file.write(data)
                    except OSError:
                        file.close()
                        path.unlink(missing_ok=True)  # half of our own file, just made
                        raise
                return path
            except FileExistsError:
                continue
    except PermissionError:
        raise WissenError(403, i18n.msg("schedule.save.denied", folder=shown)) from None
    except OSError as exc:
        log.warning("A result could not be saved: %s", type(exc).__name__)
        raise WissenError(507, i18n.msg("schedule.save.full", folder=shown)) from None
    raise WissenError(409, i18n.msg("schedule.save.many", folder=shown))


def _writable(name: str) -> bool:
    try:
        return bool(name.encode())
    except UnicodeEncodeError:
        return False


def _present(folder: Path, types: list[str]) -> dict[str, str] | None:
    """Name and "size:date" of the files of these types right in the folder. None: too many.

    A file that iCloud has not downloaded, an empty one and one that is a link are not there yet (or never).
    One whose name is no text (from an old .zip or stick, on Linux) is left out: it cannot be written down."""
    endings = tuple(end for kind in types for end in EXTENSIONS[kind])
    found: dict[str, str] = {}
    with os.scandir(folder) as entries:
        for entry in entries:
            if not entry.name.lower().endswith(endings) or not entry.is_file(follow_symlinks=False) or \
                    knowledge.left_out(Path(entry.path)) or not _writable(entry.name):
                continue
            st = entry.stat(follow_symlinks=False)
            if st.st_size and not getattr(st, "st_flags", 0) & SF_DATALESS:
                found[entry.name] = f"{st.st_size}:{st.st_mtime_ns}"
                if len(found) > MAX_FILES:
                    return None
    return found


class Inbox:
    """Which files of the watched folders are known. One file for all schedules (0600), written only after a change.

    `known[uid]["files"]`: name -> "size:date", with "-" in front while the file is gone. So a file counts once, also
    after a change; a new file under the name of one that was taken away counts again."""

    def __init__(self, path: Path, folders: knowledge.Folders) -> None:
        self.path, self.folders = path, folders
        self.lock = threading.Lock()  # a look runs in a thread, and a new schedule looks once by itself
        data = read_json(path, {})
        self.known: dict[str, dict[str, Any]] = {
            uid: row for uid, row in (data if isinstance(data, dict) else {}).items()
            if isinstance(row, dict) and isinstance(row.get("files"), dict)}
        self.pending: dict[str, dict[str, str]] = {}  # unknown files as they were at the last look
        self.looked: dict[str, float] = {}

    def store(self) -> None:
        write_json(self.path, self.known, mode=0o600)

    def keep_only(self, uids: set[str]) -> None:
        with self.lock:
            if gone := self.known.keys() - uids:
                for uid in gone:
                    del self.known[uid]
                self.store()

    def due(self, uid: str, now: float) -> bool:
        return not 0 <= now - self.looked.get(uid, float("-inf")) < LOOK_SECONDS

    def look(self, uid: str, watch: dict[str, Any]) -> str | None:
        """The name of a new file nobody writes to any more (as at the last look), the oldest first; or None.

        The first look only remembers what is there. WissenError: the folder cannot be watched."""
        with self.lock:
            return self._look(uid, watch)

    def _look(self, uid: str, watch: dict[str, Any]) -> str | None:
        self.looked[uid] = time.time()
        shown = self.folders.display(Path(watch["folder"]))
        folder = folder_of(self.folders, watch["folder"])
        try:
            present = _present(folder, watch["types"]) if folder else None
        except OSError:
            folder = present = None
        if folder is None:
            raise WissenError(404, i18n.msg("schedule.watch.gone", folder=shown))
        if present is None:
            raise WissenError(413, i18n.msg("schedule.watch.many", folder=shown, max=MAX_FILES))
        row = self.known.get(uid)
        if row is None or row.get("folder") != watch["folder"] or row.get("types") != watch["types"]:
            self.known[uid] = {"folder": watch["folder"], "types": watch["types"], "files": present}
            self.pending.pop(uid, None)
            self.store()
            return None
        files, before = row["files"], dict(row["files"])
        for name, sign in list(files.items()):
            if name in present:
                if sign.startswith("-") and sign != "-" + present[name]:
                    del files[name]  # another file; the same one was only away for a moment
                else:
                    files[name] = present[name]
            elif not sign.startswith("-"):
                files[name] = "-" + sign
        away = [name for name, sign in files.items() if sign.startswith("-")]
        for name in away[:max(0, len(away) - MAX_FILES)]:
            del files[name]
        if files != before:
            self.store()
        waiting = self.pending.get(uid, {})
        self.pending[uid] = {name: sign for name, sign in present.items() if name not in files}
        ready = [name for name, sign in self.pending[uid].items() if waiting.get(name) == sign]
        return min(ready, key=lambda name: (int(present[name].split(":")[1]), name), default=None)

    def take(self, uid: str, name: str) -> None:
        """From now on this file is known: a run that fails does not take it again by itself."""
        with self.lock:
            files, waiting = self.known[uid]["files"], self.pending.get(uid, {})
            files[name] = waiting.get(name, "0:0")
            try:
                self.store()
            except BaseException:
                del files[name]  # it did not run: the next look finds it again
                raise
            waiting.pop(name, None)

    def wrote(self, path: Path) -> None:
        """Studio's own result is no new file, for no schedule: two of them could keep each other busy for ever."""
        st = path.stat()
        with self.lock:
            rows = [row for row in self.known.values() if folder_of(self.folders, row["folder"]) == path.parent]
            for row in rows:
                row["files"][path.name] = f"{st.st_size}:{st.st_mtime_ns}"
            if rows:
                self.store()

    async def text(self, watch: dict[str, Any], name: str) -> tuple[str, bool]:
        """The text of a file and whether it is only the beginning. WissenError, DocumentError: why not."""
        folder = folder_of(self.folders, watch["folder"])
        if folder is None:
            raise WissenError(404, i18n.msg("schedule.watch.gone", folder=self.folders.display(Path(watch["folder"]))))
        path = folder / Path(name).name

        def read() -> bytes:
            if path.is_symlink():
                raise FileNotFoundError
            if path.stat().st_size > documents.MAX_UPLOAD_BYTES:
                raise WissenError(413, i18n.msg("docs.too_big", mb=documents.MAX_UPLOAD_BYTES // 1024**2))
            return path.read_bytes()

        try:
            data = await asyncio.to_thread(read)
        except OSError:
            raise WissenError(404, i18n.msg("schedule.watch.vanished")) from None
        doc = await documents.extract_isolated(name, data, max_chars=FILE_CHARS)
        text = "\n\n".join(page["text"] for page in doc["pages"] if page.get("text"))
        return text, bool(doc.get("truncated"))
