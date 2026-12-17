"""Chats as JSON files in data/chats (legacy: daten/chats); delete = move to the trash folder.

Broken files (no JSON, wrong shape) are not hidden silently: Studio puts a copy into
`data/broken/chats/` (legacy: `daten/defekt/chats/`) and reports it (`broken_view`). The
original stays where it is, so a manual repair becomes visible again.

Answers in progress: while Qwen writes, the answer sits in the chat with `partial: true`
and is saved regularly. If the server dies, `recover_interrupted()` turns it into
`interrupted: true` on the next start ("Interrupted" with "Regenerate").

The default title ("New chat") is stored in the language of the moment, but an untouched
default title is shown in the current UI language (`display_title`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from . import i18n
from .storage import now_iso, unique_target, write_json

log = logging.getLogger("studio.chats")

i18n.register({
    "chats.default_title": {"en": "New chat", "de": "Neuer Chat"},
})

# German default title (kept for callers that import it); see default_title()
DEFAULT_TITLE = i18n.msg("chats.default_title", "de")
TITLE_MAX_AUTO = 48
TITLE_MAX = 120
PREVIEW_MAX = 120
ID_RE = re.compile(r"^[a-f0-9]{16,32}$")


def default_title(lang: str | None = None) -> str:
    """Title of a chat without a title yet, in the UI language."""
    return i18n.msg("chats.default_title", lang)


def display_title(title: str | None) -> str:
    """Stored title for display: empty or an untouched default -> default in the UI language."""
    if not title or title in i18n.all_langs("chats.default_title"):
        return default_title()
    return title


def auto_title(text: str, limit: int = TITLE_MAX_AUTO) -> str:
    """Title from the first message: one line, at most `limit` characters."""
    clean = " ".join(text.split())
    if not clean:
        return default_title()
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


def _valid_chat(data: Any, chat_id: str | None = None) -> bool:
    if not isinstance(data, dict) or not ID_RE.match(str(data.get("id", ""))):
        return False
    if chat_id is not None and data.get("id") != chat_id:
        return False
    messages = data.get("messages", [])
    if not isinstance(messages, list):
        return False
    # Every message an object with a role (text, if any): otherwise append/regenerate/
    # chat_view would later fail with a 500 instead of "chat damaged".
    for m in messages:
        if not isinstance(m, dict) or not isinstance(m.get("role"), str):
            return False
        if "content" in m and not isinstance(m["content"], str):
            return False
    return True


class ChatStore:
    def __init__(self, chats_dir: Path, trash_dir: Path, defekt_dir: Path | None = None) -> None:
        self.dir = chats_dir
        self.trash = trash_dir
        self.defekt = defekt_dir
        # file name -> {"file", "copy", "since"}; only files that are broken right now
        self.broken: dict[str, dict[str, Any]] = {}
        self._broken_keys: dict[str, tuple[int, int]] = {}

    # ---- Reading with quarantine ----------------------------------------------
    def _data_label(self) -> str:
        """Name of the data folder for display: 'data' (English layout) or 'daten' (legacy)."""
        return "data" if self.defekt is not None and self.defekt.name == "broken" else "daten"

    def _read(self, path: Path, chat_id: str | None = None) -> dict[str, Any] | None:
        """Read a chat. Broken file: copy to broken/, remember the notice, None."""
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            self._forget_broken(path.name)
            return None
        except OSError:
            return None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            data = None
        if _valid_chat(data, chat_id if chat_id is not None else path.stem):
            self._forget_broken(path.name)
            if data.get("auto_title", True):
                # untouched default title: shown in the UI language (not written back by itself)
                data["title"] = display_title(data.get("title"))
            return data
        self._quarantine(path, raw)
        return None

    def _forget_broken(self, name: str) -> None:
        self.broken.pop(name, None)
        self._broken_keys.pop(name, None)

    def _quarantine(self, path: Path, raw: bytes) -> None:
        try:
            st = path.stat()
            key = (st.st_size, st.st_mtime_ns)
        except OSError:
            return
        if self._broken_keys.get(path.name) == key:
            return  # already reported and copied
        self._broken_keys[path.name] = key
        copy_rel: str | None = None
        if self.defekt is not None:
            target_dir = self.defekt / "chats"
            digest = hashlib.sha256(raw).hexdigest()[:12]
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                existing = next(iter(sorted(target_dir.glob(f"{path.stem}.*.{digest}.json"))), None)
                if existing is None:
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                    existing = target_dir / f"{path.stem}.{stamp}.{digest}.json"
                    shutil.copy2(path, existing)
                    log.error("Chat file %s is damaged, copy in %s", path.name, target_dir)
                copy_rel = f"{self._data_label()}/{self.defekt.name}/chats/{existing.name}"
            except OSError:
                log.exception("Copying the damaged chat file %s failed", path.name)
        self.broken[path.name] = {"file": f"{self._data_label()}/chats/{path.name}", "copy": copy_rel, "since": now_iso()}

    def broken_view(self) -> list[dict[str, Any]]:
        return sorted(self.broken.values(), key=lambda b: b["file"])

    def _path(self, chat_id: str) -> Path | None:
        if not ID_RE.match(chat_id or ""):
            return None
        return self.dir / f"{chat_id}.json"

    def _write(self, chat: dict[str, Any]) -> None:
        path = self._path(chat["id"])
        assert path is not None
        write_json(path, chat)

    def create(
        self,
        title: str | None = None,
        *,
        persona_id: str | None = None,
        projekt_id: str | None = None,
        summary: str | None = None,
        summary_of: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = now_iso()
        title = " ".join((title or "").split())[:TITLE_MAX]
        chat: dict[str, Any] = {
            "id": secrets.token_hex(16),
            "title": title or default_title(),
            "auto_title": not title,
            "created_at": now,
            "updated_at": now,
            "messages": [],
        }
        if persona_id:
            chat["persona_id"] = persona_id
        if projekt_id:
            chat["projekt_id"] = projekt_id
        if summary:
            chat["summary"] = summary
            chat["summary_of"] = summary_of or {}
        self._write(chat)
        return chat

    def patch(self, chat_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        """Set fields of the chat (None removes the field). No new updated_at."""
        chat = self.get(chat_id)
        if chat is None:
            return None
        for key, value in fields.items():
            if value is None:
                chat.pop(key, None)
            else:
                chat[key] = value
        self._write(chat)
        return chat

    def set_pinned(self, chat_id: str, pinned: bool) -> dict[str, Any] | None:
        """Pin or unpin. Does not change updated_at (the order of the date groups stays)."""
        if pinned:
            chat = self.get(chat_id)
            if chat is not None and chat.get("pinned"):
                return chat
            return self.patch(chat_id, {"pinned": True, "pinned_at": now_iso()})
        return self.patch(chat_id, {"pinned": None, "pinned_at": None})

    def set_ai_title(self, chat_id: str, title: str) -> dict[str, Any] | None:
        """Take an AI title, but only while the title is still automatic."""
        chat = self.get(chat_id)
        if chat is None or not chat.get("auto_title", True):
            return None
        chat["title"] = " ".join(title.split())[:TITLE_MAX] or chat.get("title") or default_title()
        chat["auto_title"] = False
        chat["title_source"] = "ki"
        self._write(chat)
        return chat

    def replace_user_message(
        self, chat_id: str, message_id: str, content: str, extra: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """Change an own message and remove everything after it (no branching).

        None if the message does not exist or is not an own message.
        """
        chat = self.get(chat_id)
        if chat is None:
            return None
        msgs = chat["messages"]
        idx = next((i for i, m in enumerate(msgs) if m.get("id") == message_id), None)
        if idx is None or msgs[idx].get("role") != "user":
            return None
        msg = msgs[idx]
        if msg.get("content") != content:
            msg["content"] = content
            msg["edited_at"] = now_iso()
        msg.update(extra or {})
        chat["messages"] = msgs[: idx + 1]
        chat["updated_at"] = now_iso()
        is_first = not any(m.get("role") == "user" for m in msgs[:idx])
        if is_first and chat.get("auto_title", True):
            chat["title"] = auto_title(content)
        self._write(chat)
        return msg

    def get(self, chat_id: str) -> dict[str, Any] | None:
        path = self._path(chat_id)
        if path is None:
            return None
        return self._read(path, chat_id)

    def list(self) -> list[dict[str, Any]]:
        out = []
        seen: set[str] = set()
        for path in self.dir.glob("*.json"):
            if not ID_RE.match(path.stem):
                continue  # not a Studio chat file
            seen.add(path.name)
            chat = self._read(path)
            if chat is None:
                continue
            messages = chat.get("messages") or []
            last = (messages[-1].get("content") or "") if messages and isinstance(messages[-1], dict) else ""
            out.append(
                {
                    "id": chat["id"],
                    "title": display_title(chat.get("title")),
                    "created_at": chat.get("created_at"),
                    "updated_at": chat.get("updated_at"),
                    "preview": preview(last),
                    "message_count": len(messages),
                    "pinned": bool(chat.get("pinned")),
                    "projekt_id": chat.get("projekt_id") if isinstance(chat.get("projekt_id"), str) else None,
                }
            )
        for name in list(self.broken):
            if name not in seen:  # file gone (deleted or moved)
                self._forget_broken(name)
        out.sort(key=lambda c: c.get("updated_at") or "", reverse=True)
        return out

    def rename(self, chat_id: str, title: str) -> dict[str, Any] | None:
        chat = self.get(chat_id)
        if chat is None:
            return None
        chat["title"] = " ".join(title.split())[:TITLE_MAX] or default_title()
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

    def update_message(self, chat_id: str, message_id: str, patch: dict[str, Any], drop: tuple[str, ...] = ()) -> dict[str, Any] | None:
        """Change a message (continue a partial answer, for example). None if it does not exist."""
        chat = self.get(chat_id)
        if chat is None:
            return None
        for msg in chat["messages"]:
            if msg.get("id") == message_id:
                msg.update(patch)
                for key in drop:
                    msg.pop(key, None)
                self._write(chat)
                return msg
        return None

    def remove_message(self, chat_id: str, message_id: str) -> bool:
        chat = self.get(chat_id)
        if chat is None:
            return False
        before = len(chat["messages"])
        chat["messages"] = [m for m in chat["messages"] if m.get("id") != message_id]
        if len(chat["messages"]) == before:
            return False
        self._write(chat)
        return True

    def truncate_after_last_user(self, chat_id: str) -> dict[str, Any] | None:
        """For "Regenerate": remove the answers after the last own message.

        Returns the last own message (None if there is none).
        """
        chat = self.get(chat_id)
        if chat is None:
            return None
        msgs = chat["messages"]
        idx = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=None)
        if idx is None:
            return None
        if len(msgs) > idx + 1:
            chat["messages"] = msgs[: idx + 1]
            chat["updated_at"] = now_iso()
            self._write(chat)
        return chat["messages"][idx]

    def recover_interrupted(self) -> int:
        """At start: mark partial answers of a crashed run as "interrupted"."""
        fixed = 0
        for path in self.dir.glob("*.json"):
            if not ID_RE.match(path.stem):
                continue
            chat = self._read(path)
            if chat is None:
                continue
            changed = False
            for msg in chat.get("messages") or []:
                if isinstance(msg, dict) and msg.get("partial"):
                    msg.pop("partial", None)
                    msg["interrupted"] = True
                    changed = True
            if changed:
                try:
                    self._write(chat)
                    fixed += 1
                except OSError:
                    log.exception("Chat %s: could not mark the interrupted answer", path.name)
        return fixed

    def delete(self, chat_id: str) -> bool:
        path = self._path(chat_id)
        if path is None or not path.exists():
            return False
        self.trash.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(unique_target(self.trash, path.name)))
        return True
