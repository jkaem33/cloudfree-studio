"""Chats als JSON-Dateien in daten/chats, Löschen = in den Papierkorb verschieben."""

from __future__ import annotations

import re
import secrets
import shutil
from pathlib import Path
from typing import Any

from .storage import now_iso, read_json, unique_target, write_json

DEFAULT_TITLE = "Neuer Chat"
TITLE_MAX_AUTO = 48
TITLE_MAX = 120
PREVIEW_MAX = 120
ID_RE = re.compile(r"^[a-f0-9]{16,32}$")


def auto_title(text: str, limit: int = TITLE_MAX_AUTO) -> str:
    """Titel aus der ersten Nachricht: eine Zeile, höchstens `limit` Zeichen."""
    clean = " ".join(text.split())
    if not clean:
        return DEFAULT_TITLE
    if len(clean) <= limit:
        return clean
    cut = clean[: limit - 1]
    space = cut.rfind(" ")
    if space >= limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,.;:-–") + "…"


def preview(text: str, limit: int = PREVIEW_MAX) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "…"


class ChatStore:
    def __init__(self, chats_dir: Path, trash_dir: Path) -> None:
        self.dir = chats_dir
        self.trash = trash_dir

    def _path(self, chat_id: str) -> Path | None:
        if not ID_RE.match(chat_id or ""):
            return None
        return self.dir / f"{chat_id}.json"

    def _write(self, chat: dict[str, Any]) -> None:
        path = self._path(chat["id"])
        assert path is not None
        write_json(path, chat)

    def create(self, title: str | None = None) -> dict[str, Any]:
        now = now_iso()
        title = (title or "").strip()[:TITLE_MAX]
        chat = {
            "id": secrets.token_hex(16),
            "title": title or DEFAULT_TITLE,
            "auto_title": not title,
            "created_at": now,
            "updated_at": now,
            "messages": [],
        }
        self._write(chat)
        return chat

    def get(self, chat_id: str) -> dict[str, Any] | None:
        path = self._path(chat_id)
        if path is None:
            return None
        chat = read_json(path)
        return chat if isinstance(chat, dict) and chat.get("id") == chat_id else None

    def list(self) -> list[dict[str, Any]]:
        out = []
        for path in self.dir.glob("*.json"):
            chat = read_json(path)
            if not isinstance(chat, dict) or not ID_RE.match(str(chat.get("id", ""))):
                continue
            messages = chat.get("messages") or []
            last = messages[-1]["content"] if messages else ""
            out.append(
                {
                    "id": chat["id"],
                    "title": chat.get("title") or DEFAULT_TITLE,
                    "created_at": chat.get("created_at"),
                    "updated_at": chat.get("updated_at"),
                    "preview": preview(last),
                    "message_count": len(messages),
                }
            )
        out.sort(key=lambda c: c.get("updated_at") or "", reverse=True)
        return out

    def rename(self, chat_id: str, title: str) -> dict[str, Any] | None:
        chat = self.get(chat_id)
        if chat is None:
            return None
        chat["title"] = " ".join(title.split())[:TITLE_MAX] or DEFAULT_TITLE
        chat["auto_title"] = False
        chat["updated_at"] = now_iso()
        self._write(chat)
        return chat

    def append(self, chat_id: str, message: dict[str, Any]) -> dict[str, Any] | None:
        chat = self.get(chat_id)
        if chat is None:
            return None
        message = {"id": secrets.token_hex(8), "created_at": now_iso(), **message}
        is_first_user = message.get("role") == "user" and not any(
            m.get("role") == "user" for m in chat["messages"]
        )
        chat["messages"].append(message)
        if is_first_user and chat.get("auto_title", True):
            chat["title"] = auto_title(message.get("content", ""))
        chat["updated_at"] = message["created_at"]
        self._write(chat)
        return message

    def delete(self, chat_id: str) -> bool:
        path = self._path(chat_id)
        if path is None or not path.exists():
            return False
        self.trash.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(unique_target(self.trash, path.name)))
        return True
