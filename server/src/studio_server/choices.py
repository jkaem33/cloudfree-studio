"""A question the model asks with buttons (`context.choice`) as plain text.

The page shows buttons (web `ChoiceBlock.tsx`); a file, a printout and a schedule's result get the question with its
answers as a list. What is not a readable question stays as it is.

A question is a code block with the language `choice`. Models also write it as a `json` block, as a block without a
language or as bare JSON. That counts too, but only once, at the very end of an answer, and only with exactly the keys
of a question: JSON somebody asked for stays JSON. The page has the same rules (web `lib/choice.ts`); both run the cases
in `server/tests/choice_blocks.json`.
"""

from __future__ import annotations

import json
import re
from typing import Any

MOST = 8
CODE_CHARS = 20_000  # a longer block is no question
QUESTION_CHARS, OPTION_CHARS = 500, 120  # of one without the language `choice`


def _object(code: str) -> dict[str, Any] | None:
    try:
        data = json.loads(code)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _read(code: str) -> dict[str, Any]:
    """Also with a closing bracket too many or too few, as models sometimes write it."""
    if len(code) > CODE_CHARS:
        return {}
    data = _object(code)
    if data is None and '"options"' in code and code.rstrip().endswith("}"):
        data = _object(re.sub(r"([\]}])(?:\s*\1)+", r"\1", code)) or _object(re.sub(r"[\]}\s]+$", "", code) + "]}")
    return data or {}


def _text(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return str(value).strip()


def parse(code: str) -> tuple[str, list[str]] | None:
    data = _read(code)
    options = data.get("options")
    if not isinstance(options, list):
        return None
    texts = [_text(o) or _text(o.get("label") if isinstance(o, dict) else None) for o in options]
    texts = list(dict.fromkeys(filter(None, texts)))[:MOST]
    question = _text(data.get("question"))
    return (question, texts) if question and len(texts) > 1 else None


def _exact(code: str) -> bool:
    """JSON that is a question and nothing else."""
    data = _read(code)
    question, options = data.get("question"), data.get("options")
    return (data.keys() <= {"question", "options", "multiple"} and isinstance(data.get("multiple", False), bool)
            and isinstance(question, str) and len(question) <= QUESTION_CHARS
            and isinstance(options, list) and len(options) <= MOST
            and all(isinstance(o, str) and o.strip() and len(o) <= OPTION_CHARS for o in options)
            and parse(code) is not None)


def _opens(line: str) -> tuple[str, str] | None:
    """The marks and the language of a line that opens a code block."""
    line = line.strip()
    info = line.lstrip(line[:1])
    marks = line[:len(line) - len(info)]
    if len(marks) < 3 or marks[0] not in "`~" or (marks[0] == "`" and "`" in info):
        return None
    return marks, info.strip().lower()


def _blocks(lines: list[str]) -> list[tuple[int, int, str]]:
    """The code blocks: first line, last line, language. Each line is read once; one without an end takes the rest."""
    found = []
    marks, language, first = "", "", 0
    for i, line in enumerate(lines):
        if marks:
            end = line.strip()
            if end.startswith(marks) and not end.strip(marks[0]):
                found.append((first, i, language))
                marks = ""
        elif opened := _opens(line):
            (marks, language), first = opened, i
    return [*found, (first, len(lines), language)] if marks else found


def settle(text: str) -> str:
    """An answer with the question at its end as a `choice` block, however the model wrote it down."""
    if '"options"' not in text:
        return text
    lines = text.split("\n")
    last = max(i for i, line in enumerate(lines) if line.strip())
    first, end, language = (_blocks(lines) or [(0, -1, "")])[-1]
    if end >= last:
        code = lines[first + 1:end] if language in ("", "json") else []
    else:
        first = next((i for i in range(last, end, -1) if lines[i].lstrip().startswith("{")), last)
        code = lines[first:last + 1]
    if '"options"' in "\n".join(lines[:first]) or not _exact("\n".join(code)):
        return text
    return "\n".join([*lines[:first], "```choice", *code, "```"])


def plain(text: str, answer: bool = True) -> str:
    """Markdown with every question as a bold line and a list. `answer`: written by the model, not by the person."""
    if '"options"' not in text:
        return text
    lines = (settle(text) if answer else text).split("\n")
    out: list[str] = []
    done = 0
    for first, end, language in _blocks(lines):
        found = parse("\n".join(lines[first + 1:end])) if language == "choice" else None
        if found:
            out += [*lines[done:first], f"**{found[0]}**\n\n" + "\n".join(f"- {o}" for o in found[1])]
            done = end + 1
    return "\n".join([*out, *lines[done:]]) if done else text
