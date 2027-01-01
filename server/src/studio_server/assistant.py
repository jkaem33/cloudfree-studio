"""Chat answers and the prompt helper: take the workbench, load the model, stream.

Every answer runs as its own asyncio task and writes events into a queue. The SSE stream
only reads from it. So a chat answer keeps running and is saved even if the connection
drops (iPhone locked, for example); the stop button (`POST /api/chats/{id}/stop`) ends
it after the next token. The prompt helper saves nothing and therefore stops when the
client leaves.

Resuming: every answer keeps a numbered event log (SSE `id` "<run>-<n>"). If the
connection drops (Mac sleeps, tab reloads, Safari in the background),
`GET /api/chats/{id}/stream?run=<run>&after=<n>` fetches exactly the missing events and
then follows the live text. Finished answers stay available for `RESUME_KEEP_SECONDS`.

Texts for the person (errors, waiting reasons) come from the catalog (`assistant.*`) in
the language of the request that started the run (contextvars carry it into the task).
"""

from __future__ import annotations

import asyncio
import logging
import math
import secrets
import threading
import time
import traceback
from contextlib import ExitStack, aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, ContextManager, Coroutine

from . import chat_tool, choices, condense, connections, i18n, note_tool, platform_support, skills, talk
from .api_tools import ToolsUnsupported
from .i18n import msg
from .chat_images import MAX_IMAGES_IN_CONTEXT, TOKENS_PER_IMAGE
from .chat_context import ChatContext, history_key
from .chat_sources import render_chats
from .chats import ChatStore, has_foreign_text, has_skill_text, last_message_id, passes_on_skill_text
from .documents import estimate_tokens, message_text, prompt_tokens, render_parts, text_tokens
from .config import MODEL_NAME
from .events import sse
from .helper import PROMPT_MAX_TOKENS, HelperService
from .llm import (
    CONTEXT_LIMIT, CONTEXT_WARN, PROMPT_HELPER_SYSTEM, BackendGone, CacheUse, ContextFull, LLMService, Unresponsive, flat_images,
    max_tokens_for, thinking_level,
)
from .workbench import Holder, Workbench
from .knowledge import render_passages
from .research import render as render_research
from .storage import now_iso

# Text chat while Qwen is loaded in image mode (mlx-vlm, without prompt cache): from this
# much history on, reloading to mlx-lm (5–15 s) pays off more than recomputing everything.
TEXT_RELOAD_MIN_TOKENS = 2000

WAITING_REFRESH_SECONDS = 5.0
# a chat answer in progress is saved this often (crash: "interrupted")
PARTIAL_SAVE_SECONDS = 3.0
# a finished answer can still be resumed this long (events up to "done")
RESUME_KEEP_SECONDS = 300.0
# "Summarize and continue": request to Qwen (as the last user message, so the chat's
# prompt cache applies) and length of the summary
i18n.register({
    "prompt.summary.instruction": {
        "en": (
            "Summarize our conversation so far for a continuation in a new chat. Record what it "
            "is about, important facts, numbers, names and decisions, open questions and what I "
            "planned to do next. Write briefly in bullet points in English, at most 300 words, "
            "without introduction and without closing sentence."
        ),
        "de": (
            "Fasse unser bisheriges Gespräch für eine Fortsetzung in einem neuen Chat zusammen. "
            "Halte fest, worum es geht, wichtige Fakten, Zahlen, Namen und Entscheidungen, offene Fragen "
            "und was ich als Nächstes vorhatte. Schreib knapp in Stichpunkten auf Deutsch, höchstens "
            "300 Wörter, ohne Einleitung und ohne Schlusssatz."
        ),
    },
    "prompt.summary.no_tool": {
        "en": " Do not call any tool and do not order any images.",
        "de": " Ruf dabei kein Werkzeug auf und bestell keine Bilder.",
    },
})


def summary_instruction(lang: str | None = None) -> str:
    """"Summarize and continue": instruction to Qwen in the UI language."""
    return i18n.msg("prompt.summary.instruction", lang)


# German texts (kept for callers that import them); see summary_instruction()
SUMMARY_INSTRUCTION = summary_instruction("de")
SUMMARY_NO_TOOL = i18n.msg("prompt.summary.no_tool", "de")
SUMMARY_MAX_TOKENS = 2048
# small buffer on top of base instruction, notes and answer budget when documents come along
DOCS_RESERVE_TOKENS = 1024
# Measurements that hold for the whole answer as soon as one part of it has them
THINKING_NOTES = ("thinking_cut", "thinking_unlimited")
# Room for an answer that must stay free after a fetched skill
SKILL_ROOM_TOKENS = 2048
# About one page of text (web: lib/amount.ts)
PAGE_TOKENS = 500

i18n.register({
    "assistant.full": {
        "en": "This chat is full: the model can keep about {limit} pages of text in view. Summarize it and continue in a new chat.",
        "de": "Dieser Chat ist voll: Das Modell behält etwa {limit} Seiten Text im Blick. Fass ihn zusammen und mach in einem neuen Chat weiter.",
    },
    "assistant.docs_too_big": {
        "en": "That no longer fits into this chat: your attachments need room for about {need}, and there is room for {free}.",
        "de": "Das passt nicht mehr in diesen Chat: Deine Anhänge brauchen Platz für etwa {need}, frei ist Platz für {free}.",
    },
    "assistant.text_too_big": {
        "en": "Your message is too long for this chat: it is about {need} long, and there is room for {free}.",
        "de": "Deine Nachricht ist zu lang für diesen Chat: Sie ist etwa {need} lang, Platz ist noch für {free}.",
    },
    # Appended to the two above: what helps in this situation
    "assistant.room.think": {
        "en": "Without “Think”, there is room for {more} more.",
        "de": "Ohne „Nachdenken“ ist Platz für {more} mehr.",
    },
    "assistant.pages.none": {"en": "less than a page", "de": "weniger als eine Seite"},
    "assistant.pages.one": {"en": "one page", "de": "eine Seite"},
    "assistant.pages.many": {"en": "{n} pages", "de": "{n} Seiten"},
    "assistant.room.new_chat": {
        "en": "Shorten it, or summarize this chat and continue in a new one.",
        "de": "Kürze sie, oder fass diesen Chat zusammen und mach in einem neuen weiter.",
    },
    "assistant.room.docs_new_chat": {
        "en": "Start a new chat for the attachments.",
        "de": "Starte für die Anhänge einen neuen Chat.",
    },
    "assistant.room.shorter": {"en": "Send a shorter text.", "de": "Schick einen kürzeren Text."},
    "assistant.room.fewer_docs": {
        "en": "Attach fewer or shorter files.",
        "de": "Häng weniger oder kürzere Dateien an.",
    },
    "assistant.passages_none": {
        "en": "There was no room left in this chat for the passages from your folders. "
              "The answer does not use them.",
        "de": "Für die Stellen aus deinen Ordnern war in diesem Chat kein Platz mehr. "
              "Die Antwort nutzt sie nicht.",
    },
    "assistant.passages_some": {
        "en": "Only {n} of {total} passages from your folders still fit into this chat.",
        "de": "Nur {n} von {total} Stellen aus deinen Ordnern passen noch in diesen Chat.",
    },
    "assistant.vision_missing": {
        "en": "The chat model cannot look at images here: its image part is missing. "
              "Send the question without an image.",
        "de": "Das Chatmodell kann hier keine Bilder ansehen: Sein Bild-Teil fehlt. "
              "Schick die Frage ohne Bild.",
    },
    "assistant.model_not_found": {"en": "Chat model not found. {error}", "de": "Chatmodell nicht gefunden. {error}"},
    "assistant.out_of_memory": {
        "en": "Not enough memory for the chat model.",
        "de": "Nicht genug Arbeitsspeicher für das Chatmodell.",
    },
    "assistant.failed": {"en": "Error while generating the answer: {error}", "de": "Fehler beim Erzeugen der Antwort: {error}"},
    "assistant.chat_not_found": {"en": "Chat not found.", "de": "Chat nicht gefunden."},
    "assistant.messages_back": {
        "en": "Earlier messages of this chat were missing here and are back now. Look at the chat and try again.",
        "de": "In diesem Chat fehlten frühere Nachrichten, sie sind jetzt wieder da. Sieh dir den Chat an und versuch es noch einmal.",
    },
    "assistant.chat_changed": {
        "en": "This chat has newer messages from another window. You see them now, and nothing was changed. "
              "Check whether you still want this, then try again.",
        "de": "In diesem Chat gibt es neuere Nachrichten aus einem anderen Fenster. Du siehst sie jetzt, und es wurde "
              "nichts geändert. Prüf, ob du das noch willst, und versuch es dann noch einmal.",
    },
    "assistant.messages_waiting": {
        "en": "Earlier messages of this chat are waiting to be put back, but that could not be saved. "
              "Free some space on the drive and try again. Nothing is lost.",
        "de": "Frühere Nachrichten dieses Chats sollen zurück an ihren Platz, aber das ließ sich nicht speichern. "
              "Schaff etwas Speicherplatz und versuch es noch einmal. Es ist nichts verloren.",
    },
    "assistant.not_sent": {
        "en": "You stopped the question before it was in the chat.",
        "de": "Du hast die Frage gestoppt, bevor sie im Chat war.",
    },
    "assistant.already_answering": {
        "en": "An answer is already running in this chat.",
        "de": "In diesem Chat läuft bereits eine Antwort.",
    },
    "assistant.summarizing": {"en": "This chat is being summarized right now.", "de": "Dieser Chat wird gerade zusammengefasst."},
    "assistant.nothing_to_regenerate": {
        "en": "There is no question in this chat yet that could be answered again.",
        "de": "In diesem Chat gibt es noch keine Frage, die sich neu beantworten ließe.",
    },
    "assistant.disk_full": {
        "en": "Your disk is full. Free up some space, then try it again.",
        "de": "Dein Speicherplatz ist voll. Mach etwas Platz frei und versuch es dann noch einmal.",
    },
    "assistant.message_gone": {"en": "This message does not exist (anymore).", "de": "Diese Nachricht gibt es nicht (mehr)."},
    "assistant.nothing_to_continue": {
        "en": "There is no unfinished answer here that could be continued.",
        "de": "Hier gibt es keine angefangene Antwort, die sich fortsetzen ließe.",
    },
    "assistant.wrong_tool": {
        "en": "The chat model wanted to use a tool that does not exist. Try it once more or choose another chat model.",
        "de": "Das Chatmodell wollte ein Werkzeug benutzen, das es nicht gibt. Versuch es noch einmal oder nimm ein anderes Chatmodell.",
    },
    "assistant.nothing_to_summarize": {
        "en": "There is nothing to summarize here yet.",
        "de": "Hier gibt es noch nichts zusammenzufassen.",
    },
    "assistant.summary_tool_only": {
        "en": "The chat model wanted to order an image instead of summarizing. Try again.",
        "de": "Das Chatmodell wollte ein Bild bestellen statt zusammenzufassen. Versuch es noch einmal.",
    },
    "assistant.summary_empty": {"en": "The chat model did not write a summary.", "de": "Das Chatmodell hat keine Zusammenfassung geschrieben."},
    "assistant.continuation_title": {"en": "{title} · Continued", "de": "{title} · Fortsetzung"},
    "assistant.draft_failed": {"en": "The image could not be ordered: {error}", "de": "Das Bild ließ sich nicht in Auftrag geben: {error}"},
    "assistant.storyboard_running": {"en": "This storyboard is already being planned.", "de": "Dieses Storyboard wird schon geplant."},
    "assistant.storyboard_stopped": {"en": "You stopped the planning.", "de": "Du hast das Planen gestoppt."},
    "assistant.storyboard_aborted": {"en": "The planning was interrupted.", "de": "Das Planen ist abgebrochen."},
    "assistant.server_ending": {"en": "Studio is closing.", "de": "Studio wird beendet."},
    "assistant.server_ended_during": {
        "en": "Studio was closed during the answer.",
        "de": "Studio wurde während der Antwort beendet.",
    },
    "assistant.prompt_helper_failed": {
        "en": "The description could not be improved: {error}",
        "de": "Die Beschreibung ließ sich nicht verbessern: {error}",
    },
    "assistant.other_answer": {"en": "Another answer is being generated right now.", "de": "Eine andere Antwort wird gerade erzeugt."},
    "assistant.other_answer_in": {"en": "Studio is still answering in “{title}”.", "de": "Studio antwortet noch in „{title}“."},
    "assistant.own_work": {
        "en": "Studio is just finishing a small task of its own.",
        "de": "Studio macht gerade noch eine Kleinigkeit fertig.",
    },
    "assistant.waiting_image_job": {"en": "Waiting until the image job is done.", "de": "Wartet, bis der Bildauftrag fertig ist."},
    # Appended to the waiting reason while an image job holds the workbench: "<reason> · <then>"
    "assistant.then.prompt": {"en": "Improving starts afterwards", "de": "Verbessern startet danach"},
    "assistant.then.storyboard": {"en": "Planning starts afterwards", "de": "Planen startet danach"},
    "assistant.then.rating": {"en": "Rating starts afterwards", "de": "Bewerten startet danach"},
    "assistant.then.chat": {"en": "Chat starts afterwards", "de": "Chat startet danach"},
    "assistant.qwen_unloaded": {"en": "The chat model is no longer loaded.", "de": "Das Chatmodell ist nicht mehr geladen."},
    # Notes for Qwen about images in the history (model-facing)
    "assistant.image_note_one": {"en": "[Image attached: {names}{why}]", "de": "[Bild angehängt: {names}{why}]"},
    "assistant.image_note_many": {"en": "[Images attached: {names}{why}]", "de": "[Bilder angehängt: {names}{why}]"},
    "assistant.image_note_name": {"en": "“{name}”", "de": "„{name}“"},
    "assistant.image_note_out_of_view": {"en": ", no longer in view", "de": ", nicht mehr im Blick"},
    # Prompt helper with a project context (model-facing)
    "assistant.prompt_helper_idea": {"en": "{context}\n\nIdea: {idea}", "de": "{context}\n\nIdee: {idea}"},
})
# German texts (kept for callers that import them); the code uses the catalog
FULL_DETAIL = i18n.msg("assistant.full", "de")
DOCS_TOO_BIG_DETAIL = i18n.msg("assistant.docs_too_big", "de")
VISION_MISSING_DETAIL = i18n.msg("assistant.vision_missing", "de")

