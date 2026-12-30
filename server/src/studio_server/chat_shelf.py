"""Finding chats and answers again: bookmarks, the archive, and answers nobody has seen yet.

- **Bookmarks** are a field of the answer (`bookmarked_at`), so they go along with a backup, a branch and a
  kept temporary chat. A branch copies the messages with their ids: the list shows such an answer once, and
  taking the bookmark away takes it from every copy.
- **Archive** is a field of the chat (`archived_at`). It only hides the chat in the list: nothing is deleted or
  moved, the search still finds it, and a new question brings the chat back.
- **Unseen**: which chats have an answer that ended while no window showed it. It says something about the
  windows and not about the chat, so it has a file of its own. A temporary chat is only kept in memory.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictBool

from .chats import ID_RE, ChatStore, display_title, preview
from .i18n import msg, register as texts
from .projects import ASSIGN_CHUNK
from .storage import now_iso, read_json, write_json

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .assistant import Run

log = logging.getLogger("studio.chat_shelf")

PREVIEW_CHARS = 220
QUESTION_CHARS = 120
DAYS_MAX = 3650

texts({
    "shelf.no_answer": {"en": "Only a finished answer can get a bookmark.", "de": "Nur eine fertige Antwort kann ein Lesezeichen bekommen."},
    "shelf.temporary": {
        "en": "A temporary chat cannot be archived. Keep it first.",
        "de": "Ein temporärer Chat lässt sich nicht archivieren. Behalte ihn zuerst.",
    },
})

_MARK = b'"bookmarked_at"'
_SIGNS = re.compile(r"^\s{0,3}(?:#{1,6}\s+|>\s?|[-*+]\s+|\d+\.\s+)|[*_`]+|^\s*\|[\s:|-]+\|\s*$", re.M)


def _plain(text: str, limit: int) -> str:
    """The start of an answer without the signs of Markdown."""
    return preview(_SIGNS.sub("", text[: limit * 6]), limit)


def _parse(stamp: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


class Bookmarks:
    """The bookmarked answers of all chats. A chat is read again only when its file changed."""

    def __init__(self, chats: ChatStore) -> None:
        self.chats = chats
        self._known: dict[str, tuple[tuple[int, int, int], list[dict[str, Any]]]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _of(chat: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        question = ""
        for m in chat.get("messages") or []:
            if not isinstance(m, dict):
                continue
            if m.get("role") == "user":
                question = str(m.get("content") or "")
            elif m.get("bookmarked_at") and m.get("id"):
                out.append({
                    "chat_id": chat["id"],
                    "title": chat.get("title"),
                    "created_at": chat.get("created_at"),
                    "archived": bool(chat.get("archived_at")),
                    "temporary": bool(chat.get("temporary")),
                    "message_id": m["id"],
                    "question": preview(question, QUESTION_CHARS),
                    "preview": _plain(str(m.get("content") or ""), PREVIEW_CHARS),
                    "bookmarked_at": m["bookmarked_at"],
                })
        return out

    def _saved(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen = set()
        for path in self.chats.dir.glob("*.json"):
            if not ID_RE.match(path.stem):
                continue
            seen.add(path.name)
            try:
                st = path.stat()
                state = (st.st_ino, st.st_size, st.st_mtime_ns)
                known = self._known.get(path.name)
                if known is None or known[0] != state:
                    known = (state, self._read(path))
                    self._known[path.name] = known
            except OSError:
                continue  # deleted a moment ago
            out.extend(known[1])
        for name in [n for n in self._known if n not in seen]:
            del self._known[name]
        return out

    def _read(self, path: Path) -> list[dict[str, Any]]:
        raw = path.read_bytes()
        if _MARK not in raw:  # most chats have none: no need to parse them
            return []
        try:
            chat = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return []  # ChatStore reports damaged files
        return self._of(chat) if isinstance(chat, dict) and chat.get("id") == path.stem else []

    def list(self) -> list[dict[str, Any]]:
        """Newest bookmark first; an answer that is also in a branch once, in the older chat."""
        with self._lock:
            found = self._saved()
        found += [entry for chat in list(self.chats.temp.values()) for entry in self._of(chat)]
        found.sort(key=lambda e: str(e.get("created_at") or ""))
        once: dict[str, dict[str, Any]] = {}
        for entry in found:
            once.setdefault(entry["message_id"], entry)
        rows = sorted(once.values(), key=lambda e: str(e["bookmarked_at"]), reverse=True)
        return [{**{k: v for k, v in e.items() if k != "created_at"}, "title": display_title(e["title"])} for e in rows]

    def chats_with(self, message_id: str) -> list[str]:
        with self._lock:
            found = self._saved()
        found += [entry for chat in list(self.chats.temp.values()) for entry in self._of(chat)]
        return [e["chat_id"] for e in found if e["message_id"] == message_id]

    def set(self, chat_id: str, message_id: str, on: bool) -> str | None:
        """Returns the time of the bookmark (None: taken away). LookupError without such an answer."""
        chat = self.chats.get(chat_id)
        answer = next((m for m in (chat or {}).get("messages") or [] if m.get("id") == message_id), None)
        if answer is None or answer.get("role") != "assistant" or answer.get("partial"):
            raise LookupError(message_id)
        if on:
            stamp = str(answer.get("bookmarked_at") or now_iso())
            self.chats.update_message(chat_id, message_id, {"bookmarked_at": stamp})
            return stamp
        for other in dict.fromkeys([chat_id, *self.chats_with(message_id)]):
            self.chats.update_message(other, message_id, {}, drop=("bookmarked_at",))
        return None


class Unseen:
    """Chats with an answer that ended while no window showed it: chat id -> id of the answer."""

    def __init__(self, path: Path, chats: ChatStore) -> None:
        self.path = path
        self.chats = chats
        raw = read_json(path, {})
        items = raw.get("chats") if isinstance(raw, dict) else None
        self.items: dict[str, str] = {
            k: str(v) for k, v in (items if isinstance(items, dict) else {}).items() if ID_RE.match(str(k))
        }

    def _save(self) -> None:
        saved = {k: v for k, v in self.items.items() if k not in self.chats.temp}
        try:
            write_json(self.path, {"version": 1, "chats": saved})
        except OSError:
            log.warning("The list of unseen answers could not be saved")  # it holds until Studio ends

    def add(self, chat_id: str, message_id: str) -> None:
        self.items[chat_id] = message_id
        if chat_id not in self.chats.temp:
            self._save()

    def clear(self, chat_id: str) -> bool:
        if self.items.pop(chat_id, None) is None:
            return False
        if chat_id not in self.chats.temp:
            self._save()
        return True

    def keep_only(self, ids: set[str]) -> None:
        """Forget chats that are gone (deleted, restored from a backup)."""
        gone = [k for k in self.items if k not in ids]
        for k in gone:
            del self.items[k]
        if gone:
            self._save()


class Shelf:
    def __init__(self, studio: Any) -> None:
        self.studio = studio
        self.bookmarks = Bookmarks(studio.chats)
        self.unseen = Unseen(studio.settings.data_path("unseen"), studio.chats)

    def rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The rows of the chat list with the mark for an unseen answer."""
        self.unseen.keep_only({r["id"] for r in rows})
        return [{**r, "unseen": r["id"] in self.unseen.items} for r in rows]

    def answer_started(self, chat_id: str) -> None:
        chat = self.studio.chats.get(chat_id)
        if chat is not None and chat.get("archived_at"):
            # a new question brings an archived chat back
            self.studio.chats.patch(chat_id, {"archived_at": None})
            self.studio.bus.publish("chat", {"id": chat_id, "archived": False})

    def answer_ended(self, run: Run) -> None:
        """Remember an answer that ended on its own; a window that shows it reports back at once."""
        event, data = next(((e, d) for _, e, d in reversed(run.events) if e in ("done", "error")), (None, {}))
        if run.chat_id is None or event is None:
            return
        answer = data.get("message") if event == "done" else None
        if event == "done" and (not answer or (data.get("stats") or {}).get("finish_reason") == "stopped"):
            return  # the person stopped it: they know
        if self.studio.chats.get(run.chat_id) is None:
            return
        self.unseen.add(run.chat_id, str((answer or {}).get("id") or run.id))
        self.studio.bus.publish("chat", {
            "id": run.chat_id, "unseen": True, "run": run.id, "failed": event == "error",
        })

    def seen(self, chat_id: str) -> None:
        if self.unseen.clear(chat_id):
            self.studio.bus.publish("chat", {"id": chat_id, "unseen": False})

    # ---- Archive ---------------------------------------------------------------
    def archive(self, chat_id: str, on: bool) -> dict[str, Any] | None:
        chat = self.studio.chats.get(chat_id)
        if chat is None:
            return None
        if chat.get("temporary"):
            raise HTTPException(409, msg("shelf.temporary"))
        if bool(chat.get("archived_at")) != on:
            chat = self.studio.chats.patch(chat_id, {"archived_at": now_iso() if on else None})
        return chat

    def older_than(self, days: int) -> list[str]:
        """Chats nobody wrote in for `days` days. Pinned ones and running answers stay where they are."""
        before = datetime.now(timezone.utc) - timedelta(days=days)
        out = []
        for row in self.studio.chats.list():
            when = _parse(row.get("updated_at"))
            if (row["archived"] or row["pinned"] or when is None or when >= before
                    or self.studio.assistant.is_generating(row["id"])):
                continue
            out.append(row["id"])
        return out


