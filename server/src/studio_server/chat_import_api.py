"""Takes over chats from other AI apps (reader: chat_import.py).

1. `POST /api/chat-import?name=…` stores the file in the work folder while it arrives, so an export of several
   100 MB never lies in memory, and starts the reader as a process of its own.
2. `GET /api/chat-import/{id}`: how far it is, then every chat in the file with what Studio knows about it
   (`new`, `here`, `newer`: the file has a newer state, `changed`: the person wrote on in Studio, `deleted`), and what was
   skipped and why.
3. `POST /api/chat-import/{id}` with the chosen `keys` writes them as normal chats. Nothing is written before.
4. `DELETE /api/chat-import/{id}` stops and throws the file away; so does an hour without a choice.

An imported chat keeps its dates and its title and remembers where it is from (`imported`). It has a fixed id, so the same
export twice does not double anything. A chat the person wrote on in Studio is never overwritten, and an earlier
state with messages the newer one has not goes to the trash of the chats first. All text of an import counts as foreign
(`foreign`): it can hold what somebody else wrote, and nothing in it may start a tool by itself.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import shutil
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from . import i18n, memory_usage, platform_support
from .chat_import import ALL_BYTES, CHATS_MAX, FREE_BYTES, MEMORY, line
from .chats import ChatStore, _row, auto_title
from .i18n import msg
from .security import PATH_BODY_LIMITS
from .storage import now_iso, unique_target, write_json

if TYPE_CHECKING:
    from fastapi import FastAPI

log = logging.getLogger("studio.chat_import")

PATH = "/api/chat-import"
FILE_BYTES = 4 * 1024**3
SCAN_SECONDS = 1800
KEEP_SECONDS = 3600
TITLES_MAX = 20  # named per reason for skipping
FOLDER = "chat-import-"
SUFFIXES = (".zip", ".json", ".md", ".markdown", ".txt")
if not any(prefix == PATH for prefix, _ in PATH_BODY_LIMITS):
    # the choice of many thousand chats is a longer request too
    PATH_BODY_LIMITS[:0] = [(PATH + "/", 4 * 1024**2), (PATH, FILE_BYTES)]

i18n.register({
    "import.type": {
        "en": "Choose the .zip of the export, its conversations.json, or a chat as JSON or Markdown.",
        "de": "Wähl die .zip-Datei des Exports, die conversations.json daraus oder einen Chat als JSON oder Markdown.",
    },
    "import.busy": {"en": "Another import is running. Wait until it is done.", "de": "Gerade läuft schon ein Import. Warte, bis er fertig ist."},
    "import.space": {
        "en": "There is not enough free space for this file on the drive. {gb} GB are missing.",
        "de": "Auf dem Laufwerk ist für diese Datei nicht genug Platz. Es fehlen {gb} GB.",
    },
    "import.gone": {"en": "This import has expired. Choose the file again.", "de": "Dieser Import ist abgelaufen. Wähl die Datei noch einmal."},
    "import.incomplete": {"en": "The file did not arrive completely. Try again.", "de": "Die Datei kam nicht vollständig an. Versuch es noch einmal."},
    "import.zip": {
        "en": "This .zip file is damaged. Download the export again.",
        "de": "Diese .zip-Datei ist beschädigt. Lade den Export noch einmal herunter.",
    },
    "import.full": {
        "en": "The free space on the drive was not enough to read this file. Free some space and try again.",
        "de": "Der freie Platz auf dem Laufwerk reichte nicht, um diese Datei zu lesen. Schaff etwas Platz und versuch es noch einmal.",
    },
    "import.size": {
        "en": "The chats in this file are too much for one import (over {gb} GB of text). Split the file and take them over in parts.",
        "de": "Die Chats in dieser Datei sind zu viel für einen Import (über {gb} GB Text). Teile die Datei auf und übernimm sie in Teilen.",
    },
    "import.read": {"en": "The file could not be read.", "de": "Die Datei ließ sich nicht lesen."},
    "import.none": {
        "en": "Studio found no chats in this file. It reads the export of ChatGPT and Claude and chats as JSON or Markdown.",
        "de": "In dieser Datei hat Studio keine Chats gefunden. Es liest den Export von ChatGPT und Claude und Chats als JSON oder Markdown.",
    },
    "import.not_ready": {"en": "The file is still being read.", "de": "Die Datei wird noch gelesen."},
    # stands in a message, where the export only names what was attached
    "import.attached": {"en": "[Attached: {names}]", "de": "[Angehängt: {names}]"},
    "import.image": {"en": "image", "de": "Bild"},
})


class Job:
    def __init__(self, folder: Path, name: str) -> None:
        self.id = secrets.token_hex(8)
        self.folder, self.name = folder, name
        self.state = "reading"  # reading, ready, importing, done, failed
        self.progress = 0.0
        self.error: str | None = None
        self.rows: list[dict[str, Any]] = []
        self.skipped: dict[str, dict[str, Any]] = {}
        self.others, self.other_names = 0, []
        self.result: dict[str, Any] | None = None
        self.task: asyncio.Task | None = None
        self.stop = False
        self.used = time.monotonic()

    def view(self) -> dict[str, Any]:
        self.used = time.monotonic()
        out = {"id": self.id, "name": self.name, "state": self.state, "progress": self.progress, "error": self.error, "result": self.result}
        if self.state in ("ready", "done"):
            out.update(chats=[{k: v for k, v in row.items() if k not in ("at", "size")} for row in self.rows],
                       skipped=[{"reason": reason, **found} for reason, found in self.skipped.items()],
                       others=self.others, other_names=self.other_names)
        return out


def state_of(store: ChatStore, key: str, updated_at: str | None) -> str:
    """What Studio knows about a chat of the file."""
    path = store._path(key)
    if path is None or not path.exists():
        return "deleted" if next(store.trash.glob(f"{key}*.json"), None) else "new"
    chat = store._read(path, key)
    if chat is None:
        return "here"  # damaged: reported elsewhere, and never replaced
    mark = chat.get("imported") if isinstance(chat.get("imported"), dict) else {}
    if not mark or chat.get("updated_at") != mark.get("updated_at"):
        return "changed" if mark else "here"
    return "newer" if (updated_at or "") > str(mark.get("updated_at") or "") else "here"


def studio_chat(chat: dict[str, Any], lang: str) -> dict[str, Any]:
    now = now_iso()
    created = chat["created_at"] or now
    updated = chat["updated_at"] or created
    messages = []
    for m in chat["messages"]:
        names = [msg("import.image", lang) if n == "image" else n for n in m["attached"]]
        note = msg("import.attached", lang, names=", ".join(names)) if names else ""
        content = "\n\n".join(filter(None, (m["content"], note) if m["role"] == "assistant" else (note, m["content"])))
        messages.append({"id": secrets.token_hex(8), "role": m["role"], "content": content, "created_at": m["created_at"] or created,
                         **({"stats": {"model": m["model"]}} if m.get("model") else {})})
    asked = next((m["content"] for m in chat["messages"] if m["role"] == "user" and m["content"]), messages[0]["content"])
    return {"id": chat["key"], "title": chat["title"] or auto_title(asked), "auto_title": False, "created_at": created, "updated_at": updated,
            "messages": messages, "foreign": True, "imported": {"from": chat["source"], "at": now, "updated_at": updated}}


def goes_on(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """Does `new` hold every message of `old`? The last answer may have grown: several parts in a row are one message."""
    before, after = old.get("messages") or [], new["messages"]
    if (old["imported"].get("from") != new["imported"]["from"]
            or [m.get("role") for m in before] != [m["role"] for m in after[:len(before)]]):
        return False
    texts = [(m["content"], str(b.get("content") or "")) for m, b in zip(after, before)]
    return all(m == b for m, b in texts[:-1]) and all(m.startswith(b) for m, b in texts[-1:])


def store_chat(store: ChatStore, chat: dict[str, Any]) -> str:
    """Writes one chat: "imported", "updated" (a newer state of one nobody wrote on), "replaced" (the same, but the
    earlier state had something the newer one has not: it is in the trash now), or "left" as it is."""
    state = state_of(store, chat["id"], chat["updated_at"])
    if state in ("here", "changed"):
        return "left"
    path = store._path(chat["id"])
    assert path is not None
    how = "imported"
    if state == "newer":
        old = store._read(path, chat["id"])
        if old is None:
            return "left"
        how = "updated"
        if not goes_on(old, chat):
            how = "replaced"
            store.trash.mkdir(parents=True, exist_ok=True)
            write_json(unique_target(store.trash, path.name), {**old, "deleted_at": now_iso()})
        before = old.get("messages") or []
        # A message that is still the same stays the one it was: its bookmark and the summaries go by its id
        chat = {**old, **chat, "messages": [
            before[n] if n < len(before) and all(before[n].get(k) == m[k] for k in ("role", "content")) else m
            for n, m in enumerate(chat["messages"])]}
    store._write(chat)
    st = path.stat()
    store._rows[path.name] = ((st.st_ino, st.st_size, st.st_mtime_ns), _row(chat))  # or the next list reads every new file again
    return how


class ChatImports:
    def __init__(self, studio: Any) -> None:
        self.studio = studio
        self.job: Job | None = None
        self.arriving = False
        self.work = studio.settings.work_dir
        for old in self.work.glob(FOLDER + "*"):  # Studio was ended while a file was here
            shutil.rmtree(old, ignore_errors=True)

    def get(self, job_id: str) -> Job:
        if self.job is None or self.job.id != job_id:
            raise HTTPException(404, msg("import.gone"))
        return self.job

    async def discard(self) -> None:
        job, self.job = self.job, None
        if job is None:
            return
        job.stop = True
        if job.task is not None and not job.task.done():
            job.task.cancel()
            await asyncio.gather(job.task, return_exceptions=True)
        await asyncio.to_thread(shutil.rmtree, job.folder, True)

    def _space(self, size: int) -> None:
        missing = size + FREE_BYTES - shutil.disk_usage(self.work).free
        if missing > 0:
            raise HTTPException(507, msg("import.space", gb=f"{missing / 1024**3:.1f}"))

    async def receive(self, request: Request, name: str) -> Job:
        if self.arriving or self.job is not None and self.job.state == "importing":
            raise HTTPException(409, msg("import.busy"))
        if not name.lower().endswith(SUFFIXES):
            raise HTTPException(415, msg("import.type"))
        size = int(request.headers.get("content-length") or 0)
        self.arriving = True
        folder: Path | None = None
        try:
            await self.discard()
            self.work.mkdir(parents=True, exist_ok=True)
            self._space(size * 2)
            folder = self.work / (FOLDER + secrets.token_hex(6))
            folder.mkdir(mode=0o700)
            job = Job(folder, line(name, 200))
            got = 0
            with (folder / "file").open("xb") as file:
                async for block in request.stream():
                    got += len(block)
                    if got > FILE_BYTES:
                        raise HTTPException(413, msg("security.too_large"))
                    await asyncio.to_thread(file.write, block)
            if got != size:
                raise HTTPException(400, msg("import.incomplete"))
            self.job = job
            job.task = asyncio.create_task(self._read(job))
            asyncio.get_running_loop().call_later(KEEP_SECONDS, self._expire, job)
            return job
        except BaseException:
            if folder is not None and self.job is None:
                shutil.rmtree(folder, ignore_errors=True)
            raise
        finally:
            self.arriving = False

    def _expire(self, job: Job) -> None:
        if self.job is not job:
            return
        left = KEEP_SECONDS - (time.monotonic() - job.used)
        if left > 0 or job.state == "importing":
            asyncio.get_running_loop().call_later(max(left, 60), self._expire, job)
        else:
            self._expiring = asyncio.create_task(self.discard())

    async def _read(self, job: Job) -> None:
        try:
            await asyncio.wait_for(self._scan(job), SCAN_SECONDS)
            if job.state == "failed":
                return
            if not job.rows:
                job.state, job.error = "failed", msg("import.none")
                return

            def compare() -> None:
                for row in job.rows:
                    if job.stop:
                        return
                    row["status"] = state_of(self.studio.chats, row["key"], row["updated_at"])

            await asyncio.to_thread(compare)
            job.rows.sort(key=lambda row: row["updated_at"] or "", reverse=True)
            job.progress, job.state = 1.0, "ready"
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - whatever a damaged file causes
            log.exception("Reading the chats of an export failed")
            job.state, job.error = "failed", msg("import.read")
        finally:
            if job.state == "failed":  # the page forgets such a job: nothing of it stays on the drive
                shutil.rmtree(job.folder, ignore_errors=True)
            else:
                (job.folder / "file").unlink(missing_ok=True)

    async def _scan(self, job: Job) -> None:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-IB", "-X", "utf8", "-m", "studio_server.chat_import",
            str(job.folder / "file"), job.name, str(job.folder), str(SCAN_SECONDS),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,  # can quote a chat
            limit=1024 * 1024, **platform_support.no_window_kwargs(),
        )
        ended = False
        try:
            assert proc.stdout is not None
            async with memory_usage.held(proc, MEMORY):
                async for raw in proc.stdout:
                    row = json.loads(raw)
                    if "chat" in row and len(job.rows) < CHATS_MAX:
                        job.rows.append(row["chat"])
                    elif "skipped" in row:
                        found = job.skipped.setdefault(row["skipped"]["reason"], {"count": 0, "titles": []})
                        found["count"] += 1
                        if row["skipped"]["title"] and len(found["titles"]) < TITLES_MAX:
                            found["titles"].append(row["skipped"]["title"])
                    elif "progress" in row:
                        job.progress = row["progress"]
                    elif "end" in row:
                        ended, job.others, job.other_names = True, row["end"]["others"], row["end"]["names"]
                    elif "error" in row:
                        reason = {"zip": "import.zip", "disk": "import.full", "size": "import.size"}.get(row["error"], "import.read")
                        job.state, job.error = "failed", msg(reason, gb=ALL_BYTES // 1024**3)
                        return
            await proc.wait()
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        if not ended:
            job.state, job.error = "failed", msg("import.read")

    def start(self, job: Job, keys: set[str]) -> None:
        if job.state != "ready":
            raise HTTPException(409, msg("import.not_ready"))
        chosen = [row for row in job.rows if row["key"] in keys]
        self._space(sum(row["size"] for row in chosen))
        job.state, job.progress = "importing", 0.0
        job.task = asyncio.create_task(self._store(job, chosen, i18n.current_lang()))

    async def _store(self, job: Job, rows: list[dict[str, Any]], lang: str) -> None:
        store = self.studio.chats
        # "replaced": how many of "updated" have their earlier state in the trash
        done = {"imported": 0, "updated": 0, "replaced": 0, "left": 0, "failed": 0, "first": None}

        def one(file: Any, row: dict[str, Any]) -> None:
            try:
                file.seek(row["at"])
                chat = studio_chat(json.loads(file.read(row["size"])), lang)
                how = "left" if self.studio.assistant.is_generating(chat["id"]) else store_chat(store, chat)
                done[how] += 1
                done["updated"] += how == "replaced"
                if how != "left":
                    row["status"], done["first"] = "here", done["first"] or chat["id"]
            except OSError as exc:
                log.warning("An imported chat could not be saved: %s", exc)
                done["failed"] += 1

        def some(file: Any, part: list[dict[str, Any]]) -> None:
            for row in part:
                if not job.stop:
                    one(file, row)

        try:
            with (job.folder / "chats.jsonl").open("rb") as file:
                for n in range(0, len(rows), 20):
                    await asyncio.to_thread(some, file, rows[n:n + 20])
                    job.progress = round((n + 20) / len(rows), 3) if n + 20 < len(rows) else 1.0
        except (OSError, ValueError, KeyError):
            log.exception("Storing imported chats failed")
            done["failed"] = len(rows) - done["imported"] - done["updated"] - done["left"]
        finally:
            # also after "Cancel" in the middle: what is stored stays and is shown
            job.result, job.state = done, "done"
            if done["first"]:
                self.studio.bus.publish("chat", {"id": done["first"], "imported": done["imported"] + done["updated"]})


class Choice(BaseModel):
    keys: list[str] = Field(max_length=CHATS_MAX)


def register(app: FastAPI, studio: Any) -> None:
    imports = ChatImports(studio)

    @app.post(PATH, status_code=202)
    async def upload(request: Request, name: str = Query(min_length=1, max_length=255)):
        return (await imports.receive(request, name)).view()

    @app.get(PATH + "/{job_id}")
    async def state(job_id: str):
        return imports.get(job_id).view()

    @app.post(PATH + "/{job_id}", status_code=202)
    async def take(job_id: str, body: Choice):
        job = imports.get(job_id)
        imports.start(job, set(body.keys))
        return job.view()

    @app.delete(PATH + "/{job_id}", status_code=204)
    async def discard(job_id: str):
        if imports.job is not None and imports.job.id == job_id:
            await imports.discard()
        return Response(status_code=204)
