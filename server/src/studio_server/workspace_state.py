"""Saved content of the workspace on disk, so that it survives the browser store.

The interface keeps workflows, graphs, layouts, notes, facts, prompts, favorites and
its view settings in localStorage. That store belongs to one browser profile, is lost when it is
cleared, does not exist beyond a run of the Mac app in Offline and Enterprise, and is in no
backup. `web/src/lib/persist.ts` therefore mirrors the values here, and this file is the truth
when the page starts.

`data/workspace.json`: `{"version": 1, "id": "...", "values": {"studio.workflows": "...", ...}}`.

- A value is the text exactly as localStorage holds it; the server never looks inside.
- `null` means "removed": without that mark a second window would bring the value back.
- `id` changes when the content is replaced as a whole (new file, restore). A page that still
  holds the content from before must not write it over the new one: 409.
- `PUT` changes only the keys it names. For lists the page also sends `base`, the `tag` of the
  value it started from. If another window or browser has saved something else since, the answer
  is 409 with that value, and the page joins both (persist.ts). Without `base` the last one wins:
  right for a single choice such as the theme.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from typing import Annotated, Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from . import i18n
from .config import Settings
from .i18n import msg
from .security import PATH_BODY_LIMITS
from .storage import keep_copy, load_or_set_aside, read_json, write_json

log = logging.getLogger("studio.workspace")

PATH = "/api/workspace/state"
KEY_PATTERN = r"^studio\.[A-Za-z0-9._-]{1,80}$"
KEY = re.compile(KEY_PATTERN)
CHANGE = re.compile(r"^studio\.text\.change\.(?:area\.)?(.+)$")  # with the id of the picture (web/src/lib/changeDraft.ts)
MAX_KEYS = 500  # every chat can hold an unsent text
MAX_VALUE_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
# One request: the page sends about 1 MB at a time; quotes inside the values are escaped twice
if not any(prefix == PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((PATH, 4 * 1024 * 1024))

i18n.register({
    "workspace.too_large": {
        "en": "One saved item is larger than {limit} MB and cannot be stored in the data folder. Make it smaller or remove part of it.",
        "de": "Ein gespeicherter Inhalt ist größer als {limit} MB und passt nicht in den Datenordner. Verkleiner ihn oder entfern einen Teil.",
    },
    "workspace.full": {
        "en": "The store for saved workspace content is full ({limit} MB). Remove something you no longer need.",
        "de": "Der Speicher für gesicherte Inhalte des Arbeitsbereichs ist voll ({limit} MB). Entfern etwas, das du nicht mehr brauchst.",
    },
    "workspace.changed": {
        "en": "Another window saved this content meanwhile. Reload the page to see both.",
        "de": "Ein anderes Fenster hat diesen Inhalt inzwischen gespeichert. Lade die Seite neu, um beides zu sehen.",
    },
    "workspace.replaced": {
        "en": "The saved content was replaced, for example by a restore. Reload the page to continue with it.",
        "de": "Die gespeicherten Inhalte wurden ersetzt, zum Beispiel durch eine Wiederherstellung. Lade die Seite neu, um damit weiterzuarbeiten.",
    },
})


Key = Annotated[str, StringConstraints(pattern=KEY_PATTERN)]


class Changes(BaseModel, extra="forbid"):
    id: str = Field(max_length=64)
    values: dict[Key, str | None] = Field(max_length=MAX_KEYS)
    base: dict[Key, Annotated[str, StringConstraints(max_length=64)]] = Field(default_factory=dict, max_length=MAX_KEYS)


def tag(value: str | None) -> str:
    """Short name of a value, to notice that it changed. Empty: there is none."""
    return "" if value is None else hashlib.sha256(value.encode()).hexdigest()[:16]


def _size(value: str | None) -> int:
    return len(value.encode()) if value else 0


def valid(data: Any) -> bool:
    return (isinstance(data, dict) and isinstance(data.get("id"), str) and isinstance(data.get("values"), dict)
            and all(KEY.match(key) and (value is None or isinstance(value, str)) for key, value in data["values"].items()))


def fresh(values: dict[str, str | None] | None = None) -> dict[str, Any]:
    return {"version": 1, "id": uuid4().hex, "values": values or {}}


def _within_limits(values: dict[str, str | None]) -> dict[str, str | None]:
    """What `change` would have accepted. A restored file can hold more, and then nothing could be saved any more:
    the largest values make room, whatever their names are (the page shows only those it knows)."""
    sizes = {key: _size(value) for key, value in values.items() if value is not None}
    total = sum(sizes.values())
    dropped = set()
    for key in sorted(sizes, key=lambda key: sizes[key], reverse=True):
        if sizes[key] <= MAX_VALUE_BYTES and total <= MAX_TOTAL_BYTES and len(sizes) - len(dropped) <= MAX_KEYS:
            break
        dropped.add(key)
        total -= sizes[key]
    return {key: value for key, value in values.items() if key not in dropped}


def _saved(settings: Settings) -> dict[str, Any]:
    data = read_json(settings.data_path("workspace"))
    values = data.get("values") if isinstance(data, dict) else None
    return values if isinstance(values, dict) else {}


def begun_changes(settings: Settings) -> set[str]:
    """Ids of the pictures with a change that was begun and not sent: what was written and painted for it."""
    return {match[1] for key, value in _saved(settings).items() if value is not None and (match := CHANGE.match(key))}


def drafted_ids(settings: Settings, kind: str) -> set[str]:
    """Files (`documents` or `images`) of messages that are not sent yet (attachments.ts) or wait in their chat (queue.ts)."""
    found: set[str] = set()
    for key, value in _saved(settings).items():
        if key.startswith((f"studio.text.files.{kind}.", f"studio.text.queue.{kind}.")) and isinstance(value, str):
            try:
                files = json.loads(value)
            except (ValueError, RecursionError):
                continue
            found.update(str(f["id"]) for f in (files if isinstance(files, list) else []) if isinstance(f, dict) and "id" in f)
    return found


class Refused(Exception):
    def __init__(self, status: int, code: str, detail: str, **more: str | None) -> None:
        super().__init__(detail)
        self.status, self.answer = status, {"detail": detail, "code": code, **more}


class WorkspaceState:
    def __init__(self, settings: Settings) -> None:
        self.path = settings.data_path("workspace")
        self.broken_dir = settings.broken_dir
        self.lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        data, aside = load_or_set_aside(self.path, valid, self.broken_dir)
        if aside is not None:
            log.error("The saved workspace content was damaged and moved to %s", aside.name)
        if data is None:
            data = fresh()
            write_json(self.path, data, mode=0o600)
        values = _within_limits(data["values"])
        if len(values) < len(data["values"]):
            aside = keep_copy(self.path, self.broken_dir)
            log.error("The saved workspace content was too large. The largest values are only in %s now", aside.name)
            data = {**data, "values": values}
            write_json(self.path, data, mode=0o600)
        return data

    def read(self) -> dict[str, Any]:
        with self.lock:
            return self._load()

    def change(self, sync_id: str, changes: dict[str, str | None], base: dict[str, str] | None = None) -> None:
        with self.lock:
            data = self._load()
            if data["id"] != sync_id:
                raise Refused(409, "replaced", msg("workspace.replaced"))
            for key, known in (base or {}).items():
                current = data["values"].get(key)
                if key in changes and current != changes[key] and tag(current) != known:
                    raise Refused(409, "changed", msg("workspace.changed"), value=current, tag=tag(current))
            if any(_size(value) > MAX_VALUE_BYTES for value in changes.values()):
                raise Refused(413, "too_large", msg("workspace.too_large", limit=MAX_VALUE_BYTES // 2**20))
            values = {**data["values"], **changes}
            if values == data["values"]:
                return
            # Marks of removed values make room for new ones, the oldest first
            for key in [k for k, v in values.items() if v is None and k not in changes][:max(0, len(values) - MAX_KEYS)]:
                del values[key]
            if len(values) > MAX_KEYS or sum(map(_size, values.values())) > MAX_TOTAL_BYTES:
                raise Refused(413, "full", msg("workspace.full", limit=MAX_TOTAL_BYTES // 2**20))
            write_json(self.path, {**data, "values": values}, mode=0o600)

    def forget_changes(self, pictures: set[str]) -> None:
        """These pictures are gone for good. The mark of removal takes the texts out of the browser as well."""
        with self.lock:
            data = self._load()
            values = {key: None if (match := CHANGE.match(key)) and match[1] in pictures else value for key, value in data["values"].items()}
            if values != data["values"]:
                write_json(self.path, {**data, "values": values}, mode=0o600)


def register(app: FastAPI, state: WorkspaceState) -> None:
    @app.exception_handler(Refused)
    async def refused(_request, exc: Refused):
        return JSONResponse(exc.answer, status_code=exc.status)

    @app.get(PATH)
    def read():
        data = state.read()
        return {"id": data["id"], "values": data["values"], "tags": {key: tag(value) for key, value in data["values"].items()}}

    @app.put(PATH)
    def change(body: Changes):
        state.change(body.id, body.values, body.base)
        return {"id": body.id, "tags": {key: tag(value) for key, value in body.values.items()}}
