"""Verified copies of everything a person made or set, and the way back.

A backup is a plain folder: the files under the same names as in STUDIO_HOME plus
`cloudfree-backup.json` with a sha256 for each of them. It holds the parts in `PARTS` and the
images; `EXCLUDED` names everything else in the data folder and why it stays out.

- **Temporary and deleted chats** are not in a backup, and neither are their images
  and the original files of their documents (`_unsaved`).
- **Create** works while Studio runs. Studio replaces its files in one step, so a file that was
  read without a change in between is complete; a file that changed is read again. The copy grows
  in a hidden folder next to the destination and gets its name only when it is complete.
- **Origin.** The manifest carries a proof made with a secret of this installation, which is in no backup (`_proof`).
  Chats of a backup without it may hold text of somebody else and are marked `foreign` when they are restored.
- **Restore into a fresh folder** (command line) or **into this Studio** (`stage_restore`): the
  checked copy waits in `STUDIO_HOME/.restore`, and `apply_pending` puts it in place at the next
  start, before anything opens the data. What was there moves to `before-restore-<time>/`, which is
  itself a backup, so the way back is one more restore.

Command line: `python -m studio_server.backup create|verify|restore`.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable, Collection, Iterator
from uuid import uuid4

from . import AlreadyRunning, acquire_instance_lock, i18n, platform_support
from .chat_context import join_origins
from .chat_images import ChatImageStore
from .chats import shown_files
from .config import LAYOUTS, ConfigError, Settings, load_settings
from .documents import ORIGINAL, WHOLE, DocumentStore
from .i18n import msg
from .storage import now_iso, read_json, unique_target, write_json
from .visible_text import visible

log = logging.getLogger("studio.backup")

# What version 1 (Studio 3.0 builds) saved; only these parts are touched when one is restored
PARTS_V1 = ("chats", "documents", "chat_images", "templates", "characters", "storyboards", "projects",
            "system_prompt", "personas", "notes", "settings", "timing", "schedules")
PARTS = (*PARTS_V1, "skills", "workspace", "layers", "night_shift", "jobs", "knowledge_folders", "adapters", "hub_models", "model_state", "manners", "videos",
         "system_prompt_origin")
IMAGES = "images"
IN_MEDIA = (IMAGES, "videos")  # the parts in the media folder
EXCLUDED = {
    "chats_trash": "trash", "projects_trash": "trash",
    "local_api": "secret token",
    "backup_key": "secret of this installation: it proves which backups are its own",
    "lock": "only while Studio runs",
    "logs": "about this computer", "metrics": "about this computer", "heat": "about this computer",
    "manifest": "about this computer's model files", "models_drive": "about this computer",
    "knowledge": "index, built again from the shared folders", "idle": "built again when idle",
    "render_cache": "unfinished work", "films": "on the way to the window", "broken": "damaged files", "restored": "note about a restore",
    "backup_auto": "about this computer's drives",
    "update_check": "about the version on this computer",
    "unseen": "about the windows of this computer",
    "skill_usage": "about this computer",
    "pack_undo": "undo of the last import",
    "agent": "about folders of this computer, with copies of files that lie outside Studio",
    "schedule_files": "about folders of this computer",
    "connections": "programs of this computer, with their secret values",
}
MANIFEST = "cloudfree-backup.json"
MANIFEST_BYTES = 100 * 1024 * 1024  # more than half a million files
VERSION = 2
STAGE = ".restore"
KEPT = "before-restore-"
KEPT_NOTE = "kept.json"  # in a kept folder until it has its manifest: which parts and which folder names
MARGIN_BYTES = 200 * 1024 * 1024
MAX_ROUNDS = 5
CHUNK = 1024 * 1024
_TRASH = {"papierkorb", "trash", ".trash"}  # the last one: platform_support.move_to_trash on a drive without a Trash
# These describe model files on this computer: a restore adds to them and removes nothing
_MODEL_LISTS = ("model_state", "hub_models", "adapters")
# Files of Finder, Explorer and external drives, half-written files of storage.write_json, and what
# was sent to the video area (an order has its own copy) or belongs to a clip or a film that is not done
_JUNK = re.compile(r"\._.*|\.DS_Store|\.localized|Thumbs\.db|desktop\.ini|\..*\.tmp|.*\.upload|.*\.\d+\.(part|source|caption)|"
                   r"\.(Spotlight-V100|Trashes|fseventsd|TemporaryItems|DocumentRevisions-V100)", re.IGNORECASE)

i18n.register({
    "backup.exists": {
        "en": "There is already something with this name: {path}. Choose another name or place.",
        "de": "Unter diesem Namen gibt es schon etwas: {path}. Wähl einen anderen Namen oder Ort.",
    },
    "backup.inside": {
        "en": "A backup cannot be inside the Studio folder ({path}). Choose a folder outside, best on another drive.",
        "de": "Eine Sicherung kann nicht im Studio-Ordner ({path}) liegen. Wähl einen Ordner außerhalb, am besten auf einer anderen Platte.",
    },
    "backup.no_place": {
        "en": "This folder is not there or its drive is not connected: {path}",
        "de": "Diesen Ordner gibt es nicht, oder seine Platte ist nicht verbunden: {path}",
    },
    "backup.no_data": {
        "en": "There is no Studio data to back up in {path}.",
        "de": "In {path} gibt es keine Studio-Daten, die gesichert werden können.",
    },
    "backup.drive_gone": {
        "en": "The drive with your Studio data is no longer connected: {path}. Connect it again and try once more.",
        "de": "Die Platte mit deinen Studio-Daten ist nicht mehr verbunden: {path}. Schließ sie wieder an und versuch es noch einmal.",
    },
    "backup.link": {
        "en": "A link lies among the Studio data: {path}. A backup does not follow links. Replace it with the real file or folder and try again.",
        "de": "Zwischen den Studio-Daten liegt eine Verknüpfung: {path}. Eine Sicherung folgt Verknüpfungen nicht. Ersetz sie durch die echte Datei oder den echten Ordner und versuch es noch einmal.",
    },
    "backup.space": {
        "en": "Not enough free space: {need} needed, {free} free.",
        "de": "Zu wenig freier Platz: {need} nötig, {free} frei.",
    },
    "backup.changing": {
        "en": "This file kept changing while it was copied: {path}. Try again in a moment.",
        "de": "Diese Datei hat sich beim Kopieren ständig geändert: {path}. Versuch es gleich noch einmal.",
    },
    "backup.copy_failed": {
        "en": "The copy of {path} differs from the original. The drive may be damaged. Nothing was kept.",
        "de": "Die Kopie von {path} weicht vom Original ab. Vielleicht ist die Platte beschädigt. Es wurde nichts behalten.",
    },
    "backup.not_a_backup": {
        "en": "This folder is not a Studio backup: {path}",
        "de": "Dieser Ordner ist keine Studio-Sicherung: {path}",
    },
    "backup.manifest": {
        "en": "The list of files in this backup ({name}) is damaged, so the backup cannot be checked.",
        "de": "Die Dateiliste dieser Sicherung ({name}) ist beschädigt, deshalb lässt sie sich nicht prüfen.",
    },
    "backup.empty": {
        "en": "This backup holds no files, so there is nothing to restore: {path}",
        "de": "Diese Sicherung enthält keine Dateien, es gibt also nichts wiederherzustellen: {path}",
    },
    "backup.newer": {
        "en": "This backup comes from a newer version of Studio. Update Studio first.",
        "de": "Diese Sicherung stammt von einer neueren Studio-Version. Aktualisier zuerst Studio.",
    },
    "backup.damaged": {
        "en": "This backup is incomplete or damaged. Missing or changed files: {count}, for example {names}.",
        "de": "Diese Sicherung ist unvollständig oder beschädigt. Fehlende oder veränderte Dateien: {count}, zum Beispiel {names}.",
    },
    "backup.canceled": {"en": "Canceled. Nothing was changed.", "de": "Abgebrochen. Es wurde nichts verändert."},
    "backup.io": {
        "en": "Reading or writing failed: {reason} ({path})",
        "de": "Lesen oder Schreiben ist fehlgeschlagen: {reason} ({path})",
    },
    "backup.linked_media": {
        "en": "The images of this Studio are on another drive through a link. Restore into a new folder with the command line instead.",
        "de": "Die Bilder dieses Studios liegen über eine Verknüpfung auf einer anderen Platte. Stell die Sicherung stattdessen über die Befehlszeile in einem neuen Ordner wieder her.",
    },
    "backup.restore_failed": {
        "en": "The backup could not be put in place: {reason}. Studio continues with the content from before.",
        "de": "Die Sicherung konnte nicht eingesetzt werden: {reason}. Studio läuft mit den bisherigen Inhalten weiter.",
    },
    "backup.restore_stuck": {
        "en": "A restore stopped halfway and could not be undone: {reason}. Nothing is lost: the content from before is in {kept}, the backup copy in {stage}. Fix the cause and start Studio again.",
        "de": "Eine Wiederherstellung ist auf halbem Weg stehen geblieben und ließ sich nicht zurücknehmen: {reason}. Es ist nichts verloren: Die bisherigen Inhalte liegen in {kept}, die Kopie der Sicherung in {stage}. Behebe die Ursache und starte Studio neu.",
    },
    "backup.cli.running": {
        "en": "Cloudfree Studio is running with this data. Make the backup in the app (Settings) or quit Studio first.",
        "de": "Cloudfree Studio läuft gerade mit diesen Daten. Sicher in der App (Einstellungen) oder beende Studio zuerst.",
    },
    "backup.cli.verified": {"en": "{count} files verified", "de": "{count} Dateien geprüft"},
})


class BackupError(ValueError):
    """Something the person can understand and act on; the text is one sentence or two."""


class BackupExists(BackupError, FileExistsError):
    pass


class Control:
    """Progress of one run, and the way to stop it from another thread."""

    def __init__(self) -> None:
        self.done = 0
        self.total = 0
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def tick(self, count: int = 0) -> None:
        if self._stop.is_set():
            raise BackupError(msg("backup.canceled"))
        self.done += count


def fmt_bytes(n: int) -> str:
    size, unit = (n / 1000**3, "GB") if n >= 1000**3 else (n / 1000**2, "MB")
    return f"{i18n.fmt_decimal(size, 1)} {unit}"


def _is_trash(name: str) -> bool:
    """Also in a spelling that leads to the same folder on macOS or Windows."""
    return (name if name.isascii() else visible(name)).casefold().rstrip(". ") in _TRASH


# ---- What belongs to a backup ---------------------------------------------------------------
def part_path(settings: Settings, part: str) -> Path:
    return settings.media_path(part) if part in IN_MEDIA else settings.data_path(part)


def part_name(settings: Settings, part: str) -> str:
    """Place of a part inside a backup, "data/chats". The same as below STUDIO_HOME."""
    return part_path(settings, part).relative_to(settings.home).as_posix()


def _files(root: Path) -> Iterator[Path]:
    if root.is_symlink():
        raise BackupError(msg("backup.link", path=root))
    if root.is_file():
        yield root
    elif root.is_dir():
        for entry in sorted(root.iterdir()):
            if not _JUNK.fullmatch(entry.name) and not _is_trash(entry.name):
                yield from _files(entry)


def content(settings: Settings, parts: tuple[str, ...] = PARTS) -> dict[str, Path]:
    """Every file of the backup: its name there and where it is now."""
    found = {}
    for part in (*parts, IMAGES):
        root, name = part_path(settings, part), part_name(settings, part)
        for path in _files(root):
            found[(PurePosixPath(name) / path.relative_to(root).as_posix()).as_posix()] = path
    return found


def _shown(folder: Path) -> set[str]:
    return shown_files(folder) if folder.is_dir() else set()


def _unsaved(settings: Settings) -> set[PurePosixPath]:
    """What `content` lists although its chat or picture is not in a backup: images and original documents
    of temporary chats and of chats in the Trash (without their suffix), and folders with layers of
    pictures in the Trash."""
    images, documents, layers = (PurePosixPath(part_name(settings, part)) for part in ("chat_images", "documents", "layers"))
    sent = DocumentStore(part_path(settings, "documents")).sent()  # before the chats, see prune_originals
    marked = ChatImageStore(part_path(settings, "chat_images")).temporary()
    # A saved chat that shows an image decides, whatever its mark says (ChatImageStore.drop_temporary)
    trash, saved = _shown(settings.chats_trash_dir), _shown(settings.chats_dir)
    return {images / name for name in (marked | trash) - saved} | {documents / name for name in sent - saved} | {
        layers / name for name in _trashed_pictures(settings) if not (settings.images_dir / f"{name}.json").exists()}


def _trashed_pictures(settings: Settings) -> set[str]:
    return {path.stem for path in settings.images_trash_dir.glob("*.json")}


def shared_content(settings: Settings) -> dict[str, Path]:
    """The files of a new backup."""
    found = content(settings)
    unsaved = _unsaved(settings)  # after the list: an image sent meanwhile is already known here
    return {name: path for name, path in found.items()
            if not {PurePosixPath(name).with_suffix(""), PurePosixPath(name).parent} & unsaved}


def _folders(settings: Settings) -> dict[Path, tuple[int, int]]:
    """The folders that hold the parts, and which ones they are. A link into nowhere is an error."""
    found = {}
    for path in (settings.data_dir, settings.data_path("knowledge"), settings.media_dir, settings.images_dir):
        try:
            stat = path.stat()
        except OSError as exc:
            if isinstance(exc, FileNotFoundError) and not path.is_symlink():
                continue
            raise BackupError(msg("backup.drive_gone", path=path)) from None
        found[path] = stat.st_dev, stat.st_ino
    return found


@contextlib.contextmanager
def _connected(settings: Settings) -> Iterator[None]:
    """Fail if a drive with Studio data goes away inside the block.

    Its files then look as if the person had deleted them, and the backup would only get smaller.
    """
    before = _folders(settings)

    def check() -> None:
        now = _folders(settings)
        for path, folder in before.items():
            if now.get(path) != folder:
                raise BackupError(msg("backup.drive_gone", path=path))

    try:
        yield
    except OSError:
        check()
        raise
    check()


def measure(settings: Settings, folder: Path) -> dict[str, int]:
    """Number of files, their size, and the space a copy needs on the drive of `folder`."""
    sizes = []
    with _connected(settings):
        for path in shared_content(settings).values():
            with contextlib.suppress(FileNotFoundError):  # just removed
                sizes.append(path.stat().st_size)
    return {"files": len(sizes), "bytes": sum(sizes), "needed": space_needed(sizes, folder)}


def space_needed(sizes: list[int], folder: Path) -> int:
    """Bytes on the drive of `folder`: exFAT drives use blocks of up to 1 MB, also for small files."""
    block = 4096
    if hasattr(os, "statvfs"):
        with contextlib.suppress(OSError):
            block = max(1, os.statvfs(folder).f_frsize)
    return sum((size + block - 1) // block * block for size in sizes) + MARGIN_BYTES


def _check_space(sizes: list[int], folder: Path) -> None:
    need, free = space_needed(sizes, folder), platform_support.disk_free(folder)
    if free is not None and need > free:
        raise BackupError(msg("backup.space", need=fmt_bytes(need), free=fmt_bytes(free)))


def checksum(path: Path, control: Control | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            digest.update(chunk)
            if control:
                control.tick(len(chunk))
    return digest.hexdigest()


# ---- Copying ---------------------------------------------------------------------------------
def _stamp(stat: os.stat_result) -> tuple[int, int, int]:
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def _make_folder(path: Path) -> None:
    """Like mkdir(parents=True), but every new folder is only for its owner."""
    if not path.is_dir():
        _make_folder(path.parent)
        path.mkdir(mode=0o700, exist_ok=True)


def _private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def _copy_file(path: Path, target: Path, control: Control) -> tuple[tuple[int, int, int], str]:
    """Copy one file and compare the result. Again if it changed meanwhile (few files do)."""
    _make_folder(target.parent)
    # Never write into a file that is shared with the backup before (_link_file)
    target.unlink(missing_ok=True)
    for _ in range(MAX_ROUNDS):
        digest = hashlib.sha256()
        with path.open("rb") as source, open(target, "wb", opener=_private) as copy:
            before = os.fstat(source.fileno())
            while chunk := source.read(CHUNK):
                digest.update(chunk)
                copy.write(chunk)
                control.tick(len(chunk))
            after = os.fstat(source.fileno())
        if _stamp(before) != _stamp(after):
            time.sleep(0.05)
            continue
        if checksum(target) != digest.hexdigest():
            raise BackupError(msg("backup.copy_failed", path=path.name))
        with contextlib.suppress(OSError):
            os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
        return _stamp(before), digest.hexdigest()
    raise BackupError(msg("backup.changing", path=path))


def _links(previous: Path | None, stage: Path) -> dict[str, tuple[Path, str]]:
    """Files of the backup before that a new one beside it may share. Empty on drives without hard links."""
    if previous is None:
        return {}
    probe = stage / ".link"
    try:
        os.link(previous / MANIFEST, probe)
        probe.unlink()
        source, manifest = read_manifest(previous)
    except (OSError, BackupError):
        return {}
    found = {name: (_plain_file(source.home, name), digest) for name, digest in manifest["files"].items()}
    return {name: (path, digest) for name, (path, digest) in found.items() if path}


def _link_file(path: Path, target: Path, old: tuple[Path, str], control: Control) -> tuple[tuple[int, int, int], str] | None:
    """Share an unchanged file with the backup before. Both sides are read in full, so damage is not passed on."""
    before, (copy, digest) = path.stat(), old
    if checksum(path) != digest or _stamp(path.stat()) != _stamp(before):
        return None
    _make_folder(target.parent)
    try:
        if checksum(copy) != digest:
            return None
        os.link(copy, target)
    except OSError:  # the old copy cannot be read, or has too many links: a missing original is another matter
        return None
    control.tick(before.st_size)
    return _stamp(before), digest


@contextlib.contextmanager
def _stage_beside(destination: Path) -> Iterator[Path]:
    """A hidden folder next to `destination` that gets its name only if the block succeeds."""
    parent = destination.parent
    if not parent.is_dir() or platform_support.unmounted(parent):
        raise BackupError(msg("backup.no_place", path=parent))
    if destination.exists() or destination.is_symlink():
        raise BackupExists(msg("backup.exists", path=destination))
    for old in parent.glob(".cloudfree-*.partial"):  # left behind by a crash or a pulled cable
        with contextlib.suppress(OSError):
            if time.time() - old.stat().st_mtime > 24 * 3600:
                shutil.rmtree(old, ignore_errors=True)
    stage = Path(tempfile.mkdtemp(prefix=".cloudfree-", suffix=".partial", dir=parent))
    try:
        yield stage
        if hasattr(os, "sync"):
            os.sync()  # the drive may be unplugged as soon as Studio says "done"
        if destination.exists() or destination.is_symlink():
            raise BackupExists(msg("backup.exists", path=destination))
        stage.rename(destination)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def own_folders(settings: Settings) -> list[Path]:
    """Where Studio's content really is: a data or media folder may be a link to another drive."""
    return [p.resolve() for p in (settings.home, settings.data_dir, settings.media_dir, settings.images_dir)]


