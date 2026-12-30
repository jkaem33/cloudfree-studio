"""Projects: chats, images and an image style bundled; the context goes to Qwen automatically.

A project has a name, a context (what Qwen should know about the project) and optionally
an image style (English, appended to every image prompt of the project).

- **Assignment** is stored on the chat (`projekt_id` in the chat file) and on the image
  (`projekt_id` in its .json); jobs carry it as their origin (`jobs.ORIGIN_KEYS`) and pass it
  on to their image. A final, an edit or an upscaled image inherits the project of its
  source image.
- **Context for Qwen**: `ChatContext.build` adds context and style of a project chat to the
  system message (`context_text`, in the UI language). The prompt cache key changes with it.
  The prompt helper gets context and style of the project you start it from.
- **Style for images**: `with_style` appends the style to text, photo and refine jobs if it
  is not in the prompt yet. `prompt_raw` keeps the prompt as you typed it.
- **Folders of the project** (`folders`: ids of shared folders): a question in one of its chats that
  uses the knowledge searches only these (`search_folders`). `knowledge`: the message field starts
  with Knowledge on. An id whose folder is not shared any more stays in the list.
- **Notes** can belong to a project (`projekt_id` of the note, chat_context.py).
- **Deleting** removes only the project (it moves to `projekte-papierkorb.json` in the data
  folder). Chats and images stay and then belong to no project; its notes become general ones, or
  go with it if the person says so (`?notes=delete`).

Storage: `projekte.json` in the data folder (0600).

API: `GET /api/projekte` · `POST /api/projekte` {name, kontext?, stil?, folders?, knowledge?} ·
`GET/PATCH/DELETE /api/projekte/{id}` · `POST /api/projekte/zuordnen` {projekt_id|null, chat_ids?,
image_ids?}.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import i18n
from .i18n import msg
from .knowledge import ID_RE as FOLDER_RE, MAX_FOLDERS
from .storage import filled, fitting, load_or_set_aside, now_iso, write_json

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio

log = logging.getLogger("studio.projects")

ID_RE = re.compile(r"^p-[0-9a-f]{10}$")

i18n.register({
    # Project context for Qwen (system message of a project chat, prompt helper)
    "prompt.project.chat": {"en": "This chat belongs to the project “{name}”.", "de": "Dieser Chat gehört zum Projekt „{name}“."},
    "prompt.project.chat_more": {
        "en": "This chat belongs to the project “{name}”. What you should know about it:",
        "de": "Dieser Chat gehört zum Projekt „{name}“. Was du darüber wissen sollst:",
    },
    "prompt.project.chat_style": {
        "en": "Image style of the project (for image prompts, in English): {style}",
        "de": "Bildstil des Projekts (für Bild-Prompts, englisch): {style}",
    },
    "prompt.project.helper": {"en": "Project “{name}”.", "de": "Projekt „{name}“."},
    "prompt.project.helper_background": {"en": "Background: {text}", "de": "Hintergrund: {text}"},
    "prompt.project.helper_style": {
        "en": "Image style of the project (work it into the prompt): {style}",
        "de": "Bildstil des Projekts (in den Prompt einarbeiten): {style}",
    },
    # Errors (HTTP details)
    "projects.name_needed": {"en": "Give the project a name.", "de": "Gib dem Projekt einen Namen."},
    "projects.name_too_long": {
        "en": "The name is too long (at most {max} characters).",
        "de": "Der Name ist zu lang (höchstens {max} Zeichen).",
    },
    "projects.context_too_long": {
        "en": "The context is too long (at most {max} characters).",
        "de": "Der Kontext ist zu lang (höchstens {max} Zeichen).",
    },
    "projects.style_too_long": {
        "en": "The image style is too long (at most {max} characters).",
        "de": "Der Bildstil ist zu lang (höchstens {max} Zeichen).",
    },
    "projects.too_many": {"en": "At most {max} projects. Delete an old one.", "de": "Höchstens {max} Projekte. Lösch ein altes."},
    "projects.name_taken": {"en": "A project “{name}” already exists.", "de": "Ein Projekt „{name}“ gibt es schon."},
    "projects.not_found": {"en": "This project does not exist (anymore).", "de": "Dieses Projekt gibt es nicht (mehr)."},
    "projects.nothing_to_assign": {"en": "Nothing to assign.", "de": "Nichts zum Zuordnen."},
    "projects.none_found": {
        "en": "None of these chats and none of these images exist (yet).",
        "de": "Keinen dieser Chats und keines dieser Bilder gibt es (noch).",
    },
    "projects.nothing_to_change": {"en": "Nothing to change.", "de": "Nichts zu ändern."},
})
NAME_MAX = 60
KONTEXT_MAX = 4000
STIL_MAX = 300
MAX_PROJEKTE = 100
MAX_ZUORDNEN = 500
# Assign in small batches on the event loop (see Projekte.assign)
ASSIGN_CHUNK = 25
# Jobs whose prompt gets the project style (edit/retouch are instructions)
STYLE_ARTS = ("text", "vorlage", "verfeinern")


class ProjektError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _line(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _block(text: Any, limit: int) -> str:
    """Multi-line text: keep the lines, trim the edges and runs of empty lines."""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    raw = re.sub(r"\n{3,}", "\n\n", raw)
    return raw[:limit]


def _folder_ids(value: Any) -> list[str]:
    """Ids of shared folders without doubles; whatever else is in the list (a file changed by hand) stays out."""
    return list(dict.fromkeys(f for f in value if isinstance(f, str) and FOLDER_RE.match(f))) if isinstance(value, list) else []


def with_style(prompt: str, stil: str | None) -> str:
    """Append the project's image style if it is not in the prompt yet."""
    prompt = str(prompt or "").strip()
    stil = str(stil or "").strip()
    if not stil or stil.casefold() in prompt.casefold():
        return prompt
    return f"{prompt.rstrip('. ')}. {stil}"


