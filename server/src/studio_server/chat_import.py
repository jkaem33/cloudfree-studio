"""Reads the chats other AI apps hand out: the data export of ChatGPT and of Claude, chats as simple JSON
or Markdown, and Studio's own export.

This module only reads and never runs inside the server: `chat_import_api.py` starts it as a process of its
own (`python -m studio_server.chat_import <file> <name> <folder>`), because an export can have several 100 MB.
It goes through the file once, chat by chat, and never holds more than one of them. For each chat it writes one
line into `chats.jsonl` and one short line about it to its output:

    {"chat": {"key", "source", "title", "created_at", "updated_at", "messages", "attachments", "at", "size"}}
    {"skipped": {"reason", "title"}}       reason: empty, big, broken, unknown, double, many
    {"error": "size"}                      or zip, disk, read, memory: nothing is taken over
    {"progress": 0.4}
    {"end": {"others": n, "names": […]}}   other files in the archive, never opened

`key` is the id the chat gets in Studio: always the same for the same chat, so importing twice does not double.

What becomes of a chat: questions and answers as text, in their order. Pictures and files are not in it, their
names are ("[Attached: …]"). Hidden messages, tool steps and thoughts of the model are left out; documents
the model wrote beside the chat (canvas, artifacts) come along in the answer.
"""

from __future__ import annotations

import codecs
import errno
import hashlib
import json
import os
import re
import shutil
import sys
import zipfile
import zlib
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from . import platform_support

ID = re.compile(r"[a-f0-9]{16,32}")
BLOCK = 1024 * 1024
CHAT_CHARS = 64 * 1024 * 1024  # one chat in the export, with everything Studio leaves out
TEXT_CHARS = 8 * 1024 * 1024  # what is left of it
MESSAGES_MAX = 50_000  # in one chat: every message costs the server memory, however short it is
CHATS_MAX = 50_000
ALL_MESSAGES_MAX = 2_000_000
ALL_BYTES = 4 * 1024**3  # of all chats together, as large as a file may be
ENTRIES_MAX = 400_000
NAMES_MAX = 5
MEMORY = 3 * 1024**3  # of this process
FREE_BYTES = 500 * 1024**2  # must stay free on the drive
LOOK_BYTES = 16 * 1024**2  # after so much written, look at the free space again: a small .zip can hold many gigabytes
TITLE_MAX = 120

_CONVERSATIONS = re.compile(r"conversations(?:[-_]\d+)?\.json", re.I)
_OWN_CHAT = re.compile(r"(?:^|/)chats/[0-9a-f]{16,32}\.(?:json|md)$")  # export.py
# belong to an export and hold no chats
_NO_CHATS = re.compile(r"(?:users?|projects|memories|message_feedback|shared_conversations|model_comparisons|cloudfree-backup|"
                       r"export_manifest|user_settings)\.json|(?:readme|liesmich|license)(?:\.\w+)?", re.I)

Chat = dict[str, Any]


class Skip(Exception):
    """This chat cannot be taken over. `reason`: see the head of the file."""

    def __init__(self, reason: str, title: str = "") -> None:
        super().__init__(reason)
        self.reason, self.title = reason, title


# ---- Small helpers -----------------------------------------------------------------------------
def when(value: Any) -> str | None:
    """A time of any export as Studio stores it (UTC with milliseconds)."""
    try:
        if isinstance(value, bool) or value in (None, "", 0):
            return None
        if isinstance(value, (int, float)):
            moment = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
        else:
            text = str(value).strip()
            if re.fullmatch(r"\d{9,13}(?:\.\d+)?", text):
                return when(float(text))
            moment = datetime.fromisoformat(text)
            moment = moment.astimezone(UTC)  # without a zone: the time of this computer
    except (ValueError, OverflowError, OSError):
        return None
    if not 1990 <= moment.year <= 2200:
        return None
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def line(value: Any, most: int = TITLE_MAX) -> str:
    text = " ".join(str(value).split()) if isinstance(value, (str, int, float)) else ""
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


def key_of(source: str, name: Any) -> str:
    return hashlib.sha256(f"{source}:{name}".encode()).hexdigest()[:32]


class TooMuch(Exception):
    """The chats of this file are larger together than ALL_BYTES."""


