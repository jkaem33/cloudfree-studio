"""Chat-Antworten und Prompt-Helfer: Werkbank nehmen, Modell laden, streamen.

Jede Antwort läuft als eigene asyncio-Aufgabe und schreibt Ereignisse in eine
Queue. Der SSE-Stream liest nur daraus. So läuft eine Chat-Antwort weiter und
wird gespeichert, auch wenn die Verbindung abreißt (z. B. iPhone gesperrt);
der Stop-Knopf (`POST /api/chats/{id}/stop`) beendet sie nach dem nächsten Token.
Der Prompt-Helfer speichert nichts und stoppt deshalb, wenn der Client geht.
"""

from __future__ import annotations

import asyncio
import secrets
import threading
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable

from .chats import ChatStore
from .config import MODEL_NAME
from .events import sse
from .llm import PROMPT_HELPER_SYSTEM, LLMService
from .workbench import Holder, Workbench

WAITING_REFRESH_SECONDS = 5.0


@dataclass
class Run:
    kind: str  # "chat" | "prompt"
    chat_id: str | None = None
    id: str = field(default_factory=lambda: secrets.token_hex(6))
    stop: threading.Event = field(default_factory=threading.Event)
    # Gleiches Signal für die Event-Loop: weckt eine Antwort, die noch auf die
    # Werkbank oder auf das Laden des Modells wartet.
    stop_async: asyncio.Event = field(default_factory=asyncio.Event)
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    task: asyncio.Task | None = None
    # "waiting" (auf die Werkbank) -> "loading" (Modell) -> "generating"
    phase: str = "waiting"
    finished: bool = False
    closed: bool = False

    def emit(self, event: str, data: dict[str, Any]) -> None:
        if not self.closed:
            self.queue.put_nowait((event, data))

    def close(self) -> None:
        """Stream beenden (der Client bekommt danach nichts mehr)."""
        if not self.closed:
            self.closed = True
            self.queue.put_nowait(None)

    def request_stop(self) -> None:
        self.stop.set()
        self.stop_async.set()


class AssistantError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _german_error(exc: BaseException) -> str:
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
    ) -> None:
        self.llm = llm
        self.workbench = workbench
        self.chats = chats
        self.chat_runs: dict[str, Run] = {}
        self._tasks: set[asyncio.Task] = set()

    def is_generating(self, chat_id: str) -> bool:
        return chat_id in self.chat_runs

    # ---- Start ------------------------------------------------------------
    def start_chat(self, chat_id: str, content: str, thinking: bool) -> Run:
        if chat_id in self.chat_runs:
            raise AssistantError(409, "In diesem Chat läuft bereits eine Antwort.")
        chat = self.chats.get(chat_id)
        if chat is None:
            raise AssistantError(404, "Chat nicht gefunden.")
        self.chats.append(chat_id, {"role": "user", "content": content, "thinking_requested": thinking})
        chat = self.chats.get(chat_id) or chat
        messages = [
            {"role": m["role"], "content": m["content"]}
            for m in chat["messages"]
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]
        run = Run(kind="chat", chat_id=chat_id)
        self.chat_runs[chat_id] = run

        def finish(answer: str, thought: str, stats: dict[str, Any]) -> dict[str, Any]:
            if not answer and not thought:
                return {"message": None}
            msg = self.chats.append(
                chat_id,
                {
                    "role": "assistant",
                    "content": answer,
                    "thinking": thought or None,
                    "stats": stats,
                    "stopped": stats.get("finish_reason") == "stopped",
                },
            )
            return {"message": msg}

        self._spawn(run, messages, thinking, finish)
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
            return False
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
    def _spawn(self, run: Run, messages, thinking: bool, finish: Callable[..., dict[str, Any]]) -> None:
        # Modell ab sofort für diese Antwort halten (auch während sie auf die Werkbank
        # wartet), bis die Aufgabe endet: so lange kein Entladen nach Leerlauf oder per Knopf.
        hold = self.llm.in_use()
        hold.__enter__()
        task = asyncio.create_task(self._run(run, messages, thinking, finish))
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

    async def _run(self, run: Run, messages, thinking: bool, finish) -> None:
        holder = Holder(kind="text", label="Eine andere Antwort wird gerade erzeugt.")
        refresher: asyncio.Task | None = None
        acquired = False
        loader: asyncio.Future | None = None

        def waiting_event(info: dict[str, Any]) -> dict[str, Any]:
            reason = info.get("reason") or "Wartet, bis der Bildauftrag fertig ist."
            if info.get("holder") == "bild":
                # kurz halten: die Modell-Pille sagt schon "Bildmodell aktiv"
                reason = f"{reason.rstrip('.')} · Chat startet danach"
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
            if not self.llm.loaded:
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
            if run.stop.is_set():
                end_stopped()
                return
            run.phase = "generating"
            answer: list[str] = []
            thought: list[str] = []
            stats: dict[str, Any] = {}
            async for kind, data in self.llm.generate(messages, thinking, run.stop):
                if kind == "thinking":
                    thought.append(data)
                    run.emit("thinking", {"text": data})
                elif kind == "token":
                    answer.append(data)
                    run.emit("token", {"text": data})
                elif kind == "stats":
                    stats = data
            result = finish("".join(answer).strip(), "".join(thought).strip(), stats)
            run.emit("done", {"stats": stats, **result})
        except asyncio.CancelledError:
            run.emit("error", {"detail": "Server wird beendet."})
            raise
        except Exception as exc:  # noqa: BLE001
            run.emit("error", {"detail": _german_error(exc)})
        finally:
            if refresher:
                refresher.cancel()
            if acquired:
                self.workbench.release()
            run.finished = True
            if run.chat_id and self.chat_runs.get(run.chat_id) is run:
                del self.chat_runs[run.chat_id]
            run.close()

    async def stream(self, run: Run, stop_on_disconnect: bool) -> AsyncIterator[dict[str, str]]:
        done = False
        try:
            while True:
                item = await run.queue.get()
                if item is None:
                    done = True
                    break
                event, data = item
                yield sse(event, data)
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