log = logging.getLogger("studio.assistant")


class RunReader:
    """Reads the event log of a run in order (like a queue).

    `get()` returns `(event, data)` and `None` when the run has ended. For tests and
    internal readers; the SSE stream uses `Run.follow()`.
    """

    def __init__(self, run: "Run", after: int = 0) -> None:
        self._it = run.follow(after)

    async def get(self) -> tuple[str, dict[str, Any]] | None:
        try:
            _seq, event, data = await self._it.__anext__()
        except StopAsyncIteration:
            return None
        return event, data


@dataclass
class Run:
    kind: str  # "chat" | "prompt" | "summary"
    chat_id: str | None = None
    id: str = field(default_factory=lambda: secrets.token_hex(6))
    stop: threading.Event = field(default_factory=threading.Event)
    # the same signal for the event loop: wakes an answer that still waits for the
    # workbench or for the model to load.
    stop_async: asyncio.Event = field(default_factory=asyncio.Event)
    # numbered log: entry i has the number i + 1
    events: list[tuple[int, str, dict[str, Any]]] = field(default_factory=list)
    _changed: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    _reader: RunReader | None = field(default=None, repr=False)
    task: asyncio.Task | None = None
    # "waiting" (for the workbench) -> "loading" (model) -> "generating" (reading the prompt, then writing)
    phase: str = "waiting"
    # it has written or called something, also while the model loads once more in the middle of it
    begun: bool = False
    finished: bool = False
    finished_at: float | None = None
    closed: bool = False
    # tool calls (images in the chat): everything from the first <tool_call>, filtered from the stream
    tool_raw: str = ""
    # skills the model fetched for this answer: [{id, name}]
    skills: list[dict[str, Any]] = field(default_factory=list)
    # note about the person the model suggested (note_tool.py), the one it says is no longer true, and whether it had to
    # be asked for its answer after it
    noted: str | None = None
    noted_over: str | None = None
    noted_first: bool = False
    # calls of tools this answer does not have; the model was told so once
    wrong_tools: bool = False
    # calls of connected programs with their results (connections.py)
    calls: list[dict[str, Any]] = field(default_factory=list)
    # was it asked for from the own account? (connections.py; None: not known)
    own: asyncio.Future[bool] | None = field(default=None, repr=False)
    # "Regenerate" and "Edit": token of the messages this answer replaces (ChatStore.put_back)
    replaced: str | None = None

    @property
    def last_seq(self) -> int:
        return len(self.events)

    def emit(self, event: str, data: dict[str, Any]) -> None:
        if not self.closed:
            self.events.append((len(self.events) + 1, event, data))
            self._wake()

    def close(self) -> None:
        """End the stream (the client gets nothing more afterwards)."""
        if not self.closed:
            self.closed = True
            self._wake()

    def _wake(self) -> None:
        # wake all waiting readers; new readers wait for a fresh event
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    async def follow(self, after: int = 0) -> AsyncIterator[tuple[int, str, dict[str, Any]]]:
        """Events with a number > `after`, then live until the run ends."""
        i = max(0, after)
        while True:
            changed = self._changed
            while i < len(self.events):
                yield self.events[i]
                i += 1
            if self.closed:
                return
            await changed.wait()

    @property
    def queue(self) -> RunReader:
        """Default reader from the start (for tests: `await run.queue.get()`)."""
        if self._reader is None:
            self._reader = RunReader(self)
        return self._reader

    def request_stop(self) -> None:
        self.stop.set()
        self.stop_async.set()


@dataclass
class Preparing:
    """A question that has arrived while Studio still looks for what goes along with it. It is not in its chat yet."""

    question: dict[str, Any]  # with an id: the changed form of this message
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    over: asyncio.Event = field(default_factory=asyncio.Event)


