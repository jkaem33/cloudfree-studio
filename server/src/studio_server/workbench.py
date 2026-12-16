"""Die „Werkbank“: eine einzige FIFO-Sperre für schwere Arbeit.

Textmodell (~20 GB) und Bildmodell (~16 GB) passen nicht gleichzeitig in
32 GB. Wer die Werkbank hält, darf ein großes Modell im Speicher haben:

- Bildauftrag: Sperre nehmen -> Textmodell entladen -> Bild-Engine (eigener
  Prozess) -> freigeben.
- Chat/Prompt-Helfer: Sperre nehmen -> Textmodell laden (falls nötig) ->
  generieren -> freigeben (Modell bleibt geladen).
- Entladen nach Leerlauf oder per Knopf: Sperre sofort nehmen (`try_acquire`)
  -> Textmodell entladen -> freigeben. Ist sie belegt, wird nicht gewartet.

Ausnahme „klein darf parallel“ (Labor 16.12.2026, Versuch j): Das Helfer-Modell
(Qwen3.5 4B, ~3,4 GB) und das Diktat (Whisper, ~1,6 GB) laufen in eigenen
Prozessen und nehmen die Werkbank *nicht*. Sie dürfen neben einem Render oder
Qwen3.6 laufen, aber nur für kurze Aufgaben (Titel, Prompt-Helfer ≤ 200 Token,
ein Diktat) und nur, wenn frisch gemessen genug Speicher frei ist und der
Speicherdruck nicht kritisch ist. Beide teilen sich dann die GPU und werden
langsamer; Swap wuchs im Labor nicht. Wartet ein Render auf Speicher, entlädt
er untätige kleine Modelle zuerst (`JobManager.free_small_models`).
"""

from __future__ import annotations

import asyncio
import inspect
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable, Literal

Kind = Literal["text", "bild"]


@dataclass
class Holder:
    kind: Kind
    label: str = ""
    # erwartete Gesamtdauer in Sekunden (für Wartezeit-Schätzung), falls bekannt
    estimate: float | None = None
    # verbleibende Sekunden, solange die Sperre gehalten wird
    remaining: Callable[[], float | None] | None = None

    def remaining_seconds(self) -> float | None:
        if self.remaining is not None:
            return self.remaining()
        return self.estimate


class Workbench:
    def __init__(self, on_change: Callable[[], None] | None = None) -> None:
        self.holder: Holder | None = None
        self._waiters: deque[tuple[asyncio.Future, Holder]] = deque()
        self._on_change = on_change

    @property
    def state(self) -> str:
        return self.holder.kind if self.holder else "frei"

    @property
    def waiting(self) -> int:
        return sum(1 for fut, _ in self._waiters if not fut.done())

    def _changed(self) -> None:
        if self._on_change:
            self._on_change()

    def wait_info(self, before: Holder | None = None) -> dict[str, Any]:
        """Grund und geschätzte Wartezeit für einen neuen (oder gegebenen) Wartenden."""
        holder = self.holder
        seconds: float | None = None
        known = True
        if holder is not None:
            r = holder.remaining_seconds()
            if r is None:
                known = False
            else:
                seconds = max(0.0, r)
        for fut, h in self._waiters:
            if h is before:
                break
            if fut.done():
                continue
            if h.estimate is None:
                known = False
            else:
                seconds = (seconds or 0.0) + h.estimate
        return {
            "holder": holder.kind if holder else None,
            "reason": holder.label if holder else "",
            "seconds": round(seconds) if (seconds is not None and known) else None,
            "position": sum(1 for f, h in self._waiters if not f.done() and h is not before)
            if before is None
            else _position(self._waiters, before),
        }

    def try_acquire(self, holder: Holder) -> bool:
        """Sperre sofort nehmen, falls frei und niemand wartet; sonst False (ohne Warten)."""
        if self.holder is None and not any(not f.done() for f, _ in self._waiters):
            self.holder = holder
            self._changed()
            return True
        return False

    async def acquire(
        self,
        holder: Holder,
        on_wait: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    ) -> None:
        if self.holder is None and not any(not f.done() for f, _ in self._waiters):
            self.holder = holder
            self._changed()
            return
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        entry = (fut, holder)
        self._waiters.append(entry)
        self._changed()
        try:
            if on_wait is not None:
                res = on_wait(self.wait_info(before=holder))
                if inspect.isawaitable(res):
                    await res
            await fut
        except BaseException:
            if fut.done() and not fut.cancelled():
                # Sperre war schon übergeben: weiterreichen
                self.release()
            else:
                fut.cancel()
                try:
                    self._waiters.remove(entry)
                except ValueError:
                    pass
                self._changed()
            raise

    def release(self) -> None:
        self.holder = None
        while self._waiters:
            fut, h = self._waiters.popleft()
            if not fut.done():
                self.holder = h
                fut.set_result(None)
                break
        self._changed()

    @asynccontextmanager
    async def hold(
        self,
        holder: Holder,
        on_wait: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    ) -> AsyncIterator[Holder]:
        await self.acquire(holder, on_wait)
        try:
            yield holder
        finally:
            self.release()


def _position(waiters, holder: Holder) -> int:
    n = 0
    for fut, h in waiters:
        if h is holder:
            return n
        if not fut.done():
            n += 1
    return n
