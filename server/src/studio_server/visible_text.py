"""Text from outside, before a person or the model reads it.

`visible` takes out the characters nobody sees: in a text for the model they could hide an instruction from the reader.
`without_marks` breaks the marks of a chat template: a document must not be able to end its own message. The page has the
counterpart that spells such characters out instead (web `lib/plainText.ts`).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

_HIDDEN = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
# Fillers that count as a letter or a mark and still show nothing, and every variation selector
_FILLERS = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u180b\u180c\u180d\u180f\u2800\u3164\uffa0") | frozenset(
    chr(c) for c in (*range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)))
_JOINER, _SELECTOR = "\u200d", "\ufe0f"
_TURN = r"<(?=[|｜](?! )[\w ./▁-]{1,60}(?<! )[|｜]>|(?:start|end)_of_turn>)"  # not `a <| b |> c`, which is code
_PART = r"<(?=/?(?:tool_call|tool_response|think)>)"
MARKS = 100_000  # control tokens of one model; usual ones have up to 7,000, speech models up to 66,000
MARK_CHARS = 100  # in one of them; usual ones have fewer than 40
_TEMPLATE = re.compile(_TURN + r"|<(?=/?(?:tool_call|tool_response|tools|think|function|parameter)(?:=|>))")


def visible(text: str) -> str:
    """Only what can be seen, and line breaks and tabs. The joiner and the selector inside an emoji stay."""
    out: list[str] = []
    for i, c in enumerate(text):
        if c in "\n\t":
            out.append(c)
        elif c == _SELECTOR:
            if out and out[-1] not in "\n\t " + _JOINER + _SELECTOR and (unicodedata.category(out[-1]) == "So" or out[-1] in "0123456789#*"):
                out.append(c)
        elif c == _JOINER:
            following = text[i + 1:i + 2]
            if out and (out[-1] == _SELECTOR or unicodedata.category(out[-1]) in ("So", "Sk")) and following and unicodedata.category(following) == "So":
                out.append(c)
        elif c not in _FILLERS and unicodedata.category(c) not in _HIDDEN:
            out.append(c)
    return "".join(out)


def without_marks(text: str) -> str:
    """The marks of a chat template (`<|im_end|>`, `</think>`, `<tool_call>`) as ordinary text."""
    return _TEMPLATE.sub("‹", text)


class Marks:
    """`without_marks` for a chat with the loaded model, which also has control tokens of its own (`special`).

    In a prompt such a mark is a token, wherever it stands. The names `<function>` and `<parameter>` are ordinary text to
    every model, also in a file somebody works on, and stay."""

    _SIGNS = {"<": "‹", "[": "⁅", "]": "⁆"}  # none of them turns back into the original in a normalizer

    def __init__(self, special: Iterable[str] = ()) -> None:
        self._turn, self._any, self._part = re.compile(_TURN), re.compile(f"{_TURN}|{_PART}"), re.compile(_PART)
        # A letter or a space at the start: then it is a word (or a gap) of every text
        self._own = {t for t in special if 2 < len(t) <= MARK_CHARS and not t[0].isalnum() and not t[0].isspace()}
        if len(self._own) > MARKS:
            self._own = set()  # not the table of a real model: only the usual marks count
        # No loop over the tokens for every text of every message: the first three letters say how long one there can be
        self._lengths: dict[str, set[int]] = {}
        for token in self._own:
            self._lengths.setdefault(token[:3], set()).add(len(token))
        first = "".join(re.escape(c) for c in sorted({t[0] for t in self._own}))
        self._start = re.compile(f"[{first}]") if first else None

    @classmethod
    def of(cls, tokenizer: Any) -> Marks:
        """With the special tokens of a tokenizer of `transformers`."""
        added = getattr(tokenizer, "added_tokens_decoder", None) or {}
        return cls(t.content for t in added.values() if t.special)

    def text(self, text: str, turns_only: bool = False) -> str:
        text = (self._turn if turns_only else self._any).sub("‹", text)

        def sign(found: re.Match[str]) -> str:
            at, c = found.start(), found[0]
            for length in self._lengths.get(text[at:at + 3], ()):
                token = text[at:at + length]
                if token in self._own and not (turns_only and self._part.match(token)):
                    return self._SIGNS.get(c, c + "·")
            return c

        return self._start.sub(sign, text) if self._start else text

    def within(self, value: Any, turns_only: bool = False) -> Any:
        """The same for every text in a JSON value: the arguments of a call, the description of a tool."""
        if isinstance(value, str):
            return self.text(value, turns_only)
        if isinstance(value, dict):
            return {self.within(k): self.within(v, turns_only) for k, v in value.items()}
        return [self.within(v, turns_only) for v in value] if isinstance(value, (list, tuple)) else value

    def messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Before the chat template. What the instructions and the model itself say about thinking and tool calls stays:
        a program may have its own form for them there. Nothing in them can end the message either."""
        out = []
        for m in messages:
            own = m.get("role") in ("system", "assistant")
            out.append({k: self.within(v, own and k == "content") if k in ("content", "reasoning_content", "tool_calls", "tool_call_id") else v
                        for k, v in m.items()})
        return out