def check_destination(settings: Settings, destination: Path) -> Path:
    destination = destination.expanduser().absolute()
    parent, own = destination.parent.resolve(), own_folders(settings)
    if any(parent.is_relative_to(folder) for folder in own) or destination.resolve() in own:
        raise BackupError(msg("backup.inside", path=settings.home))
    return destination


def create(settings: Settings, destination: Path, control: Control | None = None, *,
           previous: Path | None = None, auto: str | None = None) -> int:
    """Copy everything to the new folder `destination`. Studio may be running.

    `previous`: an older backup on the same drive; unchanged files are shared with it by hard links.
    `auto`: mark of the automatic backup that made this one (backup_auto.py).
    """
    control = control or Control()
    destination = check_destination(settings, destination)
    _folders(settings)  # a drive that is missing from the start has its own message
    if not settings.data_dir.is_dir():
        raise BackupError(msg("backup.no_data", path=settings.home))
    key = _key(settings, make=True)
    with _stage_beside(destination) as stage:
        done: dict[str, tuple[tuple[int, int, int], str]] = {}
        with _connected(settings):
            old = _links(previous, stage)
            now = {name: path.stat().st_size for name, path in shared_content(settings).items() if path.exists()}
            # What seems unchanged needs no space; if it did change, a full drive ends the run with its own message
            _check_space([size for name, size in now.items() if name not in old or old[name][0].stat().st_size != size], stage)
            control.total = sum(now.values())
            for _ in range(MAX_ROUNDS):
                # Studio went on working: also take what is new, and drop what the person deleted
                now = shared_content(settings)
                for name in done.keys() - now.keys():
                    (stage / name).unlink(missing_ok=True)
                    del done[name]
                changed = False
                for name, path in now.items():
                    control.tick()
                    try:
                        if name in done and done[name][0] == _stamp(path.stat()):
                            continue
                        shared = _link_file(path, stage / name, old[name], control) if name in old and name not in done else None
                        done[name] = shared or _copy_file(path, stage / name, control)
                        changed = True
                    except FileNotFoundError:
                        (stage / name).unlink(missing_ok=True)
                        done.pop(name, None)
                if not changed:
                    break
        if not done:
            raise BackupError(msg("backup.no_data", path=settings.home))
        _write_manifest(settings, stage, {name: digest for name, (_, digest) in done.items()}, PARTS, key, auto)
    return len(done)


