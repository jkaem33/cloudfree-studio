"""Spoken conversation in the chat ("Talk"): the short style of an answer that is read aloud.

Listening, writing down and reading aloud happen in the browser with the local models
(`web/src/lib/talk.ts`). What was said comes in as a normal message with `spoken: true`. The
instruction below stands before that one question and nowhere else: the system prompt and the
messages before it stay as they are, so the prompt cache of the chat stays valid.
"""

from __future__ import annotations

from typing import Any

from . import i18n
from .i18n import msg

i18n.register({
    "talk.spoken": {
        "en": "I am speaking with you and your answer is read aloud. Answer the way people talk: at most three "
              "short sentences, no lists, no tables, no headings. If I ask for something long, begin with the most "
              "important part and ask whether I want to hear more. What I said:",
        "de": "Ich spreche mit dir, und deine Antwort wird vorgelesen. Antworte so, wie man spricht: höchstens drei "
              "kurze Sätze, keine Listen, keine Tabellen, keine Überschriften. Wenn ich etwas Langes möchte, beginne "
              "mit dem Wichtigsten und frag, ob ich mehr hören will. Ich habe gesagt:",
    },
})


def style(message: dict[str, Any] | None) -> str:
    """Text before a spoken question; empty for a written one."""
    return msg("talk.spoken") if isinstance(message, dict) and message.get("spoken") is True else ""
