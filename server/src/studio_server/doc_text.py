"""Text from Word files of the years 1997 to 2003 (.doc), with the standard library only.

Such a file is a small file system (OLE) with the text in one stream and the tables about it in another. Read are the
main text, footnotes and text boxes, with headings, lists and tables as in office_text.py. Deleted and hidden text,
headers, comments, pictures and macros are left out. Nothing in the file is executed.
Format: [MS-DOC] and [MS-CFB]; the names of the numbers below are those of these documents.
"""

from __future__ import annotations

import bisect
import re
import struct
from collections.abc import Iterator

from .office_text import MAX_CHARS, MAX_TABLE_COLUMNS, OfficeError, _Full, _Lines

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FREE = 0xFFFFFFFA  # from here on a sector number is a mark
_PAGE = 512  # of the tables about letters and paragraphs
TITLE = 62  # number of the built-in style "Title"; 1 to 9 are the headings
# what a paragraph or a run of letters says about itself (sprm)
IN_TABLE, ROW_END, LIST, OUTLINE = 0x2416, 0x2417, 0x460B, 0x2640
DELETED, HIDDEN = 0x0800, 0x083C


class Locked(OfficeError):
    """The file has a password."""


class OldWord(OfficeError):
    """Word 95 or older, or another program behind the name .doc."""