class AssistantError(Exception):
    """`code` "busy": an answer or a summary is running in this chat. The interface waits then. "stopped": the person
    stopped the question before it was in the chat. Every other refusal is shown to the person."""

    def __init__(self, status: int, detail: str, code: str | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.code = code


@dataclass
class ChatPrompt:
    """What the model gets for one answer in a chat (`Assistant._chat_prompt`)."""

    messages: list[dict[str, Any]]
    history: list[dict[str, Any]]  # `messages` without the system message
    system_key: str
    tools: list[dict[str, Any]]
    fallback: list[dict[str, Any]] | None  # without tools, if the model is still in image mode
    vision: bool
    cache: CacheUse | None


class LoadBlocked(Exception):
    """Qwen may not be loaded right now (engine check running, for example)."""


def pages(tokens: int, *, up: bool = False) -> str:
    """An amount of text as people know it: "12 pages". What is needed is rounded up, what is free down."""
    n = math.ceil(tokens / PAGE_TOKENS) if up else max(0, tokens) // PAGE_TOKENS
    return msg("assistant.pages.none" if n < 1 else "assistant.pages.one" if n == 1 else "assistant.pages.many", n=n)


def can_continue(answer: dict[str, Any]) -> bool:
    """Is this an answer the model did not get to finish? Not one with calls of programs: it would go on without their results."""
    if answer.get("role") != "assistant" or not (answer.get("content") or answer.get("thinking")):
        return False
    if (answer.get("stats") or {}).get("finish_reason") == "length":
        return True
    return bool(answer.get("stopped") or answer.get("interrupted")) and not answer.get("calls")


class WrongTool(Exception):
    """All the model did was to call a tool that it was not offered, twice."""


def _error_text(exc: BaseException) -> str:
    """Error of a run for the person, in the current language."""
    if isinstance(exc, (LoadBlocked, ToolsUnsupported, BackendGone, WrongTool)):
        return str(exc)
    if platform_support.disk_full(exc):
        return msg("assistant.disk_full")
    if isinstance(exc, FileNotFoundError):
        return msg("assistant.model_not_found", error=str(exc))
    if isinstance(exc, MemoryError):
        return msg("assistant.out_of_memory")
    return msg("assistant.failed", error=str(exc))


# old name, kept for imports
_german_error = _error_text


# Reasons of the helper gate that freeing idle models can fix (memory, not busy)
_MEMORY_GATE_KEYS = ("app.gate.low_memory", "app.gate.pressure_high", "app.gate.pressure_critical")


def _memory_blocked(reason: str | None) -> bool:
    if not reason:
        return False
    if any(reason in i18n.all_langs(key) for key in _MEMORY_GATE_KEYS):
        return True
    # older gate texts
    return "Arbeitsspeicher frei" in reason or "Speicherdruck" in reason


class Assistant:
    def __init__(
        self,
        *,
        llm: LLMService,
        workbench: Workbench,
        chats: ChatStore,
        keep_awake: Callable[[str], ContextManager[Any]] | None = None,
        on_stats: Callable[[str, dict[str, Any]], None] | None = None,
        partial_save_seconds: float = PARTIAL_SAVE_SECONDS,
        load_gate: Callable[[], str | None] | None = None,
        missing_model: Callable[[], str | None] | None = None,
        context: ChatContext | None = None,
        on_first_answer: Callable[[str], None] | None = None,
        helper: HelperService | None = None,
        helper_gate: Callable[[], str | None] | None = None,
        image_path: Callable[[str], Path | None] | None = None,
        before_load: Callable[[], Awaitable[Any]] | None = None,
        free_idle: Callable[[], Awaitable[bool]] | None = None,
        preload_gate: Callable[[bool, bool, bool], Awaitable[str | None]] | None = None,
        image_tool: Callable[[], dict[str, Any] | None] | None = None,
        order_image: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.llm = llm
        # images in the chat: `image_tool()` returns the tool description (None = off),
        # `order_image(chat_id, {prompt, format})` creates the draft and returns the job
        self.image_tool = image_tool
        # setting `suggest_notes`: may the model suggest notes (note_tool.py)?
        self.suggest_notes: Callable[[], bool] = lambda: False
        self.order_image = order_image
        # storyboard: Qwen plans a shot list (at most one run per storyboard)
        self.storyboard_runs: dict[str, Run] = {}
        # night shift: running ratings (Qwen in image mode), for idle work and display
        self.rating_runs: set[str] = set()
        # before loading Qwen3.6 (20 GB, 23 GB in image mode): unload idle small models
        # (helper, Whisper, image descriptions, embedding), so the Mac does not swap
        self.before_load = before_load
        # too little memory for the prompt helper: unload idle models, measure again
        self.free_idle = free_idle
        # `preload_gate(vision, text, knowledge)`: why the model may not load before a question comes, None: it may
        self.preload_gate = preload_gate
        self._preload: asyncio.Task | None = None
        # the latest wish, also one that came while the model was loading
        self._preload_vision = False
        self._preload_chat: str | None = None
        self._preload_wish = 0  # counts the requests: the newest one decides, whatever measurement ends last
        # `_read_ahead`: what ends it, and whether it runs (then loading is over)
        self._ahead_stop = threading.Event()
        self._reading = False
        # helper model (Qwen3.5 4B) for the prompt helper; `helper_gate` says whether it may
        # run now (None) or why not – then Qwen3.6 writes as before.
        self.helper = helper
        self.helper_gate = helper_gate
        # images in the chat: id -> file (chat images folder)
        self.image_path = image_path
        # base instruction, persona, notes (None: Qwen gets no system message)
        self.context = context
        # after the first answer of a chat (for the AI title)
        self.on_first_answer = on_first_answer
        # "summarize and continue" (not in chat_runs: otherwise the interface would take the
        # summary for a new answer in this chat)
        self.summary_runs: dict[str, Run] = {}
        # reason why Qwen may not load right now (scripts/verify-engine.sh is computing), else None
        self.load_gate = load_gate
        # why there is no chat model at all: says more than the path of the file that is missing
        self.missing_model = missing_model
        self.workbench = workbench
        self.chats = chats
        # keep the Mac awake while an answer is being written (caffeinate)
        self.keep_awake = keep_awake
        # measurements (time to first token …) for the diagnostics
        self.on_stats = on_stats
        self.partial_save_seconds = partial_save_seconds
        self.chat_runs: dict[str, Run] = {}
        # local OpenAI-compatible API (local_api.py): runs by id, nothing is saved
        self.api_runs: dict[str, Run] = {}
        # extra fields for the "done" event of a chat answer (context fill, meter), from the app
        self.chat_extras: Callable[[dict[str, Any]], dict[str, Any]] | None = None
        # an answer in a chat started or ended: (chat id, run id), for the other open windows
        self.on_chat: Callable[[str, str], None] | None = None
        chats.answering = lambda chat_id: chat_id in self.chat_runs
        if context is not None:
            context.makes_images = self.makes_images
        # a skill was used: (chat id, skill id, "model" or "hand"); see skills_api.py
        self.on_skill: Callable[[str | None, str, str], None] | None = None
        # connected programs (connections.py), set when the routes are registered
        self.connections: connections.Connections | None = None
        # condensing a part of a chat (condense.py), likewise
        self.condenser: condense.Condenser | None = None
        # questions on their way into a chat (by chat id)
        self.preparing: dict[str, Preparing] = {}
        # finished chat runs (by run id), still resumable for a short while
        self._recent: dict[str, Run] = {}
        self.resume_keep_seconds = RESUME_KEEP_SECONDS
        self._tasks: set[asyncio.Task] = set()

    def is_generating(self, chat_id: str) -> bool:
        return chat_id in self.chat_runs or chat_id in self.preparing

    async def prepare(self, chat_id: str, question: dict[str, Any], work: Coroutine[Any, Any, Any]) -> Any:
        """Does `work` before `question` goes into its chat. Nothing else starts there meanwhile, and a stop ends it:
        then nothing was sent (409 `stopped`)."""
        try:
            self._check_free(chat_id)
        except AssistantError:
            work.close()
            raise
        mine = self.preparing[chat_id] = Preparing(question)
        task, stopper = asyncio.ensure_future(work), asyncio.ensure_future(mine.stop.wait())
        try:
            await asyncio.wait({task, stopper}, return_when=asyncio.FIRST_COMPLETED)
            if mine.stop.is_set():
                raise AssistantError(409, msg("assistant.not_sent"), "stopped")
            return task.result()
        finally:
            for waiting in (task, stopper):
                if not waiting.done():
                    waiting.cancel()
            await asyncio.gather(task, stopper, return_exceptions=True)
            if self.preparing.get(chat_id) is mine:
                del self.preparing[chat_id]
            mine.over.set()

    def is_summarizing(self, chat_id: str) -> bool:
        return chat_id in self.summary_runs

    def restore(self, chat_id: str) -> bool:
        """Put messages back that a failed answer could not put back itself (disk full).

        While no answer runs, everything that still waits in `replaced` is such a leftover."""
        return chat_id not in self.chat_runs and self.chats.put_back(chat_id)

    def _chat_changed(self, run: Run) -> None:
        if self.on_chat is None or run.kind != "chat" or run.chat_id is None:
            return
        try:
            self.on_chat(run.chat_id, run.id)
        except Exception:  # noqa: BLE001 - only news for other windows, the answer goes on
            log.exception("Could not report the change of the chat")

    def check_can_start(self, chat_id: str, *, as_shown: bool = False, last_seen: str | None = None) -> dict[str, Any]:
        """The chat, complete and free for a new answer. Raises AssistantError (404/409/507).

        `as_shown`: the request means "the last answer" or "version 2" as the page shows them.
        If messages just came back, that would hit something else: the person looks first.

        `last_seen`: id of the last message the page shows. A page that missed newer messages must
        not replace them unseen (409 `stale`). None: an older client that does not say."""
        self._check_free(chat_id)
        try:
            restored = self.restore(chat_id)
        except OSError as exc:
            log.exception("Could not put the replaced messages back")
            raise AssistantError(507, msg("assistant.messages_waiting")) from exc
        if restored and as_shown:
            raise AssistantError(409, msg("assistant.messages_back"))
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, msg("assistant.chat_not_found"))
        if last_seen is not None and last_seen != last_message_id(chat):
            raise AssistantError(409, msg("assistant.chat_changed"), "stale")
        return chat

    def _check_free(self, chat_id: str) -> None:
        if self.is_generating(chat_id):
            raise AssistantError(409, msg("assistant.already_answering"), "busy")
        if chat_id in self.summary_runs:
            raise AssistantError(409, msg("assistant.summarizing"), "busy")

    def find_run(self, chat_id: str, run_id: str | None = None) -> Run | None:
        """Run to resume: the running one or a just finished one of this chat.

        With `run_id` only exactly this run (a newer answer in the same chat is a different
        answer for the client and is not slipped in silently).
        """
        self._prune_recent()
        live = self.chat_runs.get(chat_id)
        if run_id is not None:
            if live is not None and live.id == run_id:
                return live
            run = self._recent.get(run_id)
            return run if run is not None and run.chat_id == chat_id else None
        if live is not None:
            return live
        done = [r for r in self._recent.values() if r.chat_id == chat_id]
        return max(done, key=lambda r: r.finished_at or 0.0) if done else None

    def _remember(self, run: Run) -> None:
        if run.kind != "chat" or run.chat_id is None:
            return
        run.finished_at = time.monotonic()
        self._recent[run.id] = run
        self._prune_recent()

    def _prune_recent(self) -> None:
        now = time.monotonic()
        for rid, run in list(self._recent.items()):
            if run.finished_at is not None and now - run.finished_at > self.resume_keep_seconds:
                del self._recent[rid]

    # ---- History for Qwen ---------------------------------------------------
    def _history(self, chat: dict[str, Any]) -> list[dict[str, Any]]:
        # attached documents come before the own question (with page markers);
        # attached images as `images` (id and name), resolved in `_vision_history`.
        # Answers with image jobs (tool "bild_erzeugen") carry `auftraege`; `_with_tools`
        # turns them into tool calls with results, otherwise into notes in the text
        # Condensed parts (condense.py) stand there as one exchange
        out: list[dict[str, Any]] = []
        clock = self.context.clock(chat)[1] if self.context is not None else {}
        for m in condense.for_model(chat):
            auftraege = [a for a in (m.get("auftraege") or []) if isinstance(a, dict)] if m.get("role") == "assistant" else []
            calls = m.get("calls") if m.get("role") == "assistant" else None
            if m.get("role") not in ("user", "assistant") or (not m.get("content") and not auftraege and not calls):
                continue
            item: dict[str, Any] = {"role": m["role"], "content": message_text(m) or ""}
            if m["role"] == "user" and m.get("id") in clock:
                item["content"] = f"{clock[m['id']]}\n\n{item['content']}"
            images = [i for i in (m.get("images") or []) if isinstance(i, dict) and i.get("id")]
            if images and m["role"] == "user":
                item["images"] = images
            if auftraege:
                item["auftraege"] = auftraege
            if m["role"] == "assistant" and m.get("skills"):
                item["skills"] = m["skills"]
            if calls:
                item["calls"] = calls
            out.append(item)
        return out

    def _own_instructions(self, chat: dict[str, Any]) -> str:
        """What the person has laid down for this chat: persona and project."""
        if self.context is None:
            return ""
        persona = self.context.persona_for(chat) or {}
        projekt = (self.context.project_for(chat) if self.context.project_for is not None else None) or {}
        return "\n".join(str(x or "") for x in (persona.get("prompt"), projekt.get("kontext"), projekt.get("stil")))

    def _only_suggests(self, run: Run, gen: dict[str, Any], answer: str) -> str:
        """`chat_tool.picture_or_words` for an answer that is nothing but a suggested picture, in a chat with a photo the
        model sees. About every sixth answer about a photo was one, whatever the description of the tool said."""
        if (run.kind != "chat" or run.wrong_tools or not gen.get("images") or answer.strip() or run.stop_async.is_set()
                or {c.get("name") for c in chat_tool.parse_calls(run.tool_raw)} != {chat_tool.TOOL_NAME}):
            return "picture"
        return chat_tool.picture_or_words(self._asked(run))

    def _asked(self, run: Run) -> str:
        messages = (self.chats.get(run.chat_id or "") or {}).get("messages") or []
        return str(next((m for m in reversed(messages) if m.get("role") == "user"), {}).get("content") or "")

    def _with_tools(self, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Image jobs and fetched skills as tool calls followed by a `tool` result (chat template).

        A skill was fetched before the answer, an image is ordered after it."""
        out: list[dict[str, Any]] = []
        for m in history:
            if m.get("skills"):
                out.extend(self._skill_messages(m["skills"]))
                m = {k: v for k, v in m.items() if k != "skills"}
            if m.get("calls"):
                out.extend(connections.Connections.messages(m["calls"]))
                m = {k: v for k, v in m.items() if k != "calls"}
            auftraege = m.get("auftraege")
            if not auftraege:
                out.append(m)
                continue
            item = {k: v for k, v in m.items() if k != "auftraege"}
            item["tool_calls"] = [chat_tool.as_tool_call(a) for a in auftraege]
            out.append(item)
            out.extend({"role": "tool", "content": chat_tool.tool_result(a)} for a in auftraege)
        return out

    @staticmethod
    def _auftrag_notes(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Image jobs as a short note in the answer text (image mode, summarizing, tool off)."""
        out: list[dict[str, Any]] = []
        for m in history:
            m = {k: v for k, v in m.items() if k not in ("skills", "calls")}
            auftraege = m.get("auftraege")
            if not auftraege:
                out.append(m)
                continue
            notes = "\n".join(chat_tool.auftrag_note(a) for a in auftraege)
            item = {k: v for k, v in m.items() if k != "auftraege"}
            item["content"] = f"{m['content']}\n\n{notes}".strip()
            out.append(item)
        return out

    @staticmethod
    def _image_note(images: list[dict[str, Any]], why: str = "") -> str:
        names = ", ".join(
            msg("assistant.image_note_name", name=str(i.get("name") or msg("chatimages.default_name"))) for i in images
        )
        key = "assistant.image_note_one" if len(images) == 1 else "assistant.image_note_many"
        return msg(key, names=names, why=why)

    def _found_skills(self, used: Any) -> list[dict[str, Any] | None]:
        """Today's version of the skills an answer used; None for a deleted one."""
        store = self.context.skills if self.context is not None else None
        return [store.get(str(s.get("id"))) if store is not None else None for s in used if isinstance(s, dict)]

    def _skill_messages(self, used: Any) -> list[dict[str, Any]]:
        """The calls of an earlier answer with today's text of the skills."""
        names = [str(s.get("name") or "") for s in used if isinstance(s, dict)]
        found = self._found_skills(used)
        if not names:
            return []
        return [
            {"role": "assistant", "content": "", "tool_calls": [skills.as_tool_call(n) for n in names]},
            *({"role": "tool", "content": skills.tool_result(s)} for s in found),
        ]

    def _tools(self, chat: dict[str, Any], images: bool = True) -> list[dict[str, Any]]:
        """Tools for this chat: images (not in a temporary chat, its pictures would stay in the
        gallery), the person's skills, and suggesting a note (neither temporary nor, like images,
        in Enterprise next to foreign text)."""
        out: list[dict[str, Any]] = []
        image = self._tool() if images and not chat.get("temporary") else None
        if image is not None:
            out.append(image)
        enabled = self.context.skills.enabled() if self.context is not None else []
        if enabled:
            out.append(skills.tool_spec(enabled))
        if images and self.context is not None and self.suggest_notes() and not chat.get("temporary"):
            out.append(note_tool.tool_spec())
        if self.connections is not None:
            out.extend(self.connections.specs(chat))
        return out

    def _imported(self, chat: dict[str, Any]) -> bool:
        """Does the system message of this chat hold text from a file (`ChatContext.imported`)?"""
        return self.context is not None and self.context.imported(chat)

    def _offers_imported(self, tools: list[dict[str, Any]]) -> bool:
        """Do `tools` hold the name and the sentence of a skill from a file?"""
        return (self.context is not None and any(t["function"]["name"] == skills.TOOL_NAME for t in tools)
                and any(s.get("imported") is True for s in self.context.skills.enabled()))

    def mark(self, chat: dict[str, Any], tools: list[dict[str, Any]]) -> dict[str, Any]:
        """Before the model writes something for this chat: does it read instructions beside the messages that the person
        neither wrote nor confirmed (text from a file, a new text of a connected program)? Then the chat keeps that for good,
        because everything written from then on can repeat them. Returns the chat as it is stored now."""
        marks: dict[str, Any] = {}
        if not has_skill_text(chat) and (self._imported(chat) or self._offers_imported(tools)):
            marks["skilled"] = True
        known = set(chat.get("unconfirmed") or [])
        texts = self.connections.unconfirmed(chat, tools) if self.connections is not None else set()
        if texts - known:
            marks["unconfirmed"] = sorted(known | texts)
        return self.chats.patch(chat["id"], marks) or chat if marks else chat

    def makes_images(self, chat: dict[str, Any] | None) -> bool:
        """Does the model get the tool for images in this chat? The same conditions as in `_chat_prompt`."""
        from . import enterprise
        chat = chat or {}
        if chat.get("temporary") or enterprise.managed() and has_foreign_text(chat):
            return False
        if not self.llm.tools or not self.llm.vision_tools and self._load_mode(chat.get("messages") or [])[0]:
            return False
        return self._tool() is not None

    def _tool(self) -> dict[str, Any] | None:
        """Tool "bild_erzeugen" if images in the chat are on (else None)."""
        from . import enterprise
        if not enterprise.tool_allowed("chat_image"):
            return None
        if self.image_tool is None or self.order_image is None:
            return None
        try:
            return self.image_tool()
        except Exception:  # noqa: BLE001 - answering without the tool is better than not at all
            log.exception("Tool for images in the chat not available")
            return None

    @staticmethod
    def _tool_key(system_key: str, tools: list[dict[str, Any]]) -> str:
        """Fingerprint of the system message including the tools (for the prompt cache)."""
        return f"{system_key}|werkzeug:{history_key('', [{'role': 'tool', 'content': repr(tools)}])}"

    def _as_text(self, history: list[dict[str, Any]], keep_auftraege: bool = False) -> list[dict[str, Any]]:
        """History without images: images become a note in the text (summarizing, no image mode).

        `keep_auftraege`: image jobs stay (they become tool calls afterwards)."""
        out = []
        for m in history if keep_auftraege else self._auftrag_notes(history):
            images = m.get("images")
            if images:
                out.append({"role": m["role"], "content": f"{self._image_note(images)}\n\n{m['content']}"})
            else:
                out.append(m)
        return out

    def _vision_history(self, history: list[dict[str, Any]], keep_auftraege: bool = False) -> list[dict[str, Any]]:
        """Resolve images to file paths: Qwen sees the newest `MAX_IMAGES_IN_CONTEXT`, older or
        missing ones only appear as a note in the text. `keep_auftraege` as in `_as_text`."""
        budget = MAX_IMAGES_IN_CONTEXT
        out: list[dict[str, Any]] = []
        for m in reversed(history if keep_auftraege else self._auftrag_notes(history)):
            images = m.get("images") or []
            if not images:
                out.append(m)
                continue
            paths: list[str] = []
            notes: list[dict[str, Any]] = []
            for img in images:
                path = self.image_path(str(img.get("id"))) if self.image_path is not None else None
                if path is not None and budget > 0:
                    paths.append(str(path))
                    budget -= 1
                else:
                    notes.append(img)
            content = m["content"]
            if notes:
                content = f"{self._image_note(notes, msg('assistant.image_note_out_of_view'))}\n\n{content}"
            item: dict[str, Any] = {**m, "content": content}
            item.pop("images")
            if paths:
                item["images"] = paths
            out.append(item)
        out.reverse()
        return out

    def _system(self, chat: dict[str, Any]) -> tuple[list[dict[str, str]], str]:
        if self.context is None:
            return [], ""
        try:
            text, key = self.context.build(chat)
        except Exception:  # noqa: BLE001 - answering without base instruction is better than not at all
            log.exception("Could not assemble the base instruction")
            return [], ""
        return ([{"role": "system", "content": text}] if text else []), key

    @staticmethod
    def context_tokens(chat: dict[str, Any]) -> int | None:
        """Tokens in the context after the last answer (from its measurements), else None."""
        for m in reversed(chat.get("messages") or []):
            if m.get("role") != "assistant":
                continue
            stats = m.get("stats") or {}
            value = stats.get("context_tokens")
            if value is None and stats.get("prompt_tokens") is not None:
                value = int(stats.get("prompt_tokens") or 0) + int(stats.get("tokens") or 0)
            if value:
                # parts condensed (or taken back) since this measurement
                moved = int(stats.get("condensed_saved") or 0) - condense.saved_tokens(chat)
                return max(1, int(value) + moved)
        return None

    def _estimate_history(self, chat: dict[str, Any]) -> int:
        """Rough token count of the history while there is no measured one yet."""
        return sum(text_tokens(m["content"]) for m in self._history(chat))

    def _used(self, chat: dict[str, Any], before: list[dict[str, Any]]) -> int:
        """Tokens in the context after the messages `before`, estimated while nothing is measured."""
        shown = {"messages": before, "condensed": chat.get("condensed")}
        base = self.context_tokens(shown)
        if base is None:
            # nothing measured yet (a measurement already contains base instruction and notes)
            system, _ = self._system(chat)
            base = self._estimate_history(shown) + estimate_tokens(sum(len(m["content"]) for m in system))
        return base

    def room(self, chat: dict[str, Any], level: str) -> int:
        """Tokens left for what goes along with the next question, so that the longest answer still fits."""
        limit = min(CONTEXT_LIMIT, self.llm.context_limit)
        return limit - self._used(chat, chat["messages"]) - max_tokens_for(level) - DOCS_RESERVE_TOKENS

    def _check_room(
        self, chat: dict[str, Any], before: list[dict[str, Any]], question: dict[str, Any], level: str
    ) -> None:
        """Does `question` fit into the context after the messages `before`? Raises 409 if not.

        One rule for send, edit, regenerate and continue. Passages from the folders are only
        an extra: the ones that do not fit are dropped from `question`, with a note.
        """
        limit = min(CONTEXT_LIMIT, self.llm.context_limit)
        base = self._used(chat, before)
        full = AssistantError(409, msg("assistant.full", limit=limit // PAGE_TOKENS))
        if base >= limit:
            raise full
        documents = question.get("documents") or []
        images = question.get("images") or []
        chats = render_chats(question.get("chat_sources"))
        # more of an earlier document is an extra too
        more = question.get("document_parts") or []
        if more and base + max_tokens_for(level) + DOCS_RESERVE_TOKENS + text_tokens(render_parts(more)) + text_tokens(question.get("content") or "") > limit:
            more = question["document_parts"] = []
        own = (prompt_tokens(documents) + text_tokens(render_parts(more)) + text_tokens(question.get("content") or "") + text_tokens(chats) + text_tokens(render_research(question))
               + text_tokens(skills.by_hand(question.get("skill"))) + text_tokens(talk.style(question))
               + TOKENS_PER_IMAGE * len(images))
        # room for the whole answer (8k, with short thinking 9k, with full thinking 16k) plus buffer
        free = limit - base - max_tokens_for(level) - DOCS_RESERVE_TOKENS

        def need(passages: list[dict[str, Any]]) -> int:
            return own + (text_tokens(render_passages(passages)) if passages else 0)

        found = question.get("wissen") or []
        fitting = list(found)
        while fitting and need(fitting) > free:
            fitting.pop()  # the best passages come first
        if len(fitting) < len(found):
            question["wissen"] = fitting
            question["wissen_hinweis"] = (
                # what the search itself said (files that are not read yet) stays true
                " ".join(filter(None, (msg("assistant.passages_some", n=len(fitting), total=len(found)), question.get("wissen_hinweis"))))
                if fitting else msg("assistant.passages_none")
            )
        attached = bool(documents or images or chats)
        if not attached:
            # plain text only has to leave room for some answer: a long chat may go on to its limit
            free = limit - base - DOCS_RESERVE_TOKENS
        if need([]) <= free:
            return
        if not attached and free <= 0:
            raise full  # not even a short text would fit: that is not about the message
        parts = [msg("assistant.docs_too_big" if attached else "assistant.text_too_big",
                     need=pages(need([]), up=True), free=pages(free))]
        more = max_tokens_for(level) - max_tokens_for("off")
        if attached and level != "off" and need([]) <= free + more:
            parts.append(msg("assistant.room.think", more=pages(more)))
        elif attached:
            parts.append(msg("assistant.room.docs_new_chat" if before else "assistant.room.fewer_docs"))
        else:
            parts.append(msg("assistant.room.new_chat" if before else "assistant.room.shorter"))
        raise AssistantError(409, " ".join(parts))

    # ---- Start ------------------------------------------------------------
    def start_chat(
        self,
        chat_id: str,
        content: str,
        thinking: bool,
        profile: str | None = None,
        documents: list[dict[str, Any]] | None = None,
        images: list[dict[str, Any]] | None = None,
        wissen: list[dict[str, Any]] | None = None,
        wissen_hinweis: str | None = None,
        knowledge_folders: list[str] | None = None,
        from_chats: bool = False,
        asked: dict[str, Any] | None = None,
        skill: dict[str, Any] | None = None,
        level: str | None = None,
        chat_sources: list[dict[str, Any]] | None = None,
        document_parts: list[dict[str, Any]] | None = None,
        spoken: bool = False,
        begin: Callable[..., Run] | None = None,
    ) -> Run:
        """`begin(chat_id, message_id, level, profile)`: starts the answer instead (research.py)."""
        chat = self.check_can_start(chat_id)
        if images and not self.llm.vision:
            raise AssistantError(409, msg("assistant.vision_missing"))
        level = thinking_level(thinking, level) or "off"
        user_msg: dict[str, Any] = {"role": "user", "content": content, **_asked_thinking(level)}
        if profile:
            user_msg["profile"] = profile
        if documents:
            user_msg["documents"] = documents
        if document_parts:
            user_msg["document_parts"] = document_parts
        if images:
            user_msg["images"] = images
        if chat_sources:
            user_msg["chat_sources"] = chat_sources
        if wissen is not None:
            # passages from your folders (also empty: the interface then shows the note)
            user_msg["wissen"] = wissen
            if knowledge_folders is not None:
                user_msg["knowledge_folders"] = knowledge_folders
            if from_chats:
                user_msg["wissen_chats"] = True
        if asked and (wissen is not None or asked.get("chats") is not None):
            # where the person wanted to search; "Edit" searches there again
            user_msg["asked"] = asked
        if wissen_hinweis:
            user_msg["wissen_hinweis"] = wissen_hinweis
        if skill:
            user_msg["skill"] = {k: skill[k] for k in ("id", "name", "text")}
        if spoken:
            user_msg["spoken"] = True
        # a chat that is nearly full: condense its older part first (setting `auto_condense`)
        span = self.condenser.plan(chat, user_msg, level) if self.condenser is not None and begin is None else None
        self._check_room(self.condenser.shadow(chat, span) if span else chat, chat["messages"], user_msg, level)
        saved = self.chats.append(chat_id, user_msg)
        if skill and self.on_skill:
            self.on_skill(chat_id, skill["id"], "hand")
        if begin is not None and saved is not None:
            return begin(chat_id, saved["id"], level, profile)
        if span and saved is not None:
            run = self.condenser.begin(chat_id, saved["id"], level, profile, span)
        else:
            run = self._start_chat_run(chat_id, level, profile)
        if wissen is not None:
            self._show_passages(run, user_msg)
        self._show_parts(run, user_msg)
        return run

    @staticmethod
    def left_out(stored: dict[str, Any], question: dict[str, Any]) -> dict[str, Any]:
        """The fields of the stored question that `_check_room` changed in `question`: what is stored goes to the model."""
        changed = {k for k in ("wissen", "document_parts") if question.get(k) != stored.get(k)}
        return {k: question.get(k) for k in ("wissen", "wissen_hinweis", "document_parts") if k.partition("_hinweis")[0] in changed}

    def show_left_out(self, run: Run, question: dict[str, Any], fields: dict[str, Any]) -> None:
        if "wissen" in fields:
            self._show_passages(run, question)
        if "document_parts" in fields:
            self._show_parts(run, question)

    @staticmethod
    def _show_parts(run: Run, question: dict[str, Any]) -> None:
        """Which parts of long documents go along (long_documents.py), without their text."""
        long = [d for d in question.get("documents") or [] if d.get("by_question")]
        if long or "document_parts" in question:
            run.emit("documents", {
                "documents": [{k: d.get(k) for k in ("id", "by_question", "read", "page_count", "truncated", "chars_total")} for d in long],
                "document_parts": [{k: v for k, v in p.items() if k != "pages"} for p in question.get("document_parts") or []],
            })

    @staticmethod
    def _show_passages(run: Run, question: dict[str, Any]) -> None:
        """The interface shows the passages right below the question, before the answer starts."""
        run.emit("wissen", {"wissen": question.get("wissen"), "hinweis": question.get("wissen_hinweis")})

    def start_regenerate(
        self, chat_id: str, thinking: bool | None = None, profile: str | None = None, *,
        level: str | None = None, last_seen: str | None = None,
        guest: tuple[str, Callable[[], Any], str] | None = None,
    ) -> Run:
        """"Regenerate": replace the answers after the last own message. `guest`: another model writes (`_start_chat_run`)."""
        chat = self.check_can_start(chat_id, as_shown=True, last_seen=last_seen)
        msgs = chat["messages"]
        at = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=None)
        if at is None:
            raise AssistantError(409, msg("assistant.nothing_to_regenerate"))
        last_user = msgs[at]
        level = thinking_level(thinking, level) or _stored_level(last_user)
        if profile is None:
            profile = last_user.get("profile")
        question = {**last_user, "wissen_hinweis": None}  # no new search: the old note is not part of a new one
        self._check_room(chat, msgs[:at], question, level)
        left_out = self.left_out(last_user, question)
        self.chats.truncate_after_last_user(chat_id)
        self.chats.update_message(chat_id, last_user["id"], {"asked_at": now_iso(), **left_out})
        run = self._start_chat_run(chat_id, level, profile, replaces=True, guest=guest)
        self.show_left_out(run, question, left_out)
        return run

    def start_edit(
        self,
        chat_id: str,
        message_id: str,
        content: str,
        thinking: bool | None = None,
        profile: str | None = None,
        *,
        level: str | None = None,
        passages: tuple[list[dict[str, Any]] | None, str | None, bool] | None = None,
        documents: dict[str, Any] | None = None,
        last_seen: str | None = None,
        begin: Callable[..., Run] | None = None,
    ) -> Run:
        """Edit an own message: it changes, everything after it is answered again (`begin`: as in `start_chat`).

        `passages`: result of a new search (`Studio.find_passages`); None keeps the old ones. `documents`: the fields with
        what the new question gets of long documents (`Studio.parts_for_edit`)."""
        chat = self.check_can_start(chat_id, last_seen=last_seen)
        old = next((m for m in chat["messages"] if m.get("id") == message_id), None)
        if old is None or old.get("role") != "user":
            raise AssistantError(404, msg("assistant.message_gone"))
        level = thinking_level(thinking, level) or _stored_level(old)
        if profile is None:
            profile = old.get("profile")
        extra: dict[str, Any] = {"asked_at": now_iso(), **_asked_thinking(level)}
        if profile:
            extra["profile"] = profile
        if old.get("spoken"):
            extra["spoken"] = False  # changed in writing: an ordinary question now
        if passages is not None and (passages[0] is not None or passages[1] or "wissen" in old):
            # new question: its own passages, or none; the old ones and their note no longer apply
            extra["wissen"], extra["wissen_hinweis"], extra["wissen_chats"] = passages
        extra.update(documents or {})
        question = {**old, "wissen_hinweis": None, **extra, "content": content}
        self._check_room(chat, chat["messages"][: chat["messages"].index(old)], question, level)
        if "document_parts" in question:
            extra["document_parts"] = question["document_parts"]
        if question.get("wissen") != old.get("wissen"):
            extra.update(wissen=question["wissen"], wissen_hinweis=question.get("wissen_hinweis"))
        if self.chats.replace_user_message(chat_id, message_id, content, extra) is None:
            raise AssistantError(404, msg("assistant.message_gone"))
        if begin is not None:
            return begin(chat_id, message_id, level, profile, replaces=True)
        run = self._start_chat_run(chat_id, level, profile, replaces=True)
        if "wissen" in extra:
            self._show_passages(run, question)
        self._show_parts(run, question)
        return run

    def start_continue(self, chat_id: str) -> Run:
        """"Continue": go on with a last answer that is not finished: cut at the length limit, stopped or broken off."""
        chat = self.check_can_start(chat_id, as_shown=True)
        msgs = chat["messages"]
        last = msgs[-1] if msgs else None
        if last is None or not can_continue(last):
            raise AssistantError(409, msg("assistant.nothing_to_continue"))
        self._check_room(chat, msgs, {}, "off")
        last_user = next((m for m in reversed(msgs[:-1]) if m.get("role") == "user"), None)
        level = _stored_level(last_user or {})
        if level == "off" and last.get("thinking"):
            level = "full"
        profile = (last_user or {}).get("profile")
        return self._start_chat_run(chat_id, level, profile, mode="continue")

    def start_summary(self, chat_id: str) -> Run:
        """"Summarize and continue": Qwen summarizes, Studio creates a new chat."""
        chat = self.check_can_start(chat_id)
        tools = self._tools(chat)
        history = self._as_text(self._history(chat), keep_auftraege=bool(tools))
        if not any(m["role"] == "assistant" for m in history):
            raise AssistantError(409, msg("assistant.nothing_to_summarize"))
        system, system_key = self._system(chat)
        chat = self.mark(chat, tools)
        instruction = summary = summary_instruction()
        fallback: list[dict[str, Any]] | None = None
        if tools:
            # the same system message as the chat's answers, so the prompt cache applies;
            # Qwen may not order anything here (calls are discarded, see finish)
            history = self._with_tools(history)
            system_key = self._tool_key(system_key, tools)
            instruction = summary + i18n.msg("prompt.summary.no_tool")
            # if Qwen is still in image mode (no tool): jobs as a note, instruction at the end
            fallback = [*system, *self._as_text(self._history(chat)), {"role": "user", "content": summary}]
        messages = [*system, *history, {"role": "user", "content": instruction}]
        cache = CacheUse(
            chat_id=chat_id,
            key=history_key(system_key, history),
            append_user=instruction,
            thinking=False,
        )
        run = Run(kind="summary", chat_id=chat_id)
        self.summary_runs[chat_id] = run
        old_title = chat.get("title") or "Chat"

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            if stats.get("finish_reason") == "stopped":
                return {"chat": None}
            summary = answer.strip()
            if run.tool_raw:
                # Qwen wanted to order an image despite the instruction: order nothing, keep the text before
                log.info("Summary contained a tool call; it was discarded")
            if not summary:
                if run.tool_raw:
                    raise RuntimeError(msg("assistant.summary_tool_only"))
                raise RuntimeError(msg("assistant.summary_empty"))
            new = self.chats.create(
                msg("assistant.continuation_title", title=old_title),
                persona_id=chat.get("persona_id"),
                projekt_id=chat.get("projekt_id"),
                summary=summary,
                summary_of={"id": chat_id, "title": old_title},
                # the summary may repeat text from a document: remember that for the image tool
                foreign=has_foreign_text(chat),
                # likewise for connected programs
                skilled=passes_on_skill_text(chat),
                temporary=bool(chat.get("temporary")),
                manner=chat.get("manner"),
                persona_style=chat.get("persona_style"),
            )
            self.chats.patch(chat_id, {"continued_in": {"id": new["id"], "title": new["title"]}})
            return {"chat": {"id": new["id"], "title": new["title"], "updated_at": new["updated_at"]}}

        self._spawn(
            run, messages, False, finish, profile="praezise", cache=cache, max_tokens=SUMMARY_MAX_TOKENS,
            **({"tools": tools, "tools_fallback": fallback} if tools else {}),
        )
        return run

    def _chat_prompt(self, chat: dict[str, Any], thinking: bool, cont: dict[str, Any] | None = None) -> ChatPrompt:
        """Messages, tools and cache key for the last question in `chat`, the same for an answer and for
        reading ahead. `cont`: the answer that "Continue" goes on with."""
        history = self._history(chat)
        system, system_key = self._system(chat)
        cache: CacheUse | None = None
        if cont is not None and history and history[-1]["role"] == "assistant" and history[-1]["content"] == cont.get("content"):
            history = history[:-1]
        # tools: "bild_erzeugen" and the skills (not for "continue")
        from . import enterprise
        tools = self._tools(chat, images=not (enterprise.managed() and has_foreign_text(chat))) if cont is None else []
        fallback: list[dict[str, Any]] | None = None
        vision, _ = self._load_mode(history)
        if not vision and any(m.get("images") for m in history):
            # images, but no image mode (any more): Qwen only gets a note in the text
            history = self._as_text(history)
        if vision and not self.llm.vision_tools:
            tools = []
            history = self._vision_history(history)
        else:
            if vision:
                history = self._vision_history(history, keep_auftraege=True)
            if tools:
                # if the model is still in an image mode that knows no tools at the start, this version applies
                fallback = [*system, *self._auftrag_notes(history)]
                history = self._with_tools(history)
                system_key = self._tool_key(system_key, tools)
            else:
                history = self._auftrag_notes(history)
                if cont is not None and cont.get("skills") and history and history[-1]["role"] == "user":
                    # no tools here: the instructions this answer began with stand before the question
                    texts = [skills.by_hand(s) for s in self._found_skills(cont["skills"])]
                    history = [*history[:-1], {**history[-1], "content": "\n\n".join([*filter(None, texts), history[-1]["content"]])}]
            if cont is None and history and history[-1]["role"] == "user":
                # compute cold right after an image job: the kept cache does not know the result
                # (usually it is gone anyway because Qwen was unloaded for the render)
                # or fetched a skill, whose rounds never confirm the cache (see `after`)
                after_tool = len(history) > 1 and history[-2]["role"] == "tool"
                cache = CacheUse(
                    chat_id=chat.get("id") or "",
                    key=None if after_tool else history_key(system_key, history[:-1]),
                    append_user=history[-1]["content"],
                    thinking=thinking,
                )
        return ChatPrompt([*system, *history], history, system_key, tools, fallback, vision, cache)

    def _start_chat_run(
        self, chat_id: str, level: str, profile: str | None = None, mode: str = "answer", replaces: bool = False,
        run: Run | None = None, guest: tuple[str, Callable[[], Any], str] | None = None,
    ) -> Run:
        """`run`: goes on with this one (research.py) instead of a new one. `guest`: id, factory and name of
        another model that writes this answer (LLMService.borrow)."""
        thinking = level != "off"
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, msg("assistant.chat_not_found"))
        prefix = ""
        prefix_thinking = False
        cont: dict[str, Any] | None = None
        if mode == "continue":
            cont = chat["messages"][-1]
            old_answer = cont.get("content") or ""
            old_thought = cont.get("thinking") or ""
            if thinking:
                prefix = old_thought + ("\n</think>\n\n" + old_answer if old_answer else "")
                prefix_thinking = not old_answer
            else:
                prefix = old_answer
        prompt = self._chat_prompt(chat, thinking, cont)
        messages, history, system_key = prompt.messages, prompt.history, prompt.system_key
        tools, vision, cache = prompt.tools, prompt.vision, prompt.cache
        if guest is not None:
            # another model for this answer only: it knows neither the tools nor the cache of this chat
            messages = [*self._system(chat)[0], *self._as_text(self._history(chat))]
            tools, vision, cache = [], False, None
        out_of_context = condense.saved_tokens(chat)
        foreign = has_foreign_text(chat)
        # a call the model was not offered orders nothing (images off, or a temporary chat)
        offers_images = any(t["function"]["name"] == chat_tool.TOOL_NAME for t in tools)
        images = flat_images(messages) if vision else []
        run = run or Run(kind="chat", chat_id=chat_id)
        run.own = self.connections.whose(chat) if self.connections is not None else None
        self.chat_runs[chat_id] = run
        self.mark(chat, tools)
        partial_id: str | None = cont.get("id") if cont else None
        old_answer = (cont.get("content") or "") if cont else ""
        old_thought = (cont.get("thinking") or "") if cont else ""
        commit_key: str | None = None
        # "Regenerate" and "Edit": messages that wait until this answer is saved (ChatStore.put_back)
        replaced: str | None = (chat.get("replaced") or {}).get("token") if replaces else None
        run.replaced = replaced

        def joined(answer: str, thought: str) -> tuple[str, str]:
            """With "continue" the new text is appended to the saved answer."""
            if cont is None:
                return answer, thought
            return old_answer + answer, old_thought + thought

        def save_partial(answer: str, thought: str) -> None:
            """Save the partial answer; after a crash it shows as "interrupted"."""
            nonlocal partial_id
            # what programs answered and skills said is in this text: without them the chat would count as only the person's
            heard = {"calls": run.calls} if any(c["state"] in ("done", "failed") for c in run.calls) else {}
            if used := [s for s in run.skills if s["id"]]:
                heard["skills"] = used
            if not answer.strip() and not thought.strip() and "calls" not in heard:
                return
            answer, thought = joined(answer, thought)
            fields = {"content": answer, "thinking": thought or None, **heard}
            try:
                if partial_id is None:
                    saved = self.chats.append(chat_id, {"role": "assistant", **fields, "partial": True})
                    partial_id = saved["id"] if saved else None
                else:
                    self.chats.update_message(chat_id, partial_id, fields)
            except OSError:
                log.exception("Could not save the partial answer")

        def interrupted(answer: str, thought: str, error: str | None) -> None:
            """The answer broke off (error, server ending): keep the part and mark it."""
            save_partial(answer, thought)
            if replaced is not None:
                try:
                    if self.chats.put_back(chat_id, replaced):
                        return
                except OSError:
                    log.exception("Could not put the replaced messages back")
            if partial_id is None and error:
                # not a word came: the question keeps the reason, so that it survives a reload
                try:
                    self.chats.answer_failed(chat_id, error)
                except OSError:
                    log.exception("Could not save why the answer failed")
            if partial_id is None:
                return
            patch: dict[str, Any] = {"interrupted": True}
            if run.calls:
                patch["calls"] = run.calls
            if error:
                patch["error"] = error
            try:
                self.chats.update_message(chat_id, partial_id, patch, drop=("partial", "stopped"))
            except OSError:
                log.exception("Could not mark the interrupted answer")

        def order(raw: str) -> tuple[list[dict[str, Any]], int]:
            """Turn the answer's tool calls into drafts (at most MAX_CALLS).

            Foreign text (documents, passages, images) could make Qwen order images: calls then only
            become proposals that you order with one click. Text pasted into your message counts as yours.
            Returns the cards and the number of calls dropped beyond that."""
            out: list[dict[str, Any]] = []
            calls = [c for c in chat_tool.parse_calls(raw) if c.get("name") == chat_tool.TOOL_NAME]
            dropped = max(0, len(calls) - chat_tool.MAX_CALLS)
            if dropped:
                log.info("Qwen wanted %d drafts in one answer; %d dropped", len(calls), dropped)
            for call in calls[: chat_tool.MAX_CALLS]:
                clean, problem = chat_tool.clean_call(call)
                if clean is None:
                    out.append({"job_id": None, "sheet": None, "prompt": str((call.get("arguments") or {}).get("prompt") or ""),
                                "format": None, "state": "fehler", "error": problem})
                    continue
                if foreign or run.calls:
                    out.append(chat_tool.proposal(clean))
                    continue
                try:
                    assert self.order_image is not None
                    out.append(self.order_image(chat_id, clean))
                except Exception as exc:  # noqa: BLE001 - the answer itself stays
                    log.exception("Could not create the draft from the chat")
                    out.append({"job_id": None, "sheet": None, **clean, "state": "fehler",
                                "error": _error_text(exc) if platform_support.disk_full(exc) else msg("assistant.draft_failed", error=str(exc))})
            return out, dropped

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            nonlocal commit_key
            auftraege: list[dict[str, Any]] = []
            dropped = 0
            if offers_images and cont is None and run.tool_raw and stats.get("finish_reason") != "stopped":
                # only drafts, without asking; stopped = order nothing
                auftraege, dropped = order(run.tool_raw)
            if cont is not None and not answer and not thought:
                # "continue" without new text (stopped before Qwen wrote): the text stays as it was
                state = {"stopped": stats.get("finish_reason") == "stopped"}
                return {"message": self.chats.update_message(chat_id, cont["id"], state, drop=("interrupted", "error")) if cont.get("id") else cont}
            cut = stats.get("finish_reason") == "length"
            if cont is None:
                # shortened: keep trailing whitespace, otherwise "continue" glues words together
                answer = answer.lstrip() if cut else answer.strip()
                thought = thought.strip()
                if run.wrong_tools and not answer and not auftraege and not run.calls and stats.get("finish_reason") != "stopped":
                    raise WrongTool(msg("assistant.wrong_tool"))
                if not answer and not thought and not auftraege and not run.calls:
                    if partial_id is not None:
                        self.chats.remove_message(chat_id, partial_id)
                    if replaced is not None:
                        self.chats.put_back(chat_id, replaced)
                    return {"message": None}
            else:
                answer, thought = joined(answer, thought)
                if not cut:
                    answer = answer.rstrip()
                    thought = thought.rstrip()
                prev = cont.get("stats") or {}
                stats = {
                    **stats,
                    "tokens": int(prev.get("tokens") or 0) + int(stats.get("tokens") or 0),
                    "seconds": round(float(prev.get("seconds") or 0) + float(stats.get("seconds") or 0), 2),
                    "continued": int(prev.get("continued") or 0) + 1,
                    **{k: True for k in THINKING_NOTES if prev.get(k)},
                }
            if cont is None and not run.skills and '"options"' in answer and choices.unwanted(
                    (self.chats.get(chat_id) or chat).get("messages") or [], self._own_instructions(chat)):
                answer = choices.as_sentence(answer)
            if guest is not None or self.llm.model_name:
                # the name above the answer and in exports: a chat can switch models in between
                stats = {**stats, "model": guest[2] if guest is not None else self.llm.model_name}
            if out_of_context:
                stats = {**stats, "condensed_saved": out_of_context}
            fields = {
                "content": answer,
                "thinking": thought or None,
                "stats": stats,
                "stopped": stats.get("finish_reason") == "stopped",
            }
            if auftraege:
                fields["auftraege"] = auftraege
            if dropped:
                fields["auftraege_zu_viele"] = dropped
            if any(s["id"] for s in run.skills):
                fields["skills"] = [s for s in run.skills if s["id"]]
            if run.calls:
                fields["calls"] = run.calls
            if run.noted and not run.calls and not fields["stopped"]:
                now = self.chats.get(chat_id) or chat
                projekt = self.context.project_for(now) if self.context is not None and self.context.project_for is not None else None
                note = note_tool.suggestion(run.noted, now, self.context.notes_for(projekt) if self.context is not None else [], run.noted_over)
                if note is not None:
                    fields["note_suggestions"] = [note]
            saved = None
            if partial_id is not None:
                saved = self.chats.update_message(chat_id, partial_id, fields, drop=("partial", "interrupted", "error"))
            if saved is None:
                saved = self.chats.append(chat_id, {"role": "assistant", **fields})
            if replaced is not None:
                self.chats.keep_new(chat_id, replaced)
            if (cache is not None and saved is not None and answer and stats.get("finish_reason") != "stopped"
                    and (not run.tool_raw or note_tool.only(run.tool_raw))
                    and not (run.skills or run.calls or run.noted_first or run.wrong_tools)):
                # the cache now holds history + this answer: confirm it for the next message.
                # Not after "stop": the backend may then have seen more tokens than were saved;
                # the next message rather computes cold. Likewise after a tool call: its tokens
                # are in the cache but not in the history.
                commit_key = history_key(system_key, [*history, {"role": "assistant", "content": answer}])
            if cont is None and saved is not None and self.on_first_answer is not None:
                if sum(1 for m in history if m["role"] == "user") == 1 and chat.get("auto_title", True):
                    try:
                        self.on_first_answer(chat_id)
                    except Exception:  # noqa: BLE001
                        log.exception("Could not trigger the AI title")
            out: dict[str, Any] = {"message": saved, "_stats": stats}
            if self.chat_extras is not None:
                try:
                    current = self.chats.get(chat_id)
                    if current is not None:
                        out.update(self.chat_extras(current))
                except Exception:  # noqa: BLE001 - the answer itself is saved
                    log.exception("Context and meter for the answer not available")
            return out

        async def after() -> None:
            if commit_key is not None:
                await self.llm.commit_cache(chat_id, commit_key)

        self._spawn(
            run,
            messages,
            thinking,
            finish,
            save_partial=save_partial,
            interrupted=interrupted,
            profile=profile,
            cache=cache,
            prefix=prefix,
            prefix_thinking=prefix_thinking,
            after=after,
            vision=vision,
            level=level,
            **({"images": images} if images else {}),
            **({"tools": tools, "tools_fallback": prompt.fallback} if tools else {}),
            **({"guest": guest[:2]} if guest is not None else {}),
        )
        self._chat_changed(run)
        return run

    def start_api(
        self,
        messages: list[dict[str, str]],
        thinking: bool,
        max_tokens: int,
        profile: str | None = None,
        *,
        kind: str = "api",
        prefix: str = "",
        guest: tuple[str, Callable[[], Any]] | None = None,
        plan: Any = None,
        cache: CacheUse | None = None,
    ) -> Run:
        """Local API (`/v1/chat/completions`): the active chat model answers `messages` as given.

        Same path as a chat answer (workbench wait, load gate, unloading small models before
        loading, keep awake, idle unloading afterwards, Stop), but no chat and no base
        instruction; nothing is saved. `plan` (api_tools.ToolPlan): the tools of the program that
        asks; its calls stay in the plan. `cache`: only one with `prefix`, never the one of a chat.

        Workflow steps (`kind` "workflow") use it too: `prefix` is the start of an answer that was
        cut off and goes on here, `guest` another model for this answer only (LLMService.borrow).
        """
        run = Run(kind=kind)
        self.api_runs[run.id] = run

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            return {}

        self._spawn(run, messages, thinking, finish, profile=profile, max_tokens=max_tokens, prefix=prefix, guest=guest,
                    **({"cache": cache} if cache is not None else {}),
                    **({"tools": plan.tools, "on_prompt": plan.on_prompt, "tool_filter": plan.filter} if plan is not None and plan.tools else {}))
        task = run.task
        if task is not None:
            task.add_done_callback(lambda _t: self.api_runs.pop(run.id, None))
        return run

    def stop_api_runs(self) -> int:
        """Stop every running local-API answer (the API was switched off)."""
        runs = [run for run in self.api_runs.values() if run.kind == "api"]
        for run in runs:
            run.request_stop()
        return len(runs)

    def start_storyboard(
        self,
        sb_id: str,
        messages: list[dict[str, str]],
        on_done: Callable[[str, dict[str, Any]], dict[str, Any]],
        on_fail: Callable[[str], None],
        max_tokens: int,
    ) -> Run:
        """Plan a storyboard: Qwen3.6 writes the whole shot list in one run (without thinking).

        `on_done(answer, stats)` saves the shots and returns what goes into the "done" event;
        `on_fail(reason)` marks the storyboard (error, cancel, server ending).
        """
        if sb_id in self.storyboard_runs:
            raise AssistantError(409, msg("assistant.storyboard_running"))
        run = Run(kind="storyboard", chat_id=sb_id)
        self.storyboard_runs[sb_id] = run

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            if stats.get("finish_reason") == "stopped":
                on_fail(msg("assistant.storyboard_stopped"))
                return {"storyboard": None}
            return on_done(answer, stats)

        def interrupted(answer: str, thought: str, error: str | None) -> None:
            on_fail(error or msg("assistant.storyboard_aborted"))

        self._spawn(run, messages, False, finish, interrupted=interrupted, profile="normal", max_tokens=max_tokens)
        return run

    def start_bewertung(
        self,
        messages: list[dict[str, Any]],
        on_done: Callable[[str, dict[str, Any]], None],
        max_tokens: int,
    ) -> Run:
        """Night shift: Qwen3.6 looks at a draft in image mode and rates it (without thinking).

        `on_done(answer, stats)` gets the answer, except on stop or error.
        """
        run = Run(kind="bewertung")
        self.rating_runs.add(run.id)

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            if stats.get("finish_reason") != "stopped":
                on_done(answer, stats)
            return {}

        self._spawn(run, messages, False, finish, profile="praezise", max_tokens=max_tokens, vision=True,
                    images=flat_images(messages))
        task = run.task
        if task is not None:
            task.add_done_callback(lambda _t: self.rating_runs.discard(run.id))
        return run

    async def write_title(self, messages: list[dict[str, str]], max_tokens: int) -> str | None:
        """AI title through Qwen3.6 when it is loaded anyway: no helper model next to it.

        Smoke test 2026-12-16: the helper model (3.4 GB) next to Qwen3.6 (20–23 GB) pushed
        memory pressure to "high" and swap up. Never loads by itself (`only_loaded`); None if
        Qwen was unloaded meanwhile or the run returned nothing.
        """
        run = Run(kind="titel")
        out: dict[str, str] = {}

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            if stats.get("finish_reason") != "stopped":
                out["text"] = answer
            return {}

        self._spawn(run, messages, False, finish, profile="praezise", max_tokens=max_tokens, only_loaded=True)
        if run.task is not None:
            await run.task
        return out.get("text")

    def stop_storyboard(self, sb_id: str) -> bool:
        run = self.storyboard_runs.get(sb_id)
        if run is None:
            return False
        run.request_stop()
        if run.phase != "generating":
            # still waiting for the workbench or loading: free at once (nothing is saved)
            del self.storyboard_runs[sb_id]
        return True

    def start_prompt_helper(self, idea: str, context: str = "", system: str = PROMPT_HELPER_SYSTEM) -> Run:
        """`context`: context and style of a project (projekte.helper_context), else empty."""
        run = Run(kind="prompt")
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": msg("assistant.prompt_helper_idea", context=context, idea=idea) if context else idea},
        ]

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            return {"prompt": _clean_prompt(answer)}

        if self.helper is None or not self.helper.available:
            self._spawn(run, messages, False, finish)
            return run
        # hold Qwen3.6 from now on (as in _spawn) until it is clear who writes
        hold = self.llm.in_use()
        hold.__enter__()
        task = asyncio.create_task(self._prompt_route(run, messages, finish, hold))
        run.task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return run

    async def _helper_may_run(self) -> bool:
        if self.helper is None or not self.helper.available:
            return False
        if self.helper_gate is None:
            return True
        try:
            # measures memory freshly (vm_stat): not on the event loop
            blocked = await asyncio.to_thread(self.helper_gate)
            if blocked and self.free_idle is not None and _memory_blocked(blocked):
                # idle models (image descriptions, embedding) never take precedence over you
                if await self.free_idle():
                    blocked = await asyncio.to_thread(self.helper_gate)
            return blocked is None
        except Exception:  # noqa: BLE001
            log.exception("Check for the helper model failed")
            return False

    async def _prompt_route(self, run: Run, messages, finish, hold: ContextManager[Any]) -> None:
        """Helper model if it may run ("small may run in parallel"), else Qwen3.6 through the workbench."""
        try:
            if await self._helper_may_run():
                hold.__exit__(None, None, None)
                hold = None  # type: ignore[assignment]
                await self._run_prompt_helper(run, messages, finish)
            else:
                await self._run(run, messages, False, finish)
        finally:
            if hold is not None:
                hold.__exit__(None, None, None)

    async def _run_prompt_helper(self, run: Run, messages, finish) -> None:
        """Prompt helper through the helper model; if it fails before the first word, Qwen3.6 writes."""
        helper = self.helper
        assert helper is not None
        started = time.monotonic()
        awake = ExitStack()
        parts: list[str] = []
        handed_over = False
        try:
            if self.keep_awake is not None:
                try:
                    awake.enter_context(self.keep_awake(run.kind))
                except Exception:  # noqa: BLE001 - keeping awake is optional
                    log.exception("caffeinate for the prompt helper failed")
            parallel = self.workbench.holder is not None
            if not helper.loaded:
                run.phase = "loading"
                run.emit("loading", {"model": helper.name, "helper": True, "parallel": parallel})
            result: dict[str, Any] = {}
            try:
                async with aclosing(helper.stream(messages, PROMPT_MAX_TOKENS, run.stop)) as events:
                    async for kind, item in events:
                        if kind == "delta":
                            if run.phase != "generating":
                                run.phase = "generating"
                            parts.append(item)
                            first = {"model": helper.name, "parallel": parallel} if len(parts) == 1 else {}
                            run.emit("token", {"text": item, **first})
                        else:
                            result = item
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                if parts or run.stop.is_set():
                    raise
                # the helper did not start (loading failed, process ended):
                # then as before through Qwen3.6 and the workbench
                log.warning("Helper model not available for the prompt helper, Qwen3.6 takes over: %s", type(exc).__name__)
                awake.close()
                handed_over = True
                with self.llm.in_use():
                    await self._run(run, messages, False, finish)
                return
            tokens = int(result.get("tokens") or 0)
            stopped = bool(result.get("stopped")) or run.stop.is_set()
            stats = {
                "tokens": tokens,
                "seconds": round(time.monotonic() - started, 2),
                "finish_reason": "stopped" if stopped else ("length" if tokens >= PROMPT_MAX_TOKENS else "stop"),
                "model": helper.name,
                "parallel": parallel,
            }
            text = str(result.get("text") or "".join(parts))
            run.emit("done", {"stats": stats, **finish(text, "", stats), "model": helper.name})
        except asyncio.CancelledError:
            run.emit("error", {"detail": msg("assistant.server_ending")})
            raise
        except Exception as exc:  # noqa: BLE001
            run.emit("error", {"detail": msg("assistant.prompt_helper_failed", error=str(exc))})
        finally:
            if not handed_over:
                awake.close()
                run.finished = True
                run.close()

    def stop_chat(self, chat_id: str) -> bool:
        run = self.chat_runs.get(chat_id)
        if run is None:
            question = self.preparing.pop(chat_id, None)
            if question is not None:
                question.stop.set()
                return True
            summary = self.summary_runs.get(chat_id)
            if summary is None:
                return False
            summary.request_stop()
            if summary.phase != "generating":
                # still loading or waiting for the workbench: the chat is free again at once
                del self.summary_runs[chat_id]
            return True
        run.request_stop()
        if run.phase != "generating" and not run.begun:
            # still waiting for the workbench or loading the model: this answer saves nothing
            # more, the chat is free again at once. Otherwise every new message would get
            # 409 until the image job is done.
            if run.replaced is not None:
                # now, not when the task ends: the next message must land after the old ones
                self.chats.put_back(chat_id, run.replaced)
            del self.chat_runs[chat_id]
            self._chat_changed(run)
        return True

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            try:
                await task
            except BaseException:  # noqa: BLE001
                pass

    # ---- Load while the person types ---------------------------------------
    def _load_mode(self, messages: list[dict[str, Any]], images: bool = False) -> tuple[bool, bool]:
        """How the model has to be loaded for these messages: (image mode, back to text mode).

        Back to text mode (prompt cache) only pays off with a longer history. (False, False): a
        loaded model stays as it is."""
        vision = (images or any(m.get("images") for m in messages)) and self.llm.vision
        text = (not vision and self.llm.text_reload
                and estimate_tokens(sum(len(str(m.get("content") or "")) for m in messages)) >= TEXT_RELOAD_MIN_TOKENS)
        return vision, text

    async def start_preload(self, chat_id: str | None, images: bool = False, knowledge: bool = False) -> dict[str, Any]:
        """Load the model for a question that is still being written (`knowledge`: with a search before it).

        {"state": "started" | "ready" | "skipped", "reason": why it was skipped (stable code)}."""
        messages: list[dict[str, Any]] = []
        if chat_id is not None:
            chat = self.chats.get(chat_id)
            if chat is None:
                raise AssistantError(404, msg("assistant.chat_not_found"))
            messages = [*self._system(chat)[0], *self._history(chat)]
        vision, text = self._load_mode(messages, images)
        self._preload_wish += 1
        wish = self._preload_wish
        while self._reading and (vision or chat_id != self._preload_chat):
            self._ahead_stop.set()  # the wish changed: start again from the gate
            await asyncio.wait({self._preload})
        if self._preload is None and self.preload_gate is not None:
            reason = await self.preload_gate(vision, text, knowledge)
            if reason and self._preload is None:
                return {"state": "skipped", "reason": reason}
        if self._preload is not None and not self._reading:
            if wish == self._preload_wish:
                self._preload_vision, self._preload_chat = vision, chat_id
            return {"state": "started", "reason": None}
        ready = self.llm.fits(vision, text)
        if ready:
            with self.llm.in_use():
                pass  # the idle time starts again
            if self._preload is not None or not self.llm.reads_ahead:
                return {"state": "ready", "reason": None}
        # No `give_way`: whoever comes now must wait until the load has ended. An image job would
        # otherwise find the model "unloaded" and render next to 20 GB that are just being loaded.
        holder = Holder(kind="text", label=msg("llm.loading"))
        if self.workbench.holder is not None or not self.workbench.try_acquire(holder):
            return {"state": "ready", "reason": None} if ready else {"state": "skipped", "reason": "busy"}
        self._preload_vision, self._preload_chat = vision, chat_id
        self._ahead_stop = threading.Event()
        self._preload = asyncio.create_task(self._run_preload(holder, text))
        self._tasks.add(self._preload)
        self._preload.add_done_callback(self._tasks.discard)
        return {"state": "ready" if ready else "started", "reason": None}

    async def _run_preload(self, holder: Holder, text: bool) -> None:
        try:
            if not self.llm.fits(self._preload_vision, text):
                with self.llm.in_use():
                    if self.before_load is not None:
                        try:
                            await self.before_load()
                        except Exception:  # noqa: BLE001 - as before an answer: loading works anyway
                            log.exception("Could not unload the small models before loading")
                    if self.workbench.waiting:
                        return  # an answer loads for itself, an image job needs the memory
                    vision = self._preload_vision
                    await self.llm.preload(vision, text)
                    if self._preload_vision and not vision and not self.workbench.waiting:
                        # a picture was attached while the text mode was loading
                        await self.llm.preload(vision=True)
            await self._read_ahead(holder)
        except Exception:  # noqa: BLE001 - the next question tries again and reports it
            log.exception("The chat model could not be loaded ahead of a question")
        finally:
            self._preload = None
            self._reading = False
            if self.workbench.holder is holder:
                self.workbench.release()

    async def _read_ahead(self, holder: Holder) -> None:
        """Let the loaded model read the chat up to the next question, so that this one only has to read itself.

        Unlike loading, this gives way to everybody at once: it ends after the part being read (2048
        tokens). A question in the same chat then goes on from there, any other work never waits for the rest."""
        chat_id, stop = self._preload_chat, self._ahead_stop
        chat = {"messages": []} if chat_id is None else self.chats.get(chat_id)
        if (chat is None or stop.is_set() or self.workbench.waiting or not self.llm.reads_ahead
                or chat_id in self.chat_runs or chat_id in self.summary_runs):
            return
        limit = int(CONTEXT_WARN * min(CONTEXT_LIMIT, self.llm.context_limit))
        if self._used(chat, chat["messages"]) >= limit:
            return  # Studio suggests a summary: the chat hardly goes on
        question = {"role": "user", "content": "?"}
        prompt = self._chat_prompt({**chat, "messages": [*chat["messages"], question]}, False)
        if prompt.vision or prompt.cache is None or prompt.cache.key is None:
            return
        holder.give_way = stop.set
        self._reading = True
        try:
            await self.llm.read_ahead(prompt.messages, prompt.tools or None, prompt.cache, stop,
                                      limit=limit, first=len(prompt.history) == 1)
        except Exception as exc:  # noqa: BLE001 - the question then reads everything itself
            log.warning("Reading a chat ahead of the question failed: %s", exc)

    async def preload_ended(self) -> None:
        """Wait until no preload runs. Loading cannot be interrupted, reading ahead ends at once.

        Again and again: a preload that waited for the same reading to end (`start_preload`) may start first."""
        while (task := self._preload) is not None and not task.done():
            self._ahead_stop.set()
            await asyncio.wait({task})

    # ---- Flow -------------------------------------------------------------
    def _spawn(
        self,
        run: Run,
        messages,
        thinking: bool,
        finish: Callable[..., dict[str, Any]],
        *,
        save_partial: Callable[[str, str], None] | None = None,
        interrupted: Callable[[str, str, str | None], None] | None = None,
        **gen: Any,
    ) -> None:
        # hold the model for this answer from now on (also while it waits for the workbench)
        # until the task ends: no unloading after idling or by button meanwhile.
        hold = self.llm.in_use()
        hold.__enter__()
        # Remember a running unload before yielding. On a fast machine it can
        # finish between spawning this task and acquiring the workbench.
        if self.workbench.state == "text" and self.llm.unloading:
            gen["initial_wait"] = self.workbench.wait_info()
        task = asyncio.create_task(self._run(run, messages, thinking, finish, save_partial, interrupted, **gen))
        run.task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(lambda _t: hold.__exit__(None, None, None))

    async def _acquire_or_stop(self, run: Run, holder: Holder, on_wait) -> bool:
        """Take the workbench. False if a stop came first (then nothing is held)."""
        if run.stop_async.is_set():
            return False
        acquire = asyncio.ensure_future(self.workbench.acquire(holder, on_wait))
        stopper = asyncio.ensure_future(run.stop_async.wait())
        try:
            await asyncio.wait({acquire, stopper}, return_when=asyncio.FIRST_COMPLETED)
        except BaseException:
            stopper.cancel()
            await self._abandon_acquire(acquire)
            raise
        stopper.cancel()
        if acquire.done():
            acquire.result()
            return True
        await self._abandon_acquire(acquire)
        return False

    async def _abandon_acquire(self, acquire: asyncio.Future) -> None:
        if not acquire.done():
            acquire.cancel()
        try:
            await acquire
        except asyncio.CancelledError:
            return  # waiting slot removed or lock handed on (Workbench.acquire)
        except Exception:  # noqa: BLE001
            return
        # the lock arrived before the cancel took effect: hand it on
        self.workbench.release()

    async def _run(
        self,
        run: Run,
        messages,
        thinking: bool,
        finish,
        save_partial=None,
        interrupted=None,
        *,
        after: Callable[[], Awaitable[None]] | None = None,
        vision: bool = False,
        **gen: Any,
    ) -> None:
        # nobody asked for a title or a hint: whoever waits for it did not start "another answer"
        title = (self.chats.get(run.chat_id) or {}).get("title") if run.kind == "chat" and run.chat_id else None
        holder = Holder(kind="text", label=msg("assistant.own_work") if run.kind in ("titel", "hint")
                        else msg("assistant.other_answer_in", title=title) if title else msg("assistant.other_answer"))
        refresher: asyncio.Task | None = None
        acquired = False
        loader: asyncio.Future | None = None
        awake = ExitStack()
        answer: list[str] = []
        thought: list[str] = []
        stats: dict[str, Any] = {}
        loaded_now = False
        load_seconds = 0.0
        fallback_messages = gen.pop("tools_fallback", None)
        # AI title through Qwen3.6: never load for it (20 GB for five words)
        only_loaded = bool(gen.pop("only_loaded", False))
        # Something nobody asked for (chat_hints.py): only while the workbench is free, and it stops for anybody
        give_way = bool(gen.pop("give_way", False))
        if give_way:
            holder.give_way = run.request_stop

        def waiting_event(info: dict[str, Any]) -> dict[str, Any]:
            reason = info.get("reason") or msg("assistant.waiting_image_job")
            if info.get("holder") == "bild":
                # keep it short: the model pill already says "image model active"
                then = msg({
                    "prompt": "assistant.then.prompt",
                    "storyboard": "assistant.then.storyboard",
                    "bewertung": "assistant.then.rating",
                }.get(run.kind, "assistant.then.chat"))
                reason = f"{reason.rstrip('.')} · {then}"
            return {"reason": reason, "seconds": info.get("seconds"), "holder": info.get("holder")}

        async def refresh_waiting() -> None:
            while True:
                await asyncio.sleep(WAITING_REFRESH_SECONDS)
                run.emit("waiting", waiting_event(self.workbench.wait_info(before=holder)))

        guest = gen.pop("guest", None)
        own_filter = gen.pop("tool_filter", None)  # tools of a program over the local API (api_tools.ToolPlan)
        initial_wait = gen.pop("initial_wait", None)
        if initial_wait:
            run.emit("waiting", waiting_event(initial_wait))

        def on_wait(info: dict[str, Any]) -> None:
            nonlocal refresher
            if not initial_wait or waiting_event(initial_wait) != waiting_event(info):
                run.emit("waiting", waiting_event(info))
            refresher = asyncio.create_task(refresh_waiting())

        def end_stopped() -> None:
            stopped = {"tokens": 0, **stats, "finish_reason": "stopped"}
            result = finish("".join(answer), "".join(thought), stopped)
            run.emit("done", {"stats": result.pop("_stats", stopped), **result})

        async def load() -> bool:
            """Load the model if it is not there as this answer needs it. False: stopped meanwhile, the answer has ended."""
            nonlocal loaded_now, load_seconds, loader
            # text chat with prompt cache, but Qwen is still in image mode (no cache): with a
            # longer history back to mlx-lm, otherwise every message recomputes everything
            to_text = not vision and gen.get("cache") is not None and self._load_mode(messages)[1]
            to_text = to_text or own_filter is not None and self.llm.text_reload
            # A title is not worth sending a borrowed model away: it waits like for an unloaded one
            if self.llm.loaded and not (vision and self.llm.mode != "vision") and not to_text and not (only_loaded and self.llm.guest_id):
                return True
            if only_loaded:
                raise LoadBlocked(msg("assistant.qwen_unloaded"))
            blocked = self.load_gate() if self.load_gate is not None else None
            if blocked:
                raise LoadBlocked(blocked)
            if self.before_load is not None:
                try:
                    await self.before_load()
                except Exception:  # noqa: BLE001 - cleaning up is optional, loading works anyway
                    log.exception("Could not unload the small models before loading")
            loaded_now = True
            load_started = time.monotonic()
            run.phase = "loading"
            # image mode: Qwen is (re)loaded through mlx-vlm, a text Qwen is unloaded first
            run.emit("loading", {"model": self.llm.live_name or MODEL_NAME, **({"vision": True} if vision else {})})
            loader = asyncio.ensure_future(self.llm.ensure_loaded(vision=vision, text=to_text))
            stopper = asyncio.ensure_future(run.stop_async.wait())
            try:
                await asyncio.wait({loader, stopper}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                stopper.cancel()
            if not loader.done():
                # stop while loading: end the client at once, the loading itself runs to
                # its end in the worker thread. Only then the workbench becomes free
                # (memory rule).
                end_stopped()
                if run.begun and self.chat_runs.get(run.chat_id or "") is run:  # otherwise `stop_chat` did it
                    del self.chat_runs[run.chat_id or ""]
                    self._chat_changed(run)
                run.close()
                try:
                    await loader
                except Exception:  # noqa: BLE001
                    pass
                return False
            loader.result()
            load_seconds += time.monotonic() - load_started
            return True

        try:
            if give_way:
                acquired = self.workbench.holder is None and self.workbench.try_acquire(holder)
            else:
                acquired = await self._acquire_or_stop(run, holder, on_wait)
            if refresher:
                refresher.cancel()
                refresher = None
            if not acquired or run.stop.is_set():
                end_stopped()
                return
            if self.keep_awake is not None:
                try:
                    awake.enter_context(self.keep_awake(run.kind))
                except Exception:  # noqa: BLE001 - keeping awake is optional
                    log.exception("caffeinate for the answer failed")
            if not (only_loaded and self.llm.guest_id):
                await self.llm.borrow(guest)
            if not await load():
                return
            if run.stop.is_set():
                end_stopped()
                return
            if own_filter is not None and self.llm.mode == "vision":
                raise ToolsUnsupported(msg("localapi.tools.none"))  # a model that only exists in image mode
            if gen.get("tools") and self.llm.mode == "vision" and not self.llm.vision_tools:
                # still in image mode (short text chat), and there is no tool there
                gen["tools"] = None
                gen["cache"] = None
                if fallback_messages is not None:
                    messages = fallback_messages
            announced = started_again = False
            run.phase = "generating"
            last_save = time.monotonic()
            dirty = False

            def show(text: str) -> None:
                nonlocal dirty
                if text:
                    answer.append(text)
                    run.emit("token", {"text": text})
                    dirty = True

            def offered(name: str) -> bool:
                return any(t["function"]["name"] == name for t in gen.get("tools") or [])

            # one round, or one more for each time the model fetches a skill
            tool_names = [t["function"]["name"] for t in gen.get("tools") or []]
            suggested = ""  # pictures of a round that is followed by one with words
            while True:
                tool_filter = own_filter or (chat_tool.ToolCallFilter(tool_names) if tool_names else None)
                said, pondered = len(answer), len(thought)
                run.emit("reading", {})
                try:
                    async for kind, data in self.llm.generate(messages, thinking, run.stop, tool_filter=tool_filter, **gen):
                        if kind == "thinking":
                            thought.append(data)
                            run.emit("thinking", {"text": data})
                            dirty = True
                        elif kind == "token":
                            show(data)
                            if (tool_filter is not None and not announced and run.kind == "chat" and offered(chat_tool.TOOL_NAME)
                                    and chat_tool.TOOL_NAME in tool_filter.raw):
                                announced = True
                                # the interface shows "Ordering a draft …" until the answer ends
                                run.emit("werkzeug", {"name": chat_tool.TOOL_NAME})
                        elif kind == "reading":
                            run.emit("reading", data)
                        elif kind == "stats":
                            stats = _join_stats(stats, data)
                        if save_partial is not None and dirty and time.monotonic() - last_save >= self.partial_save_seconds:
                            save_partial("".join(answer), "".join(thought))
                            last_save = time.monotonic()
                            dirty = False
                except Unresponsive:
                    if started_again or only_loaded or len(answer) > said or len(thought) > pondered or run.stop_async.is_set():
                        raise
                    # it hung before the first word: nobody needs to ask again for that, once
                    started_again = True
                    run.begun = bool(answer or thought or run.calls)
                    run.stop.clear()  # `generate` sets it when it ends
                    if not await load():
                        return
                    if run.stop_async.is_set():
                        end_stopped()
                        return
                    run.phase = "generating"
                    continue
                if tool_filter is None:
                    break
                run.tool_raw = tool_filter.raw
                fetched = self._fetch_skills(run, stats.get("context_tokens")) if (
                    run.kind == "chat" and offered(skills.TOOL_NAME) and not run.stop_async.is_set()) else []
                if not fetched and run.kind == "chat" and connections.PREFIX in run.tool_raw and not run.stop_async.is_set():
                    fetched = await self._call_programs(run, gen.get("tools") or [], stats)
                if run.kind == "chat" and offered(note_tool.TOOL_NAME) and not run.stop_async.is_set():
                    if not run.noted and (noted := note_tool.suggested(run.tool_raw)):
                        run.noted, run.noted_over = noted, note_tool.suggested(run.tool_raw, "replaces")
                    if not fetched and (fetched := note_tool.go_on(run.tool_raw, "".join(answer))):
                        run.noted_first = True
                        gen["tools"] = [t for t in gen["tools"] if t["function"]["name"] != note_tool.TOOL_NAME] or None
                    elif not fetched and (behind := note_tool.text_after(run.tool_raw)):
                        show(("\n\n" if answer else "") + behind)
                if not fetched and run.kind == "chat" and not run.stop_async.is_set():
                    called = [str(c.get("name") or "") for c in chat_tool.parse_calls(run.tool_raw)]
                    if called and not any(offered(name) for name in called):
                        if run.wrong_tools:
                            break
                        run.wrong_tools = True
                        fetched = chat_tool.no_such_tool(called, [t["function"]["name"] for t in gen.get("tools") or []])
                if not fetched and offered(chat_tool.TOOL_NAME) and (wanted := self._only_suggests(run, gen, "".join(answer))) != "picture":
                    # once more, without the tool for it
                    run.wrong_tools = True
                    gen["tools"] = [t for t in gen["tools"] if t["function"]["name"] != chat_tool.TOOL_NAME] or None
                    if wanted == "both":
                        suggested = run.tool_raw
                        messages = [*messages, *chat_tool.words_too(suggested, self._asked(run))]
                    run.tool_raw = ""
                    run.stop.clear()
                    if gen.get("cache") is not None:
                        gen["cache"] = CacheUse(chat_id=run.chat_id or "", key=None, thinking=thinking)
                    continue
                if not fetched:
                    break
                text = "".join(answer[said:])
                fetched[0]["content"] = text.strip()
                messages = [*messages, *fetched]
                if text.strip():
                    show("\n\n")
                run.tool_raw = ""
                # `generate` ends by setting `stop` itself; a stop of the person also sets `stop_async`
                run.stop.clear()
                # the held cache ends with the call: this round reads the whole history again.
                # Without a key the backend drops it first; two at once would need the memory twice.
                if gen.get("cache") is not None:
                    gen["cache"] = CacheUse(chat_id=run.chat_id or "", key=None, thinking=thinking)
                if len(run.skills) >= skills.ROUNDS_MAX:
                    gen["tools"] = [t for t in gen["tools"] or [] if t["function"]["name"] != skills.TOOL_NAME] or None
                if len(run.calls) >= connections.CALLS_MAX:
                    gen["tools"] = [t for t in gen["tools"] or [] if not connections.is_call(t["function"]["name"])] or None
            if suggested:
                run.tool_raw = f"{suggested}\n{run.tool_raw}"
            result = finish("".join(answer), "".join(thought), stats)
            # "continue": the interface gets the merged measurements of the whole answer
            run.emit("done", {"stats": result.pop("_stats", stats), **result})
            if after is not None:
                try:
                    await after()
                except Exception:  # noqa: BLE001
                    log.exception("Follow-up work of the answer failed")
            if self.on_stats is not None and stats:
                try:
                    measured = {**stats, "loaded_model": loaded_now}
                    if loaded_now:
                        # llm.generate measures only from the end of loading: add the load time,
                        # so "with loading" is the wait from sending to the first word.
                        measured["load_seconds"] = round(load_seconds, 2)
                        if stats.get("first_token_seconds") is not None:
                            measured["first_token_seconds"] = round(float(stats["first_token_seconds"]) + load_seconds, 2)
                    self.on_stats(run.kind, measured)
                except Exception:  # noqa: BLE001
                    log.exception("Measurements of the answer not saved")
        except asyncio.CancelledError:
            if interrupted is not None:
                interrupted("".join(answer), "".join(thought), msg("assistant.server_ended_during"))
            run.emit("error", {"detail": msg("assistant.server_ending")})
            raise
        except Exception as exc:  # noqa: BLE001
            detail = isinstance(exc, FileNotFoundError) and self.missing_model and self.missing_model() or _error_text(exc)
            # The kind and the places in the code: the text of an error could quote the chat
            log.warning("No answer (%s): %s at %s", run.kind, type(exc).__name__, " < ".join(
                f"{Path(f.filename).name}:{f.lineno}" for f in reversed(traceback.extract_tb(exc.__traceback__)[-6:])))
            if interrupted is not None:
                interrupted("".join(answer), "".join(thought), detail)
            error: dict[str, Any] = {"detail": detail}
            if isinstance(exc, LoadBlocked):
                # stable code (the local API answers it with 503 model_blocked)
                error["code"] = "load_blocked"
            elif isinstance(exc, ToolsUnsupported):
                error["code"] = exc.run_code
            elif isinstance(exc, ContextFull):
                error["tokens"] = exc.tokens
            run.emit("error", error)
        finally:
            awake.close()
            if refresher:
                refresher.cancel()
            if acquired:
                try:
                    if self.llm.guest_id and self.llm.state == "unloaded":
                        await self.llm.unload()  # a borrowed model that did not load is not kept
                finally:
                    if not give_way or self.workbench.holder is holder:
                        self.workbench.release()
            run.finished = True
            if run.chat_id and self.chat_runs.get(run.chat_id) is run:
                del self.chat_runs[run.chat_id]
            if run.chat_id and self.summary_runs.get(run.chat_id) is run:
                del self.summary_runs[run.chat_id]
            if run.chat_id and self.storyboard_runs.get(run.chat_id) is run:
                del self.storyboard_runs[run.chat_id]
            run.close()
            self._remember(run)
            self._chat_changed(run)

    async def _call_programs(self, run: Run, tools: list[dict[str, Any]], stats: dict[str, Any]) -> list[dict[str, Any]]:
        """The calls of connected programs in this round, each after the person's click (connections.py)."""
        chat = self.chats.get(run.chat_id or "")
        if self.connections is None or chat is None:
            return []
        free = min(CONTEXT_LIMIT, self.llm.context_limit) - (stats.get("context_tokens") or 0) - connections.ROOM_TOKENS
        others = has_foreign_text(chat) or has_skill_text(chat) or any(s["id"] for s in run.skills)
        messages = await self.connections.calls(run, chat, tools, free, others)
        if run.stop_async.is_set():
            stats["finish_reason"] = "stopped"
        return messages

    def _fetch_skills(self, run: Run, used: int | None = None) -> list[dict[str, Any]]:
        """The skills this round asked for as messages (call and results); [] if it asked for none.

        `used`: tokens in the context so far. An instruction that leaves no room for an answer is
        not handed over, and the model is told so."""
        free = min(CONTEXT_LIMIT, self.llm.context_limit) - (used or 0) - SKILL_ROOM_TOKENS
        names = [str((c.get("arguments") or {}).get("name") or "") for c in chat_tool.parse_calls(run.tool_raw)
                 if c.get("name") == skills.TOOL_NAME]
        room = skills.ROUNDS_MAX - len(run.skills)
        if not names or self.context is None or room <= 0:
            return []
        names = names[:room]
        results = []
        for name in names:
            skill = self.context.skills.by_name(name)
            result = skills.tool_result(skill)
            if skill and estimate_tokens(len(result)) > free:
                log.info("Skill %s does not fit into the chat any more", skill["id"])
                skill, result = None, skills.no_room()
            free -= estimate_tokens(len(result))
            results.append({"role": "tool", "content": result})
            # an unknown name counts too, or a confused model would ask forever
            # asked for again: it counts as a round, but the answer names it once
            again = bool(skill) and any(s["id"] == skill["id"] for s in run.skills)
            run.skills.append({"id": skill["id"], "name": skill["name"]} if skill and not again else {"id": None, "name": name[:skills.NAME_MAX]})
            if skill and not again:
                run.emit("skill", {"name": skill["name"]})
                if self.on_skill:
                    self.on_skill(run.chat_id, skill["id"], "model")
        return [{"role": "assistant", "content": "", "tool_calls": [skills.as_tool_call(n) for n in names]}, *results]

    async def stream(self, run: Run, stop_on_disconnect: bool, after: int = 0) -> AsyncIterator[dict[str, str]]:
        """SSE events from number `after` + 1; each carries the id "<run>-<n>"."""
        done = False
        try:
            async for seq, event, data in run.follow(after):
                yield sse(event, data, id=f"{run.id}-{seq}")
            done = True
        finally:
            if not done and stop_on_disconnect:
                run.request_stop()


def _asked_thinking(level: str) -> dict[str, Any]:
    """What a question stores. The plain switch stays for versions that know only on and off."""
    return {"thinking_requested": level != "off", "thinking_level": level}


def _stored_level(question: dict[str, Any]) -> str:
    return thinking_level(bool(question.get("thinking_requested")), question.get("thinking_level")) or "off"


def _join_stats(before: dict[str, Any], now: dict[str, Any]) -> dict[str, Any]:
    """Measurements of an answer in several rounds: what was written and waited for adds up."""
    if not before:
        return now
    out = {**now, **{k: before[k] for k in ("first_token_seconds", *THINKING_NOTES) if k in before}}
    for key in ("tokens", "seconds", "thinking_seconds"):
        if key in before or key in now:
            out[key] = round((before.get(key) or 0) + (now.get(key) or 0), 2)
    return out


def _clean_prompt(text: str) -> str:
    t = text.strip()
    for prefix in ("Prompt:", "prompt:", "**Prompt:**"):
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'“”":
        t = t[1:-1].strip()
    return t
