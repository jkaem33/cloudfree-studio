"""Idle work: image descriptions (gallery search) and the index of your folders.

Both are optional extras and must never block the workbench (lab 2026-12-16, test j):

- They never take the workbench. They only run while Studio does nothing else: no image
  jobs running or waiting, Qwen3.6 not loading or answering, the prompt helper not
  writing, no engine check, the computer on power, and the last work at least
  `IDLE_AFTER_SECONDS` ago.
- What the person asked for (`asked`: a folder just shared, "Read now") waits only for the
  work of Studio, not for the quiet time, the power adapter or the cool-down after a render.
- A work step is small (one image, one batch of text chunks). While it runs, a watcher
  checks every `WATCH_SECONDS` whether Studio is needed again and then sets the stop
  flag: the step ends after the next token and is repeated later.
- Only one kind of idle work at a time (`slot`): describing and indexing would otherwise
  share the GPU of the fanless Air. The folders go first (`Wissen.goes_first`).
- Before loading a model Studio measures free memory again ("small may run in parallel").
- Heat: after a render, idle work waits for the cool-down pause (like a final with
  "render later"), and after every minute of GPU work it pauses for `DUTY_REST_SECONDS`,
  so the fanless Air does not compute for hours on a large gallery.

Reasons shown to the person (`reason()`, `busy_reason()`) come from the i18n catalog
(`idle.*`) in the current language.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from typing import Any, AsyncIterator, Callable

from . import i18n
from .i18n import msg

i18n.register({
    "idle.engine_check": {"en": "Engine check running", "de": "Engine-Prüfung läuft"},
    "idle.engine_check_unclear": {"en": "Engine check unclear", "de": "Engine-Prüfung unklar"},
    "idle.image_job_running": {"en": "Image job running", "de": "Bildauftrag läuft"},
    "idle.qwen_working": {"en": "The chat model is working", "de": "Das Chatmodell arbeitet"},
    "idle.work_waiting": {"en": "Work is waiting", "de": "Arbeit wartet"},
    "idle.image_job_waiting": {"en": "Image job waiting", "de": "Bildauftrag wartet"},
    "idle.small_model_working": {"en": "A small model is working", "de": "Ein kleines Modell arbeitet"},
    "idle.on_battery": {"en": "The computer runs on battery", "de": "Der Computer läuft auf Akku"},
    "idle.cooling_after_render": {"en": "Cool-down pause after the render", "de": "Abkühlpause nach dem Render"},
    "idle.short_pause": {"en": "Short pause after the last work", "de": "Kurze Pause nach der letzten Arbeit"},
    "idle.short_cooldown": {"en": "Short cool-down pause", "de": "Kurze Abkühlpause"},
})

IDLE_AFTER_SECONDS = 90.0
POLL_SECONDS = 5.0
WATCH_SECONDS = 0.5
# Duty cycle of idle work: after this much GPU work …
DUTY_WORK_SECONDS = 60.0
# … pause this long
DUTY_REST_SECONDS = 30.0


class IdleGate:
    """May idle work run now? `reason()` gives the reason if not (short, in the UI language)."""

    def __init__(
        self,
        *,
        workbench: Any,
        jobs: Any,
        llm: Any,
        betrieb: Any,
        helpers: tuple[Any, ...] = (),
        extra: Callable[[], str | None] | None = None,
        idle_after: float = IDLE_AFTER_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        duty_work: float = DUTY_WORK_SECONDS,
        duty_rest: float = DUTY_REST_SECONDS,
    ) -> None:
        self.workbench = workbench
        self.jobs = jobs
        self.llm = llm
        self.betrieb = betrieb
        self.helpers = helpers
        self.extra = extra
        self.idle_after = idle_after
        self.clock = clock
        # Quiet right after start
        self._last_busy = clock()
        self.duty_work = duty_work
        self.duty_rest = duty_rest
        self._worked = 0.0
        self._rest_until = 0.0

    def busy_reason(self, asked: bool = False) -> str | None:
        """Is Studio needed right now? (without the quiet time afterwards)"""
        try:
            if self.betrieb.engine_check_pid() is not None:
                return msg("idle.engine_check")
        except Exception:  # noqa: BLE001
            return msg("idle.engine_check_unclear")
        holder = self.workbench.holder
        if holder is not None:
            return msg("idle.image_job_running") if holder.kind == "bild" else msg("idle.qwen_working")
        if self.workbench.waiting:
            return msg("idle.work_waiting")
        queue = self.jobs.queue_status()
        waiting = int(queue.get("waiting") or 0) - int(queue.get("later") or 0)
        if waiting > 0 and not queue.get("paused"):
            return msg("idle.image_job_waiting")
        if self.llm.busy:
            return msg("idle.qwen_working")
        for helper in self.helpers:
            if helper is not None and helper.busy:
                return msg("idle.small_model_working")
        if not asked:
            if getattr(self.betrieb, "on_battery", False):
                return msg("idle.on_battery")
            if self._cooling():
                return msg("idle.cooling_after_render")
        if self.extra is not None:
            return self.extra()
        return None

    def _cooling(self) -> bool:
        """Is the cool-down pause after the last render (`Betrieb.cooldown_seconds`) still running?"""
        end = getattr(self.betrieb, "last_engine_end", None)
        if not isinstance(end, (int, float)):
            return False
        cooldown = getattr(self.betrieb, "cooldown_seconds", 0) or 0
        clock = getattr(self.betrieb, "clock", None) or time.monotonic
        try:
            return clock() - end < float(cooldown)
        except Exception:  # noqa: BLE001
            return False

    def reason(self, asked: bool = False) -> str | None:
        busy = self.busy_reason(asked)
        now = self.clock()
        if busy:
            self._last_busy = now
            return busy
        if not asked and now - self._last_busy < self.idle_after:
            return msg("idle.short_pause")
        if now < self._rest_until:
            return msg("idle.short_cooldown")
        return None

    def worked(self, seconds: float) -> None:
        """An idle step computed this long. After `duty_work` seconds: pause."""
        self._worked += max(0.0, float(seconds))
        if self._worked >= self.duty_work:
            self._worked = 0.0
            self._rest_until = self.clock() + self.duty_rest

    def touch(self) -> None:
        """Work just happened (a message was sent, for example): restart the quiet time."""
        self._last_busy = self.clock()


@contextlib.asynccontextmanager
async def watch(busy: Callable[[], Any], stop: threading.Event, every: float = WATCH_SECONDS) -> AsyncIterator[None]:
    """While the block runs: set `stop` as soon as `busy` says so, for example because Studio is needed."""

    async def watcher() -> None:
        while not stop.is_set():
            if busy():
                stop.set()
                return
            await asyncio.sleep(every)

    task = asyncio.create_task(watcher())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task


class Waker:
    """Wakeable wait for a background loop."""

    def __init__(self) -> None:
        self._event = asyncio.Event()

    def wake(self) -> None:
        self._event.set()

    async def wait(self, seconds: float | None) -> None:
        try:
            if seconds is None:
                await self._event.wait()
            else:
                await asyncio.wait_for(self._event.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        finally:
            self._event.clear()