class _Streams:
    """The streams of an OLE file."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        if data[:8] != OLE:
            raise OldWord("no OLE file")
        shift, mini_shift = struct.unpack_from("<2H", data, 0x1E)
        if shift not in (9, 12) or mini_shift != 6:
            raise OfficeError("damaged file")
        self.size, self.mini = 1 << shift, 1 << mini_shift
        first, _, self.cutoff, mini_fat, _, more, _ = struct.unpack_from("<7I", data, 0x30)
        tables = list(struct.unpack_from("<109I", data, 0x4C))
        for sector in self._chain_of(more):
            numbers = struct.unpack(f"<{self.size // 4}I", self._sector(sector))
            tables += numbers[:-1]
        self.fat: list[int] = []
        for sector in tables:
            if sector < _FREE and len(self.fat) * self.size <= len(data):  # more than there are sectors only in a file made to fill the memory
                self.fat += struct.unpack(f"<{self.size // 4}I", self._sector(sector))
        self.mini_fat = self._numbers(self._read(first=mini_fat)) if mini_fat < _FREE else []
        self.entries: dict[str, tuple[int, int]] = {}
        folder = self._read(first=first)
        root = (0, 0)
        for at in range(0, len(folder) - 127, 128):
            length, kind = struct.unpack_from("<HB", folder, at + 64)
            start, size = struct.unpack_from("<2I", folder, at + 116)
            if kind == 5:
                root = start, size
            elif kind == 2 and 2 <= length <= 64:
                self.entries.setdefault(folder[at:at + length - 2].decode("utf-16-le", "replace"), (start, size))
        self.small = self._read(first=root[0]) if root[1] else b""

    @staticmethod
    def _numbers(raw: bytes) -> list[int]:
        return list(struct.unpack(f"<{len(raw) // 4}I", raw[:len(raw) // 4 * 4]))

    def _sector(self, n: int) -> bytes:
        part = self.data[(n + 1) * self.size:(n + 2) * self.size]
        if not part:
            raise OfficeError("damaged file")
        return part.ljust(self.size, b"\0")

    def _chain_of(self, sector: int) -> Iterator[int]:
        """The further parts of the sector table: each ends with the number of the next one."""
        for _ in range(len(self.data) // self.size + 1):
            if sector >= _FREE:
                return
            yield sector
            sector = struct.unpack_from("<I", self._sector(sector), self.size - 4)[0]

    def _read(self, first: int, most: int | None = None) -> bytes:
        out: list[bytes] = []
        sector = first
        while sector < _FREE:
            if sector >= len(self.fat) or len(out) > len(self.fat):
                raise OfficeError("damaged file")
            out.append(self._sector(sector))
            sector = self.fat[sector]
        whole = b"".join(out)
        return whole if most is None else whole[:most]

    def stream(self, name: str) -> bytes:
        if name not in self.entries:
            raise OldWord("no Word file")
        first, size = self.entries[name]
        if size >= self.cutoff:
            return self._read(first, size)
        out: list[bytes] = []
        while first < _FREE:
            if first >= len(self.mini_fat) or len(out) > len(self.mini_fat):
                raise OfficeError("damaged file")
            out.append(self.small[first * self.mini:(first + 1) * self.mini])
            first = self.mini_fat[first]
        return b"".join(out)[:size]


def _says(raw: bytes) -> dict[int, int]:
    """The numbers in a list of properties (grpprl), as far as they are short."""
    out: dict[int, int] = {}
    at = 0
    while at + 2 < len(raw):
        sprm = raw[at] | raw[at + 1] << 8
        at += 2
        size = (1, 1, 2, 4, 2, 2, 0, 3)[sprm >> 13]
        if not size:
            if sprm == 0xD608:  # the one property with a long length
                size = (raw[at] | raw[at + 1] << 8) + 1 if at + 1 < len(raw) else 0
            else:
                size = raw[at] + 1
        elif size <= 2:
            out[sprm] = int.from_bytes(raw[at:at + size], "little")
        at += size
    return out


class _Word:
    def __init__(self, data: bytes) -> None:
        files = _Streams(data)
        self.main = files.stream("WordDocument")
        ident, version = struct.unpack_from("<2H", self.main, 0)
        flags = struct.unpack_from("<H", self.main, 0x0A)[0]
        if ident != 0xA5EC or version < 0xC1:
            raise OldWord("older than Word 97")
        if flags & 0x0100:
            raise Locked("encrypted")
        self.table = files.stream("1Table" if flags & 0x0200 else "0Table")
        self.lengths = struct.unpack_from("<8i", self.main, 0x4C)  # main text, footnotes, headers, macros, comments, endnotes, text boxes, …
        self.styles = self._styles()
        self.gone = self._gone()
        self.starts, self.paragraphs = self._paragraphs()

    def _part(self, at: int) -> bytes:
        """What the header places at `at` (fc and lcb) in the table stream."""
        start, size = struct.unpack_from("<2I", self.main, at)
        return self.table[start:start + size]

    def _styles(self) -> list[int]:
        """Number of a style in this file -> number of the built-in style."""
        raw = self._part(0xA2)
        out: list[int] = []
        if len(raw) < 2:
            return out
        at = 2 + int.from_bytes(raw[:2], "little")
        while at + 2 <= len(raw):
            size = int.from_bytes(raw[at:at + 2], "little")
            out.append(int.from_bytes(raw[at + 2:at + 4], "little") & 0x0FFF if size >= 2 else 0x0FFF)
            at += 2 + size + (size & 1)
        return out

    def _pages(self, at: int) -> Iterator[bytes]:
        raw = self._part(at)
        count = (len(raw) - 4) // 8
        seen: set[int] = set()
        for i in range(max(count, 0)):
            n = int.from_bytes(raw[(count + 1 + i) * 4:(count + 2 + i) * 4], "little") & 0x3FFFFF
            page = self.main[n * _PAGE:(n + 1) * _PAGE]
            if len(page) == _PAGE and n not in seen:
                seen.add(n)
                yield page

    def _gone(self) -> list[tuple[int, int]]:
        """Places (from, to) of deleted and hidden letters."""
        out: list[tuple[int, int]] = []
        for page in self._pages(0xFA):
            count = min(page[511], 101)
            places = struct.unpack_from(f"<{count + 1}I", page, 0)
            for i in range(count):
                at = page[(count + 1) * 4 + i] * 2
                if at:
                    says = _says(page[at + 1:at + 1 + page[at]])
                    if says.get(DELETED) == 1 or says.get(HIDDEN) == 1:
                        out.append((places[i], places[i + 1]))
        return sorted(out)

    def _paragraphs(self) -> tuple[list[int], list[tuple[int, dict[int, int]]]]:
        """(where each paragraph begins, (its built-in style, what it says about itself))."""
        found: dict[int, tuple[int, dict[int, int]]] = {}
        for page in self._pages(0x102):
            count = min(page[511], 29)
            places = struct.unpack_from(f"<{count + 1}I", page, 0)
            for i in range(count):
                at = page[(count + 1) * 4 + i * 13] * 2
                style, says = 0, {}
                if at and at < 510:
                    size = 2 * page[at] - 1
                    if not page[at]:
                        at += 1
                        size = 2 * page[at]
                    raw = page[at + 1:at + 1 + size]
                    style, says = int.from_bytes(raw[:2], "little"), _says(raw[2:])
                found[places[i]] = (self.styles[style] if style < len(self.styles) else 0x0FFF, says)
            found.setdefault(places[count], (0, {}))
        starts = sorted(found)
        return starts, [found[n] for n in starts]

    def pieces(self) -> Iterator[tuple[int, int, int, bool]]:
        """(from, to, place, one byte per letter) in the order of the text."""
        raw = self._part(0x1A2)
        at = 0
        while at < len(raw) and raw[at] == 1:
            at += 3 + int.from_bytes(raw[at + 1:at + 3], "little")
        if at + 5 > len(raw) or raw[at] != 2:
            raise OfficeError("damaged file")
        raw = raw[at + 5:at + 5 + int.from_bytes(raw[at + 1:at + 5], "little")]
        count = (len(raw) - 4) // 12
        for i in range(count):
            start, end = struct.unpack_from("<2i", raw, i * 4)
            place = struct.unpack_from("<I", raw, (count + 1) * 4 + i * 8 + 2)[0]
            small = bool(place & 0x40000000)
            place &= 0x3FFFFFFF
            if 0 <= start < end:
                yield start, end, place // 2 if small else place, small

    def text(self, start: int, end: int) -> Iterator[tuple[str, int, int]]:
        """(letters, place of the first one, bytes per letter) from `start` to `end`, without what is gone."""
        for first, last, place, small in self.pieces():
            wide = 1 if small else 2
            a, b = max(first, start), min(last, end)
            if a >= b:
                continue
            at, until = place + (a - first) * wide, place + (b - first) * wide
            i = max(bisect.bisect_right(self.gone, (at, 1 << 62)) - 1, 0)
            while at < until:
                while i < len(self.gone) and self.gone[i][1] <= at:
                    i += 1
                stop = until
                if i < len(self.gone) and self.gone[i][0] < until:
                    if self.gone[i][0] <= at:
                        at = min(self.gone[i][1], until)
                        continue
                    stop = self.gone[i][0]
                raw = self.main[at:stop]
                if not raw:
                    break
                yield raw.decode("cp1252" if small else "utf-16-le", "replace"), at, wide
                at = stop

    def paragraph(self, place: int) -> tuple[int, dict[int, int]]:
        i = bisect.bisect_right(self.starts, place) - 1
        return self.paragraphs[i] if i >= 0 else (0, {})


_MARK = re.compile("[\r\x07\x0c\x0e\x13\x14\x15]")
_SIGNS = str.maketrans({"\x0b": "\n", "\x1e": "-", "\x1f": None, "\xa0": " ", "\x01": None, "\x02": None, "\x03": None, "\x04": None, "\x05": None, "\x08": None})


def doc_text(data: bytes) -> str:
    try:
        word = _Word(data)
        out = _Lines()
        line: list[str] = []
        cells: list[str] = []
        fields: list[bool] = []  # of each open field: are we in its result already?
        table = False
        size = 0

        def take() -> str:
            words = "\n".join(" ".join(part.split()) for part in "".join(line).split("\n")).strip()
            line.clear()
            return words

        def ends(sign: str, place: int) -> None:
            nonlocal table
            style, says = word.paragraph(place)
            if sign == "\x07" or says.get(IN_TABLE):
                if says.get(ROW_END):
                    out.row(cells)
                    cells.clear()
                    line.clear()
                    table = True
                elif sign == "\x07" and len(cells) < MAX_TABLE_COLUMNS:
                    cells.append(take())
                else:
                    line.append(" ")
                return
            if table:
                out.add("")
                table = False
            if words := take():
                level = style if 1 <= style <= 9 else 1 if style == TITLE else says.get(OUTLINE, 9) + 1
                out.add(("#" * min(level, 6) + " " if level <= 9 else "- " if says.get(LIST) else "") + words)
                out.add("")

        body, notes, headers, macros, comments, more_notes, boxes, _ = (max(n, 0) for n in word.lengths)
        behind = body + notes + headers + macros + comments
        for start, end in ((0, body + notes), (behind, behind + more_notes + boxes)):
            for letters, place, wide in word.text(start, end):
                at = 0
                for mark in _MARK.finditer(letters):
                    if not fields or fields[-1]:
                        line.append(letters[at:mark.start()].translate(_SIGNS))
                    # the file counts an emoji as two letters
                    place += len(letters[at:mark.start()].encode("utf-16-le", "surrogatepass")) // 2 * wide
                    at = mark.end()
                    sign = mark[0]
                    if sign == "\x13":
                        fields.append(False)
                    elif sign == "\x14":
                        if fields:
                            fields[-1] = len(fields) < 2 or fields[-2]
                    elif sign == "\x15":
                        if fields:
                            fields.pop()
                    else:
                        ends(sign, place)
                    place += wide
                if not fields or fields[-1]:
                    line.append(letters[at:].translate(_SIGNS))
                size += len(letters)
                if size > 2 * MAX_CHARS:
                    raise _Full
            fields.clear()
            ends("\r", 0) if line and not cells else None
    except (struct.error, IndexError) as exc:
        raise OfficeError("damaged file") from exc
    except _Full:
        pass
    return "\n".join(out.lines)
