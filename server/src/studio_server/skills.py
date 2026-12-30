"""Skills: saved instructions the chat model fetches by itself when a question calls for one.

A skill has a name, one sentence that says when it applies, and the instruction. The model sees
only the names and sentences of the switched-on skills, in the description of the tool
"anleitung_laden" (load instruction). When it calls the tool, `Assistant._run` hands the
instruction over and the model writes on. So thirty long instructions cost nothing until one is
needed. The answer keeps `skills: [{id, name}]`, and the history repeats the call with the text of
today, so the next question still has it.

A skill can also be chosen by hand for one message (`skill` on the own message, a copy of name and
text). That works in image mode too, where a model has no tools.

Only the person writes skills (`skills.json`); the model cannot change them. One from a file carries
`imported: true`: while it is switched on, its name and sentence stand in every prompt, so connected
programs ask before each call. The tool name stays as it is (stored data), like the one of `chat_tool.py`.
"""

from __future__ import annotations

import secrets
from typing import Any

from . import i18n
from .chat_context import ContextError, _clean_block, _clean_line, _JsonList, origin_of, set_origin
from .i18n import msg
from .storage import now_iso

TOOL_NAME = "anleitung_laden"
NAME_MAX = 60
WHEN_MAX = 300
TEXT_MAX = 8000
SKILLS_MAX = 30
# How often one answer may fetch: after that the model has to write
ROUNDS_MAX = 2

i18n.register({
    "skills.needs_name": {"en": "The skill needs a name.", "de": "Der Skill braucht einen Namen."},
    "skills.needs_when": {
        "en": "Say in one sentence when the skill applies. The model decides by it.",
        "de": "Sag in einem Satz, wann der Skill gilt. Danach entscheidet das Modell.",
    },
    "skills.needs_text": {"en": "The instruction is empty.", "de": "Die Anleitung ist leer."},
    "skills.too_long": {
        "en": "Too long: at most {max} characters fit here.",
        "de": "Zu lang: Hier passen höchstens {max} Zeichen hinein.",
    },
    "skills.exists": {"en": "A skill with this name already exists.", "de": "Einen Skill mit diesem Namen gibt es schon."},
    "skills.too_many": {
        "en": "At most {max} skills. Delete one before you save a new one.",
        "de": "Höchstens {max} Skills. Lösch einen, bevor du einen neuen speicherst.",
    },
    "skills.missing": {"en": "This skill does not exist (anymore).", "de": "Diesen Skill gibt es nicht (mehr)."},
    # For the model
    "skills.tool": {
        "en": "Loads an instruction the user saved for a certain kind of task. If one of these fits the "
              "question, call it before you answer, then follow it. If none fits, answer without it.\n{list}",
        "de": "Lädt eine Anleitung, die der Nutzer für eine bestimmte Art von Aufgabe gespeichert hat. Passt eine "
              "davon zur Frage, ruf sie auf, bevor du antwortest, und halte dich dann daran. Passt keine, "
              "antworte ohne.\n{list}",
    },
    "skills.result": {
        "en": "Instruction “{name}”. Follow it for this task:\n\n{text}",
        "de": "Anleitung „{name}“. Halte dich bei dieser Aufgabe daran:\n\n{text}",
    },
    "skills.result_unknown": {
        "en": "There is no instruction with this name. Answer without it.",
        "de": "Eine Anleitung mit diesem Namen gibt es nicht. Antworte ohne sie.",
    },
    "skills.result_no_room": {
        "en": "This chat is too long for the instruction. Answer without it and say so in one sentence.",
        "de": "Der Chat ist für die Anleitung zu lang. Antworte ohne sie und sag das in einem Satz.",
    },
    "skills.by_hand": {
        "en": "Follow my saved instruction “{name}”:\n\n{text}",
        "de": "Halte dich an meine gespeicherte Anleitung „{name}“:\n\n{text}",
    },
})


def tool_spec(skills: list[dict[str, Any]]) -> dict[str, Any]:
    names = [s["name"] for s in skills]
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": msg("skills.tool", list="\n".join(f"- {s['name']}: {s['when']}" for s in skills)),
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "enum": names}},
                "required": ["name"],
            },
        },
    }


def as_tool_call(name: str) -> dict[str, Any]:
    return {"type": "function", "function": {"name": TOOL_NAME, "arguments": {"name": name}}}


def tool_result(skill: dict[str, Any] | None) -> str:
    return msg("skills.result", name=skill["name"], text=skill["text"]) if skill else msg("skills.result_unknown")


def no_room() -> str:
    return msg("skills.result_no_room")


def by_hand(skill: Any) -> str:
    """Text before the question for a skill chosen by hand; empty without one."""
    if not isinstance(skill, dict) or not skill.get("text"):
        return ""
    return msg("skills.by_hand", name=str(skill.get("name") or ""), text=str(skill["text"]))


class SkillStore(_JsonList):
    key = "skills"

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": item["id"],
            "name": _clean_line(str(item.get("name") or ""), NAME_MAX) or "Skill",
            "when": _clean_line(str(item.get("when") or ""), WHEN_MAX),
            "text": _clean_block(str(item.get("text") or ""), TEXT_MAX),
            "enabled": bool(item.get("enabled", True)),
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
            **origin_of(item),
        }

    def enabled(self) -> list[dict[str, Any]]:
        return [s for s in self.list() if s["enabled"] and s["when"] and s["text"]]

    def by_name(self, name: str) -> dict[str, Any] | None:
        wanted = _clean_line(name, NAME_MAX).casefold()
        return next((s for s in self.enabled() if s["name"].casefold() == wanted), None)

    @staticmethod
    def _validate(data: dict[str, Any], partial: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for field, clean, limit, empty in (
            ("name", _clean_line, NAME_MAX, "skills.needs_name"),
            ("when", _clean_line, WHEN_MAX, "skills.needs_when"),
            ("text", _clean_block, TEXT_MAX, "skills.needs_text"),
        ):
            if field in data or not partial:
                value = clean(str(data.get(field) or ""), limit + 1)
                if not value:
                    raise ContextError(msg(empty))
                if len(value) > limit:
                    raise ContextError(msg("skills.too_long", max=limit))
                out[field] = value
        if "enabled" in data or not partial:
            out["enabled"] = bool(data.get("enabled", True))
        return out

    def _check_name(self, items: list[dict[str, Any]], name: str, own_id: str = "") -> None:
        if any(i["id"] != own_id and self._normalize(i)["name"].casefold() == name.casefold() for i in items):
            raise ContextError(msg("skills.exists"), 409)

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = self._validate(data)
        with self._lock:
            items = self._load()
            if len(items) >= SKILLS_MAX:
                raise ContextError(msg("skills.too_many", max=SKILLS_MAX), 409)
            self._check_name(items, fields["name"])
            now = now_iso()
            item = {"id": secrets.token_hex(6), **fields, "created_at": now, "updated_at": now}
            set_origin(item, data)
            self._save([*items, item])
        return self._normalize(item)

    def update(self, item_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
        fields = self._validate(data, partial=True)
        with self._lock:
            items = self._load()
            item = next((i for i in items if i["id"] == item_id), None)
            if item is None:
                return None
            if "name" in fields:
                self._check_name(items, fields["name"], item_id)
            item.update(fields, updated_at=now_iso())
            set_origin(item, data)
            self._save(items)
        return self._normalize(item)

    def delete(self, item_id: str) -> bool:
        with self._lock:
            items = self._load()
            rest = [i for i in items if i["id"] != item_id]
            if len(rest) == len(items):
                return False
            self._save(rest)
            return True
