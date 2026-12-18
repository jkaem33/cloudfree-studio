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
import secrets
import threading
import time
from contextlib import ExitStack, aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, ContextManager

from . import chat_tool, i18n
from .i18n import msg
from .chat_images import MAX_IMAGES_IN_CONTEXT, TOKENS_PER_IMAGE
from .chat_context import ChatContext, history_key
from .chats import ChatStore
from .documents import estimate_tokens, message_text, prompt_chars
from .config import MODEL_NAME
from .events import sse
from .helper import PROMPT_MAX_TOKENS, HelperService
from .llm import CONTEXT_LIMIT, PROMPT_HELPER_SYSTEM, CacheUse, LLMService, flat_images, max_tokens_for
from .workbench import Holder, Workbench
from .knowledge import render_passages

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

i18n.register({
    "assistant.full": {
        "en": "This chat is full ({limit} tokens). Summarize it and continue in a new chat.",
        "de": "Dieser Chat ist voll ({limit} Token). Fass ihn zusammen und mach in einem neuen Chat weiter.",
    },
    "assistant.docs_too_big": {
        "en": "That no longer fits into this chat: the documents need ≈ {need}k tokens, ≈ {free}k are free. "
              "Start a new chat for the documents.",
        "de": "Das passt nicht mehr in diesen Chat: Die Dokumente brauchen ≈ {need}k Token, frei sind ≈ {free}k. "
              "Starte für die Dokumente einen neuen Chat.",
    },
    "assistant.vision_missing": {
        "en": "Qwen cannot look at images here: the image part of the model is missing. "
              "Send the question without an image.",
        "de": "Qwen kann hier keine Bilder ansehen: Der Bild-Teil des Modells fehlt. "
              "Schick die Frage ohne Bild.",
    },
    "assistant.model_not_found": {"en": "Text model not found. {error}", "de": "Textmodell nicht gefunden. {error}"},
    "assistant.out_of_memory": {
        "en": "Not enough memory for the text model.",
        "de": "Nicht genug Arbeitsspeicher für das Textmodell.",
    },
    "assistant.failed": {"en": "Error while generating the answer: {error}", "de": "Fehler beim Erzeugen der Antwort: {error}"},
    "assistant.chat_not_found": {"en": "Chat not found.", "de": "Chat nicht gefunden."},
    "assistant.already_answering": {
        "en": "An answer is already running in this chat.",
        "de": "In diesem Chat läuft bereits eine Antwort.",
    },
    "assistant.summarizing": {"en": "Qwen is summarizing this chat right now.", "de": "Qwen fasst diesen Chat gerade zusammen."},
    "assistant.nothing_to_regenerate": {
        "en": "There is no question in this chat yet that could be answered again.",
        "de": "In diesem Chat gibt es noch keine Frage, die sich neu beantworten ließe.",
    },
    "assistant.message_gone": {"en": "This message does not exist (anymore).", "de": "Diese Nachricht gibt es nicht (mehr)."},
    "assistant.nothing_to_continue": {
        "en": "There is no shortened answer here that Qwen could continue.",
        "de": "Hier gibt es keine gekürzte Antwort, die Qwen fortsetzen könnte.",
    },
    "assistant.nothing_to_summarize": {
        "en": "There is nothing to summarize here yet.",
        "de": "Hier gibt es noch nichts zusammenzufassen.",
    },
    "assistant.summary_tool_only": {
        "en": "Qwen wanted to order an image instead of summarizing. Try again.",
        "de": "Qwen wollte ein Bild bestellen statt zusammenzufassen. Versuch es noch einmal.",
    },
    "assistant.summary_empty": {"en": "Qwen did not write a summary.", "de": "Qwen hat keine Zusammenfassung geschrieben."},
    "assistant.continuation_title": {"en": "{title} · Continued", "de": "{title} · Fortsetzung"},
    "assistant.draft_failed": {"en": "The draft could not be created: {error}", "de": "Der Entwurf ließ sich nicht anlegen: {error}"},
    "assistant.storyboard_running": {"en": "Qwen is already planning this storyboard.", "de": "Qwen plant dieses Storyboard schon."},
    "assistant.storyboard_stopped": {"en": "You stopped the planning.", "de": "Du hast das Planen gestoppt."},
    "assistant.storyboard_aborted": {"en": "The planning was interrupted.", "de": "Das Planen ist abgebrochen."},
    "assistant.server_ending": {"en": "The server is shutting down.", "de": "Server wird beendet."},
    "assistant.server_ended_during": {
        "en": "The server was shut down during the answer.",
        "de": "Der Server wurde während der Antwort beendet.",
    },
    "assistant.prompt_helper_failed": {"en": "The prompt helper failed: {error}", "de": "Der Prompt-Helfer ist fehlgeschlagen: {error}"},
    "assistant.other_answer": {"en": "Another answer is being generated right now.", "de": "Eine andere Antwort wird gerade erzeugt."},
    "assistant.waiting_image_job": {"en": "Waiting until the image job is done.", "de": "Wartet, bis der Bildauftrag fertig ist."},
    # Appended to the waiting reason while an image job holds the workbench: "<reason> · <then>"
    "assistant.then.prompt": {"en": "Improving starts afterwards", "de": "Verbessern startet danach"},
    "assistant.then.storyboard": {"en": "Planning starts afterwards", "de": "Planen startet danach"},
    "assistant.then.rating": {"en": "Rating starts afterwards", "de": "Bewerten startet danach"},
    "assistant.then.chat": {"en": "Chat starts afterwards", "de": "Chat startet danach"},
    "assistant.qwen_unloaded": {"en": "Qwen is no longer loaded.", "de": "Qwen ist nicht mehr geladen."},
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
    # "waiting" (for the workbench) -> "loading" (model) -> "generating"
    phase: str = "waiting"
    finished: bool = False
    finished_at: float | None = None
    closed: bool = False
    # tool calls (images in the chat): everything from the first <tool_call>, filtered from the stream
    tool_raw: str = ""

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


class AssistantError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class LoadBlocked(Exception):
    """Qwen may not be loaded right now (engine check running, for example)."""


def _error_text(exc: BaseException) -> str:
    """Error of a run for the person, in the current language."""
    if isinstance(exc, LoadBlocked):
        return str(exc)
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
        context: ChatContext | None = None,
        on_first_answer: Callable[[str], None] | None = None,
        helper: HelperService | None = None,
        helper_gate: Callable[[], str | None] | None = None,
        image_path: Callable[[str], Path | None] | None = None,
        before_load: Callable[[], Awaitable[Any]] | None = None,
        free_idle: Callable[[], Awaitable[bool]] | None = None,
        image_tool: Callable[[], dict[str, Any] | None] | None = None,
        order_image: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.llm = llm
        # images in the chat: `image_tool()` returns the tool description (None = off),
        # `order_image(chat_id, {prompt, format})` creates the draft and returns the job
        self.image_tool = image_tool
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
        # finished chat runs (by run id), still resumable for a short while
        self._recent: dict[str, Run] = {}
        self.resume_keep_seconds = RESUME_KEEP_SECONDS
        self._tasks: set[asyncio.Task] = set()

    def is_generating(self, chat_id: str) -> bool:
        return chat_id in self.chat_runs

    def is_summarizing(self, chat_id: str) -> bool:
        return chat_id in self.summary_runs

    def check_can_start(self, chat_id: str) -> None:
        """Up front (before knowledge search and images): chat there and free? Raises AssistantError (404/409)."""
        self._check_free(chat_id)
        if self.chats.get(chat_id) is None:
            raise AssistantError(404, msg("assistant.chat_not_found"))

    def _check_free(self, chat_id: str) -> None:
        if chat_id in self.chat_runs:
            raise AssistantError(409, msg("assistant.already_answering"))
        if chat_id in self.summary_runs:
            raise AssistantError(409, msg("assistant.summarizing"))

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
    @staticmethod
    def _history(chat: dict[str, Any]) -> list[dict[str, Any]]:
        # attached documents come before the own question (with page markers);
        # attached images as `images` (id and name), resolved in `_vision_history`.
        # Answers with image jobs (tool "bild_erzeugen") carry `auftraege`; `_with_tools`
        # turns them into tool calls with results, otherwise into notes in the text
        out: list[dict[str, Any]] = []
        for m in chat.get("messages") or []:
            auftraege = [a for a in (m.get("auftraege") or []) if isinstance(a, dict)] if m.get("role") == "assistant" else []
            if m.get("role") not in ("user", "assistant") or (not m.get("content") and not auftraege):
                continue
            item: dict[str, Any] = {"role": m["role"], "content": message_text(m) or ""}
            images = [i for i in (m.get("images") or []) if isinstance(i, dict) and i.get("id")]
            if images and m["role"] == "user":
                item["images"] = images
            if auftraege:
                item["auftraege"] = auftraege
            out.append(item)
        return out

    @staticmethod
    def _with_tools(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Image jobs as tool calls followed by a `tool` result (chat template)."""
        out: list[dict[str, Any]] = []
        for m in history:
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

    def _tool(self) -> dict[str, Any] | None:
        """Tool "bild_erzeugen" if images in the chat are on (else None)."""
        if self.image_tool is None or self.order_image is None:
            return None
        try:
            return self.image_tool()
        except Exception:  # noqa: BLE001 - answering without the tool is better than not at all
            log.exception("Tool for images in the chat not available")
            return None

    @staticmethod
    def _tool_key(system_key: str, tool: dict[str, Any]) -> str:
        """Fingerprint of the system message including the tool (for the prompt cache)."""
        return f"{system_key}|werkzeug:{history_key('', [{'role': 'tool', 'content': repr(tool)}])}"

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

    def _vision_history(self, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Resolve images to file paths: Qwen sees the newest `MAX_IMAGES_IN_CONTEXT`, older or
        missing ones only appear as a note in the text."""
        budget = MAX_IMAGES_IN_CONTEXT
        out: list[dict[str, Any]] = []
        for m in reversed(self._auftrag_notes(history)):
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
            item: dict[str, Any] = {"role": m["role"], "content": content}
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
                return int(value)
        return None

    def _estimate_history(self, chat: dict[str, Any]) -> int:
        """Rough token count of the history while there is no measured one yet."""
        return estimate_tokens(sum(len(m["content"]) for m in self._history(chat)))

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
    ) -> Run:
        self._check_free(chat_id)
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, msg("assistant.chat_not_found"))
        if images and not self.llm.vision:
            raise AssistantError(409, msg("assistant.vision_missing"))
        used = self.context_tokens(chat)
        if used is not None and used >= CONTEXT_LIMIT:
            raise AssistantError(409, msg("assistant.full", limit=f"{CONTEXT_LIMIT // 1024}k"))
        if documents or images or wissen:
            # long documents: check first whether they still fit into the context with the answer
            found_chars = len(render_passages(wissen)) if wissen else 0
            need = (
                estimate_tokens(prompt_chars(documents or []) + found_chars + len(content))
                + TOKENS_PER_IMAGE * len(images or [])
            )
            if used is not None:
                # measured: already contains base instruction and notes
                base = used
            else:
                system, _ = self._system(chat)
                base = self._estimate_history(chat) + estimate_tokens(sum(len(m["content"]) for m in system))
            # room for the whole answer (8k, with thinking 16k) plus buffer
            free = CONTEXT_LIMIT - base - max_tokens_for(thinking) - DOCS_RESERVE_TOKENS
            if need > free:
                raise AssistantError(
                    409, msg("assistant.docs_too_big", need=max(1, round(need / 1000)), free=max(0, free // 1000))
                )
        user_msg: dict[str, Any] = {"role": "user", "content": content, "thinking_requested": thinking}
        if profile:
            user_msg["profile"] = profile
        if documents:
            user_msg["documents"] = documents
        if images:
            user_msg["images"] = images
        if wissen is not None:
            # passages from your folders (also empty: the interface then shows the note)
            user_msg["wissen"] = wissen
        if wissen_hinweis:
            user_msg["wissen_hinweis"] = wissen_hinweis
        self.chats.append(chat_id, user_msg)
        return self._start_chat_run(chat_id, thinking, profile)

    def start_regenerate(self, chat_id: str, thinking: bool | None = None, profile: str | None = None) -> Run:
        """"Regenerate": replace the answers after the last own message."""
        self._check_free(chat_id)
        if self.chats.get(chat_id) is None:
            raise AssistantError(404, msg("assistant.chat_not_found"))
        last_user = self.chats.truncate_after_last_user(chat_id)
        if last_user is None:
            raise AssistantError(409, msg("assistant.nothing_to_regenerate"))
        if thinking is None:
            thinking = bool(last_user.get("thinking_requested"))
        if profile is None:
            profile = last_user.get("profile")
        return self._start_chat_run(chat_id, thinking, profile)

    def start_edit(
        self,
        chat_id: str,
        message_id: str,
        content: str,
        thinking: bool | None = None,
        profile: str | None = None,
        *,
        wissen: list[dict[str, Any]] | None = None,
        wissen_hinweis: str | None = None,
    ) -> Run:
        """Edit an own message: it changes, everything after it is answered again."""
        self._check_free(chat_id)
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, msg("assistant.chat_not_found"))
        old = next((m for m in chat["messages"] if m.get("id") == message_id), None)
        if old is None or old.get("role") != "user":
            raise AssistantError(404, msg("assistant.message_gone"))
        if thinking is None:
            thinking = bool(old.get("thinking_requested"))
        if profile is None:
            profile = old.get("profile")
        extra: dict[str, Any] = {"thinking_requested": thinking}
        if profile:
            extra["profile"] = profile
        if wissen is not None:
            # new question, newly searched passages (the old note no longer applies)
            extra["wissen"] = wissen
            extra["wissen_hinweis"] = wissen_hinweis
        if self.chats.replace_user_message(chat_id, message_id, content, extra) is None:
            raise AssistantError(404, msg("assistant.message_gone"))
        return self._start_chat_run(chat_id, thinking, profile)

    def start_continue(self, chat_id: str) -> Run:
        """"Continue": continue a last answer cut at the length limit."""
        self._check_free(chat_id)
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, msg("assistant.chat_not_found"))
        msgs = chat["messages"]
        last = msgs[-1] if msgs else None
        if last is None or last.get("role") != "assistant" or (last.get("stats") or {}).get("finish_reason") != "length":
            raise AssistantError(409, msg("assistant.nothing_to_continue"))
        used = self.context_tokens(chat)
        if used is not None and used >= CONTEXT_LIMIT:
            raise AssistantError(409, msg("assistant.full", limit=f"{CONTEXT_LIMIT // 1024}k"))
        last_user = next((m for m in reversed(msgs[:-1]) if m.get("role") == "user"), None)
        thinking = bool(last.get("thinking")) or bool((last_user or {}).get("thinking_requested"))
        profile = (last_user or {}).get("profile")
        return self._start_chat_run(chat_id, thinking, profile, mode="continue")

    def start_summary(self, chat_id: str) -> Run:
        """"Summarize and continue": Qwen summarizes, Studio creates a new chat."""
        self._check_free(chat_id)
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, msg("assistant.chat_not_found"))
        tool = self._tool()
        history = self._as_text(self._history(chat), keep_auftraege=tool is not None)
        if not any(m["role"] == "assistant" for m in history):
            raise AssistantError(409, msg("assistant.nothing_to_summarize"))
        system, system_key = self._system(chat)
        instruction = summary = summary_instruction()
        fallback: list[dict[str, Any]] | None = None
        if tool is not None:
            # the same system message as the chat's answers, so the prompt cache applies;
            # Qwen may not order anything here (calls are discarded, see finish)
            history = self._with_tools(history)
            system_key = self._tool_key(system_key, tool)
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
                summary=summary,
                summary_of={"id": chat_id, "title": old_title},
            )
            self.chats.patch(chat_id, {"continued_in": {"id": new["id"], "title": new["title"]}})
            return {"chat": {"id": new["id"], "title": new["title"], "updated_at": new["updated_at"]}}

        self._spawn(
            run, messages, False, finish, profile="praezise", cache=cache, max_tokens=SUMMARY_MAX_TOKENS,
            **({"tools": [tool], "tools_fallback": fallback} if tool is not None else {}),
        )
        return run

    def _start_chat_run(self, chat_id: str, thinking: bool, profile: str | None = None, mode: str = "answer") -> Run:
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, msg("assistant.chat_not_found"))
        history = self._history(chat)
        system, system_key = self._system(chat)
        cache: CacheUse | None = None
        prefix = ""
        prefix_thinking = False
        cont: dict[str, Any] | None = None
        if mode == "continue":
            cont = chat["messages"][-1]
            if history and history[-1]["role"] == "assistant" and history[-1]["content"] == cont.get("content"):
                history = history[:-1]
            old_answer = cont.get("content") or ""
            old_thought = cont.get("thinking") or ""
            if thinking:
                prefix = old_thought + ("\n</think>\n\n" + old_answer if old_answer else "")
                prefix_thinking = not old_answer
            else:
                prefix = old_answer
        # images in the chat: tool "bild_erzeugen" (not for "continue", not in image mode)
        tool = self._tool() if mode != "continue" else None
        fallback: list[dict[str, Any]] | None = None
        vision = any(m.get("images") for m in history)
        if vision and not self.llm.vision:
            # images, but no image mode (any more): Qwen only gets a note in the text
            history = self._as_text(history)
            vision = False
        if vision:
            tool = None
            history = self._vision_history(history)
        else:
            if tool is not None:
                # if Qwen is still in image mode at the start, this version applies (without tool)
                fallback = [*system, *self._auftrag_notes(history)]
                history = self._with_tools(history)
                system_key = self._tool_key(system_key, tool)
            else:
                history = self._auftrag_notes(history)
            if mode != "continue" and history and history[-1]["role"] == "user":
                # compute cold right after an image job: the kept cache does not know the result
                # (usually it is gone anyway because Qwen was unloaded for the render)
                after_tool = len(history) > 1 and history[-2]["role"] == "tool"
                cache = CacheUse(
                    chat_id=chat_id,
                    key=history_key(system_key, history[:-1]) if len(history) > 1 and not after_tool else None,
                    append_user=history[-1]["content"],
                    thinking=thinking,
                )
        messages = [*system, *history]
        images = flat_images(messages) if vision else []
        run = Run(kind="chat", chat_id=chat_id)
        self.chat_runs[chat_id] = run
        partial_id: str | None = cont.get("id") if cont else None
        old_answer = (cont.get("content") or "") if cont else ""
        old_thought = (cont.get("thinking") or "") if cont else ""
        commit_key: str | None = None

        def joined(answer: str, thought: str) -> tuple[str, str]:
            """With "continue" the new text is appended to the saved answer."""
            if cont is None:
                return answer, thought
            return old_answer + answer, old_thought + thought

        def save_partial(answer: str, thought: str) -> None:
            """Save the partial answer; after a crash it shows as "interrupted"."""
            nonlocal partial_id
            if not answer.strip() and not thought.strip():
                return
            answer, thought = joined(answer, thought)
            try:
                if partial_id is None:
                    saved = self.chats.append(
                        chat_id,
                        {"role": "assistant", "content": answer, "thinking": thought or None, "partial": True},
                    )
                    partial_id = saved["id"] if saved else None
                else:
                    self.chats.update_message(chat_id, partial_id, {"content": answer, "thinking": thought or None})
            except OSError:
                log.exception("Could not save the partial answer")

        def interrupted(answer: str, thought: str, error: str | None) -> None:
            """The answer broke off (error, server ending): keep the part and mark it."""
            save_partial(answer, thought)
            if partial_id is None or cont is not None:
                # with "continue" the answer stays shortened (with the new part): "continue" works again
                return
            patch: dict[str, Any] = {"interrupted": True}
            if error:
                patch["error"] = error
            try:
                self.chats.update_message(chat_id, partial_id, patch, drop=("partial",))
            except OSError:
                log.exception("Could not mark the interrupted answer")

        # if foreign text is in the context (attached documents, passages from your folders),
        # it could make Qwen order images: calls then only become proposals that you order
        # with one click. Text pasted into your message counts as yours.
        foreign = any(
            m.get("role") == "user" and (m.get("documents") or m.get("wissen")) for m in chat.get("messages") or []
        )

        def order(raw: str) -> tuple[list[dict[str, Any]], int]:
            """Turn the answer's tool calls into drafts (at most MAX_CALLS).

            Returns the cards and the number of calls dropped beyond that."""
            out: list[dict[str, Any]] = []
            calls = chat_tool.parse_calls(raw)
            dropped = max(0, len(calls) - chat_tool.MAX_CALLS)
            if dropped:
                log.info("Qwen wanted %d drafts in one answer; %d dropped", len(calls), dropped)
            for call in calls[: chat_tool.MAX_CALLS]:
                clean, problem = chat_tool.clean_call(call)
                if clean is None:
                    out.append({"job_id": None, "sheet": None, "prompt": str((call.get("arguments") or {}).get("prompt") or ""),
                                "format": None, "state": "fehler", "error": problem})
                    continue
                if foreign:
                    out.append(chat_tool.proposal(clean))
                    continue
                try:
                    assert self.order_image is not None
                    out.append(self.order_image(chat_id, clean))
                except Exception as exc:  # noqa: BLE001 - the answer itself stays
                    log.exception("Could not create the draft from the chat")
                    out.append({"job_id": None, "sheet": None, **clean, "state": "fehler",
                                "error": msg("assistant.draft_failed", error=str(exc))})
            return out, dropped

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            nonlocal commit_key
            auftraege: list[dict[str, Any]] = []
            dropped = 0
            if tool is not None and cont is None and run.tool_raw and stats.get("finish_reason") != "stopped":
                # only drafts, without asking; stopped = order nothing
                auftraege, dropped = order(run.tool_raw)
            if cont is not None and not answer and not thought:
                # "continue" without new text (stopped before Qwen wrote): the answer stays as it was
                return {"message": self.chats.update_message(chat_id, cont["id"], {}) if cont.get("id") else cont}
            cut = stats.get("finish_reason") == "length"
            if cont is None:
                # shortened: keep trailing whitespace, otherwise "continue" glues words together
                answer = answer.lstrip() if cut else answer.strip()
                thought = thought.strip()
                if not answer and not thought and not auftraege:
                    if partial_id is not None:
                        self.chats.remove_message(chat_id, partial_id)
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
                }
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
            saved = None
            if partial_id is not None:
                saved = self.chats.update_message(chat_id, partial_id, fields, drop=("partial", "interrupted"))
            if saved is None:
                saved = self.chats.append(chat_id, {"role": "assistant", **fields})
            if (cache is not None and saved is not None and answer and stats.get("finish_reason") != "stopped"
                    and not run.tool_raw):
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
            **({"images": images} if images else {}),
            **({"tools": [tool], "tools_fallback": fallback} if tool is not None else {}),
        )
        return run

    def start_api(
        self,
        messages: list[dict[str, str]],
        thinking: bool,
        max_tokens: int,
        profile: str | None = None,
    ) -> Run:
        """Local API (`/v1/chat/completions`): the active chat model answers `messages` as given.

        Same path as a chat answer (workbench wait, load gate, unloading small models before
        loading, keep awake, idle unloading afterwards, Stop), but no chat, no base
        instruction, no tools and no prompt cache; nothing is saved.
        """
        run = Run(kind="api")
        self.api_runs[run.id] = run

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            return {}

        self._spawn(run, messages, thinking, finish, profile=profile, max_tokens=max_tokens)
        task = run.task
        if task is not None:
            task.add_done_callback(lambda _t: self.api_runs.pop(run.id, None))
        return run

    def stop_api_runs(self) -> int:
        """Stop every running local-API answer (the API was switched off)."""
        runs = list(self.api_runs.values())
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

    def start_prompt_helper(self, idea: str, context: str = "") -> Run:
        """`context`: context and style of a project (projekte.helper_context), else empty."""
        run = Run(kind="prompt")
        messages = [
            {"role": "system", "content": PROMPT_HELPER_SYSTEM},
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
                log.warning("Helper model not available for the prompt helper, Qwen3.6 takes over: %s", exc)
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
            summary = self.summary_runs.get(chat_id)
            if summary is None:
                return False
            summary.request_stop()
            if summary.phase != "generating":
                # still loading or waiting for the workbench: the chat is free again at once
                del self.summary_runs[chat_id]
            return True
        run.request_stop()
        if run.phase != "generating":
            # still waiting for the workbench or loading the model: this answer saves nothing
            # more, the chat is free again at once. Otherwise every new message would get
            # 409 until the image job is done.
            del self.chat_runs[chat_id]
        return True

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            try:
                await task
            except BaseException:  # noqa: BLE001
                pass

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
        holder = Holder(kind="text", label=msg("assistant.other_answer"))
        refresher: asyncio.Task | None = None
        acquired = False
        loader: asyncio.Future | None = None
        awake = ExitStack()
        answer: list[str] = []
        thought: list[str] = []
        loaded_now = False
        load_seconds = 0.0
        fallback_messages = gen.pop("tools_fallback", None)
        # AI title through Qwen3.6: never load for it (20 GB for five words)
        only_loaded = bool(gen.pop("only_loaded", False))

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

        def on_wait(info: dict[str, Any]) -> None:
            nonlocal refresher
            run.emit("waiting", waiting_event(info))
            refresher = asyncio.create_task(refresh_waiting())

        def end_stopped() -> None:
            stopped = {"finish_reason": "stopped", "tokens": 0}
            run.emit("done", {"stats": stopped, **finish("", "", stopped)})

        try:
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
            # text chat with prompt cache, but Qwen is still in image mode (no cache): with a
            # longer history back to mlx-lm, otherwise every message recomputes everything
            to_text = (
                not vision
                and gen.get("cache") is not None
                and self.llm.loaded
                and self.llm.mode == "vision"
                and estimate_tokens(sum(len(str(m.get("content") or "")) for m in messages)) >= TEXT_RELOAD_MIN_TOKENS
            )
            if not self.llm.loaded or (vision and self.llm.mode != "vision") or to_text:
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
                run.emit("loading", {"model": MODEL_NAME, **({"vision": True} if vision else {})})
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
                    run.close()
                    try:
                        await loader
                    except Exception:  # noqa: BLE001
                        pass
                    return
                loader.result()
                load_seconds = time.monotonic() - load_started
            if run.stop.is_set():
                end_stopped()
                return
            if gen.get("tools") and self.llm.mode == "vision":
                # Qwen is still in image mode (short text chat): there is no tool there
                gen["tools"] = None
                gen["cache"] = None
                if fallback_messages is not None:
                    messages = fallback_messages
            tool_filter = chat_tool.ToolCallFilter() if gen.get("tools") else None
            announced = False
            run.phase = "generating"
            stats: dict[str, Any] = {}
            last_save = time.monotonic()
            dirty = False

            def show(text: str) -> None:
                nonlocal dirty
                if text:
                    answer.append(text)
                    run.emit("token", {"text": text})
                    dirty = True

            async for kind, data in self.llm.generate(messages, thinking, run.stop, **gen):
                if kind == "thinking":
                    thought.append(data)
                    run.emit("thinking", {"text": data})
                    dirty = True
                elif kind == "token":
                    if tool_filter is None:
                        show(data)
                    else:
                        show(tool_filter.feed(data))
                        if tool_filter.started and not announced and run.kind == "chat":
                            announced = True
                            # the interface shows "Ordering a draft …" until the answer ends
                            run.emit("werkzeug", {"name": chat_tool.TOOL_NAME})
                elif kind == "stats":
                    stats = data
                if save_partial is not None and dirty and time.monotonic() - last_save >= self.partial_save_seconds:
                    save_partial("".join(answer), "".join(thought))
                    last_save = time.monotonic()
                    dirty = False
            if tool_filter is not None:
                show(tool_filter.flush())
                run.tool_raw = tool_filter.raw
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
            if interrupted is not None:
                interrupted("".join(answer), "".join(thought), _error_text(exc))
            error: dict[str, Any] = {"detail": _error_text(exc)}
            if isinstance(exc, LoadBlocked):
                # stable code (the local API answers it with 503 model_blocked)
                error["code"] = "load_blocked"
            run.emit("error", error)
        finally:
            awake.close()
            if refresher:
                refresher.cancel()
            if acquired:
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


def _clean_prompt(text: str) -> str:
    t = text.strip()
    for prefix in ("Prompt:", "prompt:", "**Prompt:**"):
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'“”":
        t = t[1:-1].strip()
    return t
