"""Files of the scheduled workflows: a result saved in a folder, a run for each new file in a folder, and files that
every run reads anew.

These folders pass the same check as a folder shared with the knowledge (`knowledge.Folders.check`), at every use.
Nothing here changes or deletes a file of the person: a result always gets a new name, every other file is only read.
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
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import choices, documents, i18n, knowledge, office_export, platform_support
from .knowledge import WissenError
from .storage import read_json, write_json

log = logging.getLogger(__name__)

i18n.register({
    "schedule.save.gone": {"en": "Not saved: the folder {folder} is no longer there or no longer allowed.",
                           "de": "Nicht gespeichert: Der Ordner {folder} ist nicht mehr da oder nicht mehr erlaubt."},
    "schedule.save.away": {"en": "Not saved: the folder {folder} is on the drive “{drive}”, which is not connected.",
                           "de": "Nicht gespeichert: Der Ordner {folder} liegt auf der Platte „{drive}“, und die ist nicht angeschlossen."},
    "schedule.save.full": {"en": "Not saved: the drive of the folder {folder} is full.",
                           "de": "Nicht gespeichert: Das Laufwerk des Ordners {folder} ist voll."},
    "schedule.save.denied": {"en": "Not saved: Studio may not write in the folder {folder}.",
                             "de": "Nicht gespeichert: Studio darf im Ordner {folder} nicht schreiben."},
    "schedule.save.many": {"en": "Not saved: the folder {folder} has too many files with this name.",
                           "de": "Nicht gespeichert: Im Ordner {folder} liegen zu viele Dateien mit diesem Namen."},
    "schedule.watch.gone": {"en": "The folder {folder} is no longer there or no longer allowed.",
                            "de": "Der Ordner {folder} ist nicht mehr da oder nicht mehr erlaubt."},
    "schedule.watch.away": {"en": "The folder {folder} is on the drive “{drive}”, which is not connected.",
                            "de": "Der Ordner {folder} liegt auf der Platte „{drive}“, und die ist nicht angeschlossen."},
    "schedule.watch.many": {"en": "The folder {folder} has more than {max} files of these types. Choose a folder of its own "
                                  "for them.",
                            "de": "Im Ordner {folder} liegen mehr als {max} Dateien dieser Arten. Nimm dafür einen eigenen "
                                  "Ordner."},
    "schedule.watch.vanished": {"en": "The file was gone before Studio could read it.",
                                "de": "Die Datei war weg, bevor Studio sie lesen konnte."},
    "schedule.read.file": {"en": "The file {name} is no longer in the folder {folder}.",
                           "de": "Die Datei {name} ist nicht mehr im Ordner {folder}."},
    "schedule.read.empty": {"en": "Studio found no file with text in the folder {folder}. It does not look into subfolders.",
                            "de": "Studio hat im Ordner {folder} keine Datei mit Text gefunden. Unterordner liest es nicht."},
})

# Free space a drive keeps when a result is saved
SPARE_BYTES = 200 * 1024**2
MAX_SAME = 200  # files with the same name and minute
LOOK_SECONDS = 60
QUIET_SECONDS = 15  # so long nobody wrote to a new file: a scanner pauses between two pages
SETTLE_SECONDS = 3  # between the two looks after "Look now"
MAX_FILES = 5000  # a folder with more is no inbox
FILE_CHARS = 50_000
READ_FILES = 50  # of a folder in one run
ROOM_LEFT = 200  # the beginning of another file with less than that says nothing
EXTENSIONS = {
    "pdf": (".pdf",), "word": (".docx", ".doc", ".odt", ".rtf"), "excel": (".xlsx", ".ods"), "powerpoint": (".pptx", ".odp"),
    "text": tuple(documents.TEXT_EXTENSIONS), "csv": (".csv", ".tsv"),
}

# What the types meant up to 4.0.1. A folder watched since then may hold others: they are not new.
_ENDINGS_BEFORE = {"word": (".docx",), "excel": (".xlsx",), "powerpoint": (".pptx",)}

RESULTS = "results:"  # no id of a schedule begins so

FolderPath = Annotated[str, Field(min_length=1, max_length=2000)]


class SaveTo(BaseModel, extra="forbid"):
    folder: FolderPath
    format: Literal["md", "txt", "docx"] = "md"


class Watch(BaseModel, extra="forbid"):
    folder: FolderPath
    types: list[Literal["pdf", "word", "excel", "powerpoint", "text", "csv"]] = Field(min_length=1, max_length=6)


class Read(BaseModel, extra="forbid"):
    """Without `file`: all files right in the folder, the newest first, as far as they fit."""
    folder: FolderPath
    file: Annotated[str, Field(min_length=1, max_length=255)] | None = None


def folder_of(folders: knowledge.Folders, raw: str) -> Path | None:
    return folders.allowed({"pfad": raw})


def no_folder(folders: knowledge.Folders, raw: str, what: str = "watch") -> WissenError:
    """Why `folder_of` found nothing."""
    drive = folders.unplugged(raw)
    shown = folders.display(Path(raw))
    return WissenError(404, i18n.msg(f"schedule.{what}.gone", folder=shown) if drive is None else
                       i18n.msg(f"schedule.{what}.away", folder=shown, drive=drive))


def save(folders: knowledge.Folders, target: dict[str, str], name: str, text: str, lines: bool = False) -> Path:
    """Write a result as a new file and return its path. `lines`: every sign means itself. WissenError: why not."""
    shown = folders.display(Path(target["folder"]))
    folder = folder_of(folders, target["folder"])
    if folder is None:
        raise no_folder(folders, target["folder"], "save")
    fmt = target["format"]
    if fmt == "docx":
        data = office_export.answer(text, name, "docx", lines=lines)[1]
    else:
        plain = choices.plain(text) if fmt == "md" else text if lines else office_export.text(text)
        data = (plain.rstrip() + "\n").encode("utf-8")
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


def _endings(types: list[str], known: dict[str, tuple[str, ...]] | None = None) -> tuple[str, ...]:
    return tuple(end for kind in types for end in {**EXTENSIONS, **(known or {})}[kind])


def _present(folder: Path, types: list[str]) -> dict[str, str] | None:
    """Name and "size:date" of the files of these types right in the folder. None: too many.

    A file that is only in the cloud (iCloud, OneDrive), an empty one and one that is a link are not there yet (or never).
    One whose name is no text (from an old .zip or stick, on Linux) is left out: it cannot be written down."""
    endings = _endings(types)
    found: dict[str, str] = {}
    with os.scandir(folder) as entries:
        for entry in entries:
            if not entry.name.lower().endswith(endings) or not entry.is_file(follow_symlinks=False) or \
                    knowledge.left_out(Path(entry.path)) or not _writable(entry.name):
                continue
            st = entry.stat(follow_symlinks=False)
            if st.st_size and not platform_support.only_online(st):
                found[entry.name] = f"{st.st_size}:{st.st_mtime_ns}"
                if len(found) > MAX_FILES:
                    return None
    return found


def files_in(folders: knowledge.Folders, raw: str, types: list[str] | None = None, folder: Path | None = None) -> dict[str, str]:
    """`_present` of a folder that Studio may read. `folder`: it was just checked. WissenError: why not."""
    shown = folders.display(Path(raw))
    folder = folder or folder_of(folders, raw)
    try:
        present = _present(folder, types or list(EXTENSIONS)) if folder else None
    except OSError:
        folder = present = None
    if folder is None:
        raise no_folder(folders, raw)
    if present is None:
        raise WissenError(413, i18n.msg("schedule.watch.many", folder=shown, max=MAX_FILES))
    return present


def changed(sign: str) -> int:
    return int(sign.split(":")[1])


def newest(present: dict[str, str]) -> list[str]:
    return sorted(present, key=lambda name: (-changed(present[name]), name))


async def file_text(folders: knowledge.Folders, raw: str, name: str, room: int = FILE_CHARS) -> tuple[str, bool]:
    """The text of a file and whether it is only the beginning. WissenError, DocumentError: why not."""
    folder = folder_of(folders, raw)
    if folder is None:
        raise no_folder(folders, raw)
    path = folder / Path(name).name
    from .sources import read_file  # that module needs this one

    try:
        data = await asyncio.to_thread(read_file, path, folder)
    except OSError:
        raise WissenError(404, i18n.msg("schedule.watch.vanished")) from None
    except HTTPException as exc:  # too large, or only in the cloud
        raise WissenError(exc.status_code, str(exc.detail)) from None
    doc = await documents.extract_isolated(name, data, max_chars=room)
    text = "\n\n".join(page["text"] for page in doc["pages"] if page.get("text"))
    return text, bool(doc.get("truncated"))


async def read_anew(inbox: Inbox, folders: knowledge.Folders, read: dict[str, Any],
                    stopped: Callable[[], bool]) -> tuple[str, dict[str, Any]]:
    """What a run works on, as it is in the folder now, and what the result says about it. WissenError, DocumentError: why not."""
    shown = folders.display(Path(read["folder"]))
    one = read.get("file")
    present = await asyncio.to_thread(files_in if one else inbox.material, folders, read["folder"])
    if one:
        if one not in present:
            raise WissenError(404, i18n.msg("schedule.read.file", name=one, folder=shown))
        try:
            text, cut = await file_text(folders, read["folder"], one)
        except (WissenError, documents.DocumentError) as exc:
            if exc.status == 503 or one in str(exc.detail):
                raise
            raise WissenError(exc.status, f"{one}: {exc.detail}") from None
        return text, {"read": [one], "file_cut": cut}
    parts: list[str] = []
    used: list[str] = []
    unread: list[str] = []
    room, cut = FILE_CHARS, False
    names = newest(present)
    for name in names[:READ_FILES]:
        if room < ROOM_LEFT or stopped():
            break
        head = f"=== {name} ({datetime.fromtimestamp(changed(present[name]) / 1e9):%Y-%m-%d}) ===\n"
        try:
            text, short = await file_text(folders, read["folder"], name, max(1, room - len(head)))
        except (WissenError, documents.DocumentError) as exc:
            if exc.status == 503:
                raise  # too little memory right now: the run comes again
            text = ""
        if not text.strip():
            unread.append(name)
            continue
        parts.append(head + text)
        used.append(name)
        room -= len(parts[-1])
        cut = cut or short
    if not used:
        raise WissenError(422, i18n.msg("schedule.read.empty", folder=shown))
    return "\n\n".join(parts), {"read": used, "unread": unread, "left": len(names) - len(used) - len(unread), "file_cut": cut}


class Inbox:
    """Which files of the watched folders are known. One file for all schedules (0600), written only after a change.

    `known[uid]["files"]`: name -> "size:date", with "-" in front while the file is gone. So a file counts once, also
    after a change; a new file under the name of one that was taken away counts again.
    `known[RESULTS + folder]`: what schedules saved in the folder they work on, so that no run gets its old results again.
    Each row has the drive of its folder (`disk`): another one with the same letter has other files."""

    def __init__(self, path: Path, folders: knowledge.Folders) -> None:
        self.path, self.folders = path, folders
        self.lock = threading.Lock()  # a look runs in a thread, and a new schedule looks once by itself
        data = read_json(path, {})
        self.known: dict[str, dict[str, Any]] = {
            uid: row for uid, row in (data if isinstance(data, dict) else {}).items()
            if isinstance(row, dict) and isinstance(row.get("files"), dict)}
        self.pending: dict[str, dict[str, str]] = {}  # unknown files as they were at the last look
        self.ready: dict[str, list[str]] = {}  # those of them nobody writes to any more
        self.looked: dict[str, float] = {}

    def store(self) -> None:
        write_json(self.path, self.known, mode=0o600)

    def keep_only(self, uids: set[str]) -> None:
        with self.lock:
            if gone := {uid for uid in self.known if not uid.startswith(RESULTS)} - uids:
                for uid in gone:
                    del self.known[uid]
                self.store()

    def due(self, uid: str, now: float) -> bool:
        wait = 0 if self.ready.get(uid) else QUIET_SECONDS if self.pending.get(uid) else LOOK_SECONDS
        return not 0 <= now - self.looked.get(uid, float("-inf")) < wait

    def look(self, uid: str, watch: dict[str, Any], disk: dict[str, Any] | None = None, quiet: float = QUIET_SECONDS) -> str | None:
        """The name of a new file nobody writes to any more (as at the last look), the oldest first; or None.

        The first look only remembers what is there. A look sooner than `quiet` seconds after the last one cannot tell
        whether a file is complete: it finds only the ones that were. WissenError: the folder cannot be watched."""
        with self.lock:
            return self._look(uid, watch, disk, quiet)

    def _look(self, uid: str, watch: dict[str, Any], disk: dict[str, Any] | None, quiet: float) -> str | None:
        now = time.time()
        soon = 0 <= now - self.looked.get(uid, float("-inf")) < quiet
        complete = self.ready.pop(uid, [])
        if not soon:
            self.looked[uid] = now
        present = files_in(self.folders.own(watch["folder"], disk), watch["folder"], watch["types"])
        row = self.known.get(uid)
        if row is None or any(row.get(key) != value for key, value in {**watch, "disk": disk}.items()):
            self.known[uid] = {**watch, **({"disk": disk} if disk else {}), "endings": list(_endings(watch["types"])), "files": present}
            self.pending.pop(uid, None)
            self.store()
            return None
        files, before = row["files"], dict(row["files"])
        endings, known = list(_endings(watch["types"])), row.get("endings")
        if not isinstance(known, list):
            known = list(_endings(watch["types"], _ENDINGS_BEFORE))
        if known != endings:  # an update of Studio: it reads more kinds of files now
            files.update((name, sign) for name, sign in present.items() if name not in files and not name.lower().endswith(tuple(map(str, known))))
            row["endings"] = endings
            self.store()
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
        same = {name: sign for name, sign in present.items() if name not in files and waiting.get(name) == sign}
        self.pending[uid] = same if soon else {name: sign for name, sign in present.items() if name not in files}
        self.ready[uid] = [name for name in same if not soon or name in complete]
        return min(self.ready[uid], key=lambda name: (changed(present[name]), name), default=None)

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
            self.ready[uid] = [other for other in self.ready.get(uid, ()) if other != name]

    def _now(self, row: dict[str, Any]) -> Path | None:
        return folder_of(self.folders.own(row["folder"], row.get("disk")), row["folder"])

    def wrote(self, path: Path, source: Path | None = None) -> None:
        """Studio's own result is no new file, for no schedule: two of them could keep each other busy for ever.
        `source`: the folder the run worked on."""
        st = path.stat()
        with self.lock:
            rows = [row for uid, row in self.known.items() if not uid.startswith(RESULTS) and self._now(row) == path.parent]
            if source == path.parent:
                folder, disk = str(source), self.folders.disk(source)
                results = self.known.setdefault(f"{RESULTS}{disk['id']}:{folder}" if disk else RESULTS + folder,
                                                {"folder": folder, **({"disk": disk} if disk else {}), "types": [], "files": {}})
                for name in list(results["files"])[:-MAX_FILES]:
                    del results["files"][name]  # a folder with so many files is not read at all
                rows.append(results)
            for row in rows:
                row["files"][path.name] = f"{st.st_size}:{st.st_mtime_ns}"
            if rows:
                self.store()

    def material(self, folders: knowledge.Folders, raw: str, folder: Path | None = None) -> dict[str, str]:
        """`files_in` without the results saved there by the schedules that work on this folder. One that somebody changed since
        counts: only its size tells, because a copy or a cloud folder can give a file another date."""
        present = files_in(folders, raw, folder=folder)
        folder = folder or folder_of(folders, raw)
        with self.lock:
            # each row says where the folder was when they were saved; its drive can have another letter since
            results = {name: sign for key, row in self.known.items() if key.startswith(RESULTS) and folder and self._now(row) == folder
                       for name, sign in row["files"].items()}
            return {name: sign for name, sign in present.items() if sign.split(":")[0] != str(results.get(name)).split(":")[0]}
