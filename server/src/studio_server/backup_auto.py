"""Automatic backup: once a day or once a week into a folder the person chose. Off by default.

- It is the same backup as by hand (backup.py): copied, compared, with a manifest. Files that did
  not change are shared with the automatic backup before by hard links, so ten backups need little
  more space than one. Drives without hard links (exFAT) get full copies.
- It waits until Studio is idle (idle.py). A whole rhythm late it runs anyway: copying disturbs little.
- A drive that is not connected is no error: the backup follows as soon as it is back.
- After a success the oldest ones beyond `keep` go for good. Only folders with the mark of this
  Studio in their manifest count, and one with anything else in it stays.

State in `data/backup-auto.json`; it names a place on this computer, so it is not part of a backup.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import backup, i18n
from .i18n import msg
from .storage import now_iso, read_json, write_json

if TYPE_CHECKING:
    from .backup_api import BackupService

log = logging.getLogger("studio.backup")

EVERY = {"day": timedelta(days=1), "week": timedelta(days=7)}
KEEP_CHOICES = (3, 5, 10, 20)
POLL_SECONDS = 60.0
RETRY = timedelta(hours=1)  # after an error; the place may be full or read-only for a while
PREFIX = "Cloudfree-Auto-"
STAMP = "%Y-%m-%d-%H%M%S"
# Exactly the names Studio gives: a backup the person renamed is theirs and stays
NAME = re.compile(re.escape(PREFIX) + r"\d{4}-\d\d-\d\d-\d{6}")

i18n.register({
    "backup.auto.no_folder": {
        "en": "Choose a folder for the automatic backup first.",
        "de": "Wähl zuerst einen Ordner für die automatische Sicherung.",
    },
})


class AutoIn(BaseModel):
    every: Literal["off", "day", "week"]
    path: str | None = Field(default=None, min_length=1, max_length=4096)
    keep: Literal[3, 5, 10, 20] | None = None


def _time(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.astimezone()


def _past(value: Any) -> datetime | None:
    """None also for a moment still to come: the clock was wrong when it was written."""
    moment = _time(value)
    return moment if moment and moment <= datetime.now(timezone.utc) + timedelta(minutes=5) else None


class AutoBackup:
    def __init__(self, service: BackupService) -> None:
        self.service = service
        self.file = service.settings.data_path("backup_auto")
        self.wake = asyncio.Event()
        self._lock = threading.Lock()
        raw = read_json(self.file)
        data = raw if isinstance(raw, dict) else {}
        self.every = data.get("every") if data.get("every") in EVERY else "off"
        self.path = data.get("path") if isinstance(data.get("path"), str) else None
        self.keep = data.get("keep") if data.get("keep") in KEEP_CHOICES else 5
        self.mark = data.get("mark") if isinstance(data.get("mark"), str) else uuid4().hex
        self.since = data.get("since") if _time(data.get("since")) else None
        self.last = data.get("last") if _time(data.get("last")) else None
        self.error = data.get("error") if isinstance(data.get("error"), str) else None
        self.failed = data.get("failed") if _time(data.get("failed")) else None
        if self.every != "off" and self.path is None:
            self.every = "off"

    def _save(self) -> None:
        with self._lock:
            write_json(self.file, {key: getattr(self, key) for key in
                                   ("every", "path", "keep", "mark", "since", "last", "error", "failed")}, mode=0o600)

    def change(self, body: AutoIn) -> None:
        path = self.path
        if body.path is not None:
            # The same rules as for a backup by hand; also says at once if Studio cannot write there
            path = str(self.service.target(body.path).parent)
        if body.every != "off" and path is None:
            raise HTTPException(422, msg("backup.auto.no_folder"))
        if path != self.path:
            self.last = None
        if self.every == "off" and body.every != "off" or path != self.path:
            self.since, self.error, self.failed = now_iso(), None, None
        self.every, self.path, self.keep = body.every, path, body.keep or self.keep
        self._save()

    # ---- When ------------------------------------------------------------------------------------
    def due_at(self) -> datetime | None:
        if self.every == "off":
            return None
        last = _past(self.last)
        due = last + EVERY[self.every] if last else _past(self.since) or datetime.now(timezone.utc)
        failed = _past(self.failed)
        return max(due, failed + RETRY) if failed else due

    def overdue(self) -> bool:
        """No backup for two rhythms and a day: worth a word in the sidebar."""
        if self.every == "off":
            return False
        start = _past(self.last) or _past(self.since)
        return start is not None and datetime.now(timezone.utc) - start > 2 * EVERY[self.every] + timedelta(days=1)

    def place(self) -> Path | None:
        """The chosen folder, None while its drive is not connected."""
        try:
            return self.service.resolve(self.path) if self.path else None
        except (HTTPException, OSError):
            return None

    def view(self) -> dict[str, Any]:
        due = self.due_at()
        return {
            "every": self.every, "path": self.path, "keep": self.keep, "keep_choices": list(KEEP_CHOICES),
            "last": self.last, "error": self.error, "next": due.isoformat() if due else None,
            "connected": self.place() is not None if self.every != "off" else None,
        }

    def _held(self, due: datetime) -> bool:
        """Something else comes first. After one more rhythm only another backup or a restore does."""
        studio = self.service.studio
        if self.service.running or backup.pending(self.service.settings) is not None or studio.update_locked():
            return True
        late = datetime.now(timezone.utc) - due > EVERY[self.every]
        return not late and studio.idle_gate.reason() is not None

    # ---- Doing -----------------------------------------------------------------------------------
    def made(self, folder: Path) -> list[Path]:
        """Automatic backups of this Studio in the folder, the newest first (the name holds the time).

        A name from the future comes from a clock that was wrong: it counts as older than the others.
        """
        now = f"{PREFIX}{datetime.now():{STAMP}}"
        found = [p for p in folder.glob(PREFIX + "*")
                 if NAME.fullmatch(p.name) and p.is_dir() and not p.is_symlink() and backup.made_by(p) == self.mark]
        return sorted(found, key=lambda p: (p.name <= now, p.name), reverse=True)

    def _work(self, folder: Path, target: Path, control: backup.Control) -> int:
        if not os.access(folder, os.W_OK):
            raise backup.BackupError(msg("backup.read_only", path=folder))
        before = self.made(folder)
        files = backup.create(self.service.settings, target, control, previous=before[0] if before else None, auto=self.mark)
        # Never the one just made, whatever the clock says
        for old in [p for p in self.made(folder) if p != target][self.keep - 1:]:
            try:
                if not backup.remove(old):
                    log.info("Old automatic backup %s stays: it holds other files", old.name)
            except (OSError, backup.BackupError) as exc:
                log.warning("Old automatic backup %s could not be removed: %s", old.name, exc)
        return files

    async def once(self) -> bool:
        """Make the backup if it is due and nothing speaks against it. True: it ran."""
        due = self.due_at()
        if due is None or datetime.now(timezone.utc) < due or self._held(due):
            return False
        chosen = self.path
        folder = await asyncio.to_thread(self.place)
        if folder is None or self.service.running or self.path != chosen or self.every == "off":
            return False
        target = folder / f"{PREFIX}{datetime.now():{STAMP}}"
        self.service.start("create", target, lambda control: self._work(folder, target, control))
        # wait() leaves the copy alone when Studio quits; BackupService.close() then stops it and waits for it
        await asyncio.wait({self.service.task})
        if self.path != chosen:
            return True  # another folder was chosen meanwhile: that one has no backup yet
        last = self.service.last or {}
        if last.get("ok"):
            self.last, self.error, self.failed = now_iso(), None, None
        else:
            self.error, self.failed = last.get("detail") or msg("backup.failed"), now_iso()
        await asyncio.to_thread(self._save)
        return True

    async def run(self) -> None:
        while True:
            self.wake.clear()
            if await self.once():
                self.service.studio.publish_status()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.wake.wait(), POLL_SECONDS)
