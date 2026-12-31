"""How the text files of a person are read: one rule for the chat, the knowledge, the agent, skills and the terminal.

UTF-8 with or without a mark at the start, UTF-16 with one ("Unicode" of the old Windows Editor and of Excel), else
Windows-1252, which older Windows programs and the CSV files of Excel use. That last one is a guess: no file says so,
and almost any bytes make some text. Whoever shows or changes such a file says so (`GUESSED`).

The page does the same in web/src/lib/textFile.ts.
"""

from __future__ import annotations

import codecs

GUESSED = "cp1252"
MARKS = {"utf-8-sig": codecs.BOM_UTF8, "utf-16-le": codecs.BOM_UTF16_LE, "utf-16-be": codecs.BOM_UTF16_BE}


def decode(data: bytes) -> tuple[str, str]:
    """(text without its mark, encoding). ValueError: no text in UTF-16, though its mark says so.

    A byte that Windows-1252 does not know becomes "\\ufffd"."""
    for encoding, mark in MARKS.items():
        if data.startswith(mark):
            body = data[len(mark):]
            if encoding != "utf-8-sig":
                return body.decode(encoding), encoding
            try:
                return body.decode("utf-8"), encoding
            except UnicodeDecodeError:  # a program added lines in another encoding
                return body.decode(GUESSED, "replace"), GUESSED
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode(GUESSED, "replace"), GUESSED


def encode(text: str, encoding: str) -> bytes:
    """The bytes of a file with its mark. UnicodeEncodeError: this encoding has no such character."""
    return MARKS.get(encoding, b"") + text.encode("utf-8" if encoding == "utf-8-sig" else encoding)