_key_lock = threading.Lock()


def _key(settings: Settings, make: bool = False) -> bytes | None:
    """The secret of this installation, None if it has none."""
    path = settings.data_path("backup_key")
    with _key_lock:
        data = read_json(path)
        key = data.get("key") if isinstance(data, dict) else None
        if isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key):
            return bytes.fromhex(key)
        if not make:
            return None
        key = secrets.token_hex(32)
        try:
            write_json(path, {"version": 1, "key": key}, mode=0o600)
        except OSError:
            log.exception("No secret for the proof of origin")
            return None  # the backup is worth more than its proof
        return bytes.fromhex(key)


def _proof(key: bytes, manifest: dict[str, Any]) -> str:
    """Only who has the key can make it, and it fits only this list of files and checksums."""
    signed = {name: value for name, value in manifest.items() if name != "proof"}
    return hmac.new(key, json.dumps(signed, sort_keys=True).encode(), "sha256").hexdigest()


def _write_manifest(settings: Settings, folder: Path, files: dict[str, str], parts: tuple[str, ...], key: bytes | None,
                    auto: str | None = None) -> None:
    from .update_check import current_version

    manifest = {
        "version": VERSION, "layout": settings.layout, "created_at": now_iso(), "app": current_version(),
        "parts": list(parts), "files": dict(sorted(files.items())),
        **({"auto": auto} if auto else {}),
    }
    write_json(folder / MANIFEST, {**manifest, "proof": _proof(key, manifest)} if key else manifest)


