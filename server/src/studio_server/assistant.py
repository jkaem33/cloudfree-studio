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
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, ContextManager

from .chatkontext import ChatContext, history_key
from .chats import ChatStore
from .dokumente import estimate_tokens, message_text, prompt_chars
from .config import MODEL_NAME
from .events import sse
from .llm import CONTEXT_LIMIT, PROMPT_HELPER_SYSTEM, CacheUse, LLMService, max_tokens_for
from .workbench import Holder, Workbench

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
    ) -> None:
        self.llm = llm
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
    def _history(chat: dict[str, Any]) -> list[dict[str, str]]:
        # angehängte Dokumente stehen vor der eigenen Frage (mit Seitenmarken)
        return [
            {"role": m["role"], "content": message_text(m)}
            for m in chat.get("messages") or []
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]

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
    ) -> Run:
        self._check_free(chat_id)
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, "Chat nicht gefunden.")
        used = self.context_tokens(chat)
        if used is not None and used >= CONTEXT_LIMIT:
            raise AssistantError(409, FULL_DETAIL.format(limit=f"{CONTEXT_LIMIT // 1024}k"))
        if documents:
            # Lange Dokumente: vorher prüfen, ob sie samt Antwort noch in den Kontext passen
            need = estimate_tokens(prompt_chars(documents) + len(content))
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
        self, chat_id: str, message_id: str, content: str, thinking: bool | None = None, profile: str | None = None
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
        history = self._history(chat)
        if not any(m["role"] == "assistant" for m in history):
            raise AssistantError(409, "Hier gibt es noch nichts zusammenzufassen.")
        system, system_key = self._system(chat)
        messages = [*system, *history, {"role": "user", "content": SUMMARY_INSTRUCTION}]
        cache = CacheUse(
            chat_id=chat_id,
            key=history_key(system_key, history),
            append_user=SUMMARY_INSTRUCTION,
            thinking=False,
        )
        run = Run(kind="summary", chat_id=chat_id)
        self.summary_runs[chat_id] = run
        old_title = chat.get("title") or "Chat"

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            if stats.get("finish_reason") == "stopped":
                return {"chat": None}
            summary = answer.strip()
            if not summary:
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
            run, messages, False, finish, profile="praezise", cache=cache, max_tokens=SUMMARY_MAX_TOKENS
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
        elif history and history[-1]["role"] == "user":
            cache = CacheUse(
                chat_id=chat_id,
                key=history_key(system_key, history[:-1]) if len(history) > 1 else None,
                append_user=history[-1]["content"],
                thinking=thinking,
            )
        messages = [*system, *history]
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

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            nonlocal commit_key
            if cont is not None and not answer and not thought:
                # „Weiter“ ohne neuen Text (gestoppt, bevor Qwen schrieb): Antwort bleibt, wie sie war
                return {"message": self.chats.update_message(chat_id, cont["id"], {}) if cont.get("id") else cont}
            cut = stats.get("finish_reason") == "length"
            if cont is None:
                # Gekürzt: Leerzeichen am Ende behalten, sonst klebt „Weiter“ Wörter zusammen
                answer = answer.lstrip() if cut else answer.strip()
                thought = thought.strip()
                if not answer and not thought:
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
            msg = None
            if partial_id is not None:
                msg = self.chats.update_message(chat_id, partial_id, fields, drop=("partial", "interrupted"))
            if msg is None:
                msg = self.chats.append(chat_id, {"role": "assistant", **fields})
            if cache is not None and msg is not None and answer and stats.get("finish_reason") != "stopped":
                # Der Cache enthält jetzt Verlauf + diese Antwort: für die nächste Nachricht bestätigen.
                # Nach „Stopp“ nicht: Das Backend hat dann womöglich mehr Token gesehen als
                # gespeichert wurden; die nächste Nachricht rechnet lieber kalt neu.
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
        )
        return run

    def start_prompt_helper(self, idea: str) -> Run:
        run = Run(kind="prompt")
        messages = [
            {"role": "system", "content": PROMPT_HELPER_SYSTEM},
            {"role": "user", "content": idea},
        ]

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            return {"prompt": _clean_prompt(answer)}

        self._spawn(run, messages, False, finish)
        return run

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

        def waiting_event(info: dict[str, Any]) -> dict[str, Any]:
            reason = info.get("reason") or "Wartet, bis der Bildauftrag fertig ist."
            if info.get("holder") == "bild":
                # kurz halten: die Modell-Pille sagt schon "Bildmodell aktiv"
                then = "Verbessern startet danach" if run.kind == "prompt" else "Chat startet danach"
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
            if not self.llm.loaded:
                blocked = self.load_gate() if self.load_gate is not None else None
                if blocked:
                    raise LoadBlocked(blocked)
                loaded_now = True
                load_started = time.monotonic()
                run.phase = "loading"
                run.emit("loading", {"model": MODEL_NAME})
                loader = asyncio.ensure_future(self.llm.ensure_loaded())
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
            run.phase = "generating"
            stats: dict[str, Any] = {}
            last_save = time.monotonic()
            dirty = False
            async for kind, data in self.llm.generate(messages, thinking, run.stop, **gen):
                if kind == "thinking":
                    thought.append(data)
                    run.emit("thinking", {"text": data})
                    dirty = True
                elif kind == "token":
                    answer.append(data)
                    run.emit("token", {"text": data})
                    dirty = True
                elif kind == "stats":
                    stats = data
                if save_partial is not None and dirty and time.monotonic() - last_save >= self.partial_save_seconds:
                    save_partial("".join(answer), "".join(thought))
                    last_save = time.monotonic()
                    dirty = False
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
