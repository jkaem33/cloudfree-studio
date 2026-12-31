"""Beside the answers of a chat: a side question, and what fills the context.

- **Side question** (`POST …/aside`): the chat model answers with the whole chat in mind, but neither question nor
  answer goes into the history or onto the disk. The run goes on from the same history as the next question, so the
  prompt cache of the chat applies; it is not confirmed, so the next real question starts from the old mark again.
  Earlier side questions of the same window go along in the text. Closing the window stops it.
- **What fills the chat** (`GET …/context`): an estimate per part, scaled to what was measured after the last answer.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import condense, connections, note_tool, skills
from .chat_images import MAX_IMAGES_IN_CONTEXT, TOKENS_PER_IMAGE
from .chat_sources import render_chats
from .documents import render_for_prompt, render_parts, text_tokens
from .i18n import msg, register as texts
from .knowledge import render_passages
from .research import render as render_research
from .storage import now_iso

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .assistant import Run

ASIDE_TOKENS = 2048
ASIDE_EARLIER = 6
ASIDE_CHARS = 4_000
DOCUMENTS_NAMED = 8

texts({
    "prompt.aside": {
        "en": "A side question while we work on this. Answer it briefly and directly. It does not change what we are doing, and neither "
              "the question nor your answer stays in this conversation. Do not call any tool.\n\n{question}",
        "de": "Eine Zwischenfrage, während wir hieran arbeiten. Beantworte sie kurz und direkt. Sie ändert nichts an dem, was wir tun, und "
              "weder die Frage noch deine Antwort bleiben in diesem Gespräch. Ruf dabei kein Werkzeug auf.\n\n{question}",
    },
    "prompt.aside.about": {"en": "It is about this passage:\n{quote}", "de": "Es geht um diese Stelle:\n{quote}"},
    "prompt.aside.earlier": {
        "en": "Side questions so far, with your answers:\n{list}",
        "de": "Bisherige Zwischenfragen mit deinen Antworten:\n{list}",
    },
    "prompt.aside.pair": {"en": "Question: {q}\nAnswer: {a}", "de": "Frage: {q}\nAntwort: {a}"},
    "aside.no_model": {
        "en": "“{name}” cannot answer right now: {reason}",
        "de": "„{name}“ kann gerade nicht antworten: {reason}",
    },
})


class Earlier(BaseModel):
    question: str = Field(max_length=ASIDE_CHARS)
    answer: str = Field(max_length=20_000)


class AsideIn(BaseModel):
    question: str = Field(min_length=1, max_length=ASIDE_CHARS)
    # The passage it is about, marked in the chat
    quote: str | None = Field(default=None, max_length=8_000)
    earlier: list[Earlier] = Field(default_factory=list, max_length=20)


def aside_text(body: AsideIn) -> str:
    parts = []
    if body.earlier:
        parts.append(msg("prompt.aside.earlier", list="\n\n".join(
            msg("prompt.aside.pair", q=e.question, a=e.answer[:2_000]) for e in body.earlier[-ASIDE_EARLIER:])))
    if body.quote and body.quote.strip():
        parts.append(msg("prompt.aside.about", quote="\n".join(f"> {line}" for line in body.quote.strip().splitlines())))
    return msg("prompt.aside", question="\n\n".join([*parts, body.question.strip()]))


def start_aside(studio: Any, chat_id: str, body: AsideIn) -> "Run":
    from .assistant import Run

    assistant = studio.assistant
    chat = assistant.check_can_start(chat_id)
    text = aside_text(body)
    question = {"role": "user", "content": text}
    assistant._check_room(chat, chat["messages"], question, "off")
    prompt = assistant._chat_prompt({**chat, "messages": [*chat["messages"], question]}, False)
    assistant.mark(chat, prompt.tools)  # the answer can go into the message field or into a new chat
    # no `chat_id`: for the chat and its list nothing happens here
    run = Run(kind="aside")
    from .llm import flat_images

    images = flat_images(prompt.messages) if prompt.vision else []
    assistant._spawn(
        run, prompt.messages, False, lambda answer, thought, stats: {"text": answer.strip()},
        profile="normal", max_tokens=ASIDE_TOKENS, vision=prompt.vision,
        **({"cache": prompt.cache} if prompt.cache is not None else {}),
        **({"images": images} if images else {}),
        **({"tools": prompt.tools, "tools_fallback": prompt.fallback} if prompt.tools else {}),
    )
    return run


# ---- What fills the chat -------------------------------------------------------------
def parts(studio: Any, chat: dict[str, Any]) -> dict[str, Any]:
    """Tokens per part of what the model reads with the next question: [{"key", "tokens", "count"?, "items"?}]."""
    assistant = studio.assistant
    found: dict[str, dict[str, Any]] = {}

    def add(key: str, tokens: float, count: int = 0, name: str | None = None) -> None:
        if tokens <= 0:
            return
        part = found.setdefault(key, {"key": key, "tokens": 0.0, "count": 0, "items": []})
        part["tokens"] += tokens
        part["count"] += count
        if name:
            part["items"].append({"name": name, "tokens": tokens})

    if studio.context is not None:
        for key, text in studio.context.sections(chat):
            add(key, text_tokens(text))
    for tool in assistant._tools(chat):
        name = tool["function"]["name"]
        key = "skills" if name == skills.TOOL_NAME else "notes_tool" if name == note_tool.TOOL_NAME else (
            "connections" if connections.is_call(name) else "image_tool")
        add("tools" if key in ("notes_tool", "image_tool") else key, text_tokens(repr(tool)), 1)

    ranges = condense.active(chat)
    for lo, hi, r in ranges:
        add("condensed", text_tokens(msg("condense.request")) + text_tokens(str(r["text"])), hi - lo + 1)
    inside = {i for lo, hi, _ in ranges for i in range(lo, hi + 1)}
    pictures = 0
    for i, m in enumerate(chat.get("messages") or []):
        if i in inside:
            continue
        content = text_tokens(str(m.get("content") or ""))
        if m.get("role") == "assistant":
            add("answers", content, 1)
            for s, now in zip(m.get("skills") or [], assistant._found_skills(m.get("skills") or [])):
                add("skills", text_tokens(skills.tool_result(now)), 0, str(s.get("name") or ""))
            if m.get("calls"):
                add("connections", text_tokens(repr(connections.Connections.messages(m["calls"]))))
            continue
        if m.get("role") != "user":
            continue
        add("questions", content, 1)
        for d in m.get("documents") or []:
            if isinstance(d, dict):
                add("documents", text_tokens(render_for_prompt(d)), 1, str(d.get("name") or ""))
        for d in m.get("document_parts") or []:
            if isinstance(d, dict):
                add("documents", text_tokens(render_parts([d])), 0, str(d.get("name") or ""))
        if m.get("wissen"):
            add("passages", text_tokens(render_passages(m["wissen"]) or ""), len(m["wissen"]))
        if m.get("chat_sources"):
            add("chats", text_tokens(render_chats(m["chat_sources"])), len(m["chat_sources"]))
        if m.get("research"):
            add("passages", text_tokens(render_research(m) or ""))
        if m.get("skill"):
            add("skills", text_tokens(skills.by_hand(m["skill"])), 0, str(m["skill"].get("name") or ""))
        pictures += sum(1 for p in m.get("images") or [] if isinstance(p, dict))
    if pictures and studio.llm.vision:
        shown = min(pictures, MAX_IMAGES_IN_CONTEXT)
        add("images", shown * TOKENS_PER_IMAGE, shown)

    info = studio.chat_context_info(chat)
    total = sum(p["tokens"] for p in found.values())
    measured = info["tokens"] if info["tokens"] and assistant.context_tokens(chat) is not None else None
    # what is estimated here and what was measured differ by the way the model counts words
    scale = measured / total if measured and total else 1.0
    out = []
    for p in found.values():
        items = sorted(p["items"], key=lambda x: -x["tokens"])[:DOCUMENTS_NAMED]
        out.append({"key": p["key"], "tokens": round(p["tokens"] * scale), **({"count": p["count"]} if p["count"] else {}),
                    **({"items": [{"name": x["name"], "tokens": round(x["tokens"] * scale)} for x in items]} if items else {})})
    used = measured or round(total)
    return {**info, "tokens": used, "estimated": measured is None, "parts": sorted(out, key=lambda p: -p["tokens"]),
            "free": max(0, info["limit"] - used), "condensed": condense.view(chat),
            "can_condense": condense.pick(chat, keep=0) is not None, "at": now_iso()}


def register(app: "FastAPI", studio: Any, chat_stream: Callable[..., Any]) -> None:
    @app.post("/api/chats/{chat_id}/aside")
    async def aside(chat_id: str, body: AsideIn):
        """SSE like an answer; ends with the request."""
        if not body.question.strip():
            raise HTTPException(422, msg("app.message_empty"))
        return chat_stream(start_aside(studio, chat_id, body), True)

    @app.get("/api/chats/{chat_id}/context")
    async def context(chat_id: str):
        chat = studio.chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        return parts(studio, chat)
