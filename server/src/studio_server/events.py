"""SSE-Verteiler für `/api/events` (status, job, image)."""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from typing import Any, Iterator

QUEUE_SIZE = 256


def sse(event: str, data: Any, id: str | None = None) -> dict[str, str]:
    """Ereignis im Format von sse-starlette (mit `id`: nummeriert, für das Fortsetzen)."""
    message = {"event": event, "data": json.dumps(data, ensure_ascii=False)}
    if id is not None:
        message["id"] = id
    return message


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(self, event: str, data: Any) -> None:
        message = (event, data)
        for q in list(self._subscribers):
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                # Langsamer Client: ältestes Ereignis verwerfen
                try:
                    q.get_nowait()
                    q.put_nowait(message)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

    @contextmanager
    def subscribe(self) -> Iterator[asyncio.Queue]:
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._subscribers.add(q)
        try:
            yield q
        finally:
            self._subscribers.discard(q)
