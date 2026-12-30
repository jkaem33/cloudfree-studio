"""A question the model asks with buttons (a code block with the language `choice`, `context.choice`) as plain text.

The page shows buttons (web `ChoiceBlock.tsx`); a file, a printout and a schedule's result get the question with its
answers as a list. What is not a readable question stays as it is.
"""

from __future__ import annotations

import json
import re

_BLOCK = re.compile(r"^[ \t]*(```+|~~~+)[ \t]*choice[ \t]*\r?\n(.*?)\r?\n?[ \t]*\1[ \t]*$", re.S | re.M)
MOST = 8


def parse(code: str) -> tuple[str, list[str]] | None:
    try:
        data = json.loads(code)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("options"), list):
        return None
    options = [str(o.get("label") if isinstance(o, dict) else o).strip() for o in data["options"] if isinstance(o, (str, int, float, dict))]
    options = list(dict.fromkeys(o for o in options if o and o != "None"))[:MOST]
    question = data.get("question")
    return (question.strip(), options) if isinstance(question, str) and question.strip() and len(options) > 1 else None


def plain(text: str) -> str:
    """Markdown with every question as a bold line and a list."""
    if "choice" not in text:
        return text

    def as_list(m: re.Match[str]) -> str:
        found = parse(m[2])
        return m[0] if found is None else f"**{found[0]}**\n\n" + "\n".join(f"- {o}" for o in found[1])

    return _BLOCK.sub(as_list, text)
