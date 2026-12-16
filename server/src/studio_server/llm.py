"""Textmodell über mlx-lm: laden, entladen, streamen (in einem eigenen Thread).

Geprüft gegen mlx-lm 0.32.2 / mlx 0.32.5:
- `mlx_lm.load(path) -> (model, TokenizerWrapper)`
- `TokenizerWrapper.apply_chat_template(messages, add_generation_prompt=True,
  tokenize=False, enable_thinking=bool)`; das Qwen3.6-Template endet mit
  "<think>\\n" (Denken an) bzw. "<think>\\n\\n</think>\\n\\n" (Denken aus).
  Bei Denken an beginnt die Ausgabe also *innerhalb* des Denkblocks.
- `mlx_lm.stream_generate(model, tokenizer, prompt, max_tokens=..., sampler=...)`
  liefert `GenerationResponse(text, generation_tokens, generation_tps, ...)`.
- `mlx_lm.sample_utils.make_sampler(temp, top_p, top_k=...)`
- Speicher freigeben: `mx.clear_cache()` (mx.metal.clear_cache ist veraltet).
"""

from __future__ import annotations

import asyncio
import gc
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator, Protocol

from .config import clamp_idle_minutes
from .workbench import Holder, Workbench

log = logging.getLogger(__name__)

MAX_TOKENS = 4096

BUSY_DETAIL = "Qwen ist gerade beschäftigt. Entladen geht, sobald die Antwort fertig ist."
UNLOAD_LABEL = "Qwen wird entladen."

PROMPT_HELPER_SYSTEM = (
    "You turn a short image idea (often written in German) into one detailed English "
    "prompt for the text-to-image model Qwen Image 2.1. Describe the subject, the "
    "composition and framing, the lighting, the camera and lens, materials and "
    "textures, colors and the mood. If the image should contain written text, give "
    "that text verbatim in double quotes, in its original language. Write natural, "
    "flowing English sentences, about 60 to 120 words. Output only the prompt itself: "
    "no preface, no title, no explanation, no surrounding quotes."
)


@dataclass
class Chunk:
    text: str
    tokens: int = 0
    tps: float = 0.0
    prompt_tokens: int = 0
    finish_reason: str | None = None


class LLMBackend(Protocol):
    def load(self) -> None: ...
    def unload(self) -> None: ...
    def render_prompt(self, messages: list[dict[str, str]], enable_thinking: bool) -> str: ...
    def stream(self, prompt: str, max_tokens: int) -> Iterator[Chunk]: ...


class MlxBackend:
    """Echtes Modell. Alle Aufrufe laufen im selben Arbeits-Thread."""

    def __init__(self, model_dir: Path) -> None:
        self.model_dir = Path(model_dir)
        self.model = None
        self.tokenizer = None

    def _ensure_tokenizer(self) -> None:
        if self.tokenizer is None:
            from mlx_lm.utils import load_tokenizer

            self.tokenizer = load_tokenizer(self.model_dir)

    def load(self) -> None:
        if not self.model_dir.is_dir():
            raise FileNotFoundError(f"Modellordner fehlt: {self.model_dir}")
        from mlx_lm import load

        model, tokenizer = load(str(self.model_dir))
        self.model = model
        self.tokenizer = tokenizer

    def unload(self) -> None:
        import mlx.core as mx

        model = self.model
        self.model = None
        del model
        # Die Gewichte sind ab hier freigegeben; Aufräumen ist nur noch Kür und darf den
        # Zustand nicht auf "ready" festhalten.
        try:
            gc.collect()
            mx.clear_cache()
        except Exception:  # noqa: BLE001
            log.exception("Aufräumen nach dem Entladen fehlgeschlagen")

    def render_prompt(self, messages: list[dict[str, str]], enable_thinking: bool) -> str:
        self._ensure_tokenizer()
        return self.tokenizer.apply_chat_template(
            messages,
            add_generation_prompt=True,
            tokenize=False,
            enable_thinking=enable_thinking,
        )

    def stream(self, prompt: str, max_tokens: int) -> Iterator[Chunk]:
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_sampler

        if self.model is None:
            raise RuntimeError("Modell nicht geladen")
        sampler = make_sampler(temp=0.7, top_p=0.8, top_k=20)
        gen = stream_generate(
            self.model, self.tokenizer, prompt, max_tokens=max_tokens, sampler=sampler
        )
        try:
            for r in gen:
                yield Chunk(
                    text=r.text,
                    tokens=r.generation_tokens,
                    tps=r.generation_tps,
                    prompt_tokens=r.prompt_tokens,
                    finish_reason=r.finish_reason,
                )
        finally:
            gen.close()


