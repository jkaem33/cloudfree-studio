"""Chat-Antworten und Prompt-Helfer: Werkbank nehmen, Modell laden, streamen.

Jede Antwort läuft als eigene asyncio-Aufgabe und schreibt Ereignisse in eine
Queue. Der SSE-Stream liest nur daraus. So läuft eine Chat-Antwort weiter und
wird gespeichert, auch wenn die Verbindung abreißt (z. B. iPhone gesperrt);
der Stop-Knopf (`POST /api/chats/{id}/stop`) beendet sie nach dem nächsten Token.
Der Prompt-Helfer speichert nichts und stoppt deshalb, wenn der Client geht.

Fortsetzen: Jede Antwort führt ein nummeriertes Ereignisprotokoll (SSE-`id`
„<lauf>-<n>“). Reißt die Verbindung ab (Mac schläft, Tab lädt neu, Safari im
Hintergrund), holt `GET /api/chats/{id}/stream?run=<lauf>&after=<n>` genau die
fehlenden Ereignisse nach und hängt sich danach an den Live-Text. Beendete
Antworten bleiben dafür noch `RESUME_KEEP_SECONDS` lang abrufbar.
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

from . import chatwerkzeug
from .chatbilder import MAX_IMAGES_IN_CONTEXT, TOKENS_PER_IMAGE
from .chatkontext import ChatContext, history_key
from .chats import ChatStore
from .dokumente import estimate_tokens, message_text, prompt_chars
from .config import MODEL_NAME
from .events import sse
from .helfer import PROMPT_MAX_TOKENS, HelperService
from .llm import CONTEXT_LIMIT, PROMPT_HELPER_SYSTEM, CacheUse, LLMService, flat_images, max_tokens_for
from .workbench import Holder, Workbench
from .wissen import render_passages

# Text-Chat, während Qwen im Bildmodus (mlx-vlm, ohne Prompt-Cache) geladen ist: Ab so viel
# Verlauf lohnt das Umladen auf mlx-lm (5–15 s) mehr als jedes Mal alles neu vorzurechnen.
TEXT_RELOAD_MIN_TOKENS = 2000

WAITING_REFRESH_SECONDS = 5.0
# So oft wird eine entstehende Chat-Antwort gesichert (Absturz: „Abgebrochen“)
PARTIAL_SAVE_SECONDS = 3.0
# So lange lässt sich eine beendete Antwort noch fortsetzen (Ereignisse bis „done“)
RESUME_KEEP_SECONDS = 300.0
# „Zusammenfassen und neu weiter“: Auftrag an Qwen (als letzte Nutzer-Nachricht, damit der
# Prompt-Cache des Chats greift) und Länge der Zusammenfassung
SUMMARY_INSTRUCTION = (
    "Fasse unser bisheriges Gespräch für eine Fortsetzung in einem neuen Chat zusammen. "
    "Halte fest, worum es geht, wichtige Fakten, Zahlen, Namen und Entscheidungen, offene Fragen "
    "und was ich als Nächstes vorhatte. Schreib knapp in Stichpunkten auf Deutsch, höchstens "
    "300 Wörter, ohne Einleitung und ohne Schlusssatz."
)
# Beim Zusammenfassen steht das Werkzeug nur für den Prompt-Cache im Template
SUMMARY_NO_TOOL = " Ruf dabei kein Werkzeug auf und bestell keine Bilder."
SUMMARY_MAX_TOKENS = 2048
FULL_DETAIL = (
    "Dieser Chat ist voll ({limit} Token). Fass ihn zusammen und mach in einem neuen Chat weiter."
)
DOCS_TOO_BIG_DETAIL = (
    "Das passt nicht mehr in diesen Chat: Die Dokumente brauchen ≈ {need}k Token, frei sind ≈ {free}k. "
    "Starte für die Dokumente einen neuen Chat."
)
# Kleiner Puffer zusätzlich zu Grundanweisung, Notizen und Antwortbudget, wenn Dokumente dazukommen
DOCS_RESERVE_TOKENS = 1024
VISION_MISSING_DETAIL = (
    "Qwen kann hier keine Bilder ansehen: Der Bild-Teil des Modells oder mlx-vlm fehlt. "
    "Schick die Frage ohne Bild."
)

log = logging.getLogger("studio.assistant")


class RunReader:
    """Liest das Ereignisprotokoll eines Laufs der Reihe nach (wie eine Queue).

    `get()` liefert `(event, data)` und `None`, wenn der Lauf zu Ende ist. Für Tests
    und interne Leser; der SSE-Stream nutzt `Run.follow()`.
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
    # Gleiches Signal für die Event-Loop: weckt eine Antwort, die noch auf die
    # Werkbank oder auf das Laden des Modells wartet.
    stop_async: asyncio.Event = field(default_factory=asyncio.Event)
    # Nummeriertes Protokoll: Eintrag i hat die Nummer i + 1
    events: list[tuple[int, str, dict[str, Any]]] = field(default_factory=list)
    _changed: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    _reader: RunReader | None = field(default=None, repr=False)
    task: asyncio.Task | None = None
    # "waiting" (auf die Werkbank) -> "loading" (Modell) -> "generating"
    phase: str = "waiting"
    finished: bool = False
    finished_at: float | None = None
    closed: bool = False
    # Werkzeug-Aufrufe (Bilder im Chat): alles ab dem ersten <tool_call>, aus dem Stream gefiltert
    tool_raw: str = ""

    @property
    def last_seq(self) -> int:
        return len(self.events)

    def emit(self, event: str, data: dict[str, Any]) -> None:
        if not self.closed:
            self.events.append((len(self.events) + 1, event, data))
            self._wake()

    def close(self) -> None:
        """Stream beenden (der Client bekommt danach nichts mehr)."""
        if not self.closed:
            self.closed = True
            self._wake()

    def _wake(self) -> None:
        # Alle wartenden Leser wecken; neue Leser warten auf ein frisches Event
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    async def follow(self, after: int = 0) -> AsyncIterator[tuple[int, str, dict[str, Any]]]:
        """Ereignisse mit Nummer > `after`, danach live, bis der Lauf endet."""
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
        """Standard-Leser von Anfang an (für Tests: `await run.queue.get()`)."""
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
    """Qwen darf gerade nicht geladen werden (z. B. Engine-Prüfung läuft)."""


