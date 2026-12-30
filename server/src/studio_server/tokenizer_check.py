"""Is the tokenizer.json of a model that is not from the catalog safe to load in the server?

The file is a small program of its author: rules that replace text before and after the tokenizer. The library
applies them as written, without a limit: 40 rules that each double a letter turn it into 1 TB, in the only thread of the
model, and Stop does not reach it. So the rules are counted before the file is loaded, also in the check behind a
download (compatibility.smoke). How long a regular expression takes cannot be seen in the file: every prompt is
therefore encoded first in the process of the chat template (chat_template.py), which Stop and a deadline end.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any, Iterator

from . import i18n
from .i18n import msg

FILE_BYTES = 100 * 1024**2  # the largest known ones have 35 MB
RULES = 500  # objects in one part of the file; known ones have fewer than 50
GROWTH = 256  # times longer than the text; the widest known table alone gives 18
# An expression with one of these may match between two letters; then its text comes in there every time
_MAY_BE_EMPTY = re.compile(r"[*?|(^$]|\{0?,|\{0\}|\\[bBAzZGK]")

i18n.register({
    "tokenizer_check.refused": {
        "en": "The tokenizer of this model contains rules that could stop Studio. Choose another chat model under Models.",
        "de": "Der Tokenizer dieses Modells enthält Regeln, die Studio lahmlegen könnten. Wähl unter Modelle ein anderes Modell für den Chat.",
    },
})


def _rules(part: Any) -> Iterator[dict[str, Any]]:
    """Every object in a part of the file. The library takes rules without a "type" too, so it does not count here."""
    if isinstance(part, dict):
        yield part
    for value in part.values() if isinstance(part, dict) else part if isinstance(part, list) else ():
        yield from _rules(value)


def _growth(rule: dict[str, Any]) -> float:
    """How many times longer a text can be after this rule."""
    if isinstance(rule.get("content"), str) and isinstance(rule.get("pattern"), dict):
        new = len(rule["content"])
        text, expression = rule["pattern"].get("String"), rule["pattern"].get("Regex")
        if isinstance(text, str) and text:
            return max(1, new / len(text))
        return max(1, new) if isinstance(expression, str) and not _MAY_BE_EMPTY.search(expression) else 1 + new
    if isinstance(rule.get("prepend"), str):
        return 1 + len(rule["prepend"])
    if rule.get("type") == "ByteLevel":
        return 2
    if isinstance(rule.get("precompiled_charsmap"), str):
        table = base64.b64decode(rule["precompiled_charsmap"])
        texts = table[4 + int.from_bytes(table[:4], "little"):]
        return max((len(t.decode("utf-8", errors="replace")) for t in texts.split(b"\0")), default=1) or 1
    if isinstance(rule.get("single"), list):
        return max(1, sum(isinstance(piece, dict) and "Sequence" in piece for piece in rule["single"]))
    return 1


def harmless(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    for part in ("normalizer", "pre_tokenizer", "post_processor", "decoder"):
        growth = 1.0
        for count, rule in enumerate(_rules(data.get(part)), 1):
            growth *= _growth(rule)
            if count > RULES or growth > GROWTH:
                return False
    return True


def check_tokenizer(folder: Path) -> None:
    """Raises RuntimeError if the model must not be loaded. A folder without the file is for the loader to judge."""
    path = Path(folder) / "tokenizer.json"
    try:
        good = path.stat().st_size <= FILE_BYTES and harmless(json.loads(path.read_bytes()))
    except FileNotFoundError:
        return
    except (ValueError, RecursionError):
        good = False
    if not good:
        raise RuntimeError(msg("tokenizer_check.refused"))