class ThinkParser:
    """Trennt `<think>…</think>` vom Antworttext, auch über Chunk-Grenzen."""

    OPEN = "<think>"
    CLOSE = "</think>"

    def __init__(self, thinking: bool = False) -> None:
        self.thinking = thinking
        self._buf = ""
        self._lstrip = True  # führende Zeilenumbrüche am Abschnittsanfang weglassen

    @property
    def kind(self) -> str:
        return "thinking" if self.thinking else "token"

    def _emit(self, out: list[tuple[str, str]], text: str) -> None:
        if self._lstrip:
            text = text.lstrip("\n")
            if not text:
                return
            self._lstrip = False
        if out and out[-1][0] == self.kind:
            out[-1] = (self.kind, out[-1][1] + text)
        else:
            out.append((self.kind, text))

    def feed(self, text: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        self._buf += text
        while True:
            tag = self.CLOSE if self.thinking else self.OPEN
            idx = self._buf.find(tag)
            if idx != -1:
                if idx:
                    self._emit(out, self._buf[:idx])
                self._buf = self._buf[idx + len(tag) :]
                self.thinking = not self.thinking
                self._lstrip = True
                continue
            keep = 0
            for n in range(min(len(tag) - 1, len(self._buf)), 0, -1):
                if tag.startswith(self._buf[-n:]):
                    keep = n
                    break
            ready = self._buf[: len(self._buf) - keep]
            self._buf = self._buf[len(self._buf) - keep :]
            if ready:
                self._emit(out, ready)
            return out

    def flush(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if self._buf:
            self._emit(out, self._buf)
            self._buf = ""
        return out


def starts_in_thinking(prompt: str) -> bool:
    tail = prompt.rstrip()
    return tail.endswith(ThinkParser.OPEN)


class LLMBusy(Exception):
    """Modell lädt, antwortet oder ist für eine Antwort vorgemerkt: jetzt nicht entladen."""

    def __init__(self) -> None:
        super().__init__(BUSY_DETAIL)
        self.detail = BUSY_DETAIL


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class LLMService:
    """Zustand des Textmodells: unloaded | loading | ready | generating.

    Leerlauf: Ist das Modell `ready` und hält es niemand (`in_use`), läuft eine Uhr
    über `idle_minutes`. Danach wird es entladen, aber nur, wenn die Werkbank in
    diesem Moment frei ist (sie wird ohne Warten genommen und erst nach dem Entladen
    freigegeben). So kann kein Chat zwischen Laden und erstem Token stehen.
    """

    def __init__(
        self,
        backend: LLMBackend,
        on_change: Callable[[], None] | None = None,
        *,
        idle_minutes: float = 0.0,
        workbench: Workbench | None = None,
    ) -> None:
        self.backend = backend
        self.state = "unloaded"
        self._on_change = on_change
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-mlx")
        self.workbench = workbench
        self.idle_minutes = clamp_idle_minutes(idle_minutes)
        # "leerlauf" | "manuell" | "bild" | None (in diesem Serverlauf noch nie entladen)
        self.last_unload_reason: str | None = None
        self.unload_at: datetime | None = None
        self._holds = 0
        self._unloads = 0  # laufende oder angestoßene Entladevorgänge
        self._timer: asyncio.TimerHandle | None = None
        self._auto_task: asyncio.Task | None = None
        self._unload_lock = asyncio.Lock()
        self._closed = False

    def _notify(self) -> None:
        if self._on_change:
            self._on_change()

    def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self._reschedule()
            self._notify()

    # ---- Nutzung und Leerlauf ---------------------------------------------
    @property
    def busy(self) -> bool:
        """Lädt, antwortet oder wird gerade für Arbeit gehalten (Chat, Prompt-Helfer …)."""
        return self.state in ("loading", "generating") or self._holds > 0

    @contextmanager
    def in_use(self) -> Iterator[None]:
        """Modell für Arbeit halten: keine Leerlauf-Entladung, kein manuelles Entladen."""
        self._holds += 1
        if self._reschedule():
            self._notify()
        try:
            yield
        finally:
            self._holds -= 1
            if self._reschedule():
                self._notify()

    def _idle_due(self) -> bool:
        return self.idle_minutes > 0 and self.state == "ready" and not self.busy and self._unloads == 0

    def _cancel_timer(self) -> bool:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self.unload_at is None:
            return False
        self.unload_at = None
        return True

    def _reschedule(self) -> bool:
        """Leerlauf-Uhr an den Zustand anpassen. True, wenn sich `unload_at` geändert hat."""
        if self._closed or not self._idle_due():
            return self._cancel_timer()
        if self._timer is not None:
            return False  # Uhr läuft schon seit dem Ende der letzten Nutzung
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        seconds = self.idle_minutes * 60
        # Zeitpunkt zuerst: schlägt die Rechnung fehl, bleibt keine Uhr scharf zurück
        unload_at = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        self._timer = loop.call_later(seconds, self._fire)
        self.unload_at = unload_at
        return True

    def _fire(self) -> None:
        """Leerlauf-Uhr abgelaufen. Läuft synchron in der Event-Loop: Prüfen und
        Werkbank nehmen geschieht ohne Unterbrechung, ein gleichzeitig startender
        Chat kommt entweder vorher (dann kein Entladen) oder wartet auf die Werkbank
        und lädt danach neu."""
        if self._timer is not None:
            self._timer.cancel()  # harmlos, falls dies der Aufruf der Uhr selbst ist
            self._timer = None
        self.unload_at = None
        if self._closed:
            return
        acquired = False
        if self._idle_due():
            holder = Holder(kind="text", label=UNLOAD_LABEL)
            acquired = self.workbench is None or self.workbench.try_acquire(holder)
        if not acquired:
            # In Benutzung oder Werkbank belegt (z. B. Bildauftrag, der ohnehin entlädt)
            self._reschedule()
            self._notify()
            return
        self._unloads += 1
        self._notify()
        self._auto_task = asyncio.ensure_future(self._auto_unload(self.workbench is not None))

    async def _auto_unload(self, holds_workbench: bool) -> None:
        try:
            await self._unload_holding("leerlauf", holds_workbench)
        except Exception:  # noqa: BLE001 - Modell bleibt geladen, Uhr startet neu
            log.exception("Textmodell konnte nach Leerlauf nicht entladen werden")
        finally:
            self._unloads -= 1
            if self._reschedule():
                self._notify()

    async def _unload_holding(self, reason: str, holds_workbench: bool) -> bool:
        try:
            return await self.unload(reason)
        finally:
            if holds_workbench and self.workbench is not None:
                self.workbench.release()

    async def unload_now(self) -> bool:
        """Manuell entladen (Knopf). False, wenn schon entladen. LLMBusy, solange es arbeitet."""
        if self.state == "unloaded":
            return False
        if self.busy:
            raise LLMBusy()
        acquired = True
        if self.workbench is not None:
            acquired = self.workbench.try_acquire(Holder(kind="text", label=UNLOAD_LABEL))
            if not acquired:
                holder = self.workbench.holder
                if holder is not None and holder.kind == "text" and holder.label != UNLOAD_LABEL:
                    raise LLMBusy()
                # Bildauftrag (entlädt selbst) oder anderes Entladen: unload() reiht sich ein
        # Eigene Aufgabe: bricht die Anfrage ab, wird trotzdem fertig entladen und freigegeben
        task = asyncio.ensure_future(self._unload_holding("manuell", acquired and self.workbench is not None))
        return await asyncio.shield(task)

    def status(self) -> dict[str, Any]:
        minutes = self.idle_minutes
        return {
            "state": self.state,
            "idle_unload_minutes": int(minutes) if float(minutes).is_integer() else minutes,
            "unload_at": _iso(self.unload_at),
            "last_unload_reason": self.last_unload_reason,
        }

    @property
    def loaded(self) -> bool:
        return self.state in ("ready", "generating")

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._executor, fn, *args)

    async def ensure_loaded(self) -> bool:
        """Lädt das Modell, falls nötig. True, wenn tatsächlich geladen wurde."""
        if self.loaded:
            return False
        self._set("loading")
        try:
            await self._run(self.backend.load)
        except BaseException:
            self._set("unloaded")
            raise
        self._set("ready")
        return True

    async def unload(self, reason: str | None = None) -> bool:
        """Entladen. Gleichzeitige Aufrufe laufen nacheinander; der zweite tut nichts."""
        self._unloads += 1
        if self._reschedule():
            self._notify()
        try:
            async with self._unload_lock:
                if self.state == "unloaded":
                    return False
                await self._run(self.backend.unload)
                self.last_unload_reason = reason
                self._set("unloaded")
                return True
        finally:
            self._unloads -= 1
            if self._reschedule():
                self._notify()

    async def generate(
        self,
        messages: list[dict[str, str]],
        thinking: bool,
        stop: threading.Event,
        max_tokens: int = MAX_TOKENS,
    ) -> AsyncIterator[tuple[str, Any]]:
        """Liefert ("thinking", text), ("token", text) und zum Schluss ("stats", dict)."""
        loop = asyncio.get_running_loop()
        started = time.monotonic()
        prompt = await self._run(self.backend.render_prompt, messages, thinking)
        parser = ThinkParser(thinking=starts_in_thinking(prompt))
        queue: asyncio.Queue = asyncio.Queue()

        def put(item) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, item)

        def work() -> None:
            last: Chunk | None = None
            try:
                gen = self.backend.stream(prompt, max_tokens)
                try:
                    for chunk in gen:
                        last = chunk
                        put(("chunk", chunk))
                        if stop.is_set():
                            break
                finally:
                    close = getattr(gen, "close", None)
                    if close:
                        close()
            except BaseException as exc:  # noqa: BLE001 - an den Stream weiterreichen
                put(("error", exc))
            finally:
                put(("end", last))

        self._set("generating")
        fut = loop.run_in_executor(self._executor, work)
        last: Chunk | None = None
        # Denkdauer (erstes Denk-Stück bis zum ersten Antwort-Token), damit "Gedankengang · 12 s"
        # auch nach dem Neuladen eines Chats stimmt.
        think_start: float | None = None
        think_end: float | None = None

        def track(ev: tuple[str, Any]) -> tuple[str, Any]:
            nonlocal think_start, think_end
            if ev[0] == "thinking" and think_start is None:
                think_start = time.monotonic()
            elif ev[0] == "token" and think_start is not None and think_end is None:
                think_end = time.monotonic()
            return ev

        first_at: float | None = None  # erstes Token (für die Diagnose: Zeit bis zum ersten Token)
        try:
            while True:
                kind, item = await queue.get()
                if kind == "chunk":
                    if first_at is None:
                        first_at = time.monotonic()
                    last = item
                    if stop.is_set():
                        continue  # nach Stop nichts mehr ausgeben, nur auf das Thread-Ende warten
                    for ev in parser.feed(item.text):
                        yield track(ev)
                elif kind == "error":
                    raise item
                else:
                    break
            for ev in parser.flush():
                yield track(ev)
            seconds = time.monotonic() - started
            finish = "stopped" if stop.is_set() else ((last.finish_reason if last else None) or "stop")
            yield (
                "stats",
                {
                    "tokens": last.tokens if last else 0,
                    "prompt_tokens": last.prompt_tokens if last else 0,
                    "tokens_per_second": round(last.tps, 1) if last else 0.0,
                    "seconds": round(seconds, 2),
                    "finish_reason": finish,
                    **({"first_token_seconds": round(first_at - started, 2)} if first_at is not None else {}),
                    **(
                        {"thinking_seconds": round((think_end or time.monotonic()) - think_start, 1)}
                        if think_start is not None
                        else {}
                    ),
                },
            )
        finally:
            stop.set()
            try:
                await asyncio.shield(fut)
            except asyncio.CancelledError:
                raise
            except BaseException:  # noqa: BLE001
                pass
            if self.state == "generating":
                self._set("ready")

    def shutdown(self) -> None:
        self._closed = True
        self._cancel_timer()
        if self._auto_task is not None and not self._auto_task.done():
            self._auto_task.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)
