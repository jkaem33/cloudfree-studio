"""Text from RTF files (WordPad, TextEdit, old exports), with the standard library only.

RTF is text with commands (`\\par`, `\\b`) in groups (`{…}`). Only what people read is taken: headings, lists, tables
and footnotes come out as in office_text.py. Pictures, embedded objects, headers and footers, deleted and hidden text
and everything a group marks as unknown (`\\*`) are left out. Nothing in the file is executed.
"""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass, field, replace

from .office_text import MAX_CHARS, MAX_DEPTH, MAX_TABLE_COLUMNS, OfficeError, _Full, _Lines

_TOKEN = re.compile(r"\\(?:([a-zA-Z]{1,32})(-?\d{1,10})?[ ]?|'([0-9a-fA-F]{2})|([^a-zA-Z]))|([{}])|([\r\n\x00]+)|([^\\{}\r\n\x00]+)", re.DOTALL)
# groups that hold no text of the document
_LEFT_OUT = frozenset(
    "fonttbl colortbl stylesheet info pict object objdata header headerl headerr headerf footer footerl footerr footerf listtable "
    "listoverridetable revtbl rsidtbl generator themedata colorschememapping datastore latentstyles filetbl xmlnstbl fldinst annotation atnid "
    "atnauthor atndate atnicn atnref bkmkstart bkmkend sn sv ftnsep ftnsepc aftnsep aftnsepc tc xe rxe listtext pntext pnseclvl nonshppict "
    "private1 operator".split())
_WORDS = {"tab": "\t", "line": "\n", "softline": "\n", "emdash": "—", "endash": "–", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”",
          "bullet": "•", "emspace": " ", "enspace": " ", "qmspace": " ", "nestcell": " ", "nestrow": " "}
_SIGNS = {"~": " ", "_": "-", "{": "{", "}": "}", "\\": "\\", "\n": "\n\n", "\r": "\n\n"}
# \fcharset -> code page
_CHARSETS = {0: "cp1252", 128: "cp932", 129: "cp949", 134: "gbk", 136: "big5", 161: "cp1253", 162: "cp1254", 163: "cp1258", 177: "cp1255",
             178: "cp1256", 186: "cp1257", 204: "cp1251", 222: "cp874", 238: "cp1250"}
MAX_FONTS = 10_000


@dataclass
class _State:
    out: bool = True  # is text of this group part of the document?
    group: str = ""  # the destination, if one was named
    skip: int = 1  # \uc: so many characters after \u stand for it in old programs
    hidden: bool = False
    codec: str = ""
    in_table: bool = False
    level: int = 0
    note: bool = False
    line: list[str] = field(default_factory=list)


