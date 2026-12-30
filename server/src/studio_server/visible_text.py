"""Text from outside, before a person or the model reads it.

`visible` takes out the characters nobody sees: in a text for the model they could hide an instruction from the reader.
`without_marks` breaks the marks of a chat template: a document must not be able to end its own message. `Marks` does it
for a chat, and its `changed` gives an answer the marks back. The page has the counterpart that spells hidden characters
out instead (web `lib/plainText.ts`).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable, Iterable

_HIDDEN = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
# Fillers that count as a letter or a mark and still show nothing, and every variation selector
_FILLERS = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u180b\u180c\u180d\u180f\u2800\u3164\uffa0") | frozenset(
    chr(c) for c in (*range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)))
_JOINER, _SELECTOR, _KEY = "\u200d", "\ufe0f", "\u20e3"
_SKIN = "\U0001f3fb\U0001f3fc\U0001f3fd\U0001f3fe\U0001f3ff"
_TURN = r"<(?=([|｜](?! )[\w ./▁-]{1,60}(?<! )[|｜]>|(?:start|end)_of_turn>))"  # not `a <| b |> c`, which is code
_CALL = r"/?(?:tool_call|tool_response)>|(?:function|parameter)="
_PART = rf"<(?=({_CALL}|/?think>))"
_FORMS = re.compile(rf"<(?:{_CALL}|/?think>)")  # a program without `tools` may explain its own form of these in the instructions
_CALLS = re.compile(rf"<(?:{_CALL})")
_THINK, _THOUGHT = "<think>", "</think>"
MARKS = 100_000  # control tokens of one model; usual ones have up to 7,000, speech models up to 66,000
MARK_CHARS = 100  # in one of them; usual ones have fewer than 40
CHANGED_MAX = 1000  # different marks of one prompt that an answer gets back; even a page about them names fewer
_TEMPLATE = re.compile(_TURN + r"|<(?=/?(?:tool_call|tool_response|tools|think|function|parameter)(?:=|>))")


def visible(text: str) -> str:
    """Only what can be seen, and line breaks and tabs. A joiner or a selector stays only behind a picture, a selector also
    in a key such as 1️⃣."""
    out: list[str] = []
    for i, c in enumerate(text):
        if c in "\n\t":
            out.append(c)
        elif c == _SELECTOR:
            if out and (unicodedata.category(out[-1]) == "So" or out[-1] in "0123456789#*" and text[i + 1:i + 2] == _KEY):
                out.append(c)
        elif c == _JOINER:
            following = text[i + 1:i + 2]
            if out and (out[-1] in _SELECTOR + _SKIN or unicodedata.category(out[-1]) == "So") and following and unicodedata.category(following) == "So":
                out.append(c)
        elif c not in _FILLERS and unicodedata.category(c) not in _HIDDEN:
            out.append(c)
    return "".join(out)


def without_marks(text: str) -> str:
    """The marks of a chat template (`<|im_end|>`, `</think>`, `<tool_call>`) as ordinary text."""
    return _TEMPLATE.sub("‹", text)


def after_thinking(text: str) -> str:
    """An answer without the thinking in front of it. Any other `</think>` is a word of the answer."""
    return text.partition(_THOUGHT)[2] if text.lstrip().startswith(_THINK) and _THOUGHT in text else text


def _each(value: Any, change: Callable[[str], str]) -> Any:
    """`change` for every text in a JSON value: the arguments of a call, the description of a tool."""
    if isinstance(value, str):
        return change(value)
    if isinstance(value, dict):
        return {_each(k, change): _each(v, change) for k, v in value.items()}
    return [_each(v, change) for v in value] if isinstance(value, (list, tuple)) else value


class Changed:
    """The marks that `Marks` changed in one prompt. An answer gets them back: the person and their files need the real
    ones. A changed form that stood in the prompt by itself is left, because nobody can say which one the model means."""

    def __init__(self) -> None:
        self._marks: dict[str, str] = {}
        self._stood: list[str] = []
        self._own: set[str] = set()

    def note(self, form: str, mark: str) -> None:
        if len(self._marks) < CHANGED_MAX:
            self._marks[form] = mark

    def stood(self, text: Any) -> None:
        """A text of the prompt as it was before."""
        if isinstance(text, str) and any(sign in text for sign in "‹⁅⁆·"):
            self._stood.append(text)

    def explained(self, text: Any) -> None:
        """Instructions of a program that reads calls out of the answer itself: one that is only quoted stays changed."""
        if isinstance(text, str):
            self._own.update(_FORMS.findall(text))

    def back(self) -> Back:
        return Back({form: mark for form, mark in list(self._marks.items())
                     if mark not in self._own and not any(form in text for text in self._stood)})


class Back:
    """Gives one answer the marks of its prompt back, also across its pieces: only what can still become one is held."""

    def __init__(self, marks: dict[str, str]) -> None:
        self._marks = marks
        self._form = re.compile("|".join(map(re.escape, marks))) if marks else None
        self._begins = {form[:n] for form in marks for n in range(1, len(form))}
        self._longest = max(map(len, marks), default=0)
        self._hold = ""

    def text(self, text: str) -> str:
        return self._form.sub(lambda found: self._marks[found[0]], text) if self._form else text

    def feed(self, text: str) -> str:
        if self._form is None:
            return text
        text = self.text(self._hold + text)
        held = next((n for n in range(min(len(text), self._longest - 1), 0, -1) if text[-n:] in self._begins), 0)
        self._hold = text[len(text) - held:]
        return text[:len(text) - held]

    def flush(self) -> str:
        out, self._hold = self._hold, ""
        return out


class Written(str):
    """The tool calls of an answer as the model wrote them. They are read as they are, so that a call it only copied from
    somebody's text is none; `own_marks` then gives their arguments the marks of the prompt back."""

    back: Back | None = None

    @classmethod
    def of(cls, raw: str, back: Back) -> Written:
        made = cls(raw)
        made.back = back
        return made