def made_by(folder: Path) -> str | None:
    """Mark of the automatic backup that made this folder, None for every other folder."""
    data = read_json(folder / MANIFEST)
    mark = data.get("auto") if isinstance(data, dict) else None
    return mark if isinstance(mark, str) else None


def remove(folder: Path) -> bool:
    """Delete a backup for good, but only if nothing else lies in its folder. False: it stays."""
    known = {*read_manifest(folder)[1]["files"], MANIFEST}
    for path in folder.rglob("*"):
        if path.is_symlink() or path.is_file() and not _JUNK.fullmatch(path.name) and path.relative_to(folder).as_posix() not in known:
            return False
    # Renamed first: cut off halfway, it never looks like a backup, and the next one clears it away
    gone = folder.with_name(f".cloudfree-{uuid4().hex[:8]}.partial")
    folder.rename(gone)
    shutil.rmtree(gone, ignore_errors=True)
    return True


# ---- Checking a backup -------------------------------------------------------------------------
def is_backup(folder: Path) -> bool:
    return (folder / MANIFEST).is_file()


def _allowed(name: str, roots: list[PurePosixPath]) -> bool:
    """The name leads to a place inside the copy on every system, and to a file where Studio expects one."""
    path = PurePosixPath(name)
    if path.as_posix() != name or ".." in path.parts or "\\" in name:
        return False
    # Windows would leave the copy for the drive in "data/chats/C:/x"
    if any(PureWindowsPath(part).drive for part in path.parts):
        return False
    # A part is one file or a folder of files, never the other way round
    return any(path == root if root.suffix else root in path.parents for root in roots)


