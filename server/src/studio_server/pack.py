"""Packages: pass on personas, skills, saved prompts, workflows and harmless settings as one file.

A `.cfspack` is JSON: `{"format": "cloudfree-studio-pack", "version": 1, "studio", "created_at",
"name", "note", "content": {section: ...}}`. The sections are in `SECTIONS`; nothing else can go in.
Notes, facts, knowledge folders, chats, images, keys and schedules have no section on purpose.

- Export: `GET /api/pack` lists what there is with its full text, `POST /api/pack/export` writes only
  the entries the person has chosen.
- Import: `POST /api/pack/read` checks the file and answers with a preview; it saves nothing. The
  checked content waits in memory for `POST /api/pack/apply`, which gets a choice for every entry.
  An entry that does not pass the check is named and left out, the rest can still be used.
- Each section changes in one step, and only after `pack-undo.json` holds what was there before: an import
  that breaks off (full disk, power) can still be taken back. Undo takes back only what is still as the
  import left it; what the person has edited since stays.

The texts are instructions for the model, written by somebody else. Skills therefore arrive switched
off unless the person asks for more, and the interface shows every text before the import. Personas, skills,
manners and the base instruction carry the mark `imported` from then on (chat_context.py).

The lists that the page keeps (prompts, workflows, those with branches, layouts, shortcuts) are
changed in `workspace_state.py`; the page reloads afterwards and reads them from there.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import threading
from datetime import datetime
from typing import Annotated, Any, Callable, Literal
from urllib.parse import quote

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictBool, StrictInt, ValidationError, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from . import answer_manners, skills
from .chat_context import (
    PERSONA_NAME_MAX,
    PERSONA_PROMPT_MAX,
    PERSONAS_MAX,
    PROFILES,
    SYSTEM_PROMPT_MAX,
    ContextError,
    _clean_block,
    _clean_line,
    _default_persona_texts,
)
from .i18n import msg, register as texts
from .preferences import EinstellungenError
from .security import PATH_BODY_LIMITS
from .storage import now_iso, read_json, write_json
from .visible_text import visible
from .workspace_state import Refused

log = logging.getLogger("studio.pack")

PREFIX = "/api/pack"
FORMAT = "cloudfree-studio-pack"
VERSION = 1
NOTE_VERSION = 2  # of pack-undo.json; 1: written after the import, its entries carry no mark
SUFFIX = ".cfspack"
FILE_BYTES = 2 * 1024 * 1024
NAME_MAX = 80
NOTE_MAX = 1000
LEFT_NAMED = 100  # so many that found no room are named, the others counted
TITLE_MAX = 80  # shown for an entry without a name of its own

READ_PATH = PREFIX + "/read"
if not any(prefix == READ_PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((READ_PATH, FILE_BYTES + 1024))

texts({
    "pack.section.personas": {"en": "Personas", "de": "Rollen"},
    "pack.section.skills": {"en": "Skills", "de": "Skills"},
    "pack.section.manners": {"en": "Answer styles", "de": "Antwortstile"},
    "pack.section.instruction": {"en": "Base instruction", "de": "Grundanweisung"},
    "pack.section.prompts": {"en": "Saved texts", "de": "Gespeicherte Texte"},
    "pack.section.workflows": {"en": "Workflows", "de": "Abläufe"},
    "pack.section.tools": {"en": "Workflows with branches", "de": "Abläufe mit Verzweigungen"},
    "pack.section.layouts": {"en": "Layouts of the workspace", "de": "Anordnungen des Arbeitsbereichs"},
    "pack.section.settings": {"en": "Settings", "de": "Einstellungen"},
    "pack.section.shortcuts": {"en": "Keyboard shortcuts", "de": "Tastenkürzel"},
    "pack.setting.standardformat": {"en": "Default format of images", "de": "Standardformat für Bilder"},
    "pack.setting.bilder_im_chat": {"en": "Images in the chat", "de": "Bilder im Chat"},
    "pack.setting.chat_follow_ups": {"en": "Suggest next questions", "de": "Nächste Fragen vorschlagen"},
    "pack.setting.auto_condense": {"en": "Condense the older part of a chat before it is full", "de": "Den älteren Teil eines Chats zusammenfassen, bevor er voll ist"},
    "pack.setting.chat_recap": {"en": "Say after a break where the chat stood", "de": "Nach einer Pause sagen, wo der Chat stand"},
    "pack.setting.chat_check": {"en": "Look for something overlooked after longer answers", "de": "Nach längeren Antworten nach Übersehenem suchen"},
    "pack.setting.nacht_ab": {"en": "Night begins at", "de": "Die Nacht beginnt um"},
    "pack.setting.abkuehlen_minuten": {"en": "Minutes to cool down", "de": "Minuten zum Abkühlen"},
    "pack.on": {"en": "on", "de": "an"},
    "pack.off": {"en": "off", "de": "aus"},
    "pack.default": {"en": "Studio's default", "de": "Studios Voreinstellung"},
    "pack.instruction": {"en": "Base instruction", "de": "Grundanweisung"},
    "pack.shortcuts": {"en": "Own shortcuts", "de": "Eigene Kürzel"},
    "pack.persona_more": {"en": "Thinking: {thinking}", "de": "Nachdenken: {thinking}"},
    "pack.skill_when": {"en": "Applies when: {when}", "de": "Gilt, wenn: {when}"},
    "pack.no_file": {
        "en": "This is no package from Studio. Packages end in .cfspack.",
        "de": "Das ist kein Paket aus Studio. Pakete enden auf .cfspack.",
    },
    "pack.too_new": {
        "en": "This package comes from a newer Studio. Update Studio to read it.",
        "de": "Dieses Paket stammt aus einem neueren Studio. Aktualisier Studio, um es zu lesen.",
    },
    "pack.too_big": {"en": "The package is too big: at most {limit} MB.", "de": "Das Paket ist zu groß: höchstens {limit} MB."},
    "pack.empty": {"en": "There is nothing usable in this package.", "de": "In diesem Paket ist nichts Brauchbares."},
    "pack.nothing_chosen": {"en": "Choose at least one entry.", "de": "Wähl mindestens einen Eintrag."},
    "pack.changed": {
        "en": "One of the entries has changed meanwhile. Open the window again and choose once more.",
        "de": "Ein Eintrag hat sich inzwischen geändert. Öffne das Fenster neu und wähl noch einmal.",
    },
    "pack.gone": {
        "en": "Studio has forgotten this package. Choose the file again.",
        "de": "Studio hat dieses Paket vergessen. Wähl die Datei noch einmal.",
    },
    "pack.no_undo": {"en": "There is no import to undo.", "de": "Es gibt keinen Import zum Rückgängigmachen."},
    "pack.bad.entry": {"en": "damaged or too long", "de": "beschädigt oder zu lang"},
    "pack.bad.unknown": {"en": "this Studio does not know it", "de": "kennt dieses Studio nicht"},
    "pack.bad.many": {"en": "Studio holds at most {max} of them, so these stay out", "de": "Studio fasst höchstens {max} davon, deshalb bleiben diese draußen"},
    "pack.bad.twice": {"en": "is in it twice, only the first one counts", "de": "steht zweimal darin, nur der erste Eintrag zählt"},
    "pack.bad.meanwhile": {"en": "is here meanwhile, with another text", "de": "gibt es hier inzwischen schon, mit anderem Text"},
    "pack.bad.full": {"en": "no room: at most {max} fit", "de": "kein Platz: höchstens {max} passen"},
})


# ---- What one entry may look like ---------------------------------------------------------------
def _line(limit: int) -> Callable[[str], str]:
    def check(value: str) -> str:
        clean = _clean_line(visible(value), limit + 1)
        if not clean or len(clean) > limit:
            raise ValueError("length")
        return clean
    return check


def _block(limit: int, empty: bool = False) -> Callable[[str], str]:
    def check(value: str) -> str:
        clean = _clean_block(visible(value), limit + 1)
        if len(clean) > limit or not (clean or empty):
            raise ValueError("length")
        return clean
    return check


class _Entry(BaseModel, strict=True):
    """`text` and `title` are what the person sees."""

    def title(self) -> str:
        return self.name  # type: ignore[attr-defined,no-any-return]

    def text_view(self) -> str:
        return self.text  # type: ignore[attr-defined,no-any-return]


class _Unfinished(_Entry):
    """What stands here under the same name, but could not be passed on itself (empty, too long)."""

    name: str

    def text_view(self) -> str:
        return ""


class PersonaEntry(_Entry):
    name: str = Field(max_length=1000)
    prompt: str = Field(default="", max_length=100_000)
    thinking: bool = False
    profile: str | None = None
    _name = field_validator("name")(_line(PERSONA_NAME_MAX))
    _prompt = field_validator("prompt")(_block(PERSONA_PROMPT_MAX, empty=True))

    @field_validator("profile")
    @classmethod
    def _known(cls, value: str | None) -> str | None:
        return value if value in PROFILES else None

    def text_view(self) -> str:
        return "\n\n".join(filter(None, (self.prompt, msg("pack.persona_more", thinking=msg("pack.on" if self.thinking else "pack.off")))))


class SkillEntry(_Entry):
    name: str = Field(max_length=1000)
    when: str = Field(max_length=2000)
    text: str = Field(max_length=100_000)
    _name = field_validator("name")(_line(skills.NAME_MAX))
    _when = field_validator("when")(_line(skills.WHEN_MAX))
    _text = field_validator("text")(_block(skills.TEXT_MAX))

    def text_view(self) -> str:
        return f"{msg('pack.skill_when', when=self.when)}\n\n{self.text}"


class MannerEntry(_Entry):
    name: str = Field(max_length=1000)
    text: str = Field(max_length=100_000)
    _name = field_validator("name")(_line(answer_manners.NAME_MAX))
    _text = field_validator("text")(_block(answer_manners.TEXT_MAX))


class InstructionEntry(_Entry):
    text: str = Field(max_length=100_000)
    _text = field_validator("text")(_block(SYSTEM_PROMPT_MAX))

    def title(self) -> str:
        return msg("pack.instruction")


class PromptEntry(_Entry):
    text: str = Field(max_length=100_000)
    name: str | None = Field(default=None, max_length=1000)
    _text = field_validator("text")(_block(20_000))
    _name = field_validator("name")(lambda name: name and _line(TITLE_MAX)(name))

    def title(self) -> str:
        if self.name:
            return self.name
        line = _clean_line(self.text, TITLE_MAX + 1)
        return line if len(line) <= TITLE_MAX else line[:TITLE_MAX - 1].rstrip() + "…"


class WorkflowEntry(_Entry):
    name: str = Field(max_length=1000)
    steps: str = Field(max_length=100_000)
    _name = field_validator("name")(_line(120))
    _steps = field_validator("steps")(_block(50_000))

    def text_view(self) -> str:
        return self.steps


class _Position(BaseModel, strict=True):
    x: int = Field(ge=0, le=3000)
    y: int = Field(ge=0, le=3000)


class _Node(BaseModel, strict=True):
    """One step of an own tool, with the limits of `validFlow` in web/src/lib/flow.ts."""

    id: int = Field(ge=1, le=2**53 - 1)
    parents: list[int] = Field(max_length=16)
    kind: Literal["infer", "team", "unique", "sortLines", "mergeText", "substitute"]
    instruction: str = Field(max_length=4000)
    condition: str = Field(max_length=200)
    invert: bool
    repeat: int = Field(ge=1, le=4)
    retries: int = Field(ge=0, le=2)
    position: _Position | None = None
    output: Literal["draft", "video", "speech", "export"] | None = None
    _instruction = field_validator("instruction")(_block(4000, empty=True))
    _condition = field_validator("condition")(visible)


class ToolEntry(_Entry):
    name: str = Field(max_length=1000)
    nodes: list[_Node] = Field(min_length=1, max_length=16)
    _name = field_validator("name")(_line(60))

    @model_validator(mode="after")
    def _order(self) -> ToolEntry:
        seen: set[int] = set()
        for node in self.nodes:
            if node.id in seen or len(set(node.parents)) != len(node.parents) or not seen.issuperset(node.parents):
                raise ValueError("order")
            seen.add(node.id)
        return self

    def text_view(self) -> str:
        return "\n".join(f"{n.id}. {n.kind}{f' [{n.output}]' if n.output else ''}{f' ({n.condition})' if n.condition else ''}: {n.instruction}".rstrip(": ")
                         for n in self.nodes)


class LayoutEntry(_Entry):
    name: str = Field(max_length=1000)
    tab: Literal["overview", "workflowTab", "soundTab", "visualTab", "timeline", "textTab", "learnTab"]
    split: int = Field(ge=36, le=64)
    expert: bool
    wide: bool | None = None
    dock: Literal["leftDock", "rightDock", "stackDock"] | None = None
    _name = field_validator("name")(_line(50))

    def text_view(self) -> str:
        return ""


#: Nothing here deletes, opens a folder, starts work by itself or names something of this computer.
SETTINGS = ("standardformat", "bilder_im_chat", "auto_condense", "chat_follow_ups", "chat_recap", "chat_check", "nacht_ab", "abkuehlen_minuten")


class SettingEntry(_Entry):
    key: Literal[SETTINGS]  # type: ignore[valid-type]
    value: StrictBool | StrictInt | Annotated[str, Field(max_length=40)] | None

    def title(self) -> str:
        return msg(f"pack.setting.{self.key}")

    def text_view(self) -> str:
        if self.value is None:
            return msg("pack.default")
        return msg("pack.on" if self.value else "pack.off") if isinstance(self.value, bool) else str(self.value)


_SHORTCUT = re.compile(r"^[a-z]{1,20}\.[A-Za-z]{1,40}$")
_KEYS = re.compile(r"^(?:(?:mod|ctrl|alt|shift)\+){0,4}[^\s+]{1,20}$")


class ShortcutsEntry(_Entry):
    keys: dict[str, str] = Field(max_length=200)
    plain: bool = True

    @field_validator("keys")
    @classmethod
    def _combos(cls, value: dict[str, str]) -> dict[str, str]:
        if not all(_SHORTCUT.match(k) and (v == "" or _KEYS.match(v)) for k, v in value.items()):
            raise ValueError("keys")  # what a combination means is checked by lib/shortcuts.ts, which reads them
        return value

    def title(self) -> str:
        return msg("pack.shortcuts")

    def text_view(self) -> str:
        return "\n".join(f"{k}: {v or '–'}" for k, v in sorted(self.keys.items()))


# ---- Where the entries live ---------------------------------------------------------------------
class Section:
    """One kind of entry. `match` finds what an entry meets here; `write` notes the change and returns the step for the
    undo; `finish` saves the changes of all entries in one step."""

    id: str
    entry: type[_Entry]
    max: int
    #: A second one beside the existing one makes sense.
    both = True

    def __init__(self, studio: Any) -> None:
        self.studio = studio

    def own(self) -> list[_Entry]:
        raise NotImplementedError

    def used(self) -> int:
        """So many of `max` places are taken."""
        return 0

    def is_on(self, entry: _Entry) -> bool:
        """Is the own entry it would replace switched on? Replacing a skill switches it off, so the page says so first."""
        return False

    def match(self, entry: _Entry) -> _Entry | None:
        raise NotImplementedError

    def write(self, entry: _Entry, replace: bool, skills_on: bool) -> dict[str, Any]:
        raise NotImplementedError

    def undo(self, step: dict[str, Any]) -> bool:
        """False: the entry was changed since and stays. True also if there is nothing to take back, because the import
        broke off before it."""
        raise NotImplementedError

    def finish(self) -> None:
        """All entries of this section are through: save them."""


class _Store(Section):
    """Personas, skills and manners: lists of the server with `create`, `update` and `delete`."""

    store_name: str

    def __init__(self, studio: Any) -> None:
        super().__init__(studio)
        self._staged: Any = None

    @property
    def _real(self) -> Any:
        return getattr(self.studio.context, self.store_name)

    @property
    def store(self) -> Any:
        return self._staged or self._real

    def _entry(self, item: dict[str, Any]) -> _Entry | None:
        try:
            return self.entry.model_validate({k: item.get(k) for k in self.entry.model_fields})
        except ValidationError:
            return None  # an unfinished one has nothing to pass on

    def _find(self, name: str) -> dict[str, Any] | None:
        return next((i for i in self.store.list() if i["name"].casefold() == name.casefold()), None)

    def own(self) -> list[_Entry]:
        return [e for i in self.store.list() if (e := self._entry(i))]

    def used(self) -> int:
        return len(self.store.list())

    def match(self, entry: _Entry) -> _Entry | None:
        item = self._find(entry.title())
        return (self._entry(item) or _Unfinished(name=item["name"])) if item else None

    def write(self, entry: _Entry, replace: bool, skills_on: bool) -> dict[str, Any]:
        if self._staged is None:
            self._staged = self._real.staged()
        data = {**entry.model_dump(), "imported": True}
        if self.id == "skills":
            data["enabled"] = skills_on
        old = self._find(entry.title()) if replace else None
        if old is None:
            return {"do": "added", "id": self.store.create(data)["id"], "after": entry.model_dump()}
        before = {**{k: old.get(k) for k in data}, "imported": old.get("imported") is True}
        self.store.update(old["id"], data)
        return {"do": "replaced", "id": old["id"], "after": entry.model_dump(), "before": before}

    def finish(self) -> None:
        if self._staged is not None:
            staged, self._staged = self._staged, None
            self._real.commit(staged)

    def undo(self, step: dict[str, Any]) -> bool:
        item = self.store.get(step["id"])
        if item is None:
            return True
        now = self._entry(item)
        as_left = now is not None and now.model_dump() == step["after"]
        if step["do"] == "added":
            if as_left:
                self.store.delete(step["id"])
            return as_left
        # a note from before the marks says nothing about them: the entry was the person's own then
        before = {**step["before"], "imported": step["before"].get("imported") is True}
        if not as_left and any(item.get(k) != v for k, v in before.items() if k != "imported"):
            return False
        self.store.update(step["id"], before)
        return True

    def mark(self, step: dict[str, Any]) -> None:
        """An import from before the marks: its undo note still knows what it brought."""
        item = self.store.get(step["id"])
        if item is not None and not item.get("imported"):
            self.store.update(step["id"], {"imported": True})


class Personas(_Store):
    id, entry, max, store_name = "personas", PersonaEntry, PERSONAS_MAX, "personas"

    def own(self) -> list[_Entry]:
        # the built-in ones are in every Studio
        return [e for i in self.store.list() if (i["name"], i["prompt"]) not in _default_persona_texts(i["id"]) and (e := self._entry(i))]


class Skills(_Store):
    id, entry, max, store_name = "skills", SkillEntry, skills.SKILLS_MAX, "skills"

    def is_on(self, entry: _Entry) -> bool:
        item = self._find(entry.title())
        return item is not None and item["enabled"]


class Manners(_Store):
    id, entry, max, store_name = "manners", MannerEntry, answer_manners.MANNERS_MAX, "manners"


class Instruction(Section):
    id, entry, max, both = "instruction", InstructionEntry, 1, False

    def __init__(self, studio: Any) -> None:
        super().__init__(studio)
        self._new: str | None = None

    @property
    def store(self) -> Any:
        return self.studio.context.system

    def own(self) -> list[_Entry]:
        view = self.store.view()
        return [] if view["is_default"] else [InstructionEntry(text=view["text"])]

    def match(self, entry: _Entry) -> _Entry | None:
        return next(iter(self.own()), None)

    def write(self, entry: _Entry, replace: bool, skills_on: bool) -> dict[str, Any]:
        view = self.store.view()
        self._new = entry.text_view()
        return {"do": "replaced", "after": self._new, "before": "" if view["is_default"] else view["text"], "imported": self.store.imported()}

    def finish(self) -> None:
        if self._new is not None:
            self.store.write(self._new, imported=True)

    def undo(self, step: dict[str, Any]) -> bool:
        view = self.store.view()
        if ("" if view["is_default"] else view["text"]) != step["before"] and view["text"] != step["after"]:
            return False
        self.store.write(step["before"], imported=step.get("imported") is not False)  # without a word about it: nobody knows
        return True

    def mark(self, step: dict[str, Any]) -> None:
        if self.store.read() == step["after"]:
            self.store.mark_imported(step["after"])


class Settings(Section):
    id, entry, max, both = "settings", SettingEntry, len(SETTINGS), False

    def __init__(self, studio: Any) -> None:
        super().__init__(studio)
        self._new: dict[str, Any] = {}

    def own(self) -> list[_Entry]:
        from .preferences import DEFAULTS
        values = self.studio.einstellungen
        return [SettingEntry(key=k, value=values.get(k)) for k in SETTINGS if values.get(k) != DEFAULTS[k]]

    def match(self, entry: Any) -> _Entry | None:
        return SettingEntry(key=entry.key, value=self.studio.einstellungen.get(entry.key))

    def write(self, entry: Any, replace: bool, skills_on: bool) -> dict[str, Any]:
        try:
            self.studio.einstellungen.check({entry.key: entry.value})
        except EinstellungenError as exc:
            raise ContextError(str(exc)) from exc
        self._new[entry.key] = entry.value
        return {"do": "replaced", "key": entry.key, "after": entry.value, "before": self.studio.einstellungen.get(entry.key)}

    def undo(self, step: dict[str, Any]) -> bool:
        now = self.studio.einstellungen.get(step["key"])
        if now not in (step["after"], step["before"]):
            return False
        self.studio.einstellungen.update({step["key"]: step["before"]})
        return True

    def finish(self) -> None:
        self.studio.einstellungen.update(self._new)
        self.studio.apply_settings()


class _Page(Section):
    """A list the page keeps (workspace_state.py), under its key there."""

    key: str
    newest_first = False

    def __init__(self, studio: Any) -> None:
        super().__init__(studio)
        self._items: list[Any] | None = None
        self._dirty = False

    @property
    def items(self) -> list[Any]:
        if self._items is None:
            self._items = self._list(self.key)
        return self._items

    def _list(self, key: str) -> list[Any]:
        try:
            data = json.loads(self.studio.workspace.read()["values"].get(key) or "[]")
        except (ValueError, RecursionError):
            data = []  # damaged: the page shows an empty list as well
        return data if isinstance(data, list) else []

    def _keep(self, key: str, items: list[Any]) -> None:
        state = self.studio.workspace
        state.change(state.read()["id"], {key: json.dumps(items, ensure_ascii=False, separators=(",", ":"))})

    def _entry(self, item: Any) -> _Entry | None:
        try:
            return self.entry.model_validate(item)
        except ValidationError:
            return None

    def _raw(self, entry: _Entry) -> Any:
        return entry.model_dump(exclude_none=True)

    def _at(self, entry: _Entry) -> int | None:
        return next((n for n, i in enumerate(self.items) if isinstance(i, dict) and i.get("name") == entry.title()), None)

    def own(self) -> list[_Entry]:
        return [e for i in self.items if (e := self._entry(i))]

    def used(self) -> int:
        return len(self.items)

    def match(self, entry: _Entry) -> _Entry | None:
        at = self._at(entry)
        return None if at is None else self._entry(self.items[at]) or _Unfinished(name=entry.title())

    def write(self, entry: _Entry, replace: bool, skills_on: bool) -> dict[str, Any]:
        at = self._at(entry) if replace else None
        raw = self._raw(entry)
        self._dirty = True
        if at is not None:
            before, self.items[at] = self.items[at], raw
            return {"do": "replaced", "after": raw, "before": before}
        if len(self.items) >= self.max:
            raise ContextError(msg("pack.bad.full", max=self.max))
        self.items.insert(0 if self.newest_first else len(self.items), raw)
        return {"do": "added", "after": raw}

    def undo(self, step: dict[str, Any]) -> bool:
        if step["after"] not in self.items:
            if step["do"] == "replaced" and step["before"] in self.items:
                return True
            name = step["after"].get("name") if isinstance(step["after"], dict) else None
            return not any(isinstance(i, dict) and i.get("name") == name for i in self.items)
        at = self.items.index(step["after"])
        self._dirty = True
        if step["do"] == "added":
            del self.items[at]
        else:
            self.items[at] = step["before"]
        return True

    def finish(self) -> None:
        if self._dirty:
            self._keep(self.key, self.items)


class Prompts(_Page):
    id, entry, max, key, newest_first, both = "prompts", PromptEntry, 200, "studio.prompts", True, False
    #: [{name, text}] beside the texts themselves, which are plain strings: an older Studio reads those
    NAMES = "studio.promptNames"

    def __init__(self, studio: Any) -> None:
        super().__init__(studio)
        # cleaned once: each one again for every entry of a package would take minutes
        self._texts: set[str] | None = None
        self._names: list[Any] = []
        self._new_names: list[Any] = []

    def _entry(self, item: Any) -> _Entry | None:
        name = next((n.get("name") for n in self._names if isinstance(n, dict) and n.get("text") == item), None)
        return super()._entry({"text": item, "name": name}) or super()._entry({"text": item})

    def own(self) -> list[_Entry]:
        self._names = self._list(self.NAMES)
        return super().own()

    def _raw(self, entry: _Entry) -> Any:
        return entry.text_view()

    def match(self, entry: _Entry) -> _Entry | None:
        # one is kept with the space at its end that the person typed; the entry of a file has none
        if self._texts is None:
            self._texts = {own.text_view() for own in self.own()}
        return entry if entry.text_view() in self._texts else None

    def write(self, entry: _Entry, replace: bool, skills_on: bool) -> dict[str, Any]:
        step = super().write(entry, False, skills_on)  # one that is there already is the same, so nothing is replaced
        if self._texts is not None:
            self._texts.add(entry.text_view())
        if name := getattr(entry, "name", None):
            self._new_names.append({"name": name, "text": entry.text_view()})
        return step

    def finish(self) -> None:
        super().finish()
        if self._new_names:
            self._keep(self.NAMES, [*self._new_names, *self._list(self.NAMES)])


class Workflows(_Page):
    id, entry, max, key = "workflows", WorkflowEntry, 200, "studio.workflows"


class Tools(_Page):
    id, entry, max, key = "tools", ToolEntry, 24, "studio.localTools.v1"


class Layouts(_Page):
    id, entry, max, key = "layouts", LayoutEntry, 20, "studio.layouts"


class Shortcuts(Section):
    id, entry, max, both, key = "shortcuts", ShortcutsEntry, 1, False, "studio.shortcuts.v1"

    def __init__(self, studio: Any) -> None:
        super().__init__(studio)
        self._new: str | None = None

    def _raw(self) -> str | None:
        return self.studio.workspace.read()["values"].get(self.key)  # type: ignore[no-any-return]

    def own(self) -> list[_Entry]:
        try:
            entry = ShortcutsEntry.model_validate(json.loads(self._raw() or "{}"))
        except (ValueError, RecursionError):
            return []
        return [entry] if entry.keys or not entry.plain else []

    def match(self, entry: _Entry) -> _Entry | None:
        return next(iter(self.own()), None)

    def _save(self, raw: str | None) -> None:
        self.studio.workspace.change(self.studio.workspace.read()["id"], {self.key: raw})

    def write(self, entry: _Entry, replace: bool, skills_on: bool) -> dict[str, Any]:
        self._new = json.dumps(entry.model_dump())
        return {"do": "replaced", "after": self._new, "before": self._raw()}

    def finish(self) -> None:
        if self._new is not None:
            self._save(self._new)

    def undo(self, step: dict[str, Any]) -> bool:
        if self._raw() == step["before"]:
            return True
        if self._raw() != step["after"]:
            return False
        self._save(step["before"])
        return True


SECTIONS: tuple[type[Section], ...] = (Personas, Skills, Manners, Instruction, Prompts, Workflows, Tools, Layouts, Settings, Shortcuts)


def _key(entry: _Entry) -> str:
    return hashlib.sha256(json.dumps(entry.model_dump(), sort_keys=True).encode()).hexdigest()[:16]


# ---- Reading a file -----------------------------------------------------------------------------
class PackError(ValueError):
    def __init__(self, text: str) -> None:
        super().__init__(text)


def _no_constant(name: str) -> float:
    raise ValueError(name)  # NaN and Infinity are no JSON


def _named(item: Any) -> str:
    """What the person knows an entry by that is not used: its name, else how it begins."""
    said = (item.get("name") or item.get("text")) if isinstance(item, dict) else None
    return _clean_line(visible(said[:1000]), 60) if isinstance(said, str) else ""


def read_pack(data: bytes) -> tuple[dict[str, Any], dict[str, list[_Entry]], list[dict[str, Any]]]:
    """(head, entries by section, what was left out). PackError if nothing of it can be used."""
    if len(data) > FILE_BYTES:
        raise PackError(msg("pack.too_big", limit=FILE_BYTES // 2**20))
    try:
        pack = json.loads(data.decode("utf-8-sig"), parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise PackError(msg("pack.no_file")) from exc
    if not isinstance(pack, dict) or pack.get("format") != FORMAT or not isinstance(pack.get("content"), dict):
        raise PackError(msg("pack.no_file"))
    version = pack.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise PackError(msg("pack.no_file"))
    if version > VERSION:
        raise PackError(msg("pack.too_new"))

    def head(key: str, limit: int) -> str:
        value = pack.get(key)
        return _clean_block(visible(value), limit) if isinstance(value, str) else ""

    known = {s.id: s for s in SECTIONS}
    content: dict[str, list[_Entry]] = {}
    left: list[dict[str, Any]] = []
    for name, raw in pack["content"].items():
        kind = known.get(name)
        if kind is None:
            left.append({"section": "", "name": _clean_line(visible(name), 60), "reason": msg("pack.bad.unknown")})
            continue
        label = msg(f"pack.section.{name}")
        if not isinstance(raw, list):
            left.append({"section": name, "name": label, "reason": msg("pack.bad.entry")})
            continue
        if len(raw) > kind.max:
            rest = raw[kind.max:]
            left.append({"section": name, "name": label, "reason": msg("pack.bad.many", max=kind.max),
                         "names": [_named(i) or "?" for i in rest[:LEFT_NAMED]], "more": max(len(rest) - LEFT_NAMED, 0)})
        entries: list[_Entry] = []
        seen: dict[str, _Entry] = {}
        for item in raw[:kind.max]:
            try:
                entry = kind.entry.model_validate(item)
            except ValidationError:
                left.append({"section": name, "name": _named(item) or label, "reason": msg("pack.bad.entry")})
                continue
            # saved texts have no name: two may begin alike
            key = entry.text_view() if name == "prompts" else entry.title().casefold()
            if key not in seen:
                seen[key] = entry
                entries.append(entry)
            elif seen[key].model_dump() != entry.model_dump():
                left.append({"section": name, "name": entry.title(), "reason": msg("pack.bad.twice")})
        if entries:
            content[name] = entries
    if not content:
        raise PackError(msg("pack.empty"))
    return {"name": _clean_line(head("name", NAME_MAX), NAME_MAX), "note": head("note", NOTE_MAX), "studio": _clean_line(head("studio", 40), 40),
            "created_at": head("created_at", 40) or None}, content, left


# ---- Routes -------------------------------------------------------------------------------------
class ExportIn(BaseModel):
    name: str = Field(default="", max_length=400)
    note: str = Field(default="", max_length=10_000)
    #: section -> keys from `GET /api/pack`
    chosen: dict[str, list[str]] = Field(max_length=len(SECTIONS))


class ApplyIn(BaseModel):
    token: str = Field(max_length=64)
    #: section -> choice for every entry of the preview, in its order
    choices: dict[str, list[Literal["add", "replace", "both", "keep"]]] = Field(max_length=len(SECTIONS))
    skills_on: StrictBool = False


class Packs:
    def __init__(self, studio: Any) -> None:
        self.studio = studio
        self.undo_path = studio.settings.data_path("pack_undo")
        self._read: tuple[str, dict[str, Any], dict[str, list[_Entry]]] | None = None
        self._lock = threading.Lock()

    def _sections(self) -> list[Section]:
        return [kind(self.studio) for kind in SECTIONS]

    # ---- Export
    def contents(self) -> dict[str, Any]:
        sections = []
        for section in self._sections():
            items = [{"key": _key(e), "name": e.title(), "text": e.text_view()} for e in section.own()]
            sections.append({"id": section.id, "name": msg(f"pack.section.{section.id}"), "items": items})
        return {"sections": sections, "undo": self.undo_view()}

    def export(self, body: ExportIn) -> tuple[bytes, str]:
        content: dict[str, list[dict[str, Any]]] = {}
        for section in self._sections():
            wanted = set(body.chosen.get(section.id) or [])
            if not wanted:
                continue
            found = {_key(e): e for e in section.own()}
            if not wanted <= found.keys():
                raise HTTPException(409, msg("pack.changed"))
            content[section.id] = [e.model_dump(exclude_none=True) for k, e in found.items() if k in wanted]
        if not content:
            raise HTTPException(422, msg("pack.nothing_chosen"))
        name = _clean_line(visible(body.name), NAME_MAX)
        pack = {"format": FORMAT, "version": VERSION, "studio": self.studio.version, "created_at": now_iso(), "name": name,
                "note": _clean_block(visible(body.note), NOTE_MAX), "content": content}
        data = json.dumps(pack, ensure_ascii=False, indent=1).encode()
        if len(data) > FILE_BYTES:
            raise HTTPException(413, msg("pack.too_big", limit=FILE_BYTES // 2**20))
        plain = re.sub(r"[^\w .()-]+", "-", name).strip(" .-") or f"studio-{datetime.now():%Y-%m-%d}"
        return data, plain[:80] + SUFFIX

    # ---- Import
    def read(self, data: bytes) -> dict[str, Any]:
        head, content, left = read_pack(data)
        token = secrets.token_hex(16)
        with self._lock:
            self._read = (token, head, content)
        sections = []
        for section in self._sections():
            items = []
            for entry in content.get(section.id, []):
                here = section.match(entry)
                state = "new" if here is None else "same" if here.model_dump() == entry.model_dump() else "exists"
                items.append({"name": entry.title(), "text": entry.text_view(), "state": state,
                              "here": here.text_view() if here is not None and state == "exists" else None, "on": state == "exists" and section.is_on(entry)})
            if items:
                sections.append({"id": section.id, "name": msg(f"pack.section.{section.id}"), "both": section.both, "items": items,
                                 "max": section.max, "room": max(section.max - section.used(), 0)})
        return {"token": token, **head, "sections": sections, "left": left}

    def apply(self, body: ApplyIn) -> dict[str, Any]:
        with self._lock:
            if self._read is None or not secrets.compare_digest(self._read[0], body.token):
                raise HTTPException(409, msg("pack.gone"))
            _, head, content = self._read
            steps: list[dict[str, Any]] = []
            failed: list[dict[str, str]] = []
            counts = {"added": 0, "replaced": 0}
            earlier = self._undo()
            note: list[dict[str, Any]] | None = None  # what the undo note on the disk holds, if this import wrote it
            if any(len(chosen) not in (0, len(content[name])) for name, chosen in body.choices.items() if name in content):
                raise HTTPException(422, msg("pack.gone"))
            for section in self._sections():
                entries, choices = content.get(section.id, []), body.choices.get(section.id, [])
                if not choices or not entries:
                    continue
                mine: list[dict[str, Any]] = []
                try:
                    for entry, choice in zip(entries, choices):
                        if choice == "keep":
                            continue
                        here = section.match(entry)
                        if here is not None and here.model_dump() == entry.model_dump():
                            continue
                        if here is not None and choice == "add":  # there meanwhile: nothing is replaced without the choice for it
                            failed.append({"section": section.id, "name": entry.title(), "reason": msg("pack.bad.meanwhile")})
                            continue
                        try:
                            if here is not None and choice == "both":
                                entry = self._renamed(section, entry)
                            step = section.write(entry, choice == "replace", body.skills_on)
                        except ContextError as exc:
                            failed.append({"section": section.id, "name": entry.title(), "reason": str(exc)})
                            continue
                        mine.append({"section": section.id, "name": entry.title(), **step})
                    if mine:
                        self._save_note(head["name"], [*steps, *mine])  # before anything of the person is replaced
                        note = [*steps, *mine]
                        section.finish()
                        steps += mine
                except (OSError, Refused, ContextError) as exc:
                    log.warning("Import of a package: %s could not be saved: %s", section.id, type(exc).__name__)
                    failed.append({"section": section.id, "name": msg(f"pack.section.{section.id}"), "reason": getattr(exc, "strerror", None) or str(exc)})
            for step in steps:
                counts[step["do"]] += 1
            done = [{"section": msg(f"pack.section.{s['section']}"), "name": s["name"], "do": s["do"],
                     "off": s["section"] == "skills" and not body.skills_on} for s in steps]
            if steps:
                self._read = None
            if note is not None and note != steps:
                self._correct_note(head["name"], steps, earlier)
            return {**counts, "done": done, "failed": failed, "undo": self.undo_view()}

    def _save_note(self, name: str, steps: list[dict[str, Any]]) -> None:
        write_json(self.undo_path, {"version": NOTE_VERSION, "at": now_iso(), "name": name, "steps": steps}, mode=0o600)

    def _correct_note(self, name: str, steps: list[dict[str, Any]], earlier: dict[str, Any] | None) -> None:
        """The last section was not saved: the note names only what was done, or is again the one of the import before."""
        try:
            if steps:
                self._save_note(name, steps)
            elif earlier is not None:
                write_json(self.undo_path, earlier, mode=0o600)
            else:
                self.undo_path.unlink(missing_ok=True)
        except OSError:  # it names too much then, and the undo passes over what was never changed
            log.warning("The undo note of an import could not be corrected")

    @staticmethod
    def _renamed(section: Section, entry: _Entry) -> _Entry:
        name = entry.title()
        for n in range(2, 1000):
            tail = f" ({n})"
            limit = 40 if section.id in ("personas", "manners") else 50
            other = entry.model_copy(update={"name": name[: limit - len(tail)].rstrip() + tail})
            if section.match(other) is None:
                return other
        raise ContextError(msg("pack.bad.entry"))

    def mark_earlier(self) -> None:
        """Entries of an import from before the mark `imported`: the undo note is the only trace of where they came from."""
        with self._lock:
            note = self._undo()
            if note is None or note.get("version") != 1:
                return
            sections = {s.id: s for s in self._sections() if isinstance(s, (_Store, Instruction))}
            for step in note["steps"]:
                section = sections.get(step.get("section")) if isinstance(step, dict) else None
                if section is not None:
                    try:
                        section.mark(step)
                    except (KeyError, TypeError, AttributeError, ContextError, OSError):
                        log.warning("An entry of an earlier import could not be marked")

    # ---- Undo
    def _undo(self) -> dict[str, Any] | None:
        data = read_json(self.undo_path, None)
        ok = isinstance(data, dict) and isinstance(data.get("steps"), list) and data["steps"]
        return data if ok else None

    def undo_view(self) -> dict[str, Any] | None:
        data = self._undo()
        return {"at": data.get("at"), "name": str(data.get("name") or ""), "count": len(data["steps"])} if data else None

    def undo(self) -> dict[str, Any]:
        with self._lock:
            data = self._undo()
            if data is None:
                raise HTTPException(409, msg("pack.no_undo"))
            kept: list[str] = []
            undone = 0
            for section in self._sections():
                for step in reversed([s for s in data["steps"] if isinstance(s, dict) and s.get("section") == section.id]):
                    try:
                        done = section.undo(step)
                    except (KeyError, ContextError):
                        done = False
                    if done:
                        undone += 1
                    else:
                        kept.append(str(step.get("name") or ""))
                section.finish()
            self.undo_path.unlink(missing_ok=True)
            return {"undone": undone, "kept": kept}


def register(app: Any, studio: Any) -> None:
    packs = Packs(studio)
    packs.mark_earlier()

    @app.get(PREFIX)
    async def pack_contents():
        return await run_in_threadpool(packs.contents)

    @app.post(PREFIX + "/export")
    async def export_pack(body: ExportIn):
        data, name = await run_in_threadpool(packs.export, body)
        return Response(data, media_type="application/json", headers={
            "Content-Disposition": f"attachment; filename=\"studio{SUFFIX}\"; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store"})

    @app.post(READ_PATH)
    async def read_file(request: Request):
        try:
            return await run_in_threadpool(packs.read, await request.body())
        except PackError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post(PREFIX + "/apply")
    async def apply_pack(body: ApplyIn):
        result = await run_in_threadpool(packs.apply, body)
        studio.publish_status()
        return result

    @app.post(PREFIX + "/undo")
    async def undo_pack():
        result = await run_in_threadpool(packs.undo)
        studio.publish_status()
        return result

