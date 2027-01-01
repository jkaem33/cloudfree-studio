"""Chats as JSON files in data/chats (legacy: daten/chats); delete = move to the trash folder.

Broken files (no JSON, wrong shape) are not hidden silently: Studio puts a copy into
`data/broken/chats/` (legacy: `daten/defekt/chats/`) and reports it (`broken_view`). The messages
before the damage take the place of the file. If none can be read, the original stays where it is,
so a manual repair becomes visible again.

Answers in progress: while Qwen writes, the answer sits in the chat with `partial: true`
and is saved regularly. If the server dies, `recover_interrupted()` turns it into
`interrupted: true` on the next start ("Interrupted" with "Regenerate").

"Regenerate" and "Edit" remove messages before the new answer exists. Until it is saved, the
removed ones wait in the chat under `replaced`; a run that fails, stays empty or dies with the
server puts them back (`put_back`). If that cannot be written either (full disk), they keep
waiting there until the next request for this chat (`Assistant.restore`). What an unfinished
"Edit" had (new question, start of the answer) stays in the chat as `interrupted_edit`.

Once the new answer is saved, nothing is lost either: the answers of a question that was only asked
again are its `answer_versions`; after a changed question, or one with more below it than text of
answers, the chat goes on in a new course and the old one stays whole in `courses` (`_keep_course`):
`[{question: message id, at, others: [{messages}]}]`. `messages` of the chat is the course that is
shown, `at` its place among all of them. `switch_course` shows another one. Files that only a course
that is not shown has are named in `<id>-hidden.json` beside the chat (`ChatStore._note_hidden`).

A **temporary** chat (`temporary: true`) is never written to disk: it lives in `ChatStore.temp`
until it is deleted, kept (`keep`) or the server ends. `list()`, search, export and backup see
only files, so they never contain one.

Deleted chats wait in the trash folder until the person brings them back (`trash_restore`) or
deletes them for good (`trash_purge`), together with the copies in `broken/`. `deleted_at` is
written into the file on the way there.

The default title ("New chat") is stored in the language of the moment, but an untouched
default title is shown in the current UI language (`display_title`).
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import secrets
import shutil
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import i18n, platform_support
from .chat_images import message_image_ids
from .storage import (
    RESCUED, SEEN, aside_since, copy_whole, filled, fitting, notices, now_iso, parse_json, read_json, readable_part, remember,
    unique_target, write_json, written_since,
)

log = logging.getLogger("studio.chats")

i18n.register({
    "chats.default_title": {"en": "New chat", "de": "Neuer Chat"},
})

# German default title (kept for callers that import it); see default_title()
DEFAULT_TITLE = i18n.msg("chats.default_title", "de")
TITLE_MAX_AUTO = 48
TITLE_MAX = 120
PREVIEW_MAX = 120
VERSIONS_MAX = 10  # previous answers kept per question
# What an answer can have besides its text that `answer_versions` cannot keep: pictures, results of connected programs, notes
_BESIDES_TEXT = ("auftraege", "calls", "note_suggestions")
_HELD = "courses"  # `replaced` with this token only names files: a chat from before `_note_hidden`
HIDDEN = "-hidden.json"  # ending of the file beside a chat, see `ChatStore._note_hidden`
ID_RE = re.compile(r"^[a-f0-9]{16,32}$")
# file in the trash: the chat id, "-2" and so on if the same chat was deleted before
TRASH_KEY_RE = re.compile(r"^[a-f0-9]{16,32}(-[0-9]{1,4})?$")
_QUOTED = re.compile(r"^>(?: |$)")


def default_title(lang: str | None = None) -> str:
    """Title of a chat without a title yet, in the UI language."""
    return i18n.msg("chats.default_title", lang)


def display_title(title: str | None) -> str:
    """Stored title for display: empty or an untouched default -> default in the UI language."""
    if not title or title in i18n.all_langs("chats.default_title"):
        return default_title()
    return title


def _own_words(text: str) -> str:
    """The message without the quotes in it; if there is nothing else, those without their signs (web: lib/quotes.ts)."""
    lines = text.split("\n")
    own = "\n".join(line for line in lines if not _QUOTED.match(line))
    return own if own.strip() else "\n".join(_QUOTED.sub("", line) for line in lines)


def auto_title(text: str, limit: int = TITLE_MAX_AUTO) -> str:
    """Title from the first message: one line, at most `limit` characters."""
    clean = " ".join(_own_words(text).split())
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


def last_message_id(chat: dict[str, Any], generating: bool = False) -> str | None:
    """Id of the last message a page gets from the server. As in `chat_view`, the partial answer is
    left out only while it is being written: one that a full disk left behind is shown."""
    shown = (m for m in reversed(chat.get("messages") or []) if not (generating and m.get("partial")))
    return next((m["id"] for m in shown if m.get("id")), None)


# Fields of a message with text the person did not write. Pictures apart: `foreign` of a chat is "images" while there was
# nothing else, and "text" otherwise. Up to 4.0.1 it was true for both.
TEXT_FIELDS = ("documents", "wissen", "chat_sources", "calls")
FOREIGN_FIELDS = (*TEXT_FIELDS, "images")


def has_foreign_text(chat: dict[str, Any]) -> bool:
    """True if text the person did not write is or was in this chat: documents, passages, images, other
    chats, calls of connected programs, notes of a research.

    The one rule for image orders, Enterprise and "Summarize and continue". An answer that quotes such
    text can outlive its source (an edited question, a summary), so `ChatStore` stores `foreign` for
    good. Messages in `replaced` may come back and count too. Continued chats from before that field
    count as foreign.
    """
    return has_text_of_others(chat) or bool(chat.get("foreign")) or _any_message_with(chat, FOREIGN_FIELDS)


def has_text_of_others(chat: dict[str, Any]) -> bool:
    """The same without the pictures, for what the person has to confirm anyway (note_tool.py)."""
    if _any_message_with(chat, TEXT_FIELDS) or any(_read_files(m.get("research")) for m in _all_messages(chat)):
        return True
    mark = chat.get("foreign", "summary_of" in chat)
    if mark is True and _any_message_with(chat, ("images",)):
        # a chat from before that difference: its pictures are the reason, unless the text came from elsewhere as a whole
        return "summary_of" in chat or "imported" in chat
    return mark not in (False, None, "images")


def _read_files(research: Any) -> bool:
    """The notes of a research come from the passages it read, also when none of those fitted into the question."""
    return isinstance(research, dict) and bool(research.get("found") or research.get("notes"))


def has_skill_text(chat: dict[str, Any]) -> bool:
    """True if instructions of a skill are or were in this chat, or an answer was written under a persona, a manner or a
    base instruction from a file or beside the sentence of a skill from one (`Assistant.mark`; earlier `imported` on the
    answer). A skill may come from a file too, and in older data nothing tells those apart. It counts only for connected
    programs that run without asking. Like `foreign`, `skilled` is stored for good: the text of such an answer can outlive
    its marks."""
    return chat.get("skilled") is True or _any_message_with(chat, ("skill", "skills", "imported"))


def passes_on_skill_text(chat: dict[str, Any]) -> bool:
    """Is a chat that repeats text of this one (a summary, a quote) one with skill text? Also if the model read a text of a
    connected program here that nobody had confirmed (`unconfirmed`)."""
    return has_skill_text(chat) or bool(chat.get("unconfirmed"))


def _parts(chat: dict[str, Any]) -> list[Any]:
    """Everything with `messages` in a chat: itself, what a running answer replaces, and the courses that are not shown."""
    courses = chat.get("courses")
    others = [c.get("others") for c in (courses if isinstance(courses, list) else []) if isinstance(c, dict)]
    return [chat, chat.get("replaced"), *(part for parts in others if isinstance(parts, list) for part in parts)]


def _all_messages(chat: dict[str, Any]) -> list[dict[str, Any]]:
    lists = [part.get("messages") for part in _parts(chat) if isinstance(part, dict)]
    return [m for messages in lists if isinstance(messages, list) for m in messages if isinstance(m, dict)]


def hidden_ids(chat: dict[str, Any]) -> set[str]:
    """Ids of the messages in courses that are not shown."""
    return {str(m.get("id")) for m in _all_messages({"courses": chat.get("courses")})}


def _course(chat: dict[str, Any], message_id: str | None) -> dict[str, Any] | None:
    return next((c for c in chat.get("courses") or [] if c.get("question") == message_id and c.get("others")), None)


def course_view(chat: dict[str, Any], message_id: str | None) -> dict[str, int] | None:
    """For the page: how many versions there are of this question with what follows it, and which one is shown (from 0)."""
    course = _course(chat, message_id)
    return course and {"at": _place(course), "count": len(course["others"]) + 1}


def _place(course: dict[str, Any]) -> int:
    return max(0, min(int(course.get("at") or 0), len(course["others"])))


def _any_message_with(chat: dict[str, Any], fields: tuple[str, ...]) -> bool:
    return any(m.get(key) for m in _all_messages(chat) for key in fields)


def chat_file_ids(chat: Any) -> set[str]:
    """Ids of the images ("cb-…") and documents a chat shows. Messages that wait in `replaced` or `courses` may come back,
    so theirs count too."""
    used: set[str] = set()
    for message in _all_messages(chat) if isinstance(chat, dict) else []:
        used.update(message_image_ids(message))
        docs = message.get("documents")
        used.update(str(d.get("id")) for d in (docs if isinstance(docs, list) else []) if isinstance(d, dict))
    return used


def _hidden_files(chat: dict[str, Any]) -> list[str]:
    """Ids of the images and documents only its courses that are not shown have."""
    return sorted(chat_file_ids({"courses": chat.get("courses")}) - chat_file_ids(chat | {"courses": None}))


def _beside(path: Path) -> Path:
    return path.with_name(path.stem + HIDDEN)


def file_ids_in(raw: bytes) -> set[str]:
    """`chat_file_ids` of a chat file. In a damaged one, every id in its text counts."""
    try:
        chat = json.loads(raw)
    except (ValueError, RecursionError):
        chat = None
    if _valid_chat(chat):
        return chat_file_ids(chat)
    return {match.decode() for match in re.findall(rb"(?:cb-)?[0-9a-f]{16}", raw)}


def shown_files(folder: Path) -> set[str]:
    """Ids of the images and documents the chats in `folder` show. OSError if the folder or a chat cannot be
    read: nobody may take that for "not shown"."""
    used: set[str] = set()
    for path in [p for p in folder.iterdir() if p.suffix == ".json"]:  # glob would hide the error
        try:
            used |= file_ids_in(path.read_bytes())
        except FileNotFoundError:
            continue
    return used


def _valid_chat(data: Any, chat_id: str | None = None) -> bool:
    if not isinstance(data, dict) or not ID_RE.match(str(data.get("id", ""))):
        return False
    if chat_id is not None and data.get("id") != chat_id:
        return False
    messages = data.get("messages")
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


# What else a chat holds, as far as the store, the model or the page would stumble over another kind (a restored
# backup, for example)
_NUMBER = (int, float)
_NAMED = {"id": str, "name": str}
_MESSAGE = {
    **dict.fromkeys(("id", "content", "created_at", "thinking", "error", "answer_error", "edited_at", "bookmarked_at",
                     "wissen_hinweis", "thinking_level", "profile"), str),
    "answer_versions": [str], "knowledge_folders": [str], "auftraege_zu_viele": _NUMBER, "skill": _NAMED, "skills": [_NAMED],
    "stats": {**dict.fromkeys(("tokens", "tokens_per_second", "seconds", "thinking_seconds", "context_tokens", "condensed_saved",
                               "first_token_seconds", "prompt_tokens", "continued"), _NUMBER),
              **dict.fromkeys(("finish_reason", "profile", "model"), str)},
    "documents": [{**_NAMED, "kind": str, "text": str, "preview": str, "created_at": str, "pages": [{"n": _NUMBER, "text": str}], "read": [_NUMBER],
                   **dict.fromkeys(("size", "page_count", "pages_total", "chars", "chars_total", "tokens", "searched"), _NUMBER)}],
    "document_parts": [{**_NAMED, "kind": str, "pages_total": _NUMBER, "pages": [{"n": _NUMBER, "text": str}], "read": [_NUMBER]}],
    "images": [{**_NAMED, "width": _NUMBER, "height": _NUMBER}],
    "wissen": [{**dict.fromkeys(("name", "rel", "pfad", "folder", "path", "text", "chat_id", "message_id", "date"), str),
                **dict.fromkeys(("n", "score", "seite", "zeile"), _NUMBER)}],
    "chat_sources": [{"id": str, "title": str, "date": str, "text": str}],
    "calls": [{**dict.fromkeys(("id", "fn", "server", "server_name", "tool", "title", "state", "result"), str),
               "arguments": dict, "seconds": _NUMBER}],
    "research": {**dict.fromkeys(("state", "step", "notes"), str), **dict.fromkeys(("round", "rounds", "found", "files", "seconds"), _NUMBER),
                 "open": [str], "questions": [{"text": str, "round": _NUMBER, "found": _NUMBER}]},
    "note_suggestions": [{"id": str, "text": str, "state": str}],
    "auftraege": [{**dict.fromkeys(("job_id", "sheet", "prompt", "format", "state", "image_id", "error"), str),
                   **dict.fromkeys(("width", "height", "seed"), _NUMBER)}],
}
_EDIT = {"message_id": str, "content": str, "answer": str}
_CHAT = {
    **dict.fromkeys(("title", "created_at", "updated_at", "pinned_at", "archived_at", "deleted_at", "persona_id", "projekt_id", "summary",
                     "manner", "title_source"), str),
    "messages": [_MESSAGE], "summary_of": {"id": str, "title": str}, "continued_in": {"id": str, "title": str},
    "connections": [str], "unconfirmed": [str], "refused_notes": [str], "imported": {"from": str, "at": str, "updated_at": str},
    "interrupted_edit": _EDIT, "replaced": {"token": str, "messages": [_MESSAGE], "interrupted_edit": _EDIT},
    "courses": [{"question": str, "at": _NUMBER, "others": [{"messages": [_MESSAGE]}]}],
    "condensed": [{**dict.fromkeys(("id", "first", "last", "text", "created_at"), str), "saved": _NUMBER}],
    "persona_style": {"thinking_level": str, "profile": str},
    "recap": {"message_id": str, "text": str, "at": str}, "follow_ups": dict,
}


def readable_chat(raw: bytes, chat_id: str | None = None) -> dict[str, Any] | None:
    """The chat in a file, without fields of another kind than Studio writes. None: the file is damaged."""
    try:
        data = parse_json(raw)
    except ValueError:
        return None
    if not _valid_chat(data, chat_id):
        return None
    chat = fitting(data, _CHAT)
    if (chat.get("replaced") or {}).get("token") == _HELD:
        del chat["replaced"]
    for part in _parts(chat)[1:]:
        if part:  # these may come back as messages
            part["messages"] = [m for m in part.get("messages") or [] if isinstance(m.get("role"), str)]
    for message in _all_messages(chat):
        for doc in [*(message.get("documents") or []), *(message.get("document_parts") or [])]:
            doc["pages"] = [filled(page, {"n": number, "text": ""}) for number, page in enumerate(doc.get("pages") or [], 1)]
    return chat


def _row(chat: dict[str, Any]) -> dict[str, Any]:
    """Row of a chat for the lists (sidebar, trash)."""
    messages = chat.get("messages") or []
    last = (messages[-1].get("content") or "") if messages and isinstance(messages[-1], dict) else ""
    return {
        "id": chat["id"],
        "title": display_title(chat.get("title")),
        "created_at": chat.get("created_at"),
        "updated_at": chat.get("updated_at"),
        "preview": preview(last),
        "message_count": len(messages),
        "pinned": bool(chat.get("pinned")),
        "projekt_id": chat.get("projekt_id") if isinstance(chat.get("projekt_id"), str) else None,
        "archived": bool(chat.get("archived_at")),
    }


class ChatStore:
    def __init__(self, chats_dir: Path, trash_dir: Path, defekt_dir: Path | None = None) -> None:
        self.dir = chats_dir
        self.trash = trash_dir
        self.defekt = defekt_dir
        # file name -> {"file", "copy", "since"}; only files that are broken right now
        self.broken: dict[str, dict[str, Any]] = {}
        self._broken_keys: dict[str, tuple[int, int]] = {}
        # file name -> (file state, row of `list()`); a chat is read again only when its file changed
        self._rows: dict[str, tuple[tuple[int, int, int], dict[str, Any]]] = {}
        # temporary chats, only here: id -> chat
        self.temp: dict[str, dict[str, Any]] = {}
        # chats with an answer a full disk did not take: id -> chat, as it is until it can be saved (`save_unsaved`)
        self.unsaved: dict[str, dict[str, Any]] = {}
        # the same for chats that were deleted meanwhile: name in the trash without ".json" -> chat
        self.unsaved_trash: dict[str, dict[str, Any]] = {}
        # is an answer being written in this chat? (set by the assistant)
        self.answering: Callable[[str], bool] = lambda _chat_id: False
        # brings waiting image cards up to date when a chat is read (big_ideas_api.py)
        self.refresh: Callable[[dict[str, Any]], None] | None = None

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
        data = readable_chat(raw, chat_id if chat_id is not None else path.stem)
        if data is not None:
            self._forget_broken(path.name)
            # what lies on the disk is a saved chat, whatever a file from elsewhere says
            data.pop("temporary", None)
            if data.get("auto_title", True):
                # untouched default title: shown in the UI language (not written back by itself)
                data["title"] = display_title(data.get("title"))
            return data
        return self._quarantine(path, raw, chat_id if chat_id is not None else path.stem)

    def _forget_broken(self, name: str) -> None:
        self.broken.pop(name, None)
        self._broken_keys.pop(name, None)

    def _quarantine(self, path: Path, raw: bytes, chat_id: str) -> dict[str, Any] | None:
        """Keep a copy of a damaged chat and go on with the messages before the damage. None: there are none."""
        try:
            st = path.stat()
            key = (st.st_size, st.st_mtime_ns)
        except OSError:
            return None
        if self._broken_keys.get(path.name) == key:
            return None  # already reported and copied
        self._broken_keys[path.name] = key
        copy_rel: str | None = None
        since = datetime.fromtimestamp(st.st_mtime).astimezone()
        if self.defekt is not None:
            target_dir = self.defekt / "chats"
            digest = hashlib.sha256(raw).hexdigest()[:12]
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                existing = next((copy for copy in sorted(target_dir.glob(f"{path.stem}.*.{digest}.json"), reverse=True)
                                 if not written_since(path, copy) and copy.read_bytes() == raw), None)
                if existing is None:
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                    existing = target_dir / f"{path.stem}.{stamp}.{digest}.json"
                    copy_whole(path, existing)
                    log.error("Chat file %s is damaged, copy in %s", path.name, target_dir)
                copy_rel = f"{self._data_label()}/{self.defekt.name}/chats/{existing.name}"
                chat = self._what_is_left(raw, chat_id)
                if chat is not None:
                    write_json(path, chat)
                    remember(self.defekt, [f"chats/{existing.name}"], RESCUED)
                    self._forget_broken(path.name)
                    return chat
            except OSError:
                log.exception("Keeping what is left of the damaged chat file %s failed", path.name)
        self.broken[path.name] = {"file": f"{self._data_label()}/chats/{path.name}", "copy": copy_rel,
                                  "since": since.isoformat(timespec="seconds"), "rescued": False}
        return None

    @staticmethod
    def _what_is_left(raw: bytes, chat_id: str) -> dict[str, Any] | None:
        part = readable_part(raw)
        if not isinstance(part, dict) or not part.get("messages"):
            return None
        part.pop("temporary", None)
        # These marks stand behind the messages: whether the chat had them is among what was lost
        part.update(foreign="text", skilled=True)
        return readable_chat(json.dumps(part).encode(), chat_id)

    def broken_view(self) -> list[dict[str, Any]]:
        """Damaged chats of the last two weeks the person has not heard about: the ones that cannot be read, and the
        ones that go on without their end (`rescued`)."""
        found = [row for row in self.broken.values() if row["copy"] is None]
        if self.defekt is not None:
            known = notices(self.defekt)
            left_out = {row["copy"].rpartition("/")[2]: row for row in self.broken.values() if row["copy"]}
            for name in {*left_out, *(n.partition("/")[2] for n, state in known.items() if n.startswith("chats/") and state == RESCUED)}:
                since = aside_since(name.split(".")[1]) if name.count(".") == 3 else None
                if since is None or known.get(f"chats/{name}") == SEEN or not (self.defekt / "chats" / name).is_file():
                    continue
                row = left_out.get(name) or {"file": f"{self._data_label()}/chats/{name.partition('.')[0]}.json",
                                             "copy": f"{self._data_label()}/{self.defekt.name}/chats/{name}", "rescued": True}
                found.append({**row, "since": since.isoformat(timespec="seconds")})
        return sorted(found, key=lambda b: b["file"])

    def _path(self, chat_id: str) -> Path | None:
        if not ID_RE.match(chat_id or ""):
            return None
        return self.dir / f"{chat_id}.json"

    def _write(self, chat: dict[str, Any]) -> None:
        if has_foreign_text(chat):
            chat["foreign"] = "text" if has_text_of_others(chat) else "images"
        if has_skill_text(chat):
            chat["skilled"] = True
        if chat.get("temporary"):
            self.temp[chat["id"]] = copy.deepcopy(chat)
            return
        path = self._path(chat["id"])
        assert path is not None
        try:
            self._save(path, chat)
        except OSError as exc:
            # An answer cannot be asked for again just like that; for anything else the person hears at once that it did not work
            if not platform_support.disk_full(exc) or not self.answering(chat["id"]):
                raise
            if chat["id"] not in self.unsaved:
                log.error("The disk is full: the answer in chat %s waits in memory", chat["id"])
            self.unsaved[chat["id"]] = copy.deepcopy(chat)
        else:
            self.unsaved.pop(chat["id"], None)

    def _save(self, path: Path, chat: dict[str, Any]) -> None:
        self._note_hidden(path, chat)
        write_json(path, chat)

    @staticmethod
    def _note_hidden(path: Path, chat: dict[str, Any]) -> None:
        """Files that only `courses` show are named in a file beside the chat. Studio 4.0.1 knows no `courses` and would
        remove them, but in a file that is no chat every id counts as in use (`file_ids_in`), and its lists leave it out."""
        beside, files = _beside(path), _hidden_files(chat)
        try:
            if not files:
                beside.unlink(missing_ok=True)
            elif read_json(beside) != {"files": files}:
                write_json(beside, {"files": files})
        except OSError:  # the chat itself counts
            log.exception("Chat %s: could not note the files of its hidden versions", path.name)

    def _drop_notes_without_chat(self) -> None:
        """Another version of Studio deleted the chat, and not what stood beside it."""
        for folder in (self.dir, self.trash):
            for beside in folder.glob("*" + HIDDEN):
                name = beside.name.removesuffix(HIDDEN) + ".json"
                if not (self.dir / name).exists() and not (self.trash / name).exists():
                    beside.unlink(missing_ok=True)

    def save_unsaved(self) -> list[str]:
        """Try again to save what a full disk did not take. Returns the ids of the chats that are saved now."""
        saved = []
        for chat_id, chat in list(self.unsaved.items()):
            try:
                self._write(chat)
            except OSError:
                continue
            if chat_id not in self.unsaved:
                saved.append(chat_id)
        for key, chat in list(self.unsaved_trash.items()):
            try:
                self._save(self.trash / f"{key}.json", chat)
            except OSError:
                continue
            self.unsaved_trash.pop(key, None)
        return saved

    def create(
        self,
        title: str | None = None,
        *,
        persona_id: str | None = None,
        projekt_id: str | None = None,
        summary: str | None = None,
        summary_of: dict[str, Any] | None = None,
        foreign: bool = False,
        skilled: bool = False,
        temporary: bool = False,
        manner: str | None = None,
        persona_style: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """`foreign`, `skilled`: the first message or the summary repeats text of a chat with that mark."""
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
        if temporary:
            chat["temporary"] = True
        if persona_id:
            chat["persona_id"] = persona_id
        if persona_style:
            chat["persona_style"] = persona_style  # ChatContext.persona_style
        if projekt_id:
            chat["projekt_id"] = projekt_id
        if manner:
            chat["manner"] = manner  # answer_manners.py; without it "standard"
        if summary:
            chat["summary"] = summary
            chat["summary_of"] = summary_of or {}
            chat["foreign"] = foreign
        elif foreign:
            chat["foreign"] = True
        if skilled:
            chat["skilled"] = True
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
        """Change an own message and remove everything after it.

        The removed messages wait in `replaced`, see `put_back` and `keep_new`. None if the message does not
        exist or is not an own message.
        """
        chat = self.get(chat_id)
        if chat is None:
            return None
        msgs = chat["messages"]
        idx = next((i for i, m in enumerate(msgs) if m.get("id") == message_id), None)
        if idx is None or msgs[idx].get("role") != "user":
            return None
        self._replace_tail(chat, idx)
        # an earlier try to edit one of these messages: this one takes its place, if it succeeds
        kept = chat.get("interrupted_edit") or {}
        if any(m.get("id") == kept.get("message_id") for m in chat["replaced"]["messages"]):
            chat["replaced"]["interrupted_edit"] = chat.pop("interrupted_edit", None)
        msg = msgs[idx]
        msg.pop("answer_error", None)
        if msg.get("content") != content:
            # they answered another question; until the new answer is there, they wait in `replaced`
            msg.pop("answer_versions", None)
            msg["content"] = content
            msg["edited_at"] = now_iso()
        msg.update(extra or {})
        chat["updated_at"] = now_iso()
        is_first = not any(m.get("role") == "user" for m in msgs[:idx])
        if is_first and chat.get("auto_title", True):
            chat["title"] = auto_title(content)
        self._write(chat)
        return msg

    def branch(self, chat_id: str, message_id: str) -> dict[str, Any] | None:
        source = self.get(chat_id)
        if source is None:
            return None
        for index, message in enumerate(source["messages"]):
            if message.get("id") != message_id:
                continue
            now = now_iso()
            branch = {key: source[key] for key in ("persona_id", "persona_style", "projekt_id", "summary", "summary_of", "foreign", "skilled", "unconfirmed",
                                                   "temporary", "manner", "condensed") if key in source}
            branch.update(id=secrets.token_hex(16), title=("⑂ " + source["title"])[:TITLE_MAX],
                          auto_title=False, created_at=now, updated_at=now,
                          messages=source["messages"][:index + 1])
            self._write(branch)
            return branch
        return None

    def get(self, chat_id: str) -> dict[str, Any] | None:
        path = self._path(chat_id)
        if path is None:
            return None
        if chat_id in self.temp or chat_id in self.unsaved:
            chat = copy.deepcopy(self.temp.get(chat_id) or self.unsaved[chat_id])
            if chat.get("auto_title", True):
                chat["title"] = display_title(chat.get("title"))
        else:
            chat = self._read(path, chat_id)
        if chat is not None and self.refresh is not None:
            self.refresh(chat)
        return chat

    def list(self) -> list[dict[str, Any]]:
        out = []
        seen: set[str] = set()
        for path in self.dir.glob("*.json"):
            if not ID_RE.match(path.stem):
                continue  # not a Studio chat file
            seen.add(path.name)
            if path.stem in self.unsaved:
                out.append(_row(self.unsaved[path.stem]))
                continue
            try:
                st = path.stat()
            except OSError:
                continue  # deleted a moment ago
            # taken before reading: a write in between makes the next call read the file again
            state = (st.st_ino, st.st_size, st.st_mtime_ns)
            known = self._rows.get(path.name)
            if known is not None and known[0] == state:
                out.append({**known[1], "title": display_title(known[1]["title"])})
                continue
            self._rows.pop(path.name, None)
            chat = self._read(path)
            if chat is None:
                continue
            row = _row(chat)
            self._rows[path.name] = (state, row)
            out.append(dict(row))
        for name in list(self._rows):
            if name not in seen:
                self._rows.pop(name, None)
        for name in list(self.broken):
            if name not in seen:  # file gone (deleted or moved)
                self._forget_broken(name)
        out.sort(key=lambda c: c.get("updated_at") or "", reverse=True)
        return out

    def temporary(self) -> list[dict[str, Any]]:
        """Rows of the temporary chats, newest first."""
        rows = [{**_row(chat), "temporary": True} for chat in self.temp.values()]
        return sorted(rows, key=lambda c: c.get("updated_at") or "", reverse=True)

    def keep(self, chat_id: str) -> dict[str, Any] | None:
        """"Keep this chat": a temporary chat becomes a saved one. None if it is not temporary."""
        chat = copy.deepcopy(self.temp.get(chat_id))
        if chat is None:
            return None
        chat.pop("temporary", None)
        self._write(chat)  # a full disk raises here: the chat then stays temporary
        self.temp.pop(chat_id, None)
        return chat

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
        if chat["messages"]:
            chat["messages"][-1].pop("answer_error", None)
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

    def set_answer(self, chat_id: str, message_id: str, content: str) -> dict[str, Any] | None:
        """"Edit as document": the person changed an answer. The text before stays with the question
        as a previous answer. None if there is no such answer."""
        chat = self.get(chat_id)
        if chat is None:
            return None
        msgs = chat["messages"]
        at = next((i for i, m in enumerate(msgs) if m.get("id") == message_id), None)
        if at is None or msgs[at].get("role") != "assistant":
            return None
        answer = msgs[at]
        old = answer.get("content") or ""
        if old == content:
            return chat
        if old and at and msgs[at - 1].get("role") == "user":
            question = msgs[at - 1]
            versions = question.get("answer_versions") or []
            if old not in versions:
                question["answer_versions"] = [*versions, old][-VERSIONS_MAX:]
        answer["content"] = content
        answer["edited_at"] = now_iso()
        chat["updated_at"] = answer["edited_at"]
        self._write(chat)
        return chat

    def answer_failed(self, chat_id: str, error: str) -> None:
        """No answer came to the last own message. `answer_error` counts only while it is the last one."""
        chat = self.get(chat_id)
        if chat is not None and chat["messages"] and chat["messages"][-1].get("role") == "user":
            chat["messages"][-1]["answer_error"] = error
            self._write(chat)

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

        The removed answers wait in `replaced`, see `put_back`. Returns the last own message
        (None if there is none).
        """
        chat = self.get(chat_id)
        if chat is None:
            return None
        msgs = chat["messages"]
        idx = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=None)
        if idx is None:
            return None
        if len(msgs) > idx + 1:
            self._replace_tail(chat, idx)
            chat["updated_at"] = now_iso()
            self._write(chat)
        return chat["messages"][idx]

    @staticmethod
    def _replace_tail(chat: dict[str, Any], idx: int) -> None:
        """Cut the chat after the own message `idx`, keep the cut part in `replaced` and the
        answers to this question as its previous answers."""
        msgs = chat["messages"]
        chat["replaced"] = {"token": secrets.token_hex(8), "messages": copy.deepcopy(msgs[idx:])}
        answers = []
        for m in msgs[idx + 1:]:
            if m.get("role") != "assistant":
                break
            if m.get("content"):
                answers.append(m["content"])
        if answers:
            msgs[idx]["answer_versions"] = [*(msgs[idx].get("answer_versions") or []), *answers][-VERSIONS_MAX:]
        chat["messages"] = msgs[: idx + 1]

    def keep_new(self, chat_id: str, token: str) -> None:
        """The new answer is saved: the replaced messages become an earlier course of the chat."""
        chat = self.get(chat_id)
        if chat is not None and (chat.get("replaced") or {}).get("token") == token:
            self._keep_course(chat, chat.pop("replaced").get("messages") or [])
            self._write(chat)

    @staticmethod
    def _keep_course(chat: dict[str, Any], old: list[dict[str, Any]]) -> None:
        """The old question with everything that followed it stays, unless only the text of its answers followed and the
        question is the same: that is in its `answer_versions`."""
        if len(old) < 2:
            return
        now = next((m for m in chat["messages"] if m.get("id") == old[0].get("id")), None)
        only_text = all(m.get("role") == "assistant" and not any(m.get(key) for key in _BESIDES_TEXT) for m in old[1:])
        if now is None or (only_text and now.get("content") == old[0].get("content")):
            return
        now.pop("answer_versions", None)  # they went with their course
        course = _course(chat, now["id"])
        if course is None:
            course = {"question": now["id"], "at": 0, "others": []}
            chat["courses"] = [*(c for c in chat.get("courses") or [] if c.get("question") != now["id"]), course]
        course["others"].insert(_place(course), {"messages": old})
        course["at"] = len(course["others"])

    def switch_course(self, chat_id: str, message_id: str, index: int) -> dict[str, Any] | None:
        """Show another version of a question with everything that followed it; the one shown until now stays among
        them. No new `updated_at`: nothing was written. None if question or version do not exist."""
        chat = self.get(chat_id)
        if chat is None:
            return None
        msgs, course = chat["messages"], _course(chat, message_id)
        idx = next((i for i, m in enumerate(msgs) if m.get("id") == message_id), None)
        if idx is None or course is None or not 0 <= index <= len(course["others"]):
            return None
        at = _place(course)
        if index == at:
            return chat
        every = [*course["others"][:at], {"messages": msgs[idx:]}, *course["others"][at:]]
        shown = every.pop(index)["messages"]
        if not shown or shown[0].get("id") != message_id:
            return None
        course.update(at=index, others=every)
        chat["messages"] = [*msgs[:idx], *shown]
        if chat.get("auto_title", True) and not any(m.get("role") == "user" for m in msgs[:idx]):
            chat["title"] = auto_title(shown[0].get("content") or "")
        self._write(chat)
        return chat

    def put_back(self, chat_id: str, token: str | None = None) -> bool:
        """No new answer came: put the replaced messages back. False if there are none.

        `token`: only the ones cut for this run (a newer run may have cut others meanwhile).
        """
        chat = self.get(chat_id)
        if chat is None or not self._put_back(chat, token):
            return False
        self._write(chat)
        return True

    @staticmethod
    def _put_back(chat: dict[str, Any], token: str | None = None) -> bool:
        replaced = chat.get("replaced")
        if not isinstance(replaced, dict) or (token is not None and replaced.get("token") != token):
            return False
        del chat["replaced"]
        old = replaced.get("messages")
        if not isinstance(old, list) or not old or not isinstance(old[0], dict):
            return False
        msgs = chat["messages"]
        idx = next((i for i, m in enumerate(msgs) if m.get("id") == old[0].get("id")), None)
        if idx is None:
            return False
        # what the new answer got to say before it broke off stays readable: below the same question
        # as a previous answer, else together with the new question (it is no answer to the old one)
        part = [m["content"] for m in msgs[idx + 1:] if m.get("role") == "assistant" and (m.get("content") or "").strip()]
        kept = replaced.get("interrupted_edit")
        question = msgs[idx].get("content")
        if question == old[0].get("content"):
            if part:
                old[0]["answer_versions"] = [*(old[0].get("answer_versions") or []), *part][-VERSIONS_MAX:]
        elif part or not kept or not kept.get("answer") or kept.get("message_id") != old[0].get("id"):
            # a new try without a word, also with other wording, does not take the place of a partial answer
            kept = {"message_id": old[0].get("id"), "content": question, "answer": "\n\n".join(part)}
        if kept:
            chat["interrupted_edit"] = kept
        chat["messages"] = [*msgs[:idx], *old]
        if chat.get("auto_title", True) and not any(m.get("role") == "user" for m in msgs[:idx]):
            chat["title"] = auto_title(old[0].get("content") or "")
        return True

    def use_version(self, chat_id: str, message_id: str, index: int) -> dict[str, Any] | None:
        """"Use this answer": a previous answer takes the place of the current one, which
        becomes a previous answer itself. None if question or version do not exist. ValueError if
        the current answer has image cards: a previous answer is only text, they would be lost."""
        chat = self.get(chat_id)
        if chat is None:
            return None
        msgs = chat["messages"]
        at = next((i for i, m in enumerate(msgs) if m.get("id") == message_id), None)
        versions = list(msgs[at].get("answer_versions") or []) if at is not None else []
        if at is None or not 0 <= index < len(versions):
            return None
        if at + 1 < len(msgs) and msgs[at + 1].get("auftraege"):
            raise ValueError("the current answer has image cards")
        answer = {"id": secrets.token_hex(8), "created_at": now_iso(), "role": "assistant", "content": versions.pop(index)}
        if at + 1 < len(msgs) and msgs[at + 1].get("role") == "assistant":
            if msgs[at + 1].get("content"):
                versions.append(msgs[at + 1]["content"])
            msgs[at + 1] = answer
        else:
            msgs.insert(at + 1, answer)
        msgs[at]["answer_versions"] = versions
        chat["updated_at"] = now_iso()
        self._write(chat)
        return chat

    def recover_interrupted(self) -> int:
        """At start: mark partial answers of a crashed run as "interrupted", or put the messages
        back that this run was about to replace."""
        fixed = 0
        for path in self.dir.glob("*.json"):
            if not ID_RE.match(path.stem):
                continue
            try:
                chat = self._read(path)
                if chat is not None and self._settle(chat):
                    self._write(chat)
                    fixed += 1
                elif chat is not None and chat.get("courses"):  # a version that does not know them may have taken it away
                    self._note_hidden(path, chat)
            except Exception:  # noqa: BLE001 - one chat must not keep Studio from starting
                log.exception("Chat %s: could not mark the interrupted answer", path.name)
        try:
            self._drop_notes_without_chat()
        except OSError:
            log.exception("What is left of deleted chats could not be removed")
        return fixed

    def _settle(self, chat: dict[str, Any]) -> bool:
        """Nobody writes on in this chat any more: end what was unfinished. True if it changed."""
        changed = self._put_back(chat)
        for msg in chat.get("messages") or []:
            if isinstance(msg, dict) and msg.get("partial"):
                msg.pop("partial", None)
                msg["interrupted"] = True
                changed = True
        return changed

    def delete(self, chat_id: str) -> bool:
        """Into the trash; a temporary chat is gone for good."""
        if self.temp.pop(chat_id, None) is not None:
            return True
        path = self._path(chat_id)
        if path is None or not path.exists():
            return False
        self.save_unsaved()
        self.trash.mkdir(parents=True, exist_ok=True)
        target = unique_target(self.trash, path.name)
        shutil.move(str(path), str(target))
        with suppress(OSError):  # not there, mostly
            shutil.move(str(_beside(path)), str(_beside(target)))
        unsaved = self.unsaved.pop(chat_id, None)
        chat = unsaved or self._trash_read(target)
        if chat is not None:
            chat = {**chat, "deleted_at": now_iso()}
            try:
                self._save(target, chat)
            except OSError:  # full disk: it is in the trash, only without the date
                log.exception("Chat %s: could not note when it was deleted", path.name)
                if unsaved is not None:
                    self.unsaved_trash[target.stem] = chat
        return True

    def drop_unsent(self, chat_id: str) -> dict[str, Any] | None:
        """The first message of a new chat was taken back before it went out: the chat goes for good. None, and it stays,
        if there is anything in it, or if the person gave it a name or pinned it."""
        chat = self.get(chat_id)
        if chat is None or _all_messages(chat) or any(chat.get(key) for key in ("summary", "pinned")) or not chat.get("auto_title", True):
            return None
        if self.temp.pop(chat_id, None) is None:
            self.unsaved.pop(chat_id, None)
            if (path := self._path(chat_id)) is not None:
                path.unlink(missing_ok=True)
        return chat

    # ---- Trash ------------------------------------------------------------
    def _trash_read(self, path: Path) -> dict[str, Any] | None:
        if path.stem in self.unsaved_trash:
            return copy.deepcopy(self.unsaved_trash[path.stem])
        try:
            chat = readable_chat(path.read_bytes())
        except OSError:
            return None
        if chat is None:
            return None
        chat.pop("temporary", None)  # as in _read
        return chat

    def _trash_path(self, key: str) -> Path | None:
        path = self.trash / f"{key}.json"
        return path if TRASH_KEY_RE.match(key or "") and path.is_file() else None

    def trash_list(self) -> list[dict[str, Any]]:
        """Deleted chats, the last deleted first. `readable` is false for a damaged file: it can
        only be deleted for good."""
        rows = []
        for path in self.trash.glob("*.json"):
            if not TRASH_KEY_RE.match(path.stem):
                continue
            chat = self._trash_read(path)
            row = _row(chat) if chat is not None else {"id": path.stem, "title": path.name, "updated_at": None, "message_count": 0}
            rows.append({**row, "key": path.stem, "readable": chat is not None, "deleted_at": (chat or {}).get("deleted_at")})
        rows.sort(key=lambda r: str(r["deleted_at"] or r["updated_at"] or ""), reverse=True)
        return rows

    def trash_get(self, key: str) -> dict[str, Any] | None:
        path = self._trash_path(key)
        return self._trash_read(path) if path is not None else None

    def trash_restore(self, key: str) -> dict[str, Any] | None:
        """Bring a deleted chat back. None if it is not there or cannot be read."""
        path = self._trash_path(key)
        chat = self._trash_read(path) if path is not None else None
        if path is None or chat is None:
            return None
        chat.pop("deleted_at", None)
        self._settle(chat)
        target = self._path(chat["id"])
        if target is None or target.exists() or chat["id"] in self.temp:
            chat["id"] = secrets.token_hex(16)
        self._write(chat)
        path.unlink(missing_ok=True)
        _beside(path).unlink(missing_ok=True)
        self.unsaved_trash.pop(key, None)
        return chat

    def trash_purge(self, key: str | None = None) -> tuple[int, set[str]]:
        """Delete for good: one chat, or all of them. Returns how many, and the ids of their images and documents."""
        if key is None:
            paths = [p for p in self.trash.glob("*.json") if TRASH_KEY_RE.match(p.stem)]
        else:
            one = self._trash_path(key)
            paths = [one] if one is not None else []
        count, files = 0, set()
        for path in paths:
            try:
                files |= file_ids_in(path.read_bytes())
            except OSError:  # it goes all the same; its files wait for the hourly clean-up
                log.exception("Chat %s: could not read which files it shows", path.name)
            self.unsaved_trash.pop(path.stem, None)
            path.unlink(missing_ok=True)
            _beside(path).unlink(missing_ok=True)
            count += 1
        for chat_id in {path.stem.partition("-")[0] for path in paths}:
            self._drop_broken_copies(chat_id)
        return count, files

    def _drop_broken_copies(self, chat_id: str) -> None:
        """The copies of a damaged file go with the chat, unless another file of it is left."""
        if self.defekt is None or (self.dir / f"{chat_id}.json").exists() or any(self.trash.glob(f"{chat_id}*.json")):
            return
        for path in (self.defekt / "chats").glob(f"{chat_id}.*.json"):
            path.unlink(missing_ok=True)