class BookmarkIn(BaseModel):
    on: StrictBool


class ArchiveIn(BaseModel):
    archived: StrictBool


class ArchiveOldIn(BaseModel):
    days: int = Field(ge=1, le=DAYS_MAX)
    # only count them, for the question before it
    dry_run: StrictBool = False


class ArchiveManyIn(BaseModel):
    ids: list[str] = Field(max_length=100_000)
    archived: StrictBool


def register(app: FastAPI, studio: Any) -> Shelf:
    shelf = studio.shelf = Shelf(studio)

    @app.get("/api/bookmarks")
    async def list_bookmarks():
        return {"bookmarks": await asyncio.to_thread(shelf.bookmarks.list)}

    @app.put("/api/chats/{chat_id}/messages/{message_id}/bookmark")
    async def set_bookmark(chat_id: str, message_id: str, body: BookmarkIn):
        if studio.chats.get(chat_id) is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        try:
            stamp = shelf.bookmarks.set(chat_id, message_id, body.on)
        except LookupError as exc:
            raise HTTPException(404, msg("shelf.no_answer")) from exc
        studio.bus.publish("chat", {"id": chat_id, "bookmark": {"message_id": message_id, "at": stamp}})
        return {"message_id": message_id, "bookmarked_at": stamp}

    @app.post("/api/chats/{chat_id}/seen", status_code=204)
    async def chat_seen(chat_id: str):
        shelf.seen(chat_id)

    @app.put("/api/chats/{chat_id}/archive")
    async def archive_chat(chat_id: str, body: ArchiveIn):
        if shelf.archive(chat_id, body.archived) is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        studio.bus.publish("chat", {"id": chat_id, "archived": body.archived})
        return {"id": chat_id, "archived": body.archived}

    @app.post("/api/chats/archive/older")
    async def archive_older(body: ArchiveOldIn):
        ids = shelf.older_than(body.days)
        if body.dry_run:
            return {"ids": [], "count": len(ids)}
        return await _many(ids, True)

    @app.post("/api/chats/archive/many")
    async def archive_many(body: ArchiveManyIn):
        return await _many(body.ids, body.archived)

    async def _many(ids: list[str], on: bool) -> dict[str, Any]:
        done = []
        for n, chat_id in enumerate(dict.fromkeys(ids)):
            if n and n % ASSIGN_CHUNK == 0:
                await asyncio.sleep(0)  # thousands after an import: answers go on in between
            try:
                if shelf.archive(chat_id, on) is not None:
                    done.append(chat_id)
            except HTTPException:
                continue  # a temporary chat
            except OSError:
                log.exception("Chat %s could not be archived", chat_id)
                break  # a full disk: say which ones made it
        studio.bus.publish("chat", {"archived_many": len(done)})
        return {"ids": done, "count": len(done)}

    return shelf
