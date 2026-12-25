"""Backup and restore in the app: `/api/backup`. The work itself is in backup.py.

- `GET /api/backup`: what runs, the last result, a restore that waits for the restart, the
  result of the last one, and the kept content from before a restore.
- `GET /api/backup/folders?path=`: folders to choose from (names only): below the home folder
  like in Knowledge, and external drives.
- `POST /api/backup/plan` `{path}`: size, free space and the name of a backup in this folder.
- `POST /api/backup/create|verify|restore` `{path}`: start one of them; the state shows progress.
- `POST /api/backup/cancel`: stop what runs, or give up a restore that waits for the restart.
- `POST /api/backup/auto` `{every, path?, keep?}`: the automatic backup (backup_auto.py).
- `POST /api/backup/restart`, `POST /api/backup/seen`: put it in place now; close the result.

One at a time, in a thread, so Studio stays usable. In Enterprise the data must not leave the
encrypted volume: everything except the state answers 403.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import backup, backup_auto, enterprise, i18n, platform_support, update_check
from .i18n import msg
from .knowledge import BROWSE_MAX, _hidden, _within
from .storage import now_iso, read_json, write_json

log = logging.getLogger("studio.backup")

PREFIX = "/api/backup"

i18n.register({
    "backup.busy": {
        "en": "A backup or a restore is already running.",
        "de": "Es läuft schon eine Sicherung oder eine Wiederherstellung.",
    },
    "backup.enterprise": {
        "en": "In Enterprise mode your data stays on the encrypted volume. Use the encrypted backup of the app instead.",
        "de": "Im Enterprise-Modus bleiben deine Daten auf dem verschlüsselten Volume. Nimm stattdessen die verschlüsselte Sicherung der App.",
    },
    "backup.not_here": {
        "en": "Choose a folder in your home folder or on an external drive.",
        "de": "Wähl einen Ordner in deinem Benutzerordner oder auf einer externen Platte.",
    },
    "backup.read_only": {
        "en": "Studio cannot write to this folder: {path}",
        "de": "In diesen Ordner kann Studio nicht schreiben: {path}",
    },
    "backup.failed": {
        "en": "Something unexpected went wrong. Nothing was changed. Details are in the log under Operations.",
        "de": "Etwas Unerwartetes ist schiefgegangen. Es wurde nichts verändert. Einzelheiten stehen im Protokoll unter Betrieb.",
    },
    "backup.nothing_waits": {
        "en": "No restore is waiting for a restart.",
        "de": "Es wartet keine Wiederherstellung auf einen Neustart.",
    },
    "backup.work_running": {
        "en": "Studio is still working (an answer, an image or a download). Wait until it is done or stop it, then restart.",
        "de": "Studio arbeitet noch (eine Antwort, ein Bild oder ein Download). Warte, bis es fertig ist, oder brich es ab. Starte dann neu.",
    },
    "backup.restart_auto": {
        "en": "\n  Cloudfree Studio restarts and puts the backup in place.",
        "de": "\n  Cloudfree Studio startet neu und setzt die Sicherung ein.",
    },
    "backup.restart_manual": {
        "en": "Quit Studio and start it again: then the backup is put in place.",
        "de": "Beende Studio und starte es wieder: Dann wird die Sicherung eingesetzt.",
    },
})


class PathIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class BackupService:
    def __init__(self, studio: Any) -> None:
        self.studio = studio
        self.settings = studio.settings
        self.kind: str | None = None
        self.path = ""
        self.control = backup.Control()
        self.last: dict[str, Any] | None = None
        self.task: asyncio.Task | None = None
        self.kept_control = backup.Control()
        self.auto = backup_auto.AutoBackup(self)

    @property
    def running(self) -> bool:
        return self.kind is not None

    def view(self) -> dict[str, Any]:
        settings = self.settings
        plan = backup.pending(settings)
        restored = read_json(settings.data_path("restored"))
        return {
            "allowed": not enterprise.managed(),
            "reason": msg("backup.enterprise") if enterprise.managed() else None,
            "running": {"kind": self.kind, "path": self.path, "done": self.control.done, "total": self.control.total}
            if self.running else None,
            "last": self.last,
            # While it is still copied, `running` says so
            "pending": {key: plan.get(key) for key in ("from", "created_at", "files")} if plan and not self.running else None,
            "restored": restored if isinstance(restored, dict) and not restored.get("seen") else None,
            "kept": [{"path": str(p), "name": p.name, "ready": backup.is_backup(p)} for p in backup.kept_folders(settings)],
            "auto": self.auto.view(),
            "restart": "auto" if update_check.shell_kind() else "manual",
        }

    # ---- Choosing a place --------------------------------------------------------------------
    def resolve(self, raw: str) -> Path:
        """A folder the person may choose: below home or on an external drive, or kept content."""
        try:
            path = Path(raw).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            raise HTTPException(404, msg("backup.no_place", path=raw)) from None
        if path in [p.resolve() for p in backup.kept_folders(self.settings)]:
            return path
        folders = self.studio.wissen.folders
        home = folders._root()
        drive = next((d for d in platform_support.external_drives() if _within(path, d.resolve())), None)
        if _within(path, home):
            allowed = not (folders._is_hidden_below(path, home) or folders._is_library(path) or folders._is_appdata(path))
        else:
            allowed = drive is not None and not folders._is_hidden_below(path, drive.resolve())
        if not path.is_dir() or not allowed or any(_within(path, own) for own in backup.own_folders(self.settings)):
            raise HTTPException(422, msg("backup.not_here"))
        return path

    def folders(self, raw: str | None) -> dict[str, Any]:
        folders = self.studio.wissen.folders
        home = folders._root()
        path = self.resolve(raw) if raw else home
        drives = [d.resolve() for d in platform_support.external_drives()]
        own = backup.own_folders(self.settings)
        found = []
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    child = Path(entry.path)
                    if (_hidden(entry.name) or not entry.is_dir(follow_symlinks=False) or any(_within(child, o) for o in own)
                            or folders._is_library(child) or folders._is_appdata(child)):
                        continue
                    found.append({"name": folders.label(child), "path": str(child), "backup": backup.is_backup(child)})
        except PermissionError:
            raise HTTPException(403, msg("wissen.no_access" if platform_support.IS_MACOS else "wissen.no_access_other")) from None
        except OSError:
            raise HTTPException(422, msg("wissen.unreadable_folder")) from None
        found.sort(key=lambda item: item["name"].casefold())
        return {
            "path": str(path),
            "name": folders.label(path),
            "display": folders.display(path),
            "parent": None if path == home or path in drives else str(path.parent),
            "folders": found[:BROWSE_MAX],
            "more": max(0, len(found) - BROWSE_MAX),
            "backup": backup.is_backup(path),
            "writable": os.access(path, os.W_OK),
            "places": [{"name": folders.label(home), "path": str(home)}, *(
                {"name": s["name"], "path": s["pfad"]} for s in folders.shortcuts()
            ), *({"name": d.name or str(d), "path": str(d)} for d in drives)],
        }

    def target(self, raw: str) -> Path:
        """New folder for a backup in the chosen one, named after the moment."""
        folder = self.resolve(raw)
        if not os.access(folder, os.W_OK):
            raise HTTPException(403, msg("backup.read_only", path=folder))
        return folder / f"Cloudfree-Backup-{datetime.now():%Y-%m-%d-%H%M}"

    def plan(self, raw: str) -> dict[str, Any]:
        target = self.target(raw)
        return {
            "path": str(target), "name": target.name, **backup.measure(self.settings, target.parent),
            "free": platform_support.disk_free(target.parent),
            # A second copy on the same drive does not help when that drive breaks
            "same_drive": target.parent.stat().st_dev == self.settings.home.stat().st_dev,
        }

    # ---- Running ------------------------------------------------------------------------------
    def start(self, kind: str, path: Path, work: Callable[[backup.Control], int]) -> None:
        if self.running:
            raise HTTPException(409, msg("backup.busy"))
        self.kind, self.path, self.control, self.last = kind, str(path), backup.Control(), None
        self.task = asyncio.create_task(self._run(work), name="studio-backup")

    async def _run(self, work: Callable[[backup.Control], int]) -> None:
        result: dict[str, Any] = {"kind": self.kind, "path": self.path, "ok": False}
        try:
            with self.studio.keep_awake.hold("backup"):
                files = await asyncio.to_thread(work, self.control)
            result.update(ok=True, files=files)
        except backup.BackupError as exc:
            result["detail"] = str(exc)
        except OSError as exc:
            log.exception("Backup failed")
            result["detail"] = msg("backup.io", reason=exc.strerror or exc, path=exc.filename or self.path)
        except Exception:  # noqa: BLE001 - shown to the person, details in the log
            log.exception("Backup failed")
            result["detail"] = msg("backup.failed")
        finally:
            self.kind = None
            self.last = {**result, "at": now_iso()}

    async def close(self) -> None:
        self.control.stop()
        self.kept_control.stop()
        if self.task is not None:
            await asyncio.gather(self.task, return_exceptions=True)

    async def finish_kept(self) -> None:
        """After a restore: make the replaced content a backup of its own (reads all of it once)."""
        await asyncio.to_thread(backup.finish_kept, self.settings, self.kept_control)


def register(app: FastAPI, studio: Any) -> None:
    service: BackupService = studio.backups

    def allowed() -> None:
        if enterprise.managed():
            raise HTTPException(403, msg("backup.enterprise"))

    @app.exception_handler(backup.BackupError)
    async def backup_error(_request, exc: backup.BackupError):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get(PREFIX)
    async def state():
        return await asyncio.to_thread(service.view)

    @app.get(PREFIX + "/folders")
    async def folders(path: str | None = Query(default=None, max_length=4096)):
        allowed()
        return await asyncio.to_thread(service.folders, path)

    @app.post(PREFIX + "/plan")
    async def plan(body: PathIn):
        allowed()
        return await asyncio.to_thread(service.plan, body.path)

    @app.post(PREFIX + "/create", status_code=202)
    async def create(body: PathIn):
        allowed()
        target = await asyncio.to_thread(service.target, body.path)
        service.start("create", target, lambda control: backup.create(studio.settings, target, control))
        return await asyncio.to_thread(service.view)

    @app.post(PREFIX + "/auto")
    async def auto(body: backup_auto.AutoIn):
        allowed()
        await asyncio.to_thread(service.auto.change, body)
        service.auto.wake.set()
        return await asyncio.to_thread(service.view)

    @app.post(PREFIX + "/verify", status_code=202)
    async def verify(body: PathIn):
        allowed()
        path = await asyncio.to_thread(service.resolve, body.path)
        service.start("verify", path, lambda control: len(backup.verify(path, control)[1]))
        return await asyncio.to_thread(service.view)

    @app.post(PREFIX + "/restore", status_code=202)
    async def restore(body: PathIn):
        allowed()
        path = await asyncio.to_thread(service.resolve, body.path)
        service.start("restore", path, lambda control: backup.stage_restore(studio.settings, path, control)["files"])
        return await asyncio.to_thread(service.view)

    @app.post(PREFIX + "/cancel")
    async def cancel():
        if service.running:
            service.control.stop()
            await asyncio.gather(service.task, return_exceptions=True)
        else:
            await asyncio.to_thread(backup.discard_pending, studio.settings)
        return await asyncio.to_thread(service.view)

    @app.post(PREFIX + "/seen")
    async def seen():
        path = studio.settings.data_path("restored")
        note = read_json(path)
        if isinstance(note, dict):
            write_json(path, {**note, "seen": True})
        service.last = None
        return await asyncio.to_thread(service.view)

    @app.post(PREFIX + "/restart", status_code=202)
    async def restart():
        allowed()
        if service.running:
            raise HTTPException(409, msg("backup.busy"))
        if backup.pending(studio.settings) is None:
            raise HTTPException(409, msg("backup.nothing_waits"))
        if not update_check.shell_kind():
            # Nobody would start the server again: the person does it
            raise HTTPException(409, msg("backup.restart_manual"))
        await studio.assistant.preload_ended()
        if studio._update_busy():
            raise HTTPException(409, msg("backup.work_running"))
        update_check._set_restart(True)
        log.info("Restart requested to put a backup in place")

        def stop() -> None:
            print(msg("backup.restart_auto"), flush=True)
            platform_support.request_shutdown()

        return JSONResponse({"restarting": True}, status_code=202, background=BackgroundTask(stop))
