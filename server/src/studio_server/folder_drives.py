"""Shared folders on a second or external drive: which drive is there, and what on it nobody may share.

`knowledge.Folders` asks here for every folder outside the home folder. A drive counts only while it is connected to this
computer itself: files on a network drive would travel through the network each time Studio looks at them.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

from . import platform_support
from .platform_support import Drive

FRESH_SECONDS = 3.0
AGAIN_SECONDS = 0.5  # a drive that is not in the list may have been connected a moment ago
BACKUP_NOTE = "cloudfree-backup.json"  # backup.MANIFEST; that module needs knowledge.py

# At the top of a drive these belong to a system, whoever uses it
_TOP = {"windows", "windows.old", "winnt", "$windows.~bt", "$recycle.bin", "program files", "program files (x86)", "programdata", "users",
        "documents and settings", "perflogs", "msocache", "system volume information", "lost+found", "backups.backupdb"}
# These only next to other folders of a system: the drive of another computer, a copy of one, a Time Machine backup
_SYSTEM = {"applications", "library", "system", "users", "network", "volumes", "private", "cores", "bin", "boot", "dev", "etc", "home", "lib",
           "lib32", "lib64", "libx32", "media", "mnt", "opt", "proc", "root", "run", "sbin", "snap", "srv", "sys", "tmp", "usr", "var"}
_HOME = (".bashrc", ".bash_profile", ".bash_history", ".profile", ".zshrc", ".zprofile", ".zsh_history", ".ssh", ".config", "Library/Preferences")


def _is_system(folder: Path) -> bool:
    """Is this the top folder of macOS, Windows or Linux?"""
    return any(all((folder / part).is_dir() for part in parts)
               for parts in (("System/Library",), ("Users", "Library"), ("Windows/System32",), ("etc", "usr")))


def _is_home(folder: Path) -> bool:
    """Is this the home folder of another account? A drive without owners (exFAT) cannot tell: there everything is yours."""
    if os.path.lexists(folder / "NTUSER.DAT"):
        return True
    if platform_support.IS_WINDOWS:
        return False
    return folder.stat().st_uid != os.getuid() and any(os.path.lexists(folder / name) for name in _HOME)  # type: ignore[attr-defined]


def is_foreign(folder: Path, top: bool = False) -> bool:
    """A folder of a system or the home folder of somebody else. `top`: it lies right on the drive."""
    name = folder.name.casefold()
    try:
        return top and name in _TOP or (name in _TOP or name in _SYSTEM) and _is_system(folder.parent) or _is_home(folder)
    except OSError:
        return False  # nobody can look inside either


def is_backup(folder: Path) -> bool:
    """A backup of Studio holds the chats and files of Studio itself."""
    return os.path.lexists(folder / BACKUP_NOTE)


class Drives:
    """The connected drives, looked up again after a few seconds."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._found: list[Drive] = []
        self._at = float("-inf")

    def all(self, age: float = FRESH_SECONDS) -> list[Drive]:
        with self._lock:
            if time.monotonic() - self._at > age:
                self._found = [d if d.network else d._replace(path=d.path.resolve()) for d in platform_support.drives()]
                self._at = time.monotonic()
            return self._found

    def of(self, path: Path) -> Drive | None:
        """The drive that holds `path` (a real path)."""
        from .knowledge import _within

        def look(drives: list[Drive]) -> Drive | None:
            return max((d for d in drives if _within(path, d.path)), key=lambda d: len(d.path.parts), default=None)

        found = look(self.all())
        return found if found and (found.network or os.path.isdir(found.path)) else look(self.all(AGAIN_SECONDS))

    def place_of(self, path: Path, known: dict[str, Any] | None) -> Path | None:
        """Where `path` is now. `known`: what `note` said about its drive. The drive may have another letter or name today,
        and another drive may be in its place: then None."""
        here = self.of(path)
        if not known:
            return path
        uid = known.get("id")
        if here and not here.network and (not uid or here.id in (uid, None)):  # None: it does not say, so its place counts
            return path
        parts = path.parts[len(Path(str(known.get("path"))).parts):]
        now = next((d for d in self.all() if uid and d.id == uid and not d.network), None)
        return now.path.joinpath(*parts) if now and parts else None if here else path


def note(drive: Drive) -> dict[str, Any]:
    """What Studio keeps with a folder to know its drive again."""
    return {"id": drive.id, "name": drive.name, "path": str(drive.path)}


def is_note(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("path"), str) and isinstance(value.get("name"), str) and isinstance(
        value.get("id"), str | None)
