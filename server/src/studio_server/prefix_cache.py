"""Prompt cache for the local API (MLX): requests that begin with the same tokens.

A coding agent sends its whole conversation with every request: a system message and tool
descriptions of 5,000 to 25,000 tokens, then what happened so far, then one new result. Reading all
of that again for every step would take most of the time. llama-server compares prompts by itself;
for MLX this module does it, next to the prompt cache of the open chat and without touching that.

It is safer than the cache of a chat because nothing is assumed: the new prompt is rendered and
tokenized completely, and only tokens that are exactly the same as the ones held are not read again.
The recurrent layers of Qwen3.5 and 3.6 cannot be cut back to any place, so states are kept at a few
places (`stops`): behind the system message with the tools, and before the last answers. An answer of
the model that comes back a little different (other spaces in a tool call) costs only that answer.

One conversation is held, in memory only, and it goes with the model, after `SHARED_SECONDS` without
a request, or when memory gets short (`llm.LLMService`).
"""

from __future__ import annotations

from typing import Any, Callable

# Below this many tokens reading is quick, and a small side question of an agent (a title, for example)
# must not push the long conversation out
MIN_TOKENS = 1024
SHARED_SECONDS = 600
KEEP_LAST = 4


def same_start(held: list[int], new: list[int]) -> int:
    """How many tokens at the beginning are the same."""
    n = min(len(held), len(new))
    if held[:n] == new[:n]:
        return n
    low, high = 0, n  # the lists are long, and comparing slices is much quicker than a loop
    while low < high:
        middle = (low + high + 1) // 2
        if held[:middle] == new[:middle]:
            low = middle
        else:
            high = middle - 1
    return low


def stops(ids: list[int], head: int | None, after: int) -> list[int]:
    """Where a state is worth keeping, behind `after`: the end of the first message and the start of the answer.

    `head`: the token that begins a message (`<|im_start|>`), None if the model has no such single token."""
    if head is None:
        return []
    begins = [i for i, token in enumerate(ids) if token == head and i]
    return sorted({i for i in (begins[:1] + begins[-1:]) if i > after})


def keep(marks: list[Any]) -> list[Any]:
    """The first mark (system message and tools) and the newest ones; every mark holds some memory."""
    return marks if len(marks) <= KEEP_LAST + 1 else [marks[0], *marks[-KEEP_LAST:]]


def best_mark(marks: list[Any], limit: int) -> Any | None:
    """The last mark that lies within the first `limit` tokens."""
    return max((m for m in marks if m.position <= limit), key=lambda m: m.position, default=None)


class SharedPrefix:
    """The held conversation of one `MlxBackend`. All calls run in its worker thread."""

    def __init__(self, backend: Any) -> None:
        self.backend = backend
        self.session: Any = None

    def drop(self) -> None:
        self.session = None

    def open(self, prompt: str, progress: Callable[[int, int], None]) -> tuple[Any, list[int], int]:
        """The session for this request, the tokens still to read, and how many were read here already."""
        backend = self.backend
        ids = backend._encode(prompt)
        backend.room(len(ids))
        session = self.session
        if session is not None and not self._go_back(session, ids):
            session = self.session = None  # freed before the new one grows
        if session is None:
            session = self.session = backend.new_session()
        read = 0
        if backend.marks_allowed(session):
            heads = backend._encode("<|im_start|>")
            for end in stops(ids, heads[0] if len(heads) == 1 else None, len(session.tokens)):
                session.rest = ids[len(session.tokens):end]
                read += len(session.rest)
                backend._read_rest(session, progress)
                session.marks = keep([*session.marks, backend.mark_here(session, "")])
        return session, ids[len(session.tokens):], read

    def _go_back(self, session: Any, ids: list[int]) -> bool:
        """Bring the cache to a state that is a beginning of `ids`. False: nothing of it fits."""
        same = same_start(session.tokens, ids)
        session.rest = []
        if same == len(session.tokens) and same < len(ids):
            return same > 0
        # At least one token must be left to read, or there is nothing to answer
        limit = min(same, len(ids) - 1)
        if self.backend.cuts_anywhere(session):
            if limit < MIN_TOKENS:
                return False
            mark = self.backend.mark_at(session, limit)
        else:
            mark = best_mark(session.marks, limit) if self.backend.marks_allowed(session) else None
        if mark is None:
            return False
        self.backend._rewind(session, mark)
        session.marks = [m for m in session.marks if m.position <= mark.position]
        return True

    def stopped(self, session: Any) -> None:
        """Stop while the last part was read: nobody knows how much of it the cache holds."""
        mark = best_mark(session.marks, len(session.tokens))
        if mark is None or mark.position != len(session.tokens):
            self.session = None
        else:
            self.backend._rewind(session, mark)