def _german_error(exc: BaseException) -> str:
    if isinstance(exc, LoadBlocked):
        return str(exc)
    if isinstance(exc, FileNotFoundError):
        return f"Textmodell nicht gefunden. {exc}"
    if isinstance(exc, MemoryError):
        return "Nicht genug Arbeitsspeicher für das Textmodell."
    return f"Fehler beim Erzeugen der Antwort: {exc}"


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
        # Bilder im Chat: `image_tool()` liefert die Werkzeug-Beschreibung (None = aus),
        # `order_image(chat_id, {prompt, format})` legt den Entwurf an und gibt den Auftrag zurück
        self.image_tool = image_tool
        self.order_image = order_image
        # Storyboard: Qwen plant eine Shotliste (je Storyboard höchstens ein Lauf)
        self.storyboard_runs: dict[str, Run] = {}
        # Nachtschicht: laufende Bewertungen (Qwen im Bildmodus), für Leerlauf und Anzeige
        self.rating_runs: set[str] = set()
        # Vor dem Laden von Qwen3.6 (20 GB, im Bildmodus 23 GB): untätige kleine Modelle
        # (Helfer, Whisper, Bildbeschreibung, Embedding) entladen, damit der Mac nicht swappt
        self.before_load = before_load
        # Zu wenig Speicher für den Prompt-Helfer: untätige Leerlauf-Modelle entladen, neu messen
        self.free_idle = free_idle
        # Helfer-Modell (Qwen3.5 4B) für den Prompt-Helfer; `helper_gate` sagt, ob es jetzt
        # laufen darf (None) oder warum nicht – dann schreibt Qwen3.6 wie bisher.
        self.helper = helper
        self.helper_gate = helper_gate
        # Bilder im Chat: Id -> Datei (daten/chatbilder)
        self.image_path = image_path
        # Grundanweisung, Persona, Notizen (None: Qwen bekommt keine Systemnachricht)
        self.context = context
        # Nach der ersten Antwort eines Chats (für den KI-Titel)
        self.on_first_answer = on_first_answer
        # „Zusammenfassen und neu weiter“ (nicht in chat_runs: sonst hielte die Oberfläche
        # die Zusammenfassung für eine neue Antwort in diesem Chat)
        self.summary_runs: dict[str, Run] = {}
        # Grund, warum Qwen gerade nicht laden darf (scripts/engine-pruefen.sh rechnet), sonst None
        self.load_gate = load_gate
        self.workbench = workbench
        self.chats = chats
        # Mac wach halten, solange eine Antwort entsteht (caffeinate)
        self.keep_awake = keep_awake
        # Messwerte (Zeit bis zum ersten Token …) an die Diagnose
        self.on_stats = on_stats
        self.partial_save_seconds = partial_save_seconds
        self.chat_runs: dict[str, Run] = {}
        # Beendete Chat-Läufe (nach Lauf-ID), noch kurz fortsetzbar
        self._recent: dict[str, Run] = {}
        self.resume_keep_seconds = RESUME_KEEP_SECONDS
        self._tasks: set[asyncio.Task] = set()

    def is_generating(self, chat_id: str) -> bool:
        return chat_id in self.chat_runs

    def is_summarizing(self, chat_id: str) -> bool:
        return chat_id in self.summary_runs

    def check_can_start(self, chat_id: str) -> None:
        """Vorab (vor Wissen-Suche und Bildern): Chat da und frei? Wirft AssistantError (404/409)."""
        self._check_free(chat_id)
        if self.chats.get(chat_id) is None:
            raise AssistantError(404, "Chat nicht gefunden.")

    def _check_free(self, chat_id: str) -> None:
        if chat_id in self.chat_runs:
            raise AssistantError(409, "In diesem Chat läuft bereits eine Antwort.")
        if chat_id in self.summary_runs:
            raise AssistantError(409, "Qwen fasst diesen Chat gerade zusammen.")

    def find_run(self, chat_id: str, run_id: str | None = None) -> Run | None:
        """Lauf zum Fortsetzen: der laufende oder ein eben beendeter dieses Chats.

        Mit `run_id` nur genau dieser Lauf (eine neuere Antwort im selben Chat ist
        für den Client eine andere Antwort und wird nicht stillschweigend untergeschoben).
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

    # ---- Verlauf für Qwen ---------------------------------------------------
    @staticmethod
    def _history(chat: dict[str, Any]) -> list[dict[str, Any]]:
        # angehängte Dokumente stehen vor der eigenen Frage (mit Seitenmarken);
        # angehängte Bilder als `images` (Id und Name), aufgelöst in `_vision_history`
        # Antworten mit Bildaufträgen (Werkzeug „bild_erzeugen“) tragen `auftraege`; daraus
        # werden in `_with_tools` Werkzeug-Aufrufe samt Ergebnis, sonst Hinweise im Text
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
        """Bildaufträge als Werkzeug-Aufrufe mit `tool`-Ergebnis dahinter (Chat-Template)."""
        out: list[dict[str, Any]] = []
        for m in history:
            auftraege = m.get("auftraege")
            if not auftraege:
                out.append(m)
                continue
            item = {k: v for k, v in m.items() if k != "auftraege"}
            item["tool_calls"] = [chatwerkzeug.as_tool_call(a) for a in auftraege]
            out.append(item)
            out.extend({"role": "tool", "content": chatwerkzeug.tool_result(a)} for a in auftraege)
        return out

    @staticmethod
    def _auftrag_notes(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Bildaufträge als kurzer Hinweis im Antworttext (Bildmodus, Zusammenfassen, Werkzeug aus)."""
        out: list[dict[str, Any]] = []
        for m in history:
            auftraege = m.get("auftraege")
            if not auftraege:
                out.append(m)
                continue
            notes = "\n".join(chatwerkzeug.auftrag_note(a) for a in auftraege)
            item = {k: v for k, v in m.items() if k != "auftraege"}
            item["content"] = f"{m['content']}\n\n{notes}".strip()
            out.append(item)
        return out

    @staticmethod
    def _image_note(images: list[dict[str, Any]], why: str = "") -> str:
        names = ", ".join(f"„{i.get('name') or 'Bild'}“" for i in images)
        word = "Bild" if len(images) == 1 else "Bilder"
        return f"[{word} angehängt: {names}{why}]"

    def _tool(self) -> dict[str, Any] | None:
        """Werkzeug „bild_erzeugen“, falls Bilder im Chat an sind (sonst None)."""
        if self.image_tool is None or self.order_image is None:
            return None
        try:
            return self.image_tool()
        except Exception:  # noqa: BLE001 - ohne Werkzeug antworten ist besser als gar nicht
            log.exception("Werkzeug für Bilder im Chat nicht verfügbar")
            return None

    @staticmethod
    def _tool_key(system_key: str, tool: dict[str, Any]) -> str:
        """Fingerabdruck der Systemnachricht samt Werkzeug (für den Prompt-Cache)."""
        return f"{system_key}|werkzeug:{history_key('', [{'role': 'tool', 'content': repr(tool)}])}"

    def _as_text(self, history: list[dict[str, Any]], keep_auftraege: bool = False) -> list[dict[str, Any]]:
        """Verlauf ohne Bilder: Bilder werden zu einem Hinweis im Text (Zusammenfassen, kein Bildmodus).

        `keep_auftraege`: Bildaufträge bleiben stehen (werden danach zu Werkzeug-Aufrufen)."""
        out = []
        for m in history if keep_auftraege else self._auftrag_notes(history):
            images = m.get("images")
            if images:
                out.append({"role": m["role"], "content": f"{self._image_note(images)}\n\n{m['content']}"})
            else:
                out.append(m)
        return out

    def _vision_history(self, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Bilder zu Dateipfaden auflösen: die neuesten `MAX_IMAGES_IN_CONTEXT` sieht Qwen,
        ältere oder fehlende stehen nur als Hinweis im Text."""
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
                content = f"{self._image_note(notes, ', nicht mehr im Blick')}\n\n{content}"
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
        except Exception:  # noqa: BLE001 - ohne Grundanweisung antworten ist besser als gar nicht
            log.exception("Grundanweisung ließ sich nicht zusammensetzen")
            return [], ""
        return ([{"role": "system", "content": text}] if text else []), key

    @staticmethod
    def context_tokens(chat: dict[str, Any]) -> int | None:
        """Token im Kontext nach der letzten Antwort (aus deren Messwerten), sonst None."""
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
        """Grobe Token-Zahl des Verlaufs, solange es noch keine gemessene gibt."""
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
            raise AssistantError(404, "Chat nicht gefunden.")
        if images and not self.llm.vision:
            raise AssistantError(409, VISION_MISSING_DETAIL)
        used = self.context_tokens(chat)
        if used is not None and used >= CONTEXT_LIMIT:
            raise AssistantError(409, FULL_DETAIL.format(limit=f"{CONTEXT_LIMIT // 1024}k"))
        if documents or images or wissen:
            # Lange Dokumente: vorher prüfen, ob sie samt Antwort noch in den Kontext passen
            found_chars = len(render_passages(wissen)) if wissen else 0
            need = (
                estimate_tokens(prompt_chars(documents or []) + found_chars + len(content))
                + TOKENS_PER_IMAGE * len(images or [])
            )
            if used is not None:
                # gemessen: enthält Grundanweisung und Notizen schon
                base = used
            else:
                system, _ = self._system(chat)
                base = self._estimate_history(chat) + estimate_tokens(sum(len(m["content"]) for m in system))
            # Platz für die ganze Antwort (8k, mit Denken 16k) plus Puffer
            free = CONTEXT_LIMIT - base - max_tokens_for(thinking) - DOCS_RESERVE_TOKENS
            if need > free:
                raise AssistantError(
                    409, DOCS_TOO_BIG_DETAIL.format(need=max(1, round(need / 1000)), free=max(0, free // 1000))
                )
        msg: dict[str, Any] = {"role": "user", "content": content, "thinking_requested": thinking}
        if profile:
            msg["profile"] = profile
        if documents:
            msg["documents"] = documents
        if images:
            msg["images"] = images
        if wissen is not None:
            # Fundstellen aus deinen Ordnern (auch leer: die Oberfläche zeigt dann den Hinweis)
            msg["wissen"] = wissen
        if wissen_hinweis:
            msg["wissen_hinweis"] = wissen_hinweis
        self.chats.append(chat_id, msg)
        return self._start_chat_run(chat_id, thinking, profile)

    def start_regenerate(self, chat_id: str, thinking: bool | None = None, profile: str | None = None) -> Run:
        """„Neu erzeugen“: Antworten nach der letzten eigenen Nachricht ersetzen."""
        self._check_free(chat_id)
        if self.chats.get(chat_id) is None:
            raise AssistantError(404, "Chat nicht gefunden.")
        last_user = self.chats.truncate_after_last_user(chat_id)
        if last_user is None:
            raise AssistantError(409, "In diesem Chat gibt es noch keine Frage, die sich neu beantworten ließe.")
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
        """Eigene Nachricht bearbeiten: sie ändert sich, alles danach wird neu beantwortet."""
        self._check_free(chat_id)
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, "Chat nicht gefunden.")
        old = next((m for m in chat["messages"] if m.get("id") == message_id), None)
        if old is None or old.get("role") != "user":
            raise AssistantError(404, "Diese Nachricht gibt es nicht (mehr).")
        if thinking is None:
            thinking = bool(old.get("thinking_requested"))
        if profile is None:
            profile = old.get("profile")
        extra: dict[str, Any] = {"thinking_requested": thinking}
        if profile:
            extra["profile"] = profile
        if wissen is not None:
            # neue Frage, neu gesuchte Fundstellen (der alte Hinweis gilt nicht mehr)
            extra["wissen"] = wissen
            extra["wissen_hinweis"] = wissen_hinweis
        if self.chats.replace_user_message(chat_id, message_id, content, extra) is None:
            raise AssistantError(404, "Diese Nachricht gibt es nicht (mehr).")
        return self._start_chat_run(chat_id, thinking, profile)

    def start_continue(self, chat_id: str) -> Run:
        """„Weiter“: eine an der Längengrenze gekürzte letzte Antwort fortsetzen."""
        self._check_free(chat_id)
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, "Chat nicht gefunden.")
        msgs = chat["messages"]
        last = msgs[-1] if msgs else None
        if last is None or last.get("role") != "assistant" or (last.get("stats") or {}).get("finish_reason") != "length":
            raise AssistantError(409, "Hier gibt es keine gekürzte Antwort, die Qwen fortsetzen könnte.")
        used = self.context_tokens(chat)
        if used is not None and used >= CONTEXT_LIMIT:
            raise AssistantError(409, FULL_DETAIL.format(limit=f"{CONTEXT_LIMIT // 1024}k"))
        last_user = next((m for m in reversed(msgs[:-1]) if m.get("role") == "user"), None)
        thinking = bool(last.get("thinking")) or bool((last_user or {}).get("thinking_requested"))
        profile = (last_user or {}).get("profile")
        return self._start_chat_run(chat_id, thinking, profile, mode="continue")

    def start_summary(self, chat_id: str) -> Run:
        """„Zusammenfassen und neu weiter“: Qwen fasst zusammen, Studio legt einen neuen Chat an."""
        self._check_free(chat_id)
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, "Chat nicht gefunden.")
        tool = self._tool()
        history = self._as_text(self._history(chat), keep_auftraege=tool is not None)
        if not any(m["role"] == "assistant" for m in history):
            raise AssistantError(409, "Hier gibt es noch nichts zusammenzufassen.")
        system, system_key = self._system(chat)
        instruction = SUMMARY_INSTRUCTION
        fallback: list[dict[str, Any]] | None = None
        if tool is not None:
            # gleiche Systemnachricht wie die Antworten des Chats, damit der Prompt-Cache greift;
            # bestellen darf Qwen hier nichts (Aufrufe werden verworfen, siehe finish)
            history = self._with_tools(history)
            system_key = self._tool_key(system_key, tool)
            instruction = SUMMARY_INSTRUCTION + SUMMARY_NO_TOOL
            # Steckt Qwen noch im Bildmodus (ohne Werkzeug): Aufträge als Hinweis, Anweisung am Ende
            fallback = [*system, *self._as_text(self._history(chat)), {"role": "user", "content": SUMMARY_INSTRUCTION}]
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
                # Qwen wollte trotz Anweisung ein Bild bestellen: nichts bestellen, Text davor behalten
                log.info("Zusammenfassung enthielt einen Werkzeug-Aufruf; er wurde verworfen")
            if not summary:
                if run.tool_raw:
                    raise RuntimeError("Qwen wollte ein Bild bestellen statt zusammenzufassen. Versuch es noch einmal.")
                raise RuntimeError("Qwen hat keine Zusammenfassung geschrieben.")
            new = self.chats.create(
                f"{old_title} · Fortsetzung",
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
            raise AssistantError(404, "Chat nicht gefunden.")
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
        # Bilder im Chat: Werkzeug „bild_erzeugen“ (nicht beim „Weiter“, nicht im Bildmodus)
        tool = self._tool() if mode != "continue" else None
        fallback: list[dict[str, Any]] | None = None
        vision = any(m.get("images") for m in history)
        if vision and not self.llm.vision:
            # Bilder, aber kein Bildmodus (mehr): Qwen bekommt nur einen Hinweis im Text
            history = self._as_text(history)
            vision = False
        if vision:
            tool = None
            history = self._vision_history(history)
        else:
            if tool is not None:
                # Steckt Qwen beim Start noch im Bildmodus, gilt diese Fassung (ohne Werkzeug)
                fallback = [*system, *self._auftrag_notes(history)]
                history = self._with_tools(history)
                system_key = self._tool_key(system_key, tool)
            else:
                history = self._auftrag_notes(history)
            if mode != "continue" and history and history[-1]["role"] == "user":
                # Direkt nach einem Bildauftrag kalt rechnen: der gehaltene Cache kennt das Ergebnis
                # nicht (meist ist er ohnehin weg, weil Qwen für den Render entladen wurde)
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
            """Beim „Weiter“ hängt der neue Text an die gespeicherte Antwort."""
            if cont is None:
                return answer, thought
            return old_answer + answer, old_thought + thought

        def save_partial(answer: str, thought: str) -> None:
            """Teilantwort sichern; nach einem Absturz steht sie als „Abgebrochen“ da."""
            nonlocal partial_id
            if not answer.strip() and not thought.strip():
                return
            answer, thought = joined(answer, thought)
            try:
                if partial_id is None:
                    msg = self.chats.append(
                        chat_id,
                        {"role": "assistant", "content": answer, "thinking": thought or None, "partial": True},
                    )
                    partial_id = msg["id"] if msg else None
                else:
                    self.chats.update_message(chat_id, partial_id, {"content": answer, "thinking": thought or None})
            except OSError:
                log.exception("Teilantwort konnte nicht gespeichert werden")

        def interrupted(answer: str, thought: str, error: str | None) -> None:
            """Antwort brach ab (Fehler, Server endet): Teil behalten und markieren."""
            save_partial(answer, thought)
            if partial_id is None or cont is not None:
                # Beim „Weiter“ bleibt die Antwort gekürzt (mit dem neuen Teil): „Weiter“ geht erneut
                return
            patch: dict[str, Any] = {"interrupted": True}
            if error:
                patch["error"] = error
            try:
                self.chats.update_message(chat_id, partial_id, patch, drop=("partial",))
            except OSError:
                log.exception("Abgebrochene Antwort konnte nicht markiert werden")

        # Steht fremder Text im Kontext (angehängte Dokumente, Fundstellen aus deinen Ordnern),
        # könnte er Qwen zum Bestellen anstiften: Aufrufe werden dann nur Vorschläge, die du
        # mit einem Klick bestellst. Eingefügter Text in deiner Nachricht zählt als deiner.
        foreign = any(
            m.get("role") == "user" and (m.get("documents") or m.get("wissen")) for m in chat.get("messages") or []
        )

        def order(raw: str) -> tuple[list[dict[str, Any]], int]:
            """Werkzeug-Aufrufe der Antwort in Entwürfe verwandeln (höchstens MAX_CALLS).

            Gibt die Karten und die Zahl der verworfenen Aufrufe darüber hinaus zurück."""
            out: list[dict[str, Any]] = []
            calls = chatwerkzeug.parse_calls(raw)
            dropped = max(0, len(calls) - chatwerkzeug.MAX_CALLS)
            if dropped:
                log.info("Qwen wollte %d Entwürfe in einer Antwort; %d entfallen", len(calls), dropped)
            for call in calls[: chatwerkzeug.MAX_CALLS]:
                clean, problem = chatwerkzeug.clean_call(call)
                if clean is None:
                    out.append({"job_id": None, "sheet": None, "prompt": str((call.get("arguments") or {}).get("prompt") or ""),
                                "format": None, "state": "fehler", "error": problem})
                    continue
                if foreign:
                    out.append(chatwerkzeug.proposal(clean))
                    continue
                try:
                    assert self.order_image is not None
                    out.append(self.order_image(chat_id, clean))
                except Exception as exc:  # noqa: BLE001 - die Antwort selbst bleibt
                    log.exception("Entwurf aus dem Chat ließ sich nicht anlegen")
                    out.append({"job_id": None, "sheet": None, **clean, "state": "fehler",
                                "error": f"Der Entwurf ließ sich nicht anlegen: {exc}"})
            return out, dropped

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            nonlocal commit_key
            auftraege: list[dict[str, Any]] = []
            dropped = 0
            if tool is not None and cont is None and run.tool_raw and stats.get("finish_reason") != "stopped":
                # Nur Entwürfe, ohne Nachfrage; gestoppt = nichts bestellen
                auftraege, dropped = order(run.tool_raw)
            if cont is not None and not answer and not thought:
                # „Weiter“ ohne neuen Text (gestoppt, bevor Qwen schrieb): Antwort bleibt, wie sie war
                return {"message": self.chats.update_message(chat_id, cont["id"], {}) if cont.get("id") else cont}
            cut = stats.get("finish_reason") == "length"
            if cont is None:
                # Gekürzt: Leerzeichen am Ende behalten, sonst klebt „Weiter“ Wörter zusammen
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
            msg = None
            if partial_id is not None:
                msg = self.chats.update_message(chat_id, partial_id, fields, drop=("partial", "interrupted"))
            if msg is None:
                msg = self.chats.append(chat_id, {"role": "assistant", **fields})
            if (cache is not None and msg is not None and answer and stats.get("finish_reason") != "stopped"
                    and not run.tool_raw):
                # Der Cache enthält jetzt Verlauf + diese Antwort: für die nächste Nachricht bestätigen.
                # Nach „Stopp“ nicht: Das Backend hat dann womöglich mehr Token gesehen als
                # gespeichert wurden; die nächste Nachricht rechnet lieber kalt neu. Ebenso nach
                # einem Werkzeug-Aufruf: Dessen Token stehen im Cache, aber nicht im Verlauf.
                commit_key = history_key(system_key, [*history, {"role": "assistant", "content": answer}])
            if cont is None and msg is not None and self.on_first_answer is not None:
                if sum(1 for m in history if m["role"] == "user") == 1 and chat.get("auto_title", True):
                    try:
                        self.on_first_answer(chat_id)
                    except Exception:  # noqa: BLE001
                        log.exception("KI-Titel ließ sich nicht anstoßen")
            return {"message": msg, "_stats": stats}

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

    def start_storyboard(
        self,
        sb_id: str,
        messages: list[dict[str, str]],
        on_done: Callable[[str, dict[str, Any]], dict[str, Any]],
        on_fail: Callable[[str], None],
        max_tokens: int,
    ) -> Run:
        """Storyboard planen: Qwen3.6 schreibt die ganze Shotliste in einem Lauf (ohne Denken).

        `on_done(antwort, stats)` speichert die Shots und liefert, was im „done“-Ereignis steht;
        `on_fail(grund)` markiert das Storyboard (Fehler, Abbruch, Server endet).
        """
        if sb_id in self.storyboard_runs:
            raise AssistantError(409, "Qwen plant dieses Storyboard schon.")
        run = Run(kind="storyboard", chat_id=sb_id)
        self.storyboard_runs[sb_id] = run

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            if stats.get("finish_reason") == "stopped":
                on_fail("Du hast das Planen gestoppt.")
                return {"storyboard": None}
            return on_done(answer, stats)

        def interrupted(answer: str, thought: str, error: str | None) -> None:
            on_fail(error or "Das Planen ist abgebrochen.")

        self._spawn(run, messages, False, finish, interrupted=interrupted, profile="normal", max_tokens=max_tokens)
        return run

    def start_bewertung(
        self,
        messages: list[dict[str, Any]],
        on_done: Callable[[str, dict[str, Any]], None],
        max_tokens: int,
    ) -> Run:
        """Nachtschicht: Qwen3.6 sieht einen Entwurf im Bildmodus und bewertet ihn (ohne Denken).

        `on_done(antwort, stats)` bekommt die Antwort, außer bei Stopp oder Fehler.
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
        """KI-Titel über Qwen3.6, wenn es ohnehin geladen ist: kein Helfer-Modell daneben.

        Smoke-Test 16.12.: Das Helfer-Modell (3,4 GB) neben Qwen3.6 (20–23 GB) trieb den
        Speicherdruck auf „erhöht“ und die Auslagerung hoch. Lädt nie selbst (`only_loaded`);
        None, wenn Qwen inzwischen entladen wurde oder der Lauf nichts lieferte.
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
            # wartet noch auf die Werkbank oder lädt: sofort frei (es wird nichts gespeichert)
            del self.storyboard_runs[sb_id]
        return True

    def start_prompt_helper(self, idea: str, context: str = "") -> Run:
        """`context`: Kontext und Stil eines Projekts (projekte.helper_context), sonst leer."""
        run = Run(kind="prompt")
        messages = [
            {"role": "system", "content": PROMPT_HELPER_SYSTEM},
            {"role": "user", "content": f"{context}\n\nIdee: {idea}" if context else idea},
        ]

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            return {"prompt": _clean_prompt(answer)}

        if self.helper is None or not self.helper.available:
            self._spawn(run, messages, False, finish)
            return run
        # Qwen3.6 ab sofort halten (wie bei _spawn), bis feststeht, wer schreibt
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
            # misst den Arbeitsspeicher frisch (vm_stat): nicht auf der Ereignisschleife
            blocked = await asyncio.to_thread(self.helper_gate)
            if blocked and self.free_idle is not None and ("Arbeitsspeicher frei" in blocked or "Speicherdruck" in blocked):
                # Leerlauf-Modelle (Bildbeschreibung, Embedding) haben Vorrang nie vor dir
                if await self.free_idle():
                    blocked = await asyncio.to_thread(self.helper_gate)
            return blocked is None
        except Exception:  # noqa: BLE001
            log.exception("Prüfung für das Helfer-Modell fehlgeschlagen")
            return False

    async def _prompt_route(self, run: Run, messages, finish, hold: ContextManager[Any]) -> None:
        """Helfer-Modell, wenn es darf („klein darf parallel“), sonst Qwen3.6 über die Werkbank."""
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
        """Prompt-Helfer über das Helfer-Modell; schlägt es vor dem ersten Wort fehl, schreibt Qwen3.6."""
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
                except Exception:  # noqa: BLE001 - Wachhalten ist Kür
                    log.exception("caffeinate für den Prompt-Helfer fehlgeschlagen")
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
                # Helfer kam nicht in Gang (Laden fehlgeschlagen, Prozess beendet):
                # dann wie früher über Qwen3.6 und die Werkbank
                log.warning("Helfer-Modell für den Prompt-Helfer nicht verfügbar, Qwen3.6 übernimmt: %s", exc)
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
            run.emit("error", {"detail": "Server wird beendet."})
            raise
        except Exception as exc:  # noqa: BLE001
            run.emit("error", {"detail": f"Der Prompt-Helfer ist fehlgeschlagen: {exc}"})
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
                # Lädt noch oder wartet auf die Werkbank: Der Chat ist sofort wieder frei
                del self.summary_runs[chat_id]
            return True
        run.request_stop()
        if run.phase != "generating":
            # Wartet noch auf die Werkbank oder lädt das Modell: Diese Antwort
            # speichert nichts mehr, der Chat ist sofort wieder frei. Sonst
            # bekäme jede neue Nachricht 409, bis der Bildauftrag fertig ist.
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

    # ---- Ablauf -----------------------------------------------------------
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
        # Modell ab sofort für diese Antwort halten (auch während sie auf die Werkbank
        # wartet), bis die Aufgabe endet: so lange kein Entladen nach Leerlauf oder per Knopf.
        hold = self.llm.in_use()
        hold.__enter__()
        task = asyncio.create_task(self._run(run, messages, thinking, finish, save_partial, interrupted, **gen))
        run.task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(lambda _t: hold.__exit__(None, None, None))

    async def _acquire_or_stop(self, run: Run, holder: Holder, on_wait) -> bool:
        """Werkbank nehmen. False, wenn vorher Stop kam (dann wird nichts gehalten)."""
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
            return  # Warteplatz entfernt bzw. Sperre weitergereicht (Workbench.acquire)
        except Exception:  # noqa: BLE001
            return
        # Sperre kam an, bevor der Abbruch wirkte: weiterreichen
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
        holder = Holder(kind="text", label="Eine andere Antwort wird gerade erzeugt.")
        refresher: asyncio.Task | None = None
        acquired = False
        loader: asyncio.Future | None = None
        awake = ExitStack()
        answer: list[str] = []
        thought: list[str] = []
        loaded_now = False
        load_seconds = 0.0
        fallback_messages = gen.pop("tools_fallback", None)
        # KI-Titel über Qwen3.6: nie dafür laden (20 GB für fünf Wörter)
        only_loaded = bool(gen.pop("only_loaded", False))

        def waiting_event(info: dict[str, Any]) -> dict[str, Any]:
            reason = info.get("reason") or "Wartet, bis der Bildauftrag fertig ist."
            if info.get("holder") == "bild":
                # kurz halten: die Modell-Pille sagt schon "Bildmodell aktiv"
                then = {
                    "prompt": "Verbessern startet danach",
                    "storyboard": "Planen startet danach",
                    "bewertung": "Bewerten startet danach",
                }.get(run.kind, "Chat startet danach")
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
                except Exception:  # noqa: BLE001 - Wachhalten ist Kür
                    log.exception("caffeinate für die Antwort fehlgeschlagen")
            # Text-Chat mit Prompt-Cache, aber Qwen steckt noch im Bildmodus (ohne Cache): bei
            # längerem Verlauf zurück auf mlx-lm, sonst rechnet jede Nachricht alles neu vor
            to_text = (
                not vision
                and gen.get("cache") is not None
                and self.llm.loaded
                and self.llm.mode == "vision"
                and estimate_tokens(sum(len(str(m.get("content") or "")) for m in messages)) >= TEXT_RELOAD_MIN_TOKENS
            )
            if not self.llm.loaded or (vision and self.llm.mode != "vision") or to_text:
                if only_loaded:
                    raise LoadBlocked("Qwen3.6 ist nicht mehr geladen.")
                blocked = self.load_gate() if self.load_gate is not None else None
                if blocked:
                    raise LoadBlocked(blocked)
                if self.before_load is not None:
                    try:
                        await self.before_load()
                    except Exception:  # noqa: BLE001 - Aufräumen ist Kür, Laden geht trotzdem
                        log.exception("Kleine Modelle ließen sich vor dem Laden nicht entladen")
                loaded_now = True
                load_started = time.monotonic()
                run.phase = "loading"
                # Bildmodus: Qwen wird über mlx-vlm (neu) geladen, ein Text-Qwen vorher entladen
                run.emit("loading", {"model": MODEL_NAME, **({"vision": True} if vision else {})})
                loader = asyncio.ensure_future(self.llm.ensure_loaded(vision=vision, text=to_text))
                stopper = asyncio.ensure_future(run.stop_async.wait())
                try:
                    await asyncio.wait({loader, stopper}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    stopper.cancel()
                if not loader.done():
                    # Stop während des Ladens: Client sofort beenden, das Laden
                    # selbst läuft im Arbeits-Thread zu Ende. Erst danach wird die
                    # Werkbank frei (Speicherregel).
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
                # Qwen steckt (kurzer Text-Chat) noch im Bildmodus: dort gibt es kein Werkzeug
                gen["tools"] = None
                gen["cache"] = None
                if fallback_messages is not None:
                    messages = fallback_messages
            tool_filter = chatwerkzeug.ToolCallFilter() if gen.get("tools") else None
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
                            # Die Oberfläche zeigt „Bestellt einen Entwurf …“, bis die Antwort endet
                            run.emit("werkzeug", {"name": chatwerkzeug.TOOL_NAME})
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
            # „Weiter“: die Oberfläche bekommt die zusammengeführten Messwerte der ganzen Antwort
            run.emit("done", {"stats": result.pop("_stats", stats), **result})
            if after is not None:
                try:
                    await after()
                except Exception:  # noqa: BLE001
                    log.exception("Nacharbeit der Antwort fehlgeschlagen")
            if self.on_stats is not None and stats:
                try:
                    measured = {**stats, "loaded_model": loaded_now}
                    if loaded_now:
                        # llm.generate misst erst ab dem Ende des Ladens: Ladezeit dazurechnen,
                        # damit „mit Laden“ die Wartezeit vom Absenden bis zum ersten Wort ist.
                        measured["load_seconds"] = round(load_seconds, 2)
                        if stats.get("first_token_seconds") is not None:
                            measured["first_token_seconds"] = round(float(stats["first_token_seconds"]) + load_seconds, 2)
                    self.on_stats(run.kind, measured)
                except Exception:  # noqa: BLE001
                    log.exception("Messwerte der Antwort nicht gespeichert")
        except asyncio.CancelledError:
            if interrupted is not None:
                interrupted("".join(answer), "".join(thought), "Der Server wurde während der Antwort beendet.")
            run.emit("error", {"detail": "Server wird beendet."})
            raise
        except Exception as exc:  # noqa: BLE001
            if interrupted is not None:
                interrupted("".join(answer), "".join(thought), _german_error(exc))
            run.emit("error", {"detail": _german_error(exc)})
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
        """SSE-Ereignisse ab Nummer `after` + 1; jedes trägt die id „<lauf>-<n>“."""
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
