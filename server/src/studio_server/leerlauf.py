"""Leerlauf-Arbeit: Bildbeschreibungen (Galerie-Suche) und der Index deiner Ordner.

Beides ist Kür und darf die Werkbank nie blockieren (Labor 16.12.2026, Versuch j):

- Es nimmt die Werkbank nicht. Es läuft nur, wenn Studio nichts anderes tut: keine
  Bildaufträge laufen oder warten, Qwen3.6 lädt oder antwortet nicht, der Prompt-Helfer
  schreibt nicht, keine Engine-Prüfung, der Mac hängt am Netzteil, und die letzte Arbeit
  ist mindestens `IDLE_AFTER_SECONDS` her.
- Ein Arbeitsschritt ist klein (ein Bild, ein Stapel Textabschnitte). Während er läuft,
  prüft ein Wächter alle `WATCH_SECONDS`, ob Studio wieder gebraucht wird, und setzt dann
  den Stopp: Der Schritt endet nach dem nächsten Token und wird später wiederholt.
- Immer nur eine Leerlauf-Arbeit gleichzeitig (`slot`): Beschreiben und Indizieren teilen
  sich sonst die GPU des lüfterlosen Air.
- Vor dem Laden eines Modells misst Studio frisch den Speicher (wie „klein darf parallel“).
- Wärme: Nach einem Render wartet die Leerlauf-Arbeit die Abkühlpause ab (wie ein Final mit
  „Später rechnen“), und nach jeder Minute GPU-Arbeit macht sie `DUTY_REST_SECONDS` Pause,
  damit der lüfterlose Air bei einer großen Galerie nicht stundenlang durchrechnet.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from typing import Any, AsyncIterator, Callable

IDLE_AFTER_SECONDS = 90.0
POLL_SECONDS = 5.0
WATCH_SECONDS = 0.5
# Takt der Leerlauf-Arbeit: nach so viel GPU-Arbeit …
DUTY_WORK_SECONDS = 60.0
# … so lange Pause
DUTY_REST_SECONDS = 30.0


class IdleGate:
    """Darf Leerlauf-Arbeit jetzt laufen? `reason()` gibt den Grund, falls nicht (deutsch, kurz)."""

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
        # Nach dem Start erst einmal Ruhe: der Mac hat eben Studio hochgefahren
        self._last_busy = clock()
        self.duty_work = duty_work
        self.duty_rest = duty_rest
        self._worked = 0.0
        self._rest_until = 0.0

    def busy_reason(self) -> str | None:
        """Wird Studio gerade gebraucht? (ohne die Ruhezeit danach)"""
        try:
            if self.betrieb.engine_check_pid() is not None:
                return "Engine-Prüfung läuft"
        except Exception:  # noqa: BLE001
            return "Engine-Prüfung unklar"
        holder = self.workbench.holder
        if holder is not None:
            return "Bildauftrag läuft" if holder.kind == "bild" else "Qwen arbeitet"
        if self.workbench.waiting:
            return "Arbeit wartet"
        queue = self.jobs.queue_status()
        waiting = int(queue.get("waiting") or 0) - int(queue.get("later") or 0)
        if waiting > 0 and not queue.get("paused"):
            return "Bildauftrag wartet"
        if self.llm.busy:
            return "Qwen arbeitet"
        for helper in self.helpers:
            if helper is not None and helper.busy:
                return "Ein kleines Modell arbeitet"
        if getattr(self.betrieb, "on_battery", False):
            return "Mac läuft auf Akku"
        if self._cooling():
            return "Abkühlpause nach dem Render"
        if self.extra is not None:
            return self.extra()
        return None

    def _cooling(self) -> bool:
        """Läuft noch die Abkühlpause nach dem letzten Render (`Betrieb.cooldown_seconds`)?"""
        end = getattr(self.betrieb, "last_engine_end", None)
        if not isinstance(end, (int, float)):
            return False
        cooldown = getattr(self.betrieb, "cooldown_seconds", 0) or 0
        clock = getattr(self.betrieb, "clock", None) or time.monotonic
        try:
            return clock() - end < float(cooldown)
        except Exception:  # noqa: BLE001
            return False

    def reason(self) -> str | None:
        busy = self.busy_reason()
        now = self.clock()
        if busy:
            self._last_busy = now
            return busy
        if now - self._last_busy < self.idle_after:
            return "Kurze Pause nach der letzten Arbeit"
        if now < self._rest_until:
            return "Kurze Abkühlpause"
        return None

    def worked(self, seconds: float) -> None:
        """Ein Leerlauf-Schritt hat so lange gerechnet. Nach `duty_work` Sekunden: Pause."""
        self._worked += max(0.0, float(seconds))
        if self._worked >= self.duty_work:
            self._worked = 0.0
            self._rest_until = self.clock() + self.duty_rest

    def touch(self) -> None:
        """Gerade wurde gearbeitet (z. B. eine Nachricht gesendet): Ruhezeit neu starten."""
        self._last_busy = self.clock()


@contextlib.asynccontextmanager
async def watch(gate: IdleGate, stop: threading.Event, every: float = WATCH_SECONDS) -> AsyncIterator[None]:
    """Solange der Block läuft: wird Studio gebraucht, `stop` setzen."""

    async def watcher() -> None:
        while not stop.is_set():
            if gate.busy_reason():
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
    """Weckbares Warten für eine Hintergrundschleife."""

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