class Talk:
    """Collects the messages of one chat. Several in a row from the same side become one: between two parts of an
    answer stood the steps of a tool, and a chat model expects question and answer in turn."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []  # "content" is a list of texts until `chat`
        self.size = 0
        self.attached = 0

    def room(self, size: int) -> None:
        """Before a text is built that may be much longer than what stands in the file."""
        if self.size + size > TEXT_CHARS:
            raise Skip("big")

    def add(self, role: str, text: str, at: Any = None, model: Any = None, names: list[str] | None = None) -> None:
        text = text.replace("\r\n", "\n").replace("\x00", "").strip()
        names = [n for n in (line(n, 200) for n in names or []) if n]
        if not text and not names:
            return
        self.size += len(text) + sum(map(len, names)) + 2 * (1 + len(names))
        self.room(0)
        self.attached += len(names)
        last = self.messages[-1] if self.messages else None
        if last is None or last["role"] != role:
            if len(self.messages) >= MESSAGES_MAX:
                raise Skip("big")
            last = {"role": role, "content": [], "created_at": when(at), "attached": []}
            self.messages.append(last)
        if text:
            last["content"].append(text)
        last["attached"] += names
        if role == "assistant" and line(model, 80):
            last["model"] = line(model, 80)

    def chat(self, source: str, key: str, title: Any, created: Any, updated: Any) -> Chat:
        if not self.messages:
            raise Skip("empty", line(title))
        for m in self.messages:
            m["content"] = "\n\n".join(m["content"])
        times = [m["created_at"] for m in self.messages if m["created_at"]]
        first = when(created) or (times[0] if times else None) or when(updated)
        last = when(updated) or (times[-1] if times else None) or first
        return {"key": key, "source": source, "title": line(title), "created_at": first, "updated_at": max(filter(None, (first, last)), default=None),
                "messages": self.messages, "attachments": self.attached}


# ---- ChatGPT -----------------------------------------------------------------------------------
_MARK = re.compile("\ue200[^\ue201]*\ue201|[\ue000-\uf8ff]|【\\d+(?::\\d+)?†[^】\n]*】")


def _links(text: str, meta: dict[str, Any], talk: Talk) -> str:
    """Marks of sources become links where the export names the address, and go away where it does not."""
    for ref in meta.get("content_references") or []:
        mark = ref.get("matched_text") if isinstance(ref, dict) else None
        if not isinstance(mark, str) or not mark.strip() or mark not in text:
            continue
        shown = ref.get("alt") if isinstance(ref.get("alt"), str) else ""
        if not shown:
            items = [i for i in ref.get("items") or [ref] if isinstance(i, dict) and str(i.get("url") or "").startswith(("http://", "https://"))]
            shown = " ".join(f"([{line(i.get('title') or i.get('attribution') or i['url'], 80)}]({i['url']}))" for i in items[:3])
        talk.room(len(text) + text.count(mark) * (len(shown) - len(mark)))
        text = text.replace(mark, shown)
    return re.sub(r"[ \t]+([.,;:!?])(?=\s|$)", r"\1", _MARK.sub("", text)) if _MARK.search(text) else text


def _canvas(raw: str) -> str:
    """A document the model wrote beside the chat."""
    try:
        doc = json.loads(raw)
    except ValueError:
        return ""
    if not isinstance(doc, dict) or not isinstance(doc.get("content"), str):
        return ""
    kind = str(doc.get("type") or "")
    name = line(doc.get("name"), 80)
    return (f"**{name}**\n\n" if name else "") + (fenced(doc["content"], kind.partition("/")[2]) if kind.startswith("code") else doc["content"])


def fenced(code: str, language: str = "") -> str:
    fence = "`" * max(3, max((len(m) for m in re.findall(r"`+", code)), default=0) + 1)
    return f"{fence}{language if re.fullmatch(r'[\w+#-]{1,20}', language) else ''}\n{code.rstrip()}\n{fence}"


def chatgpt(data: dict[str, Any]) -> Chat:
    mapping = data["mapping"]
    node = data.get("current_node")
    if node not in mapping:
        # the newest message nobody answered
        def born(key: str) -> float:
            at = ((mapping[key] or {}).get("message") or {}).get("create_time")
            return float(at) if isinstance(at, (int, float)) else 0.0

        ends = [k for k, n in mapping.items() if isinstance(n, dict) and not n.get("children")]
        node = max(ends, key=born, default=None)
    path: list[dict[str, Any]] = []
    seen: set[str] = set()
    while isinstance(node, str) and node not in seen and isinstance(mapping.get(node), dict):
        seen.add(node)
        message = mapping[node].get("message")
        if isinstance(message, dict):
            path.append(message)
        node = mapping[node].get("parent")
    talk = Talk()
    for m in reversed(path):
        author = m.get("author") if isinstance(m.get("author"), dict) else {}
        role, meta = author.get("role"), m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        content = m.get("content") if isinstance(m.get("content"), dict) else {}
        kind = content.get("content_type")
        if meta.get("is_visually_hidden_from_conversation") or role not in ("user", "assistant", "tool"):
            continue
        parts = content.get("parts") if isinstance(content.get("parts"), list) else []
        names = [a.get("name") or "" for a in meta.get("attachments") or [] if isinstance(a, dict)]
        pictures = sum(isinstance(p, dict) and p.get("content_type") == "image_asset_pointer" for p in parts)
        if role == "tool":
            if pictures:  # drawn for this answer
                talk.add("assistant", "", m.get("create_time"), names=["image"] * pictures)
            continue
        if role == "assistant" and str(m.get("recipient") or "all") != "all":
            if str(m["recipient"]).startswith("canmore.create"):
                raw = content.get("text") or "".join(p for p in parts if isinstance(p, str))
                talk.add("assistant", _canvas(str(raw)), m.get("create_time"), meta.get("model_slug"))
            continue
        if kind not in ("text", "multimodal_text", "code"):
            continue  # thoughts, custom instructions, pages a tool read
        texts = [p for p in parts if isinstance(p, str)] or ([content["text"]] if isinstance(content.get("text"), str) else [])
        texts += [str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("content_type") == "audio_transcription"]
        text = "\n\n".join(t for t in texts if t.strip())
        if kind == "code" and text.strip():
            text = fenced(text, str(content.get("language") or "").replace("unknown", ""))
        names += ["image"] * max(0, pictures - len(names))
        talk.add(role, _links(text, meta, talk), m.get("create_time"), meta.get("model_slug") or data.get("default_model_slug"), names)
    name = data.get("conversation_id") or data.get("id") or f"{data.get('create_time')}:{data.get('title')}"
    return talk.chat("chatgpt", key_of("chatgpt", name), data.get("title"), data.get("create_time"), data.get("update_time"))


# ---- Claude ------------------------------------------------------------------------------------
_ARTIFACT = re.compile(r"<antArtifact\b([^>]*)>(.*?)</antArtifact>", re.S)
_THINKING = re.compile(r"<antThinking>.*?</antThinking>\s*", re.S)


def _artifact(title: Any, kind: Any, language: Any, content: str) -> str:
    head = f"**{line(title, 80)}**\n\n" if line(title) else ""
    kind = str(kind or "")
    if kind in ("text/markdown", ""):
        return head + content
    language = str(language or {"text/html": "html", "image/svg+xml": "svg", "application/vnd.ant.mermaid": "mermaid",
                                "application/vnd.ant.react": "tsx"}.get(kind, ""))
    return head + fenced(content, language)


def claude(data: dict[str, Any]) -> Chat:
    talk = Talk()
    written: dict[str, dict[str, Any]] = {}
    for m in data["chat_messages"]:
        if not isinstance(m, dict):
            continue
        role = {"human": "user", "assistant": "assistant"}.get(str(m.get("sender")))
        if role is None:
            continue
        texts: list[str] = []
        size = 0
        parts = m.get("content") if isinstance(m.get("content"), list) else []
        for part in parts:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
            elif part.get("type") == "tool_use" and part.get("name") == "artifacts" and isinstance(part.get("input"), dict):
                call = part["input"]
                doc = written.setdefault(str(call.get("id")), {"content": ""})
                doc.update({k: call[k] for k in ("title", "type", "language") if call.get(k)})
                if isinstance(call.get("content"), str):
                    doc["content"] = call["content"]
                elif isinstance(call.get("old_str"), str) and isinstance(call.get("new_str"), str):
                    doc["content"] = doc["content"].replace(call["old_str"], call["new_str"], 1)
                if doc["content"]:
                    size += len(doc["content"])  # each change shows the whole document again
                    talk.room(size)
                    texts.append(_artifact(doc.get("title"), doc.get("type"), doc.get("language"), doc["content"]))
        if not any(t.strip() for t in texts) and isinstance(m.get("text"), str):
            texts = [m["text"]]
        text = _THINKING.sub("", "\n\n".join(t.strip() for t in texts if t.strip()))

        def old(found: re.Match[str]) -> str:
            attrs = dict(re.findall(r'(\w+)="([^"]*)"', found[1]))
            return _artifact(attrs.get("title"), attrs.get("type"), attrs.get("language"), found[2].strip("\n"))

        names = [str(f.get("file_name") or "") for key in ("attachments", "files") for f in m.get(key) or [] if isinstance(f, dict)]
        talk.add(role, _ARTIFACT.sub(old, text), m.get("created_at"), None, list(dict.fromkeys(names)))
    name = data.get("uuid") or f"{data.get('created_at')}:{data.get('name')}"
    return talk.chat("claude", key_of("claude", name), data.get("name"), data.get("created_at"), data.get("updated_at"))


# ---- Studio and simple JSON --------------------------------------------------------------------
_ROLES = {"user": "user", "human": "user", "me": "user", "you": "user", "assistant": "assistant", "ai": "assistant", "bot": "assistant",
          "model": "assistant", "gpt": "assistant", "chatbot": "assistant"}


def simple(data: dict[str, Any], fallback: str = "") -> Chat:
    """{"title", "messages": [{"role", "content", "created_at"}]}, as Studio and many other programs write it."""
    talk = Talk()
    studio = "auto_title" in data and bool(ID.fullmatch(str(data.get("id"))))
    for m in data["messages"]:
        if not isinstance(m, dict):
            continue
        role = _ROLES.get(str(m.get("role") or m.get("from") or m.get("sender") or "").lower())
        content = m.get("content", m.get("text", m.get("value")))
        names = [str(d.get("name") or "") for key in ("documents", "images", "attachments", "files") for d in m.get(key) or [] if isinstance(d, dict)]
        if isinstance(content, dict):
            content = content.get("text") or content.get("parts")
        if isinstance(content, list):
            content = "\n\n".join(p if isinstance(p, str) else str(p.get("text") or "") for p in content if isinstance(p, (str, dict)))
        if role is None or not isinstance(content, (str, type(None))):
            continue
        stats = m.get("stats") if isinstance(m.get("stats"), dict) else {}
        talk.add(role, content or "", m.get("created_at") or m.get("create_time") or m.get("timestamp"), stats.get("model") or m.get("model"), names)
    created, updated = (data.get(f"{k}_at") or data.get(f"{k}_time") for k in ("created", "updated"))
    title = data.get("title") or data.get("name")
    if studio:
        return talk.chat("studio", data["id"], title, created, updated)
    chat = talk.chat("file", "", title or fallback, created, updated)
    chat["key"] = key_of("file", data.get("id") or json.dumps([chat["title"], chat["created_at"], chat["messages"][0]["content"]]))
    return chat


def convert(data: Any, fallback: str = "") -> Chat:
    if isinstance(data, dict):
        try:
            if isinstance(data.get("mapping"), dict):
                return chatgpt(data)
            if isinstance(data.get("chat_messages"), list):
                return claude(data)
            if isinstance(data.get("messages"), list):
                return simple(data, fallback)
        except Skip as skip:
            skip.title = skip.title or line(data.get("title") or data.get("name") or fallback)
            raise
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
            raise Skip("broken", line(data.get("title") or data.get("name") or fallback)) from exc
    raise Skip("unknown", fallback)


# ---- Markdown ----------------------------------------------------------------------------------
_YOU = {"you", "du", "user", "nutzer", "human", "me", "ich", "frage", "question", "prompt"}
_MODEL = {"answer", "antwort", "assistant", "assistent", "ai", "ki", "bot", "chatgpt", "claude", "gemini", "copilot", "model", "modell",
          "response", "mistral", "le chat", "perplexity", "deepseek", "grok"}
_NO_NAME = {"answer", "antwort", "assistant", "assistent"}
# The heading of a message in the files of Studio: "## You · Dec 31, 2026, 2:24 PM", "## Du · 31.12.2026, 14:24" and as
# versions up to 4.0 wrote the time: "2026-12-31T13:24:05.123Z", "12/31/2026, 02:24 PM"
_OWN = re.compile(r"(?P<level>#{1,6})\s+(?P<name>.+?)\s+·\s+(?P<time>\d{4}-\d\d-\d\d[T ][\d:.]+(?:Z|[+-]\d\d:?\d\d)?|\d\d?\.\d\d?\.\d{4}, \d\d?:\d\d|"
                  r"(?:[A-Z][a-z][a-z] \d\d?, |\d\d?/\d\d?/)\d{4}, \d\d?:\d\d\s[AP]M)\s*")
_FORMS = ("%d.%m.%Y, %H:%M", "%b %d, %Y, %I:%M %p", "%m/%d/%Y, %I:%M %p")
_PERSONA = re.compile(r"_(?:Persona|Rolle): .*_")

Speaker = tuple[str, str | None, str | None]  # role, model, time


def _own_speaker(heading: re.Match[str]) -> Speaker:
    name, at = heading["name"], " ".join(heading["time"].split())
    for form in _FORMS:
        try:
            at = datetime.strptime(at, form).isoformat()  # the time of this computer, see `when`
            break
        except ValueError:
            continue
    known = name.lower()
    return ("user", None, at) if known in _YOU else ("assistant", None if known in _NO_NAME else name, at)


def _speaker(text: str) -> Speaker | None:
    """When a heading or a bold word names who speaks: "## You", "**ChatGPT:**"."""
    plain = re.sub(r"[*_:#]", "", text).strip()
    known = re.sub(r"^\W+", "", plain).lower()  # "🧑 You"
    if known in _YOU:
        return "user", None, None
    return ("assistant", None if known in _NO_NAME else plain, None) if known in _MODEL else None


def markdown(text: str, fallback: str = "", day: str | None = None) -> Chat:
    """A chat as Markdown: Studio's own export, or any text where headings or bold names say who speaks.

    In a file of Studio only the headings with a time separate the messages, so an answer may contain anything,
    also "**Question:**" or a code block that was never closed. Messages from before Studio noted times come first."""
    talk = Talk()
    title, head = "", []
    role: Speaker | None = None
    body: list[str] = []
    fence = ""

    def close() -> None:
        nonlocal body
        if role is not None:
            talk.add(role[0], "\n".join([*head, *body]), role[2], role[1])
            head.clear()
        elif any(row.strip() for row in body):
            head.extend([*body, ""])  # before the first speaker: the summary of an earlier chat
        body = []

    rows = text.replace("\r\n", "\n").split("\n")
    own = {at: found for at, row in enumerate(rows) if (found := _OWN.fullmatch(row))}
    level = next((found["level"] for found in own.values() if found["name"].lower() in _YOU), None)  # None: dates in any other text
    own = {at: found for at, found in own.items() if found["level"] == level}
    start = min(own, default=len(rows))
    for at, row in enumerate(rows):
        if at >= start:
            if at in own:
                close()
                role = _own_speaker(own[at])
            else:
                body.append(row)
            continue
        if own and role is None and _PERSONA.fullmatch(row):
            continue
        mark = re.match(r"\s{0,3}(`{3,}|~{3,})", row)
        if fence:
            if mark and mark[1].startswith(fence) and not row.strip(" `~"):
                fence = ""
        elif mark:
            fence = mark[1]
        else:
            heading = re.fullmatch(r"(#{1,6})\s+(.+?)(?:\s+#+)?\s*", row)
            bold = re.fullmatch(r"\s*(?:\*\*|__)([^*_]{1,40}?):?(?:\*\*|__)\s*:?\s*(.*)", row)
            found = _speaker(heading[2]) if heading else _speaker(bold[1]) if bold else None
            if found:
                close()
                role, body = found, [bold[2]] if bold and not heading else []
                continue
            if heading and role is None and not title and len(heading[1]) == 1:
                title = heading[2]
                continue
        body.append(row)
    close()
    if not talk.messages:
        raise Skip("unknown", fallback)
    chat = talk.chat("file", "", title or fallback, None, None)
    chat["created_at"] = chat["created_at"] or day
    chat["updated_at"] = chat["updated_at"] or day
    chat["key"] = key_of("file", json.dumps([chat["title"], chat["messages"][0]["created_at"], chat["messages"][0]["content"]]))
    return chat


# ---- Reading a big file ------------------------------------------------------------------------
_DECODER = json.JSONDecoder()
_SIGNS = re.compile(r'["\\{}\[\]]')


class Feed:
    """The text of a file piece by piece."""

    def __init__(self, file: IO[bytes], report: Callable[[int], None]) -> None:
        self.file, self.report = file, report
        self.decode = codecs.getincrementaldecoder("utf-8-sig")("replace").decode
        self.text, self.at, self.ended = "", 0, False

    def more(self, size: int = 0) -> bool:
        if self.ended:
            return False
        data = self.file.read(size or BLOCK)
        self.ended = not data
        self.text = self.text[self.at:] + self.decode(data, self.ended)
        self.at = 0
        self.report(len(data))
        return bool(data)

    def sign(self) -> str:
        """The next character that is no space, without taking it. "" at the end."""
        while True:
            while self.at < len(self.text):
                if not self.text[self.at].isspace():
                    return self.text[self.at]
                self.at += 1
            if not self.more():
                return ""

    def value(self) -> Any:
        """The JSON value that starts here. Skip("big") goes past one that is too long, Skip("broken") ends the file."""
        while True:
            try:
                data, end = _DECODER.raw_decode(self.text, self.at)
                if end < len(self.text) or self.ended:
                    self.at = end
                    return data
            except RecursionError as exc:
                self._past()
                raise Skip("broken") from exc
            except ValueError as exc:
                if self.ended:
                    self.at = len(self.text)
                    raise Skip("broken") from exc
            size = len(self.text) - self.at
            if size > CHAT_CHARS:
                self._past()
                raise Skip("big")
            # twice as much each time: a long chat is not read again for every block
            self.more(max(BLOCK, min(size, CHAT_CHARS - size)))

    def _past(self) -> None:
        depth, quoted = 0, False
        while True:
            skip = -1
            for found in _SIGNS.finditer(self.text, self.at):
                sign, at = found[0], found.start()
                if at == skip:
                    continue
                if sign == "\\":
                    skip = at + 1
                elif sign == '"':
                    quoted = not quoted
                elif not quoted:
                    depth += 1 if sign in "{[" else -1
                    if depth <= 0:
                        self.at = at + 1
                        return
            # a backslash at the very end belongs to the next character
            self.at = len(self.text) - 1 if skip == len(self.text) else len(self.text)
            if not self.more():
                return


def values(feed: Feed) -> Iterator[Any]:
    """The chats of a JSON file: the entries of the list it is or holds, or the one chat it is. Skip is yielded, not raised."""
    if feed.sign() != "[":
        try:
            data = feed.value()
        except Skip as skip:
            yield skip
            return
        if isinstance(data, dict):
            for key in ("conversations", "chats", "data", "items"):
                if isinstance(data.get(key), list):
                    yield from data[key]
                    return
        yield data
        return
    feed.at += 1
    while True:
        sign = feed.sign()
        if sign in ("]", ""):
            if not sign:
                yield Skip("broken")  # cut off while it was downloaded
            return
        if sign == ",":
            feed.at += 1
            continue
        try:
            yield feed.value()
        except Skip as skip:
            yield skip
            if skip.reason == "broken" and feed.ended and feed.at >= len(feed.text):
                return


# ---- The process -------------------------------------------------------------------------------
class Work:
    def __init__(self, folder: Path, total: int, say: Callable[[dict[str, Any]], None]) -> None:
        self.folder, self.looked = folder, 0
        self.out = (folder / "chats.jsonl").open("wb")
        self.total, self.say = max(total, 1), say
        self.read = self.said = 0
        self.keys: set[str] = set()
        self.messages = 0
        self.others = 0
        self.names: list[str] = []

    def progress(self, size: int) -> None:
        self.read += size
        if self.read - self.said > self.total / 100:
            self.said = self.read
            self.say({"progress": round(min(self.read / self.total, 1), 3)})

    def take(self, data: Any, fallback: str, make: Callable[..., Chat] = convert, **more: Any) -> None:
        try:
            if isinstance(data, Skip):
                raise data
            chat = make(data, fallback, **more)
            if chat["key"] in self.keys:
                raise Skip("double", chat["title"])
            if len(self.keys) >= CHATS_MAX or self.messages + len(chat["messages"]) > ALL_MESSAGES_MAX:
                raise Skip("many", chat["title"])
        except Skip as skip:
            self.say({"skipped": {"reason": skip.reason, "title": skip.title}})
            return
        self.keys.add(chat["key"])
        self.messages += len(chat["messages"])
        row = json.dumps(chat, ensure_ascii=False).encode("utf-8", "replace") + b"\n"
        at = self.out.tell()
        if at + len(row) > ALL_BYTES:
            raise TooMuch
        if at + len(row) - self.looked > LOOK_BYTES:
            self.looked = at
            if shutil.disk_usage(self.folder).free < FREE_BYTES + len(row):
                raise OSError(errno.ENOSPC, "FREE_BYTES")
        self.out.write(row)
        self.say({"chat": {**{k: chat[k] for k in ("key", "source", "title", "created_at", "updated_at", "attachments")},
                           "title": chat["title"] or line(next((m["content"] for m in chat["messages"] if m["content"]), ""), 80),
                           "messages": len(chat["messages"]), "at": at, "size": len(row)}})

    def json(self, file: IO[bytes], fallback: str) -> None:
        for data in values(Feed(file, self.progress)):
            self.take(data, fallback)

    def text(self, file: IO[bytes], fallback: str, day: str | None) -> None:
        raw = file.read(TEXT_CHARS + 1)
        self.progress(len(raw))
        self.take(Skip("big", fallback) if len(raw) > TEXT_CHARS else raw.decode("utf-8-sig", "replace"), fallback, markdown, day=day)

    def archive(self, path: Path) -> None:
        with zipfile.ZipFile(path) as archive:
            entries = [e for e in archive.infolist() if not e.is_dir()]
            if len(entries) > ENTRIES_MAX:
                raise zipfile.BadZipFile
            files = [e for e in entries if "__MACOSX" not in e.filename and not e.filename.rpartition("/")[2].startswith(".")]
            base = {id(e): e.filename.rpartition("/")[2] for e in files}
            own = [e for e in files if _OWN_CHAT.search(e.filename)]
            # Whatever else Studio's own archive holds was sent in a chat, or it describes a picture or a clip
            looked = own if any(e.filename.endswith(".json") for e in own) else files
            chosen = [e for e in looked if _CONVERSATIONS.fullmatch(base[id(e)])]
            if not chosen:
                jsons = {e.filename.lower().removesuffix(".json") for e in looked if e.filename.lower().endswith(".json")}
                chosen = [e for e in looked if not _NO_CHATS.fullmatch(base[id(e)]) and (
                    e.filename.lower().endswith(".json") and not re.search(r"(?:^|/)(?:images|bilder)/", e.filename)
                    or e.filename.lower().endswith((".md", ".markdown")) and e.filename.lower().rpartition(".")[0] not in jsons)]
            left = [e for e in files if e not in chosen]
            self.others = len(left)
            self.names = [line(base[id(e)], 80) for e in left[:NAMES_MAX]]
            self.total = max(1, sum(e.file_size for e in chosen))
            for entry in sorted(chosen, key=lambda e: [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", e.filename)]):
                stem = base[id(entry)].rpartition(".")[0]
                try:
                    with archive.open(entry) as file:
                        if entry.filename.lower().endswith(".json"):
                            self.json(file, "" if _CONVERSATIONS.fullmatch(base[id(entry)]) else stem)
                        else:
                            self.text(file, stem, when(datetime(*entry.date_time).isoformat()) if entry.date_time[0] > 1980 else None)
                except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, ValueError):
                    self.say({"skipped": {"reason": "broken", "title": stem}})  # damaged, or with a password


def scan(path: Path, name: str, folder: Path, say: Callable[[dict[str, Any]], None]) -> None:
    """Reads the file at `path` (called `name`) and writes `folder`/chats.jsonl."""
    work = Work(folder, path.stat().st_size, say)
    with work.out:
        with path.open("rb") as file:
            start = file.read(4)
        stem = name.rpartition(".")[0] or name
        if start[:2] == b"PK":
            work.archive(path)
        elif name.lower().endswith((".md", ".markdown", ".txt")):
            with path.open("rb") as file:
                work.text(file, stem, when(datetime.now(UTC).isoformat()))
        else:
            with path.open("rb") as file:
                work.json(file, stem)
    say({"end": {"others": work.others, "names": work.names}})


def _main(argv: list[str]) -> int:
    platform_support.limit_self(int(argv[4]), MEMORY)
    out = sys.stdout

    def say(row: dict[str, Any]) -> None:
        out.write(json.dumps(row, ensure_ascii=True) + "\n")
        if "chat" not in row:
            out.flush()

    try:
        scan(Path(argv[1]), argv[2], Path(argv[3]), say)
    except zipfile.BadZipFile:
        say({"error": "zip"})
    except OSError as exc:
        say({"error": "disk" if exc.errno == errno.ENOSPC else "read"})
    except TooMuch:
        say({"error": "size"})
    except MemoryError:
        say({"error": "memory"})
    out.flush()
    os._exit(0)  # nothing to tidy up: large structures would take seconds


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
