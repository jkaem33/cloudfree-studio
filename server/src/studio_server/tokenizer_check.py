"""Is the tokenizer.json of a model that is not from the catalog safe to load in the server?

The file is a small program of its author: rules that replace text before and after the tokenizer. The library
applies them as written, without a limit: 40 rules that each double a letter turn it into 1 TB, in the only thread of the
model, and Stop does not reach it. So the file may hold only rules whose growth is known, and their product is limited
before the file is loaded, also in the check behind a download (compatibility.smoke).

How long a regular expression takes cannot be seen in the file. So the rules behind the model may hold none, and with the
others the server never works itself: the process of the chat template turns text into tokens (chat_template.py), which
Stop and a deadline end.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

from . import i18n
from .i18n import msg

FILE_BYTES = 100 * 1024**2  # the largest known ones have 35 MB
RULES = 500  # in one part of the file; known ones have fewer than 50
PIECES = 50  # in one template around the text; known ones have fewer than 10
GROWTH = 1024  # times longer than the text, all rules before the model together; usual files stay below 200
DECODER_GROWTH = 4  # behind the model; usual files stay at 2
# How many times longer a text can be behind one rule of a type. A type that is neither here nor in _growth is refused
_LONGER = {
    "normalizer": {"BertNormalizer": 3, "ByteLevel": 4, "Lowercase": 2, "NFC": 4, "NFD": 4, "NFKC": 18, "NFKD": 18,
                   "Nmt": 1, "Strip": 1, "StripAccents": 1},
    "pre_tokenizer": {"BertPreTokenizer": 1, "ByteLevel": 5, "CharDelimiterSplit": 1, "Digits": 1, "FixedLength": 1,
                      "Metaspace": 2, "Punctuation": 1, "Split": 1, "UnicodeScripts": 1, "Whitespace": 1, "WhitespaceSplit": 1},
    "post_processor": {"BertProcessing": 1, "ByteLevel": 1, "RobertaProcessing": 1},
    "decoder": {"ByteFallback": 1, "ByteLevel": 1, "Fuse": 1, "Metaspace": 1, "Strip": 1, "WordPiece": 2},
}
# All that a rule of a type has. With anything else in it, the library may read it as another rule than its name says
_TRIM, _SPACE = ("add_prefix_space", "trim_offsets", "use_regex"), ("replacement", "prepend_scheme", "split", "add_prefix_space", "str_rep")
_KEYS = {
    "BertNormalizer": ("clean_text", "handle_chinese_chars", "strip_accents", "lowercase"), "BertProcessing": ("sep", "cls"),
    "BPEDecoder": ("suffix",), "ByteLevel": _TRIM, "CharDelimiterSplit": ("delimiter",), "Digits": ("individual_digits",),
    "FixedLength": ("length",), "Metaspace": _SPACE, "Precompiled": ("precompiled_charsmap",), "Prepend": ("prepend",),
    "Punctuation": ("behavior",), "Replace": ("pattern", "content"), "RobertaProcessing": ("sep", "cls", "trim_offsets", "add_prefix_space"),
    "Split": ("pattern", "behavior", "invert"), "Strip": ("strip_left", "strip_right", "content", "start", "stop"), "TemplateProcessing": ("single", "pair", "special_tokens"),
    "WordPiece": ("prefix", "cleanup"),
}
_INNER = {"normalizer": "normalizers", "pre_tokenizer": "pretokenizers", "post_processor": "processors", "decoder": "decoders"}
# Letters and sets of letters, also repeated. Any other expression may match between two letters, and its text comes in there
_MATCHES_A_LETTER = re.compile(r"(?:(?:\[[^\[\]\\]+\]|[^\[\]\\(){}*+?|^$.])\+?)+")

i18n.register({
    "tokenizer_check.refused": {
        "en": "The tokenizer of this model contains rules that could stop Studio. Choose another chat model under Models.",
        "de": "Der Tokenizer dieses Modells enthält Regeln, die Studio lahmlegen könnten. Wähl unter Modelle ein anderes Modell für den Chat.",
    },
    "tokenizer_check.missing": {
        "en": "This model has no file tokenizer.json, so Studio cannot check its tokenizer. Choose another chat model under Models.",
        "de": "Diesem Modell fehlt die Datei tokenizer.json, darum kann Studio seinen Tokenizer nicht prüfen. Wähl unter Modelle ein anderes Modell für den Chat.",
    },
})


def _growth(part: str, rule: dict[str, Any]) -> float:
    """How many times longer a text can be behind this rule. Raises an error for a rule that is not known."""
    kind = rule["type"]
    if kind == "Replace" and part in ("normalizer", "decoder"):
        (form, old), = rule["pattern"].items()
        new = len(rule["content"])
        if form == "String" and old:
            return max(1, new / len(old))
        if form == "Regex" and part == "normalizer":
            return max(1, new) if _MATCHES_A_LETTER.fullmatch(old) else 1 + new
        raise ValueError(form)
    if kind == "Prepend" and part == "normalizer":
        return 1 + len(rule["prepend"])
    if kind == "Precompiled" and part == "normalizer":
        table = base64.b64decode(rule["precompiled_charsmap"])
        texts = table[4 + int.from_bytes(table[:4], "little"):]
        return max((len(t[0].decode("utf-8", errors="replace")) for t in re.finditer(rb"[^\0]+", texts)), default=1)
    if kind == "TemplateProcessing" and part == "post_processor":
        if max([len(rule["single"]), *(len(token["ids"]) for token in rule["special_tokens"].values())]) > PIECES:
            raise ValueError(kind)
        return max(1, sum("Sequence" in piece for piece in rule["single"]))
    if kind == "BPEDecoder" and part == "decoder" and rule["suffix"]:  # an empty one stands between all letters
        return 1
    return _LONGER[part][kind]


def _total(part: str, rule: Any) -> float:
    """The growth of all rules in one part of the file."""
    growth, waiting, seen = 1.0, [] if rule is None else [rule], 0
    while waiting:
        rule, seen = waiting.pop(), seen + 1
        allowed = (_INNER[part],) if rule["type"] == "Sequence" else _KEYS.get(rule["type"], ())
        if not rule.keys() <= {"type", *allowed}:
            raise ValueError(rule["type"])
        if rule["type"] == "Sequence":
            waiting.extend(rule[_INNER[part]])
        else:
            growth *= _growth(part, rule)
        if seen > RULES or growth > GROWTH:
            raise ValueError(part)
    return growth


def harmless(data: Any) -> bool:
    try:
        before = [_total(part, data.get(part)) for part in ("normalizer", "pre_tokenizer", "post_processor")]
        return before[0] * before[1] * before[2] <= GROWTH and _total("decoder", data.get("decoder")) <= DECODER_GROWTH
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """An object of the file. Of a name that stands in it twice, the library may take the other one."""
    found = dict(pairs)
    if len(found) < len(pairs):
        raise ValueError("a name stands there twice")
    return found


def check_tokenizer(folder: Path) -> None:
    """Raises RuntimeError if the model must not be loaded. Without the file the libraries make the same rules out of
    another one (tokenizer.model), which nobody has counted then."""
    path = Path(folder) / "tokenizer.json"
    try:
        good = path.stat().st_size <= FILE_BYTES and harmless(json.loads(path.read_bytes(), object_pairs_hook=_once))
    except FileNotFoundError:
        raise RuntimeError(msg("tokenizer_check.missing")) from None
    except (ValueError, RecursionError):
        good = False
    if not good:
        raise RuntimeError(msg("tokenizer_check.refused"))