def read_manifest(folder: Path, key: bytes | None = None) -> tuple[Settings, dict[str, Any]]:
    """The list of files in a backup. Every name in it is checked before it is used as a path.

    `own` in the answer: the installation with this `key` made the backup.
    """
    folder = folder.expanduser().absolute()
    try:
        with (folder / MANIFEST).open("rb") as stream:
            raw = stream.read(MANIFEST_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        raise BackupError(msg("backup.not_a_backup", path=folder)) from None
    try:
        if len(raw) > MANIFEST_BYTES:
            raise ValueError("Too large")
        data = json.loads(raw.decode("utf-8"))
        version, layout, files = data["version"], data["layout"], data["files"]
        if isinstance(version, int) and version > VERSION:
            raise BackupError(msg("backup.newer"))
        parts = PARTS_V1 if version == 1 else tuple(data["parts"])
        if version not in (1, VERSION) or layout not in LAYOUTS:
            raise ValueError("Unknown version or layout")
        if set(parts) - set(PARTS):
            raise BackupError(msg("backup.newer"))
        source = load_settings(home=folder, layout=layout)
        roots = [PurePosixPath(part_name(source, part)) for part in (*parts, IMAGES)]
        for name, digest in files.items():
            if not re.fullmatch("[0-9a-f]{64}", digest) or not _allowed(name, roots):
                raise ValueError(f"Unexpected entry {name!r}")
        proof = data.get("proof")
        own = bool(key) and isinstance(proof, str) and hmac.compare_digest(proof.encode(errors="replace"), _proof(key, data).encode())
    except BackupError:
        raise
    except (UnicodeDecodeError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise BackupError(msg("backup.manifest", name=MANIFEST)) from None
    # Version 1 also listed files Finder had added to the data folder, and the Trash of the storyboards
    kept = {name: digest for name, digest in files.items()
            if not any(_JUNK.fullmatch(p) or _is_trash(p) for p in PurePosixPath(name).parts)}
    if not kept:
        raise BackupError(msg("backup.empty", path=folder))
    return source, {"version": version, "parts": parts, "files": kept, "created_at": data.get("created_at"), "own": own}


def _plain_file(folder: Path, name: str) -> Path | None:
    """The file `name` of a backup, or None if it is missing or reached through a link."""
    path = folder
    for part in PurePosixPath(name).parts:
        path = path / part
        if path.is_symlink():
            return None
    return path if path.is_file() else None


def backup_size(folder: Path) -> int:
    source, manifest = read_manifest(folder)
    return sum(path.stat().st_size for path in (_plain_file(source.home, name) for name in manifest["files"]) if path)


def verify(folder: Path, control: Control | None = None) -> tuple[Settings, dict[str, str]]:
    """Compare every file with its checksum. Other files in the folder do not matter."""
    source, manifest = read_manifest(folder)
    if control:
        control.total = backup_size(folder)
    wrong = []
    for name, digest in manifest["files"].items():
        path = _plain_file(source.home, name)
        if path is None or checksum(path, control) != digest:
            wrong.append(name)
    if wrong:
        raise BackupError(msg("backup.damaged", count=len(wrong), names=", ".join(wrong[:3])))
    return source, manifest["files"]


# ---- Restoring ------------------------------------------------------------------------------------
def _has(row: Any, field: str, values: Collection[str]) -> bool:
    return isinstance(row, dict) and isinstance(row.get(field), str) and row[field] in values


def _adapt(folder: Callable[[str], Path], own: bool) -> None:
    """What must not simply go on in another place or at another time. `folder(part)`: the copy."""
    from .jobs import TERMINAL_STATES
    from .night_shift import ACTIVE_PHASES
    from .schedules import at_rest
    from .videos import STOPPED, WORKING

    if not own and folder("chats").is_dir():
        # Somebody else may have written them: nothing in them may start a tool or an order by itself
        for path in [path for path in folder("chats").iterdir() if path.suffix.casefold() == ".json"]:
            chat = read_json(path)
            if isinstance(chat, dict):  # also without messages: its summary goes to the model
                write_json(path, {**chat, "foreign": "text"}, mode=0o600)
    path = folder("schedules")
    rows = read_json(path)
    if isinstance(rows, list):
        # The person switches each of them on again
        write_json(path, [at_rest(row) if isinstance(row, dict) else row for row in rows], mode=0o600)
    path = folder("jobs")
    data = read_json(path)
    shifts = [read_json(file) for file in folder("night_shift").glob("ns-*.json")]
    # The night shift waits with the queue until the person resumes it, also when only its rating is left
    orders = data.get("jobs") if isinstance(data, dict) else None
    if isinstance(data, dict) and (any(isinstance(job, dict) and not _has(job, "state", TERMINAL_STATES)
                                       for job in (orders if isinstance(orders, list) else []))
                                   or any(_has(ns, "phase", ACTIVE_PHASES) for ns in shifts)):
        write_json(path, {**data, "pausiert": True})
    path = folder("model_state")
    data = read_json(path)
    if isinstance(data, dict):
        # Checksums and paused downloads belong to the model files of the other computer
        write_json(path, {**data, "verified": {}, "probes": {}, "jobs": {}})
    path = folder("workspace")
    data = read_json(path)
    if isinstance(data, dict):
        write_json(path, {**data, "id": uuid4().hex}, mode=0o600)
    for path in folder("videos").glob("*.json"):
        row = read_json(path)
        if _has(row, "state", WORKING):
            write_json(path, {**row, "state": STOPPED})  # "Try again" starts it


def _copy_verified(source: Settings, files: dict[str, str], target: Callable[[str], Path], control: Control) -> None:
    for name, digest in files.items():
        path = _plain_file(source.home, name)
        if path is None or _copy_file(path, target(name), control)[1] != digest:
            raise BackupError(msg("backup.damaged", count=1, names=name))


def restore_to(folder: Path, destination: Path, control: Control | None = None, settings: Settings | None = None) -> int:
    """Restore into a new folder, for example the STUDIO_HOME of another computer. `settings`: the Studio that may
    recognize the backup as its own."""
    control = control or Control()
    destination = destination.expanduser().absolute()
    verify(folder)
    source, manifest = read_manifest(folder, _key(settings) if settings else None)
    files = manifest["files"]
    with _stage_beside(destination) as stage:
        control.total = backup_size(folder)
        _check_space([control.total], stage)
        _copy_verified(source, files, lambda name: stage / name, control)
        _adapt(lambda part: stage / part_name(source, part), manifest["own"])
    return len(files)


def pending(settings: Settings) -> dict[str, Any] | None:
    """The restore that waits for the next start."""
    plan = read_json(settings.home / STAGE / "plan.json")
    return plan if isinstance(plan, dict) and isinstance(plan.get("parts"), dict) and isinstance(plan.get("stamp"), str) else None


def discard_pending(settings: Settings) -> None:
    stage = settings.home / STAGE
    (stage / "plan.json").unlink(missing_ok=True)
    shutil.rmtree(stage, ignore_errors=True)


def stage_restore(settings: Settings, folder: Path, control: Control | None = None) -> dict[str, Any]:
    """Check a backup and copy it into `.restore`. The plan is written last: without it, nothing happens."""
    control = control or Control()
    folder = folder.expanduser().absolute()
    source, manifest = read_manifest(folder, _key(settings))
    _folders(settings)
    if settings.media_dir.exists() and settings.media_dir.stat().st_dev != settings.home.stat().st_dev \
            or settings.images_dir.is_symlink() or settings.data_dir.is_symlink():
        raise BackupError(msg("backup.linked_media"))
    size = backup_size(folder)
    _check_space([size], settings.home)
    discard_pending(settings)
    control.total = size
    stage = settings.home / STAGE
    stage.mkdir(mode=0o700)
    try:
        parts = (*manifest["parts"], IMAGES)
        names = {part: part_name(source, part) for part in parts}

        def target(name: str) -> Path:
            """The other install may use the other folder names (config.LAYOUTS)."""
            path = PurePosixPath(name)
            part = next(p for p, root in names.items() if path == PurePosixPath(root) or PurePosixPath(root) in path.parents)
            place = stage / part_name(settings, part) / path.relative_to(names[part])
            if not place.is_relative_to(stage):  # read_manifest refuses such names; never write one outside
                raise BackupError(msg("backup.manifest", name=MANIFEST))
            return place

        _copy_verified(source, manifest["files"], target, control)
        _adapt(lambda part: stage / part_name(settings, part), manifest["own"])
        plan = {
            "version": 1, "from": str(folder), "created_at": manifest["created_at"], "files": len(manifest["files"]),
            "stamp": unique_target(settings.home, f"{KEPT}{datetime.now():%Y-%m-%d-%H%M%S}").name.removeprefix(KEPT),
            # true: the backup has this part; false: it goes away because the backup has none
            "parts": {part: (stage / part_name(settings, part)).exists() for part in parts},
        }
        write_json(stage / "plan.json", plan, mode=0o600)
        return plan
    except BaseException:
        discard_pending(settings)
        raise


def _merge_current(settings: Settings, staged: Path, part: str) -> None:
    """Keep what only this computer knows, right before the staged file takes its place."""
    current = read_json(part_path(settings, part))
    data = read_json(staged)
    if part == "adapters" and isinstance(current, list) and isinstance(data, list):
        rows = [row for row in current if isinstance(row, dict)]
        for row in data:
            if not isinstance(row, dict) or any(own.get("sha256") == row.get("sha256") for own in rows):
                continue
            name, number = str(row.get("name")), 2
            while any(own.get("name") == row.get("name") for own in rows):  # another file with this name
                row, number = {**row, "name": f"{name[:55]}-{number}"}, number + 1
            rows.append(row)
        write_json(staged, rows, mode=0o600)
    if not isinstance(current, dict) or not isinstance(data, dict):
        return
    if part == "model_state":
        own = {key: current.get(key) or {} for key in ("verified", "probes", "jobs")}
        write_json(staged, {**data, **own})
    elif part == "hub_models":
        write_json(staged, {**data, **current})
    elif part == "workspace" and isinstance(current.get("values"), dict):
        # null removes in the browser what the person added after the backup (workspace_state.py)
        values = data.get("values") if isinstance(data.get("values"), dict) else {}
        write_json(staged, {**data, "values": {**dict.fromkeys(current["values"]), **values}}, mode=0o600)


def _trash_in(folder: Path) -> list[Path]:
    """Chats, storyboards and night shifts have their Trash inside their own folder."""
    return [path for path in sorted(folder.iterdir()) if _is_trash(path.name) and path.is_dir()] if folder.is_dir() else []


def _fill_gaps(settings: Settings, plan: dict[str, Any], stage: Path) -> None:
    """Parts the backup covers but does not have, although something of them must be there afterwards."""
    if "system_prompt" in plan["parts"]:  # a backup from before that list, for example
        plan["parts"].setdefault("system_prompt_origin", False)
    for part, has in plan["parts"].items():
        current, staged = part_path(settings, part), stage / part_name(settings, part)
        if has:
            continue
        if part == "workspace":
            data = read_json(current)
            if not isinstance(data, dict) or not isinstance(data.get("values"), dict):
                continue
            # The browser must forget its values too
            write_json(staged, {"version": 1, "id": uuid4().hex, "values": dict.fromkeys(data["values"])}, mode=0o600)
        elif part == "system_prompt_origin" and current.exists():
            write_json(staged, {"version": 1, "imported": []})  # `join_origins` adds what this installation knows
        elif _trash_in(current):
            _make_folder(staged)
        else:
            continue
        plan["parts"][part] = True
    write_json(stage / "plan.json", plan, mode=0o600)


def _keep_for_trash(settings: Settings, plan: dict[str, Any], stage: Path) -> None:
    """The Trash stays in place, but a backup has neither the images and documents of its chats
    nor the layers of its pictures.

    They come along into the staged copy. Those of temporary chats go now: they would stay in the
    folder with the content from before. Runs again after a crash, with the same result.
    """
    trash = _shown(settings.chats_trash_dir) | _shown(stage / part_name(settings, "chats_trash"))
    ChatImageStore(part_path(settings, "chat_images")).drop_temporary(_shown(settings.chats_dir) | trash)
    if not (settings.home / (KEPT + plan["stamp"])).exists():  # else the chats may have moved there before a crash
        DocumentStore(part_path(settings, "documents")).prune_originals(lambda: _shown(settings.chats_dir) | trash, min_age=0)
    for part, names in (("chat_images", {image + end for image in trash for end in (".jpg", ".json")}),
                        ("documents", {doc + end for doc in trash for end in (ORIGINAL, WHOLE)}),
                        ("layers", _trashed_pictures(settings))):
        current, staged = part_path(settings, part), stage / part_name(settings, part)
        if part not in plan["parts"] or plan["parts"][part] and not staged.exists():
            continue  # stays as it is, or was done before a crash
        for path in [path for name in sorted(names) for path in _files(current / name)]:
            _copy_file(path, staged / path.relative_to(current), Control())
            plan["parts"][part] = True


def _remove_if_empty(kept: Path) -> None:
    """A kept folder without any content goes away again."""
    if not any(path.is_file() for path in kept.rglob("*") if path != kept / KEPT_NOTE):
        (kept / KEPT_NOTE).unlink(missing_ok=True)
        for folder, _, _ in os.walk(kept, topdown=False):
            with contextlib.suppress(OSError):
                os.rmdir(folder)


def apply_pending(settings: Settings) -> None:
    """Put a staged restore in place. Runs at the start, before any service opens the data.

    Each part moves in two renames on one drive: the current one into `before-restore-<time>/`,
    then the staged one to its place. The Trash inside a part changes to the staged one before, so
    it stays. A start after a crash in between continues where it stopped, because a part that has
    left the stage is done.
    """
    stage = settings.home / STAGE
    plan = pending(settings)
    if plan is None:
        if stage.is_dir():  # a copy that was never finished
            shutil.rmtree(stage, ignore_errors=True)
        return
    kept = settings.home / (KEPT + plan["stamp"])
    result = {"at": now_iso(), "from": plan.get("from"), "created_at": plan.get("created_at"), "files": plan.get("files")}

    def move(source: Path, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)

    try:
        _keep_for_trash(settings, plan, stage)
        _fill_gaps(settings, plan, stage)
        _make_folder(kept)
        write_json(kept / KEPT_NOTE, {"layout": settings.layout, "parts": [part for part in plan["parts"] if part != IMAGES]})
        for part, has in plan["parts"].items():
            name = part_name(settings, part)
            current, staged, old = settings.home / name, stage / name, kept / name
            if has and not staged.exists():
                continue  # done before a crash
            if not has and part in _MODEL_LISTS:
                continue
            if has and part in (*_MODEL_LISTS, "workspace"):
                _merge_current(settings, staged, part)
            if has and part == "system_prompt_origin":
                join_origins(current, staged, "system_prompt" in plan["parts"])
            for trash in _trash_in(current):  # only with `has`, see _fill_gaps
                move(trash, staged / trash.name)
            if current.exists():
                move(current, unique_target(old.parent, old.name))
            if has:
                move(staged, current)
        _remove_if_empty(kept)
        write_json(settings.data_path("restored"), {**result, "ok": True, "kept": str(kept) if kept.is_dir() else None})
    except Exception as exc:  # whatever it is: without the way back, every later start would stop here again
        log.exception("Restore failed, moving everything back")
        reason = getattr(exc, "strerror", None) or str(exc)
        try:
            # From what lies where, not from memory: a start before a crash may have moved parts too
            for part, has in plan["parts"].items():
                name = part_name(settings, part)
                current, staged, old = settings.home / name, stage / name, kept / name
                if has and current.exists() and not staged.exists():
                    move(current, staged)
                if old.exists() and not current.exists():
                    move(old, current)
                for trash in _trash_in(staged):
                    move(trash, current / trash.name)
        except OSError:
            log.exception("Moving back failed")
            raise BackupError(msg("backup.restore_stuck", reason=reason, kept=kept, stage=stage)) from exc
        _remove_if_empty(kept)
        with contextlib.suppress(OSError):
            write_json(settings.data_path("restored"), {**result, "ok": False, "detail": msg("backup.restore_failed", reason=reason)})
    discard_pending(settings)


def finish_kept(settings: Settings, control: Control | None = None) -> None:
    """Give replaced content its list of checksums, so that it can be restored like any backup."""
    for kept in kept_folders(settings):
        if is_backup(kept):
            continue
        try:
            note = read_json(kept / KEPT_NOTE)
            source = load_settings(home=kept, layout=note["layout"] if note else settings.layout)
            # Without a note (an earlier build) only what is there goes back, and nothing is removed for it
            parts = tuple(part for part in PARTS if (part in note["parts"] if note else part_path(source, part).exists()))
            files = {name: checksum(path, control) for name, path in content(source, parts).items()}
            _write_manifest(source, kept, files, parts, _key(settings, make=True))
            (kept / KEPT_NOTE).unlink(missing_ok=True)
        except (BackupError, OSError):
            log.exception("%s has no list of checksums yet", kept.name)


def kept_folders(settings: Settings) -> list[Path]:
    return sorted((p for p in settings.home.glob(KEPT + "*") if p.is_dir()), reverse=True)


# ---- Command line ------------------------------------------------------------------------------------
def copy(source: Settings, destination: Path, restore: bool = False) -> int:
    """Create a backup of a Studio that is not running, or restore one into a new folder."""
    if restore:
        return restore_to(source.home, destination)
    if not source.data_dir.is_dir():
        raise BackupError(msg("backup.no_data", path=source.home))
    lock = acquire_instance_lock(source.lock_file)
    try:
        return create(source, destination)
    finally:
        os.close(lock)


def main(argv: list[str] | None = None) -> int:
    from .preferences import read_language

    platform_support.ensure_utf8_stdio()
    parser = argparse.ArgumentParser(prog="studio_server.backup", description="Verified backups of the Studio content.")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("create", help="back up STUDIO_HOME into a new folder").add_argument("destination", type=Path)
    commands.add_parser("verify", help="compare a backup with its checksums").add_argument("source", type=Path)
    restore = commands.add_parser("restore", help="restore a backup into a new folder")
    restore.add_argument("source", type=Path)
    restore.add_argument("destination", type=Path)
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        lang = read_language(settings.settings_file)
        i18n.set_fallback(lambda: lang)
        if args.action == "verify":
            count = len(verify(args.source)[1])
        elif args.action == "create":
            count = copy(settings, args.destination)
        else:
            count = restore_to(args.source, args.destination, settings=settings)
    except AlreadyRunning:
        print(msg("backup.cli.running"), file=sys.stderr)
        return 1
    except (BackupError, ConfigError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except OSError as exc:
        print(msg("backup.io", reason=exc.strerror or exc, path=exc.filename or ""), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(msg("backup.canceled"), file=sys.stderr)
        return 1
    print(msg("backup.cli.verified", count=count))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
