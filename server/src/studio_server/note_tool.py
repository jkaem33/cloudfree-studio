"""The chat model may suggest a note about the person; only their click saves it.

The model gets the tool "suggest_note" beside images and skills. It calls it at the end of an answer
in which the person said something lasting about themselves, so a suggestion costs no run of its own.
The call never shows in the text. `finish` in `Assistant._start_chat_run` turns it into
`note_suggestions: [{id, text, state}]` on the answer, and the page shows its card for a new note.

- The tool is always offered while the setting `suggest_notes` is on (not in a temporary chat):
  taking it away in the middle of a chat would change the system message and with it the prompt cache.
  What counts is checked afterwards (`suggestion`): no suggestion once text of others is in the chat
  (documents, passages, other chats; a picture does not count, the person sees what is saved), none that says what a note says already, and none that
  came before in this chat. A refused one is kept in the chat (`refused_notes`), also after its answer went.
- A note that no longer holds: the model may name it (`replaces`, kept with the suggestion as its id). That and what
  note_match.py finds is asked about when the person saves (`save`), never decided for them.
- The history does not repeat the call: other models' templates want a result after a call. The held
  cache of the chat keeps it, which only tells the model that it has asked already (`only`).
- A model that calls the tool without having answered gets one more round (`go_on`).

API: `POST /api/chats/{id}/note-suggestions/{suggestion_id}` `{action: "save"|"refuse", text?, projekt_id?, ask?, replaces?}`,
`POST /api/notizen` `{text, projekt_id?, ask?, replaces?}`: with `ask`, 409 `{code: "note_known", notes}` instead of saving
beside notes that say something else; `replaces` takes their place. `POST /api/notizen/{id}/restore` brings them back.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import chat_tool, i18n
from .chat_context import NOTE_MAX, ContextError, _clean_line
from .chats import has_text_of_others
from .i18n import msg
from .note_match import SAME_SHARE, against, covers
from .visible_text import own_marks, visible

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio

TOOL_NAME = "suggest_note"
REFUSED_MAX = 50

i18n.register({
    "notes.tool": {
        "en": "Suggests one short note about the user for future chats. Use it only when the user has just said "
              "something lasting about themselves or about how they want things (name, family, work, health, taste, "
              "a standing rule) that is not in the notes yet, or that a note no longer holds. Not for questions, tasks, passing moods or guesses. "
              "Write your whole answer first and call this once at the very end; do not mention it in the answer. "
              "The user decides whether the note is saved.",
        "de": "Schlägt eine kurze Notiz über den Nutzer für künftige Chats vor. Nur aufrufen, wenn der Nutzer gerade "
              "etwas Dauerhaftes über sich oder darüber gesagt hat, wie er etwas haben möchte (Name, Familie, Arbeit, "
              "Gesundheit, Geschmack, eine feste Regel), und es noch nicht in den Notizen steht oder eine Notiz nicht "
              "mehr stimmt. Nicht bei Fragen, "
              "Aufgaben, Stimmungen oder Vermutungen. Schreib zuerst deine ganze Antwort und ruf das Werkzeug einmal "
              "ganz am Ende auf; erwähne es in der Antwort nicht. Der Nutzer entscheidet, ob die Notiz gespeichert wird.",
    },
    "notes.tool.text": {
        "en": "One sentence as the user would write it about themselves, for example “I am a vegetarian.”",
        "de": "Ein Satz, wie der Nutzer ihn selbst über sich schreiben würde, zum Beispiel „Ich esse kein Fleisch.“",
    },
    "notes.tool.replaces": {
        "en": "Only if one of the notes is no longer true because of this: the text of that note, word for word.",
        "de": "Nur wenn eine der Notizen dadurch nicht mehr stimmt: der Text dieser Notiz, Wort für Wort.",
    },
    "notes.tool.go_on": {
        "en": "The note is suggested to the user. Now write your answer.",
        "de": "Die Notiz ist dem Nutzer vorgeschlagen. Schreib jetzt deine Antwort.",
    },
    "notes.suggestion_gone": {
        "en": "This suggestion does not exist (anymore).",
        "de": "Diesen Vorschlag gibt es nicht (mehr).",
    },
})


def tool_spec() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": msg("notes.tool"),
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "description": msg("notes.tool.text")},
                               "replaces": {"type": "string", "description": msg("notes.tool.replaces")}},
                "required": ["text"],
            },
        },
    }


def _calls(raw: str) -> list[dict[str, Any]]:
    return [c for c in chat_tool.parse_calls(raw) if c.get("name") == TOOL_NAME]


def suggested(raw: str, field: str = "text") -> str | None:
    """The text of the first call in the held-back part of an answer, or the note it says is no longer true (`replaces`)."""
    text = next((str(c["arguments"].get(field) or "") for c in _calls(raw)), "")
    return _clean_line(visible(text), NOTE_MAX + 1) or None  # the card must show all that is saved


def only(raw: str) -> bool:
    """Nothing but complete calls of this tool: the held cache may stay valid."""
    calls = chat_tool.parse_calls(raw)
    return bool(calls) and all(c.get("name") == TOOL_NAME for c in calls) and not _without_calls(raw)


def _without_calls(raw: str) -> str:
    return chat_tool.split_calls(raw or "")[1].strip()


def text_after(raw: str) -> str:
    """What the model wrote behind the call although it should not: that is still its answer."""
    rest = _without_calls(raw) if _calls(raw) else ""
    return "" if chat_tool.OPEN_TAG in rest else own_marks(raw, rest)


def go_on(raw: str, answer: str) -> list[dict[str, Any]]:
    """The call came before any answer: the messages for one more round, else []."""
    text = suggested(raw)
    if answer.strip() or text is None or not only(raw):
        return []
    call = {"type": "function", "function": {"name": TOOL_NAME, "arguments": {"text": text}}}
    return [{"role": "assistant", "content": "", "tool_calls": [call]}, {"role": "tool", "content": msg("notes.tool.go_on")}]


def suggestion(text: str | None, chat: dict[str, Any], notes: list[dict[str, Any]], replaces: str | None = None) -> dict[str, Any] | None:
    """The suggestion for the answer, or None. `notes`: those the model gets in this chat; `replaces`: the one it says is over."""
    if not text or len(text) > NOTE_MAX or has_text_of_others(chat):
        return None
    earlier = [str(s.get("text") or "") for m in chat.get("messages") or [] for s in m.get("note_suggestions") or [] if isinstance(s, dict)]
    if any(covers(old, text, SAME_SHARE) for old in [*earlier, *(str(r) for r in chat.get("refused_notes") or [])]):
        return None
    named = next((n for n in notes if replaces and covers(n["text"], replaces) and not covers(n["text"], text)), None)
    said = max((str(n.get("updated_at") or "") for n in notes if covers(n["text"], text)), default=None)
    # a note says so already: worth a question only if a newer one says something else
    if said is not None and not any(str(n.get("updated_at") or "") > said for n in notes if n is named or against(n["text"], text)):
        return None
    return {"id": secrets.token_hex(6), "text": text, "state": "open", **({"replaces": named["id"]} if named else {})}


# ---- API --------------------------------------------------------------------------------------
class NoteKnown(ContextError):
    """Other notes say something else about the same thing: the page shows them and asks."""

    def __init__(self, notes: list[dict[str, Any]]) -> None:
        super().__init__(msg("context.note_known"), 409)
        self.extra = {"code": "note_known", "notes": notes}


class NoteChoice(BaseModel):
    # Refuse with the notes that say something else (`NoteKnown`) instead of saving beside them
    ask: bool = False
    # The person's answer: this note takes the place of these
    replaces: list[str] = Field(default_factory=list, max_length=100)


def save(studio: "Studio", text: str, projekt_id: str | None, choice: NoteChoice, named: str | None = None) -> dict[str, Any]:
    """Save a note, for the card in the chat and the list in the settings. `named`: a note the model says is no longer true."""
    pid = studio.projekte.check_id(projekt_id)
    if choice.ask and not choice.replaces:
        known = studio.context.notes_against(text, pid)
        if named and all(n["id"] != named for n in known):
            known += [n for n in studio.context.notes_view() if n["id"] == named and not covers(n["text"], text)]
        if known:
            raise NoteKnown(known)
    return studio.context.notes.add(text, pid, choice.replaces)


class AnswerSuggestionIn(NoteChoice):
    action: Literal["save", "refuse"]
    # The person may change the text before saving, and choose for whom it is
    text: str | None = Field(default=None, max_length=2000)
    projekt_id: str | None = Field(default=None, max_length=20)


def register(app: FastAPI, studio: "Studio") -> None:
    @app.post("/api/notizen/{note_id}/restore")
    async def restore_note(note_id: str):
        note = studio.context.notes.restore(note_id)
        if note is None:
            raise HTTPException(404, msg("app.note_missing"))
        return note

    @app.post("/api/chats/{chat_id}/note-suggestions/{suggestion_id}")
    async def answer_suggestion(chat_id: str, suggestion_id: str, body: AnswerSuggestionIn):
        chat = studio.chats.get(chat_id)
        found = next(
            ((m, s) for m in (chat or {}).get("messages") or [] for s in m.get("note_suggestions") or []
             if isinstance(s, dict) and s.get("id") == suggestion_id), None)
        if chat is None or found is None:
            raise HTTPException(404, msg("notes.suggestion_gone"))
        message, entry = found
        note = None
        if body.action == "save":
            note = save(studio, body.text if body.text is not None else str(entry["text"]), body.projekt_id, body, entry.get("replaces"))
        else:
            studio.chats.patch(chat_id, {"refused_notes": [*(chat.get("refused_notes") or []), entry["text"]][-REFUSED_MAX:]})
        state = "saved" if note else "refused"
        rows = [{**s, "state": state} if s is entry else s for s in message["note_suggestions"]]
        studio.chats.update_message(chat_id, message["id"], {"note_suggestions": rows})
        return {"note": note, "note_suggestions": rows}
