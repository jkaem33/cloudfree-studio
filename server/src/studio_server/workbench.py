"""The "workbench": a single FIFO lock for heavy work.

The text model (~20 GB) and the image model (~16 GB) do not fit into 32 GB at
the same time. Whoever holds the workbench may keep a large model in memory:

- Image job: take the lock -> unload the text model -> image engine (separate
  process) -> release.
- Chat/prompt helper: take the lock -> load the text model (if needed) ->
  generate -> release (the model stays loaded).
- Unload after idle time or by button: take the lock at once (`try_acquire`)
  -> unload the text model -> release. If it is taken, do not wait.

Exception "small may run in parallel" (lab 2026-12-16, test j): the helper model
(Qwen3.5 4B, ~3.4 GB) and dictation (Whisper, ~1.6 GB) run in their own
processes and do *not* take the workbench. They may run next to a render or
Qwen3.6, but only for short tasks (titles, prompt helper ≤ 200 tokens, one
dictation) and only if a fresh measurement shows enough free memory and memory
pressure is not critical. Both then share the GPU and get slower; swap did not
grow in the lab. If a render waits for memory, it unloads idle small models
first (`JobManager.free_small_models`).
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
    # expected total duration in seconds (for the wait estimate), if known
    estimate: float | None = None
    # remaining seconds while the lock is held
    remaining: Callable[[], float | None] | None = None
    # Background work (the check of a new model) that leaves as soon as anybody else wants the
    # workbench: it is called once, must stop the work right away and never releases afterwards.
    give_way: Callable[[], None] | None = None
    # "bild" that makes a clip: the interface names it
    clip: bool = False

    def remaining_seconds(self) -> float | None:
        if self.remaining is not None:
            return self.remaining()
        return self.estimate


class Workbench:
    def __init__(self, on_change: Callable[[], None] | None = None) -> None:
        self.holder: Holder | None = None
        self._waiters: deque[tuple[asyncio.Future, Holder]] = deque()
        self._on_change = on_change
        # A schedule that waited too long is next (schedules.py). Until all of its steps are done, ordered pictures
        # and clips stay in their queue: otherwise the models would change places after every step.
        self.turn = False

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
        """Reason and estimated wait time for a new (or the given) waiter."""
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

    def _clear_way(self) -> None:
        holder = self.holder
        if holder is not None and holder.give_way is not None:
            self.holder = None
            holder.give_way()

    def try_acquire(self, holder: Holder) -> bool:
        """Take the lock at once if it is free and nobody waits; else False (no waiting)."""
        if self.turn and holder.kind == "bild":
            return False
        self._clear_way()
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
        self._clear_way()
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
                # The lock was already handed over: pass it on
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