def context_text(projekt: dict[str, Any] | None, lang: str | None = None) -> str:
    """Section for Qwen's system message (empty if the project adds nothing), in `lang`."""
    if not projekt:
        return ""
    kontext = str(projekt.get("kontext") or "").strip()
    stil = str(projekt.get("stil") or "").strip()
    name = projekt.get("name")
    if not kontext and not stil:
        return msg("prompt.project.chat", lang, name=name)
    parts = [msg("prompt.project.chat_more", lang, name=name)]
    if kontext:
        parts.append(kontext)
    if stil:
        parts.append(msg("prompt.project.chat_style", lang, style=stil))
    return "\n".join(parts)


def helper_context(projekt: dict[str, Any] | None, lang: str | None = None) -> str:
    """Addition for the prompt helper: context and style of the project, short."""
    if not projekt:
        return ""
    lines = [msg("prompt.project.helper", lang, name=projekt.get("name"))]
    if projekt.get("kontext"):
        lines.append(msg("prompt.project.helper_background", lang, text=_line(projekt["kontext"], 800)))
    if projekt.get("stil"):
        lines.append(msg("prompt.project.helper_style", lang, style=str(projekt["stil"])))
    return "\n".join(lines)


_PROJECT = dict.fromkeys(("id", "name", "kontext", "stil", "created_at", "updated_at"), str)


