"""Chats als JSON-Dateien in daten/chats, Löschen = in den Papierkorb verschieben.

Kaputte Dateien (kein JSON, falsche Form) werden nicht still ausgeblendet: Studio
legt eine Kopie nach `daten/defekt/chats/` und meldet sie (`broken_view`). Das
Original bleibt liegen, damit eine Reparatur von Hand wieder sichtbar wird.

Angefangene Antworten: Während Qwen schreibt, liegt die Antwort mit `partial: true`
im Chat und wird regelmäßig gespeichert. Stirbt der Server, macht
`recover_interrupted()` beim nächsten Start daraus `interrupted: true`
(„Abgebrochen“ mit „Neu erzeugen“).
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

from .storage import now_iso, unique_target, write_json

log = logging.getLogger("studio.chats")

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


def _valid_chat(data: Any, chat_id: str | None = None) -> bool:
    if not isinstance(data, dict) or not ID_RE.match(str(data.get("id", ""))):
        return False
    if chat_id is not None and data.get("id") != chat_id:
        return False
    messages = data.get("messages", [])
    if not isinstance(messages, list):
        return False
    # Jede Nachricht ein Objekt mit Rolle (Text, falls vorhanden): sonst stürzen
    # append/regenerate/chat_view später mit einem 500 ab statt „Chat beschädigt“.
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
        # Dateiname -> {"file", "copy", "since"}; nur Dateien, die gerade kaputt sind
        self.broken: dict[str, dict[str, Any]] = {}
        self._broken_keys: dict[str, tuple[int, int]] = {}

    # ---- Lesen mit Quarantäne -------------------------------------------------
    def _read(self, path: Path, chat_id: str | None = None) -> dict[str, Any] | None:
        """Chat lesen. Kaputte Datei: Kopie nach defekt/, Hinweis merken, None."""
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
            return  # schon gemeldet und kopiert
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
                    log.error("Chat-Datei %s ist beschädigt, Kopie in defekt/chats", path.name)
                copy_rel = f"daten/defekt/chats/{existing.name}"
            except OSError:
                log.exception("Kopie der beschädigten Chat-Datei %s fehlgeschlagen", path.name)
        self.broken[path.name] = {"file": f"daten/chats/{path.name}", "copy": copy_rel, "since": now_iso()}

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
            "title": title or DEFAULT_TITLE,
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
        """Felder des Chats setzen (None entfernt das Feld). Kein neues updated_at."""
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
        """Anheften oder lösen. Ändert updated_at nicht (die Reihenfolge der Datumsgruppen bleibt)."""
        if pinned:
            chat = self.get(chat_id)
            if chat is not None and chat.get("pinned"):
                return chat
            return self.patch(chat_id, {"pinned": True, "pinned_at": now_iso()})
        return self.patch(chat_id, {"pinned": None, "pinned_at": None})

    def set_ai_title(self, chat_id: str, title: str) -> dict[str, Any] | None:
        """KI-Titel übernehmen, aber nur, solange der Titel noch automatisch ist."""
        chat = self.get(chat_id)
        if chat is None or not chat.get("auto_title", True):
            return None
        chat["title"] = " ".join(title.split())[:TITLE_MAX] or chat.get("title") or DEFAULT_TITLE
        chat["auto_title"] = False
        chat["title_source"] = "ki"
        self._write(chat)
        return chat

    def replace_user_message(
        self, chat_id: str, message_id: str, content: str, extra: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """Eigene Nachricht ändern und alles danach entfernen (kein Verzweigen).

        None, wenn es die Nachricht nicht gibt oder sie keine eigene ist.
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
                continue  # keine Studio-Chat-Datei
            seen.add(path.name)
            chat = self._read(path)
            if chat is None:
                continue
            messages = chat.get("messages") or []
            last = (messages[-1].get("content") or "") if messages and isinstance(messages[-1], dict) else ""
            out.append(
                {
                    "id": chat["id"],
                    "title": chat.get("title") or DEFAULT_TITLE,
                    "created_at": chat.get("created_at"),
                    "updated_at": chat.get("updated_at"),
                    "preview": preview(last),
                    "message_count": len(messages),
                    "pinned": bool(chat.get("pinned")),
                    "projekt_id": chat.get("projekt_id") if isinstance(chat.get("projekt_id"), str) else None,
                }
            )
        for name in list(self.broken):
            if name not in seen:  # Datei weg (gelöscht oder verschoben)
                self._forget_broken(name)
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

    def update_message(self, chat_id: str, message_id: str, patch: dict[str, Any], drop: tuple[str, ...] = ()) -> dict[str, Any] | None:
        """Eine Nachricht ändern (z. B. Teilantwort fortschreiben). None, wenn es sie nicht gibt."""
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
        """Für „Neu erzeugen“: Antworten nach der letzten eigenen Nachricht entfernen.

        Gibt die letzte eigene Nachricht zurück (None, wenn es keine gibt).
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
        """Beim Start: Teilantworten eines abgestürzten Laufs als „Abgebrochen“ markieren."""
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
                    log.exception("Chat %s: abgebrochene Antwort ließ sich nicht markieren", path.name)
        return fixed

    def delete(self, chat_id: str) -> bool:
        path = self._path(chat_id)
        if path is None or not path.exists():
            return False
        self.trash.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(unique_target(self.trash, path.name)))
        return True
