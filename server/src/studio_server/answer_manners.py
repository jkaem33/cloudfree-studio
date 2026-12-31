"""Answer manners: how the chat model answers, chosen per chat.

"Precise / Normal / Creative" are sampler settings; a manner is an instruction in the system message
(`ChatContext.build`). Three come with Studio (short, explain, learn), own ones have a name and an
instruction. A chat remembers its manner in `manner`; without the field it is "standard", which adds
nothing, so chats from before keep their prompt cache. An own manner that was deleted counts as
standard too. The setting `answer_manner` is the choice for new chats.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Response
from pydantic import BaseModel, Field

from .chat_context import ContextError, _clean_block, _clean_line, _JsonList, origin_of, set_origin
from .i18n import msg, register as texts
from .storage import now_iso

if TYPE_CHECKING:
    from fastapi import FastAPI

STANDARD = "standard"
BUILT_IN = ("short", "explain", "learn")
NAME_MAX = 40
TEXT_MAX = 1500
MANNERS_MAX = 20

texts({
    "manners.short": {
        "en": "Answer style: short. Get to the point in a few sentences or a short list. Leave out introductions, "
              "repetitions and closing remarks. Go into detail only when the user asks for it, but never drop a warning that matters.",
        "de": "Antwortstil: kurz. Komm in wenigen Sätzen oder einer kurzen Liste auf den Punkt. Lass Einleitungen, Wiederholungen und "
              "Schlusssätze weg. Geh nur ins Detail, wenn der Nutzer danach fragt, aber lass nie eine wichtige Warnung weg.",
    },
    "manners.explain": {
        "en": "Answer style: explaining. For what you recommend or do, say in one or two short sentences why. "
              "Explain a technical term in plain words when you use it for the first time.",
        "de": "Antwortstil: erklären. Sag zu dem, was du empfiehlst oder tust, in ein oder zwei kurzen Sätzen, warum. "
              "Erkläre einen Fachbegriff in einfachen Worten, wenn du ihn zum ersten Mal benutzt.",
    },
    "manners.learn": {
        "en": "Answer style: learning. Help the user to understand it and do it themselves instead of handing over a finished "
              "solution. Ask one short question back about what they know or would try, give a hint or the next step, and leave them a "
              "part they can manage. Say honestly whether their attempt is right and why. If they ask for the finished solution, give it.",
        "de": "Antwortstil: lernen. Hilf dem Nutzer, es zu verstehen und selbst zu machen, statt ihm eine fertige Lösung zu geben. Stell "
              "eine kurze Rückfrage, was er schon weiß oder versuchen würde, gib einen Hinweis oder den nächsten Schritt und überlass ihm "
              "einen Teil, den er schaffen kann. Sag ehrlich, ob sein Versuch stimmt und warum. Will er die fertige Lösung, gib sie ihm.",
    },
    "manners.own": {
        "en": "Answer style “{name}”, chosen by the user. Keep to it in every answer, also where something above says "
              "otherwise about length, form or tone:\n{text}",
        "de": "Antwortstil „{name}“, vom Nutzer gewählt. Halte dich in jeder Antwort daran, auch wo oben etwas anderes über "
              "Länge, Form oder Ton steht:\n{text}",
    },
    "manners.needs_name": {"en": "The answer style needs a name.", "de": "Der Antwortstil braucht einen Namen."},
    "manners.needs_text": {"en": "The answer style needs an instruction.", "de": "Der Antwortstil braucht eine Anweisung."},
    "manners.too_long": {"en": "Too long: at most {max} characters.", "de": "Zu lang: höchstens {max} Zeichen."},
    "manners.too_many": {"en": "At most {max} answer styles of your own are possible.", "de": "Mehr als {max} eigene Antwortstile gehen nicht."},
    "manners.exists": {"en": "There is already an answer style with this name.", "de": "Einen Antwortstil mit diesem Namen gibt es schon."},
    "manners.missing": {"en": "This answer style no longer exists.", "de": "Diesen Antwortstil gibt es nicht mehr."},
})


class MannerStore(_JsonList):
    """The own manners (`answer-manners.json`)."""

    key = "manners"

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": item["id"],
            "name": _clean_line(str(item.get("name") or ""), NAME_MAX) or "Manner",
            "text": _clean_block(str(item.get("text") or ""), TEXT_MAX),
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
            **origin_of(item),
        }

    @staticmethod
    def _validate(data: dict[str, Any], partial: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for field, clean, limit, empty in (
            ("name", _clean_line, NAME_MAX, "manners.needs_name"),
            ("text", _clean_block, TEXT_MAX, "manners.needs_text"),
        ):
            if field in data or not partial:
                value = clean(str(data.get(field) or ""), limit + 1)
                if not value:
                    raise ContextError(msg(empty))
                if len(value) > limit:
                    raise ContextError(msg("manners.too_long", max=limit))
                out[field] = value
        return out

    def _check_name(self, items: list[dict[str, Any]], name: str, own_id: str = "") -> None:
        if any(i["id"] != own_id and self._normalize(i)["name"].casefold() == name.casefold() for i in items):
            raise ContextError(msg("manners.exists"), 409)

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = self._validate(data)
        with self._lock:
            items = self._load()
            if len(items) >= MANNERS_MAX:
                raise ContextError(msg("manners.too_many", max=MANNERS_MAX), 409)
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

    def known(self, manner: Any) -> bool:
        return manner == STANDARD or manner in BUILT_IN or (isinstance(manner, str) and self.get(manner) is not None)

    def own_of(self, chat: dict[str, Any] | None) -> dict[str, Any] | None:
        """The own manner this chat uses, None for the ones that come with Studio."""
        manner = (chat or {}).get("manner")
        return self.get(manner) if isinstance(manner, str) and manner != STANDARD and manner not in BUILT_IN else None

    def text_for(self, chat: dict[str, Any] | None, lang: str | None = None) -> str:
        """The instruction for the system message; empty for the standard."""
        manner = (chat or {}).get("manner")
        if manner in BUILT_IN:
            return msg(f"manners.{manner}", lang)
        own = self.own_of(chat)
        return msg("manners.own", lang, name=own["name"], text=own["text"]) if own and own["text"] else ""


class MannerIn(BaseModel):
    # limits with their texts are in MannerStore
    name: str = Field(max_length=400)
    text: str = Field(max_length=20_000)


class MannerPatchIn(BaseModel):
    name: str | None = Field(default=None, max_length=400)
    text: str | None = Field(default=None, max_length=20_000)


def checked(studio: Any, manner: str | None) -> str | None:
    """What a chat stores for a chosen manner: None for the standard. Unknown ids are refused."""
    if manner is None or manner == STANDARD:
        return None
    if not studio.context.manners.known(manner):
        raise HTTPException(422, msg("manners.missing"))
    return manner


def for_new_chat(studio: Any, asked: str | None) -> str | None:
    """The manner of a new chat: the chosen one, else the one from the settings."""
    if asked is not None:
        return checked(studio, asked)
    default = studio.einstellungen.get("answer_manner")
    return default if default and default != STANDARD and studio.context.manners.known(default) else None


def register(app: FastAPI, studio: Any) -> None:
    store: MannerStore = studio.context.manners

    @app.get("/api/manners")
    async def list_manners():
        return {"manners": store.list(), "max": MANNERS_MAX}

    @app.post("/api/manners", status_code=201)
    async def create_manner(body: MannerIn):
        return store.create(body.model_dump())

    @app.patch("/api/manners/{manner_id}")
    async def update_manner(manner_id: str, body: MannerPatchIn):
        item = store.update(manner_id, body.model_dump(exclude_unset=True))
        if item is None:
            raise HTTPException(404, msg("manners.missing"))
        return item

    @app.delete("/api/manners/{manner_id}", status_code=204)
    async def delete_manner(manner_id: str):
        if not store.delete(manner_id):
            raise HTTPException(404, msg("manners.missing"))
        if studio.einstellungen.get("answer_manner") == manner_id:
            studio.einstellungen.update({"answer_manner": None})
        return Response(status_code=204)