def own_marks(raw: str, value: Any) -> Any:
    """`value`, read from the calls in `raw`, with the marks its prompt had."""
    back = getattr(raw, "back", None)
    try:
        return _each(value, back.text) if back is not None else value
    except RecursionError:
        return value


class Marks:
    """`without_marks` for a chat with the loaded model, which also has control tokens of its own (`special`).

    In a prompt such a mark is a token, wherever it stands. `<function=…>` is ordinary text to every model, but an answer
    that only quotes it would be a call. `changed` knows what was changed since the last `messages`."""

    _SIGNS = {"<": "‹", "[": "⁅", "]": "⁆"}  # none of them turns back into the original in a normalizer

    def __init__(self, special: Iterable[str] = ()) -> None:
        self.changed = Changed()
        self._usual = re.compile(f"{_TURN}|{_PART}")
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

    def text(self, text: str, stays: re.Pattern[str] | None = None) -> str:
        """`stays`: marks that are left as they are."""
        def change(mark: str) -> str:
            if stays is not None and stays.fullmatch(mark):
                return mark[0]
            sign = self._SIGNS.get(mark[0], mark[0] + "·")
            self.changed.note(sign + mark[1:], mark)
            return sign

        def own(found: re.Match[str]) -> str:
            at = found.start()
            for length in self._lengths.get(text[at:at + 3], ()):
                token = text[at:at + length]
                if token in self._own:
                    return change(token)
            return found[0]

        text = self._usual.sub(lambda found: change("<" + found[found.lastindex or 1]), text)
        return self._start.sub(own, text) if self._start else text

    def within(self, value: Any, stays: re.Pattern[str] | None = None) -> Any:
        """The same for every text in a JSON value: the arguments of a call, the description of a tool."""
        return _each(value, lambda text: self.text(text, stays))

    def messages(self, messages: list[dict[str, Any]], tools: Any = None) -> list[dict[str, Any]]:
        """Before the chat template; `changed` begins anew. Without `tools`, what the instructions say about thinking and tool
        calls stays: a program may have its own form for them there. Nothing in them can end the message either."""
        self.changed = Changed()
        out = []
        for m in messages:
            role, content = m.get("role"), m.get("content")
            new = {k: self.within(v) if k in ("reasoning_content", "tool_calls", "tool_call_id") else v for k, v in m.items()}
            if role == "assistant" and isinstance(content, str):
                new["content"] = self._answer(content, bool(tools))
            elif "content" in m:
                own = role == "system" and not tools
                new["content"] = self.within(content, _FORMS if own else None)
                self.changed.stood(content)
                if own:
                    self.changed.explained(content)
            out.append(new)
        return out

    def _answer(self, text: str, tools: bool) -> str:
        """An earlier answer. A program may send its thinking in front. Any other `</think>` is text: a chat template would
        cut off all that stands before it. Without tools, calls are the own form of the program; with tools, they stand in
        `tool_calls`, and what looks like one here is a quote."""
        head = text.find(_THOUGHT) + len(_THOUGHT) if text.lstrip().startswith(_THINK) and _THOUGHT in text else 0
        return self.text(text[:head], _FORMS) + self.text(text[head:], None if tools else _CALLS)
