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
- The history does not repeat the call: other models' templates want a result after a call. The held
  cache of the chat keeps it, which only tells the model that it has asked already (`only`).
- A model that calls the tool without having answered gets one more round (`go_on`).

API: `POST /api/chats/{id}/note-suggestions/{suggestion_id}` `{action: "save"|"refuse", text?, projekt_id?}`.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import chat_tool, i18n
from .chat_context import NOTE_MAX, _clean_line
from .chat_search import _stems
from .chats import has_text_of_others
from .i18n import msg
from .visible_text import own_marks, visible

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio

TOOL_NAME = "suggest_note"
REFUSED_MAX = 50
# So much of a new text must be in an old one to count as the same
SAME_SHARE = 0.75

i18n.register({
    "notes.tool": {
        "en": "Suggests one short note about the user for future chats. Use it only when the user has just said "
              "something lasting about themselves or about how they want things (name, family, work, health, taste, "
              "a standing rule) that is not in the notes yet. Not for questions, tasks, passing moods or guesses. "
              "Write your whole answer first and call this once at the very end; do not mention it in the answer. "
              "The user decides whether the note is saved.",
        "de": "Schlägt eine kurze Notiz über den Nutzer für künftige Chats vor. Nur aufrufen, wenn der Nutzer gerade "
              "etwas Dauerhaftes über sich oder darüber gesagt hat, wie er etwas haben möchte (Name, Familie, Arbeit, "
              "Gesundheit, Geschmack, eine feste Regel), und es noch nicht in den Notizen steht. Nicht bei Fragen, "
              "Aufgaben, Stimmungen oder Vermutungen. Schreib zuerst deine ganze Antwort und ruf das Werkzeug einmal "
              "ganz am Ende auf; erwähne es in der Antwort nicht. Der Nutzer entscheidet, ob die Notiz gespeichert wird.",
    },
    "notes.tool.text": {
        "en": "One sentence as the user would write it about themselves, for example “I am a vegetarian.”",
        "de": "Ein Satz, wie der Nutzer ihn selbst über sich schreiben würde, zum Beispiel „Ich esse kein Fleisch.“",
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
                "properties": {"text": {"type": "string", "description": msg("notes.tool.text")}},
                "required": ["text"],
            },
        },
    }


def _calls(raw: str) -> list[dict[str, Any]]:
    return [c for c in chat_tool.parse_calls(raw) if c.get("name") == TOOL_NAME]


def suggested(raw: str) -> str | None:
    """The text of the first call in the held-back part of an answer."""
    text = next((str(c["arguments"].get("text") or "") for c in _calls(raw)), "")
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


def _covers(old: str, new: str) -> bool:
    """Does `old` already say what `new` says?"""
    words = set(_stems(new))
    if not words:
        return _clean_line(old, NOTE_MAX).casefold() == _clean_line(new, NOTE_MAX).casefold()
    return len(words & set(_stems(old))) / len(words) >= SAME_SHARE


def suggestion(text: str | None, chat: dict[str, Any], notes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The suggestion for the answer, or None. `notes`: those the model gets in this chat."""
    if not text or len(text) > NOTE_MAX or has_text_of_others(chat):
        return None
    earlier = [str(s.get("text") or "") for m in chat.get("messages") or [] for s in m.get("note_suggestions") or [] if isinstance(s, dict)]
    known = [*earlier, *(str(n.get("text") or "") for n in notes), *(str(r) for r in chat.get("refused_notes") or [])]
    if any(_covers(old, text) for old in known):
        return None
    return {"id": secrets.token_hex(6), "text": text, "state": "open"}


# ---- API --------------------------------------------------------------------------------------
class AnswerSuggestionIn(BaseModel):
    action: Literal["save", "refuse"]
    # The person may change the text before saving, and choose for whom it is
    text: str | None = Field(default=None, max_length=2000)
    projekt_id: str | None = Field(default=None, max_length=20)


def register(app: FastAPI, studio: "Studio") -> None:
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
            note = studio.context.notes.add(body.text if body.text is not None else str(entry["text"]), studio.projekte.check_id(body.projekt_id))
        else:
            studio.chats.patch(chat_id, {"refused_notes": [*(chat.get("refused_notes") or []), entry["text"]][-REFUSED_MAX:]})
        state = "saved" if note else "refused"
        rows = [{**s, "state": state} if s is entry else s for s in message["note_suggestions"]]
        studio.chats.update_message(chat_id, message["id"], {"note_suggestions": rows})
        return {"note": note, "note_suggestions": rows}