class ProjektStore:
    def __init__(self, path: Path, broken_dir: Path) -> None:
        self.path = path
        self.trash_path = path.with_name(path.stem + "-papierkorb.json")
        self.broken_dir = broken_dir

    def _load(self, path: Path) -> list[Any]:
        """A damaged file moves aside, so that the next save does not replace what is in it."""
        data, aside = load_or_set_aside(path, lambda value: isinstance(value, list), self.broken_dir)
        if aside is not None:
            log.error("The projects file was damaged and moved to %s", aside.name)
        return data or []

    def list(self) -> list[dict[str, Any]]:
        try:
            return self._items()
        except OSError:
            return []

    def _items(self) -> list[dict[str, Any]]:
        """For a change: a file that cannot be read right now is an error, not an empty list to write back."""
        items = [filled(p, {"name": "?"}) for p in fitting(self._load(self.path), [_PROJECT]) if ID_RE.match(p.get("id") or "")]
        items.sort(key=lambda p: str(p.get("name") or "").casefold())
        return items

    def _write(self, items: list[dict[str, Any]]) -> None:
        write_json(self.path, items, mode=0o600)

    def get(self, projekt_id: str | None) -> dict[str, Any] | None:
        if not isinstance(projekt_id, str) or not ID_RE.match(projekt_id):
            return None
        return next((p for p in self.list() if p["id"] == projekt_id), None)

    def style(self, projekt_id: str | None) -> str | None:
        p = self.get(projekt_id)
        return (str(p.get("stil") or "").strip() or None) if p else None

    @staticmethod
    def check(data: dict[str, Any], partial: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "name" in data or not partial:
            name = _line(data.get("name"), NAME_MAX + 1)
            if not name:
                raise ProjektError(422, msg("projects.name_needed"))
            if len(name) > NAME_MAX:
                raise ProjektError(422, msg("projects.name_too_long", max=str(NAME_MAX)))
            out["name"] = name
        if "kontext" in data or not partial:
            kontext = _block(data.get("kontext"), KONTEXT_MAX + 1)
            if len(kontext) > KONTEXT_MAX:
                raise ProjektError(422, msg("projects.context_too_long", max=str(KONTEXT_MAX)))
            out["kontext"] = kontext
        if "stil" in data or not partial:
            stil = _line(data.get("stil"), STIL_MAX + 1)
            if len(stil) > STIL_MAX:
                raise ProjektError(422, msg("projects.style_too_long", max=str(STIL_MAX)))
            out["stil"] = stil
        if data.get("folders") is not None:
            out["folders"] = _folder_ids(data["folders"])[:MAX_FOLDERS]
        if data.get("knowledge") is not None:
            out["knowledge"] = bool(data["knowledge"])
        return out

    def _name_taken(self, items: list[dict[str, Any]], name: str, skip: str | None = None) -> bool:
        key = name.casefold()
        return any(p["id"] != skip and str(p.get("name") or "").casefold() == key for p in items)

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = self.check(data)
        items = self._items()
        if len(items) >= MAX_PROJEKTE:
            raise ProjektError(409, msg("projects.too_many", max=str(MAX_PROJEKTE)))
        if self._name_taken(items, fields["name"]):
            raise ProjektError(409, msg("projects.name_taken", name=fields["name"]))
        now = now_iso()
        projekt = {"id": "p-" + secrets.token_hex(5), **fields, "created_at": now, "updated_at": now}
        items.append(projekt)
        self._write(items)
        return projekt

    def update(self, projekt_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
        fields = self.check(data, partial=True)
        items = self._items()
        projekt = next((p for p in items if p["id"] == projekt_id), None)
        if projekt is None:
            return None
        if "name" in fields and self._name_taken(items, fields["name"], skip=projekt_id):
            raise ProjektError(409, msg("projects.name_taken", name=fields["name"]))
        projekt.update(fields)
        projekt["updated_at"] = now_iso()
        self._write(items)
        return projekt

    def delete(self, projekt_id: str) -> bool:
        items = self._items()
        projekt = next((p for p in items if p["id"] == projekt_id), None)
        if projekt is None:
            return False
        trash = self._load(self.trash_path)
        trash.append({**projekt, "deleted_at": now_iso()})
        write_json(self.trash_path, trash[-200:], mode=0o600)
        self._write([p for p in items if p["id"] != projekt_id])
        return True


# ---- API --------------------------------------------------------------------------
class ProjektIn(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX + 20)
    kontext: str = Field(default="", max_length=KONTEXT_MAX + 200)
    stil: str = Field(default="", max_length=STIL_MAX + 50)
    # Shared folders a question in this project searches (none: as chosen in the chat), Knowledge on from the start
    folders: list[str] = Field(default_factory=list, max_length=MAX_FOLDERS)
    knowledge: bool = False


class ProjektPatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX + 20)
    kontext: str | None = Field(default=None, max_length=KONTEXT_MAX + 200)
    stil: str | None = Field(default=None, max_length=STIL_MAX + 50)
    folders: list[str] | None = Field(default=None, max_length=MAX_FOLDERS)
    knowledge: bool | None = None


class ZuordnenIn(BaseModel):
    # null: take it out of the project
    projekt_id: str | None = Field(default=None, max_length=20)
    chat_ids: list[str] = Field(default_factory=list, max_length=MAX_ZUORDNEN)
    image_ids: list[str] = Field(default_factory=list, max_length=MAX_ZUORDNEN)


class Projekte:
    def __init__(self, studio: "Studio") -> None:
        self.studio = studio
        self.store = ProjektStore(studio.settings.data_path("projects"), studio.settings.broken_dir)
        # Qwen gets the context of a chat's project; image jobs get the style
        studio.context.project_for = self.for_chat
        studio.context.project_ids = lambda: {p["id"] for p in self.store.list()}
        studio.jobs.project_style = self.store.style

    def for_chat(self, chat: dict[str, Any] | None) -> dict[str, Any] | None:
        return self.store.get((chat or {}).get("projekt_id"))

    def search_folders(self, chat: dict[str, Any] | None, chosen: list[str] | None) -> list[str] | None:
        """Where a question of `chat` searches: only in the folders of its project if that has any, there in
        the ones the person chose. None: everywhere."""
        own = _folder_ids((self.for_chat(chat) or {}).get("folders"))
        return ([f for f in chosen or [] if f in own] or own) if own else chosen

    def check_id(self, projekt_id: str | None) -> str | None:
        """None stays None; an unknown id is an error (422)."""
        if not projekt_id:
            return None
        if self.store.get(projekt_id) is None:
            raise ProjektError(422, msg("projects.not_found"))
        return projekt_id

    def counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for chat in self.studio.chats.list():
            pid = chat.get("projekt_id")
            if pid:
                out.setdefault(pid, {"chats": 0, "bilder": 0})["chats"] += 1
        for pid, n in self.studio.images.project_counts().items():
            out.setdefault(pid, {"chats": 0, "bilder": 0})["bilder"] = n
        return out

    def view(self, projekt: dict[str, Any], counts: dict[str, dict[str, int]] | None = None) -> dict[str, Any]:
        c = (counts if counts is not None else self.counts()).get(projekt["id"], {})
        return {**projekt, "folders": _folder_ids(projekt.get("folders")), "knowledge": projekt.get("knowledge") is True,
                "chats": int(c.get("chats") or 0), "bilder": int(c.get("bilder") or 0)}

    async def assign(self, projekt_id: str | None, chat_ids: list[str], image_ids: list[str]) -> dict[str, Any]:
        """Assign chats and images to a project (None: take them out of the project).

        Runs on the event loop, not in a thread: a running answer also writes chat files
        (update_message), and ChatStore.patch reads and writes the whole file. In small
        batches, so that answers and events keep running in between."""
        chats_done = []
        for n, chat_id in enumerate(dict.fromkeys(chat_ids)):
            if n and n % ASSIGN_CHUNK == 0:
                await asyncio.sleep(0)
            if self.studio.chats.get(chat_id) is None:
                continue
            if self.studio.chats.patch(chat_id, {"projekt_id": projekt_id}) is not None:
                chats_done.append(chat_id)
        images: list[dict[str, Any]] = []
        ids = list(dict.fromkeys(image_ids))
        for i in range(0, len(ids), ASSIGN_CHUNK):
            if i:
                await asyncio.sleep(0)
            images.extend(self.studio.images.set_project(ids[i:i + ASSIGN_CHUNK], projekt_id))
        return {"chats": chats_done, "images": images}


def register(app: FastAPI, studio: "Studio") -> None:
    projekte: Projekte = studio.projekte

    @app.exception_handler(ProjektError)
    async def projekt_error(_request, exc: ProjektError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    def get_or_404(projekt_id: str) -> dict[str, Any]:
        projekt = projekte.store.get(projekt_id)
        if projekt is None:
            raise HTTPException(404, msg("projects.not_found"))
        return projekt

    def changed(projekt_id: str) -> None:
        studio.bus.publish("projekt", {"id": projekt_id})

    @app.get("/api/projekte")
    async def list_projekte():
        counts = await asyncio.to_thread(projekte.counts)
        return {"projekte": [projekte.view(p, counts) for p in projekte.store.list()]}

    @app.post("/api/projekte", status_code=201)
    async def create_projekt(body: ProjektIn):
        projekt = projekte.store.create(body.model_dump())
        changed(projekt["id"])
        return projekte.view(projekt, {})

    @app.post("/api/projekte/zuordnen")
    async def assign_projekt(body: ZuordnenIn):
        pid = projekte.check_id(body.projekt_id)
        if not body.chat_ids and not body.image_ids:
            raise HTTPException(422, msg("projects.nothing_to_assign"))
        result = await projekte.assign(pid, body.chat_ids, body.image_ids)
        if not result["chats"] and not result["images"]:
            raise HTTPException(404, msg("projects.none_found"))
        for image in result["images"]:
            studio.bus.publish("image_changed", image)
        for chat_id in result["chats"]:
            studio.bus.publish("chat", {"id": chat_id, "projekt_id": pid})
        changed(pid or "")
        return {"projekt_id": pid, "chats": result["chats"], "images": [i["id"] for i in result["images"]]}

    @app.get("/api/projekte/{projekt_id}")
    async def get_projekt(projekt_id: str):
        projekt = get_or_404(projekt_id)
        counts = await asyncio.to_thread(projekte.counts)
        return projekte.view(projekt, counts)

    @app.patch("/api/projekte/{projekt_id}")
    async def patch_projekt(projekt_id: str, body: ProjektPatchIn):
        get_or_404(projekt_id)
        data = {k: getattr(body, k) for k in body.model_fields_set if getattr(body, k) is not None}
        if not data:
            raise HTTPException(422, msg("projects.nothing_to_change"))
        projekt = projekte.store.update(projekt_id, data)
        if projekt is None:
            raise HTTPException(404, msg("projects.not_found"))
        changed(projekt_id)
        counts = await asyncio.to_thread(projekte.counts)
        return projekte.view(projekt, counts)

    @app.delete("/api/projekte/{projekt_id}", status_code=204)
    async def delete_projekt(projekt_id: str, notes: Literal["keep", "delete"] = "keep"):
        """`notes`: its notes stay and are then for every chat, or go with the project."""
        get_or_404(projekt_id)
        projekte.store.delete(projekt_id)
        studio.context.notes.leave_project(projekt_id, delete=notes == "delete")
        changed(projekt_id)
        return Response(status_code=204)
