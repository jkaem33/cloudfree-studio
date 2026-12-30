"""Changes to a text as search/replace blocks: the model writes only the places it changes.

    <<<<<<< SEARCH
    exact lines of the file
    =======
    the new lines
    >>>>>>> REPLACE

The search text has to fit exactly one place. Whitespace may differ only if there is still exactly one
place. `web/src/lib/editBlocks.ts` does the same for the code area; both run the cases in
`server/tests/edit_blocks.json`. Texts here have "\\n" as the line end (`agent_files.py` keeps the real ones).
Error texts are for the model, so they are English.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Sequence

_START = re.compile(r"\s*<{5,9} ?SEARCH\s*", re.IGNORECASE)
_MIDDLE = re.compile(r"\s*={5,9}\s*")
_END = re.compile(r"\s*>{5,9} ?REPLACE\s*", re.IGNORECASE)
_NEW_START = re.compile(r"\s*<{5,9} ?CONTENT\s*", re.IGNORECASE)
_NEW_END = re.compile(r"\s*>{5,9} ?END\s*", re.IGNORECASE)
_FENCE = re.compile(r"\s*(`{3,}|~{3,})[^\n]*\n(.*?)\n?[ \t]*\1\s*", re.DOTALL)


class EditError(ValueError):
    """Why a change does not fit; the model reads it and tries again."""


@dataclass
class Block:
    """`splits`: (search, replace) for every "=======" line, because the file can contain such a line itself.
    The longest search text comes first: if it fits, the shorter ones are only its beginning."""

    splits: list[tuple[list[str], list[str]]]


def lines_of(text: str) -> list[str]:
    return text.split("\n") if text else []


def parse_blocks(answer: str) -> list[Block]:
    """The blocks in an answer; [] if there are none. EditError for a block that is not complete."""
    blocks: list[Block] = []
    inside: list[str] | None = None
    for line in answer.replace("\r\n", "\n").split("\n"):
        if _START.fullmatch(line):
            if inside is not None:
                raise EditError("A block has no '>>>>>>> REPLACE' line at its end.")
            inside = []
        elif inside is None:
            continue
        elif _END.fullmatch(line):
            marks = [i for i, text in enumerate(inside) if _MIDDLE.fullmatch(text)]
            if not marks:
                raise EditError("A block has no '=======' line between the old and the new lines.")
            blocks.append(Block([(inside[:i], inside[i + 1:]) for i in reversed(marks)]))
            inside = None
        else:
            inside.append(line)
    if inside is not None:
        raise EditError("The last block has no '>>>>>>> REPLACE' line at its end.")
    return blocks


def parse_content(answer: str) -> str | None:
    """The contents of a new file: between the CONTENT marks, else in one code fence around everything."""
    answer = answer.replace("\r\n", "\n")
    lines = answer.split("\n")
    start = next((i for i, line in enumerate(lines) if _NEW_START.fullmatch(line)), None)
    if start is not None:
        end = next((i for i in range(len(lines) - 1, start, -1) if _NEW_END.fullmatch(lines[i])), None)
        if end is None:
            raise EditError("The contents have no '>>>>>>> END' line at their end.")
        text = "\n".join(lines[start + 1:end])
        return text + "\n" if text else ""
    fence = _FENCE.fullmatch(answer)
    return fence[2] + "\n" if fence else None


def _places(lines: Sequence[str], search: Sequence[str], key: Callable[[str], str]) -> list[int]:
    want, have = [key(line) for line in search], [key(line) for line in lines]
    n = len(want)
    return [i for i in range(len(have) - n + 1) if have[i] == want[0] and have[i:i + n] == want]


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip(" \t"))]


def _shifted(search: list[str], found: list[str], replace: list[str]) -> list[str] | None:
    """`replace` with the indentation of the place that was found; None if the two do not differ evenly."""
    pairs = [(_indent(s), _indent(f)) for s, f in zip(search, found, strict=True) if s.strip()]
    if all(s == f for s, f in pairs):
        return replace
    s, f = pairs[0]
    if f.endswith(s):
        extra = f[:len(f) - len(s)]
        if all(b == extra + a for a, b in pairs):
            return [extra + line if line.strip() else line for line in replace]
    if s.endswith(f):
        extra = s[:len(s) - len(f)]
        if all(a == extra + b for a, b in pairs) and all(line.startswith(extra) or not line.strip() for line in replace):
            return [line[len(extra):] if line.strip() else line for line in replace]
    return None


def _without_edges(search: list[str], replace: list[str]) -> tuple[list[str], list[str]]:
    """Both without the empty lines the search text starts and ends with."""
    before = next(i for i, line in enumerate(search) if line.strip())
    after = next(i for i, line in enumerate(reversed(search)) if line.strip())
    while before and replace and not replace[0].strip():
        before, replace, search = before - 1, replace[1:], search[1:]
    while after and replace and not replace[-1].strip():
        after, replace, search = after - 1, replace[:-1], search[:-1]
    return search[before:len(search) - after], replace


def _where(places: Sequence[int]) -> str:
    return ", ".join(str(i + 1) for i in places[:5]) + (" …" if len(places) > 5 else "")


def _apply_one(lines: list[str], search: list[str], replace: list[str]) -> list[str]:
    if not any(line.strip() for line in search):
        raise EditError("The SEARCH part is empty. Put the lines there that you want to change.")
    several: list[int] = []
    for key in (lambda line: line, lambda line: line.rstrip(), None):
        if key is not None:
            places = _places(lines, search, key)
            if len(places) == 1:
                return [*lines[:places[0]], *replace, *lines[places[0] + len(search):]]
        else:
            search, replace = _without_edges(search, replace)
            places = _places(lines, search, str.strip)
            if len(places) == 1:
                at = places[0]
                new = _shifted(search, lines[at:at + len(search)], replace)
                if new is not None:
                    return [*lines[:at], *new, *lines[at + len(search):]]
                places = []
        if len(places) > 1:
            several = places
            break
    # part of one line
    if not several and len(search) == 1:
        hits = [i for i, line in enumerate(lines) if search[0] in line]
        if len(hits) == 1 and lines[hits[0]].count(search[0]) == 1:
            changed = lines[hits[0]].replace(search[0], "\n".join(replace))
            return [*lines[:hits[0]], *changed.split("\n"), *lines[hits[0] + 1:]]
        several = hits
    if several:
        raise EditError(f"The SEARCH part fits several places (lines {_where(several)}). Add the lines before or after it, "
                        "so that it fits only one.")
    first = next(line.strip() for line in search if line.strip())
    near = [i for i, line in enumerate(lines) if line.strip() == first]
    hint = f" Its first line stands in line {_where(near)}, but the lines after it differ." if near else ""
    raise EditError(f"The SEARCH part is not in the file: '{first[:120]}'.{hint} Copy the lines exactly as they are in the file now.")


def apply_blocks(text: str, blocks: Sequence[Block]) -> str:
    """The text with all changes, or EditError and no change at all."""
    lines = lines_of(text)
    problems = []
    for n, block in enumerate(blocks, 1):
        problem: EditError | None = None
        for search, replace in block.splits:
            try:
                lines = _apply_one(lines, search, replace)
                problem = None
                break
            except EditError as exc:
                problem = exc
        if problem is not None:
            problems.append(f"Block {n}: {problem}" if len(blocks) > 1 else str(problem))
    if problems:
        raise EditError("\n".join(problems))
    return "\n".join(lines)


def leave_out(before: str, after: str, places: Sequence[Sequence[int]]) -> str:
    """`after` without some of its changes. Each place is [from, to, new from, new to]: these lines of `after`
    go back to those of `before` (counted from 0, the end is not part of it)."""
    old, new = lines_of(before), lines_of(after)
    done = done_new = 0
    for place in places:
        if len(place) != 4 or not all(isinstance(n, int) for n in place):
            raise ValueError("place")
        a, b, c, d = place
        if not (done <= a <= b <= len(old) and done_new <= c <= d <= len(new)):
            raise ValueError("place")
        done, done_new = b, d
    for a, b, c, d in reversed(places):
        new[c:d] = old[a:b]
    return "\n".join(new)