def rtf_text(data: bytes) -> str:
    text = data.decode("latin-1")
    if not text.lstrip("\ufeff \r\n\t").startswith("{\\rtf"):
        raise OfficeError("no RTF")
    out = _Lines()
    main: list[str] = []
    state = _State(line=main)
    stack: list[_State] = []
    cells: list[str] = []
    notes: list[str] = []
    fonts: dict[int, str] = {}
    codec = "cp1252"
    font = 0
    raw = bytearray()  # letters as numbers of the code page: some take two
    units: list[int] = []  # letters as UTF-16
    skipping = taken = 0
    bullet = star = table = False

    def flush() -> None:
        if raw:
            state.line.append(raw.decode(state.codec or codec, "replace"))
            raw.clear()
        if units:
            state.line.append(b"".join(u.to_bytes(2, "little") for u in units).decode("utf-16-le", "replace"))
            units.clear()

    def take(line: list[str]) -> str:
        words = "\n".join(" ".join(part.split()) for part in "".join(line).split("\n")).strip()
        line.clear()
        return words

    def paragraph() -> None:
        nonlocal bullet, table
        if state.in_table or state.note or cells:
            state.line.append(" ")
            return
        if words := take(main):
            if table:
                out.add("")
                table = False
            out.add(("#" * state.level + " " if state.level else "- " if bullet else "") + words)
            out.add("")
        bullet = False

    pos, end = 0, len(text)
    try:
        while pos < end and taken <= 2 * MAX_CHARS:  # a paragraph can be endless
            token = _TOKEN.match(text, pos)
            if token is None:  # a lone backslash at the end
                break
            pos = token.end()
            word, number, code, sign, brace, _breaks, plain = token.groups()
            if brace == "{":
                flush()
                stack.append(replace(state))
                if len(stack) > MAX_DEPTH:
                    raise OfficeError("nested too deeply")
                star, skipping = False, 0
            elif brace == "}":
                flush()
                if state.note and stack and not stack[-1].note:
                    if words := take(state.line):
                        notes.append(words)
                if not stack:
                    break
                state = stack.pop()
                star, skipping = False, 0
            elif word:
                value = int(number) if number else None
                if word == "bin":  # so many bytes of a picture
                    pos += max(value or 0, 0)
                elif word == "u" and value is not None:
                    if raw:
                        flush()
                    if state.out and not state.hidden:
                        units.append(value & 0xFFFF)
                    skipping = state.skip
                    continue
                skipping = 0
                if state.group == "fonttbl" and not star:
                    if word == "f" and value is not None:
                        font = value
                    elif word == "fcharset" and len(fonts) < MAX_FONTS:
                        fonts[font] = _CHARSETS.get(value or 0, "")
                    continue
                if star or word in _LEFT_OUT:
                    if word in ("listtext", "pntext") and state.out:
                        bullet = True
                    known = word in ("shpinst", "footnote")  # a text box; LibreOffice marks a footnote so
                    if not known:
                        state.out, state.group = False, word
                    star = False
                    if not known:
                        continue
                if word == "ansicpg":
                    try:
                        codec = codecs.lookup(f"cp{value}").name if value else codec
                    except LookupError:
                        pass
                elif word == "uc":
                    state.skip = min(max(value or 0, 0), 32)
                elif not state.out:
                    continue
                elif word == "f":
                    flush()
                    state.codec = fonts.get(value or 0, "")
                elif word in ("v", "deleted"):
                    flush()
                    state.hidden = value != 0
                elif word == "plain":
                    flush()
                    state.hidden = False
                elif word == "pard":
                    state.in_table, state.level = False, 0
                elif word == "intbl":
                    state.in_table = True
                elif word == "outlinelevel":
                    state.level = min(value or 0, 5) + 1 if (value or 0) < 9 else 0
                elif word == "footnote":
                    flush()
                    state.note, state.line = True, []
                elif word in ("par", "sect", "page", "column"):
                    flush()
                    paragraph()
                elif word == "cell":
                    flush()
                    if len(cells) < MAX_TABLE_COLUMNS:
                        cells.append(take(state.line))
                elif word == "row":
                    flush()
                    out.row(cells)
                    cells.clear()
                    table = True
                elif word in _WORDS and not state.hidden:
                    flush()
                    state.line.append(_WORDS[word])
            elif code or sign:
                if skipping:
                    skipping -= 1
                elif sign == "*":
                    star = True
                elif state.out and not state.hidden:
                    if code:
                        if units:
                            flush()
                        raw.append(int(code, 16))
                    elif sign in "\r\n":
                        flush()
                        paragraph()
                    elif sign in _SIGNS:
                        flush()
                        state.line.append(_SIGNS[sign])
            elif plain:
                star = False
                if skipping:
                    drop = min(skipping, len(plain))
                    skipping -= drop
                    plain = plain[drop:]
                if plain and state.out and not state.hidden:
                    flush()
                    taken += len(plain)
                    # letters beyond ASCII are not allowed, but some programs write them
                    state.line.append(plain if plain.isascii() else plain.encode("latin-1").decode(state.codec or codec, "replace"))
        flush()
        if cells:
            out.row(cells)
            cells.clear()
        state.in_table = False
        paragraph()
        for note in notes:
            out.add(note)
            out.add("")
    except _Full:
        pass
    return "\n".join(out.lines)
