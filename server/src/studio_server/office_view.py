"""An Excel file as the person sees it in Excel: cells with their look, for the document panel.

`sheets()` gives plain data for the interface, never HTML or CSS: colours are always "#rrggbb",
everything else is a number or a word from a fixed set. `sheets_isolated()` does the same in a
separate process with a time limit. The limits for unpacking and the XML rules are those of
office_text.py. Formulas are not calculated: a cell shows the value Excel saved for it, in its
number format, with the separators and month names of the interface language.

Result: {"sheets": [...], "styles": [...], "truncated": bool, "omitted": [...]}: which of
"charts", "images" and "conditional" (conditional formatting) the file has and the result leaves out.
A sheet has "name", "columns" (width in px of each visible column), "rows", "truncated" and
"gridlines". A row has "n" (its number in Excel), "height" (px or null) and "cells": "c" counts the
visible columns from 0, "text", "s" is an index into "styles" or null, "cs"/"rs" count visible
columns and rows of a merged cell. Empty rows are left out, so a gap in "n" is an empty row, unless
"hidden_rows" ([[first, last], ...], only if there are any) names it. "hidden_columns" (numbers from 0
as in the file, only if there are any) is there to letter the columns correctly.
A style without a key has Excel's default (11 pt, black, bottom, left; numbers carry "align").
The look of "Format as table" is part of the styles of its cells.

Not shown and not named: several fonts in one cell, rotated text.
"""

from __future__ import annotations

import asyncio
import colorsys
import json
import logging
import math
import operator
import re
import sys
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Context, Decimal
from functools import lru_cache
from typing import Any, NamedTuple

from . import documents, i18n, platform_support
from .i18n import msg
from .office_text import MAX_CELL_CHARS, MAX_CHARS, Archive, OfficeError, _column, _shared_strings, _time_kind

log = logging.getLogger("studio.documents")

MAX_SHEETS = 200
MAX_ROWS = 5_000
MAX_COLUMNS = 200
MAX_CELLS = 100_000
MAX_FORMATS = 65_536  # Excel's own limit for cell formats, fonts, fills and borders
EMPTY_ROWS = 200  # of a table below the last row with content; it can reach down to the end of the sheet
VIEW_TIMEOUT = 60.0
TOO_WIDE = "########"  # what Excel shows for a date it cannot show

# what Excel shows in a cell in its German version
i18n.register({f"office_view.{en}": {"en": en, "de": de} for en, de in {
    "TRUE": "WAHR", "FALSE": "FALSCH", "#REF!": "#BEZUG!", "#VALUE!": "#WERT!", "#NUM!": "#ZAHL!", "#N/A": "#NV",
}.items()})


# ---- Number formats ----------------------------------------------------------------------------
_ACCOUNTING = '_({0}* #,##0{1}_);_({0}* (#,##0{1});_({0}* "-"{2}_);_(@_)'
_BUILTIN = {
    1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 5: '"$"#,##0_);("$"#,##0)', 6: '"$"#,##0_);[Red]("$"#,##0)',
    7: '"$"#,##0.00_);("$"#,##0.00)', 8: '"$"#,##0.00_);[Red]("$"#,##0.00)', 9: "0%", 10: "0.00%", 11: "0.00E+00",
    12: "# ?/?", 13: "# ??/??", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm AM/PM", 19: "h:mm:ss AM/PM",
    20: "h:mm", 21: "h:mm:ss", 37: "#,##0_);(#,##0)", 38: "#,##0_);[Red](#,##0)", 39: "#,##0.00_);(#,##0.00)",
    40: "#,##0.00_);[Red](#,##0.00)", 41: _ACCOUNTING.format("", "", ""), 42: _ACCOUNTING.format('"$"', "", ""),
    43: _ACCOUNTING.format("", ".00", "??"), 44: _ACCOUNTING.format('"$"', ".00", "??"),
    45: "mm:ss", 46: "[h]:mm:ss", 47: "mm:ss.0", 48: "##0.0E+0", 49: "@",
}
# these follow the system language in Excel; 27-36 and 50-58 are East Asian dates
_SHORT_DATE = {"en": "m/d/yyyy", "de": "dd.mm.yyyy"}
_BUILTIN_LANG = {
    lang: {**_BUILTIN, **dict.fromkeys((14, *range(27, 37), *range(50, 59)), _SHORT_DATE[lang]), **extra}
    for lang, extra in {
        "en": {22: "m/d/yyyy h:mm"},
        "de": {15: "dd. mmm yy", 16: "dd. mmm", 17: "mmm yy", 20: "hh:mm", 21: "hh:mm:ss", 22: "dd.mm.yyyy hh:mm"},
    }.items()
}
_LONG_DATE = {"en": "dddd, mmmm d, yyyy", "de": "dddd, d. mmmm yyyy"}
_LONG_TIME = {"en": "h:mm:ss AM/PM", "de": "hh:mm:ss"}

_COLOURS = {"black": 8, "white": 9, "red": 10, "green": 11, "blue": 12, "yellow": 13, "magenta": 14, "cyan": 15}
_COMPARE = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "=": operator.eq, "<>": operator.ne}
_QUOTED = r'"[^"]*"?|\\.|[_*].|\[[^\]]*\]'
_SPLIT = re.compile(_QUOTED + "|.", re.S)
_DATE_TOKEN = re.compile(_QUOTED + r"|am/pm|a/p|y+|m+|d+|h+|s+|\.0+|.", re.I | re.S)
_NUMBER_TOKEN = re.compile(_QUOTED + r"|general|e[+-]|.", re.I | re.S)


class _Section(NamedTuple):
    tokens: list[tuple[str, str]]  # ("text", shown as it is) or ("code", lower case)
    kind: str  # "date", "duration" or ""
    colour: int | None
    compare: str
    limit: float
    lang: str | None  # of month names, [$-407]


@lru_cache(maxsize=1024)
def _sections(code: str) -> list[_Section]:
    parts = [""]
    for token in _SPLIT.findall(code[:255]):
        if token == ";":
            parts.append("")
        else:
            parts[-1] += token
    return [_section(part) for part in parts[:4]]


def _section(part: str) -> _Section:
    # without padding first: the D and M in "_D_M" are widths, not a day and a month
    kind = _time_kind(re.sub(r'"[^"]*"?|\\.|[_*].', "", part))
    tokens: list[tuple[str, str]] = []
    colour, compare, limit, lang = None, "", 0.0, None
    for token in (_DATE_TOKEN if kind else _NUMBER_TOKEN).findall(part):
        inner = token[1:-1]
        if token[0] == '"':
            tokens.append(("text", token.strip('"')))
        elif len(token) == 2 and token[0] == "\\":
            tokens.append(("text", token[1]))
        elif len(token) == 2 and token[0] in "_*":  # room as wide as a character, or filled with it
            tokens.append(("text", " "))
        elif token == "[":  # one that is never closed
            tokens.append(("text", token))
        elif token[0] != "[":
            tokens.append(("code", token.lower()))
        elif inner[:1] == "$":
            symbol, _, locale = inner[1:].partition("-")
            tokens.append(("text", symbol))
            lang = i18n.normalize(locale)
            if re.fullmatch(r"[0-9a-fA-F]{3,8}", locale):
                lang = {7: "de", 9: "en"}.get(int(locale, 16) & 0x3FF)
        elif re.fullmatch(r"h+|m+|s+", inner, re.I):
            tokens.append(("code", token.lower()))
        elif match := re.fullmatch(r"(<=|>=|<>|<|>|=)\s*(-?[0-9]+(?:\.[0-9]+)?)", inner):
            compare, limit = match[1], float(match[2])
        elif inner.lower() in _COLOURS:
            colour = _COLOURS[inner.lower()]
        elif (match := re.fullmatch(r"color\s*([0-9]{1,2})", inner, re.I)) and 1 <= int(match[1]) <= 56:
            colour = int(match[1]) + 7
    return _Section(tokens, kind, colour, compare, limit, lang)


def _round(value: Decimal, digits: int) -> str:
    return f"{value.quantize(Decimal(1).scaleb(-digits), context=Context(prec=1000, rounding=ROUND_HALF_UP)):f}"


def _general(value: Decimal, point: str) -> str:
    """At most 11 characters, as in a cell of normal width."""
    if value == 0:
        return "0"
    if Decimal("0.0001") <= value < 10**11:
        text = _round(value, max(0, 10 - len(str(int(value)))))
        text = text.rstrip("0").rstrip(".") if "." in text else text
    else:
        mantissa, _, exponent = f"{value:.5E}".partition("E")
        text = f"{mantissa.rstrip('0').rstrip('.')}E{exponent[0]}{int(exponent[1:]):02}"
    return text.replace(".", point)


def _number_text(tokens: list[tuple[str, str]], value: Decimal, lang: str) -> str:
    point, comma = (",", ".") if lang == "de" else (".", ",")
    codes = {i: text for i, (kind, text) in enumerate(tokens) if kind == "code"}
    slots = [i for i, text in codes.items() if text in ("0", "#", "?")]
    if slots and "/" in codes.values():  # fractions
        return _general(value, point)
    dot = next((i for i, text in codes.items() if text == "."), len(tokens))
    power = next((i for i, text in codes.items() if text in ("e+", "e-")), len(tokens))
    whole_slots = [i for i in slots if i < min(dot, power)]
    part_slots = [i for i in slots if dot < i < power]
    commas = [i for i, text in codes.items() if text == "," and slots and i > slots[0]]
    grouped = any(whole_slots and i < whole_slots[-1] for i in commas)
    scale = sum(1 for i in commas if not whole_slots or i > whole_slots[-1])
    value = value.scaleb(2 * list(codes.values()).count("%") - 3 * scale)
    exponent = 0
    if power < len(tokens) and value:
        step = max(1, len(whole_slots))
        exponent = value.adjusted() // step * step
        if len(_round(value.scaleb(-exponent), len(part_slots)).partition(".")[0]) > step:
            exponent += step  # 9.99 rounds up to 10
        value = value.scaleb(-exponent)
    whole, _, part = _round(value, len(part_slots)).partition(".")
    digits = [] if whole == "0" else list(whole)

    shown: dict[int, str] = {}
    count = 0
    for i in reversed(whole_slots):
        text = ""
        while True:
            digit = digits.pop() if digits else {"0": "0", "?": " ", "#": ""}[codes[i]]
            if digit.isdigit():
                text = digit + (comma if grouped and count and count % 3 == 0 else "") + text
                count += 1
            else:
                text = digit + text
            if i != whole_slots[0] or not digits:  # the first place takes all digits that are left
                break
        shown[i] = text
    for n, i in enumerate(part_slots):
        shown[i] = part[n] if codes[i] == "0" or part[n:].strip("0") else " " if codes[i] == "?" else ""
    power_slots = [i for i in slots if i > power]
    for i in power_slots:
        shown[i] = str(abs(exponent)).zfill(len(power_slots)) if i == power_slots[0] else ""

    out = []
    for i, (kind, text) in enumerate(tokens):
        if kind == "text":
            out.append(text)
        elif i in shown:
            out.append(shown[i])
        elif text == "general":
            out.append(_general(value, point))
        elif i == dot:
            out.append(("" if whole_slots else "".join(digits)) + point)
        elif i == power:
            out.append("E" + ("-" if exponent < 0 else text[1].replace("-", "")))
        elif text != "," or not slots:
            out.append(text)
    return "".join(out)


def _date_text(section: _Section, value: float, lang: str, date1904: bool) -> str:
    codes = [(i, text) for i, (kind, text) in enumerate(section.tokens) if kind == "code"]
    fraction = max((len(text) - 1 for _, text in codes if text.startswith(".0")), default=0)
    ticks = int(_round(Decimal(repr(abs(value))) * 86_400 * 10**fraction, 0))
    seconds, ticks = divmod(ticks, 10**fraction)
    days, clock = divmod(seconds, 86_400)
    if days > 2_958_465 or (value < 0 and section.kind != "duration"):
        return TOO_WIDE
    if date1904:
        moment = datetime(1904, 1, 1) + timedelta(days=min(days, 2_957_003))
    else:  # Excel counts a 29 February 1900 that never was
        moment = datetime(1899, 12, 31 if days < 60 else 30) + timedelta(days=days)
    year, month, day = (moment.year, moment.month, moment.day) if days or date1904 else (1900, 1, 0)
    hour, minute, second = clock // 3600, clock // 60 % 60, clock % 60
    names = section.lang or lang
    month_name = i18n._MONTHS[names][month - 1]
    half_day = any(text in ("am/pm", "a/p") for _, text in codes)
    units = [(i, text) for i, text in codes if text.lstrip("[")[0] in "ymdhs"]
    minutes = {i for n, (i, text) in enumerate(units) if text in ("m", "mm") and (
        (n and "h" in units[n - 1][1]) or (n + 1 < len(units) and "s" in units[n + 1][1]))}

    out = []
    for i, (kind, text) in enumerate(section.tokens):
        unit, size = text.strip("[]")[:1], len(text.strip("[]"))
        if kind == "text":
            out.append(text)
        elif text in ("am/pm", "a/p"):
            out.append(("PM" if hour >= 12 else "AM")[: 2 if text == "am/pm" else 1])
        elif text.startswith(".0"):
            out.append(("," if lang == "de" else ".") + str(ticks).zfill(fraction)[: len(text) - 1])
        elif text.startswith("["):
            out.append(str(seconds // {"h": 3600, "m": 60, "s": 1}[unit]).zfill(size))
        elif unit == "y":
            out.append(str(year) if size > 2 else f"{year % 100:02}")
        elif i in minutes:
            out.append(str(minute).zfill(min(size, 2)))
        elif unit == "m":
            short = "Mrz" if month_name == "März" else month_name[:3]
            out.append(str(month).zfill(size) if size < 3 else {3: short, 5: month_name[0]}.get(size, month_name))
        elif unit == "d":
            name = i18n.weekday_name(moment, names)
            out.append(str(day).zfill(size) if size < 3 else name if size > 3 else name[: 2 if names == "de" else 3])
        elif unit == "h":
            out.append(str((hour % 12 or 12) if half_day else hour).zfill(min(size, 2)))
        elif unit == "s":
            out.append(str(second).zfill(min(size, 2)))
        else:
            out.append("." if text == "/" and names == "de" else text)  # "/" stands for the separator of the language
    return "".join(out)


def format_number(value: float, code: str, lang: str, date1904: bool = False) -> tuple[str, int | None]:
    """A number as Excel shows it, and the colour (palette index) its format gives it."""
    if re.match(r"\[\$-(F800|x-sysdate)\]", code, re.I):
        code = _LONG_DATE[lang]
    elif re.match(r"\[\$-(F400|x-systime)\]", code, re.I):
        code = _LONG_TIME[lang]
    sections = [s for s in _sections(code)[:3] if ("code", "@") not in s.tokens]
    unsigned = value < 0
    if not sections:
        section, unsigned = _sections("General")[0], False
    elif any(s.compare for s in sections):
        section = next((s for s in sections if not s.compare or _COMPARE[s.compare](value, s.limit)), None)
        if section is None:
            return TOO_WIDE, None
        unsigned = section.compare in ("<", "<=") and section.limit <= 0
    elif len(sections) == 1:
        section, unsigned = sections[0], False
    else:
        section = sections[1] if value < 0 else sections[2] if value == 0 and len(sections) > 2 else sections[0]
    if section.kind:
        # Excel shows no negative time; the length of it says more than ########
        text = _date_text(section, value, lang, date1904)
    else:
        # 0.1 + 0.2 is stored as 0.30000000000000004; Excel keeps 15 digits
        text = _number_text(section.tokens, Decimal(f"{abs(value):.15g}"), lang)
    text = text.strip()
    return ("-" + text if value < 0 and not unsigned and text and text != TOO_WIDE else text), section.colour


def format_text(text: str, code: str) -> str:
    """Text in a cell whose format says something about text ("@" with words around it)."""
    sections = _sections(code)
    section = sections[-1]
    if len(sections) < 4 and ("code", "@") not in section.tokens:
        return text
    return "".join(text if token == ("code", "@") else token[1] for token in section.tokens)


# ---- Colours and cell styles -------------------------------------------------------------------
_PALETTE = ("000000 ffffff ff0000 00ff00 0000ff ffff00 ff00ff 00ffff " * 2 + (
    "800000 008000 000080 808000 800080 008080 c0c0c0 808080 9999ff 993366 ffffcc ccffff 660066 ff8080 0066cc ccccff "
    "000080 ff00ff ffff00 00ffff 800080 800000 008080 0000ff 00ccff ccffff ccffcc ffff99 99ccff ff99cc cc99ff ffcc99 "
    "3366ff 33cccc 99cc00 ffcc00 ff9900 ff6600 666699 969696 003366 339966 003300 333300 993300 993366 333399 333333")).split()
# lt1, dk1, lt2, dk2, accent1-6, links: the order in which cells count them, which is not that of the file
_THEME_ORDER = ("lt1", "dk1", "lt2", "dk2", *(f"accent{n}" for n in range(1, 7)), "hlink", "folHlink")
_THEME = "ffffff 000000 e7e6e6 44546a 4472c4 ed7d31 a5a5a5 ffc000 5b9bd5 70ad47 0563c1 954f72".split()
_LINES = {
    "thin": (1, "solid"), "hair": (1, "dotted"), "dotted": (1, "dotted"), "dashed": (1, "dashed"),
    "dashDot": (1, "dashed"), "dashDotDot": (1, "dashed"), "medium": (2, "solid"), "mediumDashed": (2, "dashed"),
    "mediumDashDot": (2, "dashed"), "mediumDashDotDot": (2, "dashed"), "slantDashDot": (2, "dashed"),
    "thick": (3, "solid"), "double": (3, "double"),
}
_SIDES = {"left": "l", "right": "r", "top": "t", "bottom": "b", "start": "l", "end": "r"}
_INSIDE = {"horizontal": "h", "vertical": "v"}  # lines between the cells of a table
_ALIGN = {"left": "left", "center": "center", "right": "right", "centerContinuous": "center", "justify": "left",
          "distributed": "center", "fill": "left"}
_VALIGN = {"top": "top", "center": "middle", "bottom": "bottom", "justify": "top", "distributed": "middle"}
_FONT = {"b": "bold", "i": "italic", "u": "underline", "strike": "strike"}
_PARTS = {"numFmts", "fonts", "fills", "borders", "cellStyleXfs", "cellXfs", "cellStyles", "dxfs", "tableStyles", "colors",
          "extLst"}


def _int(value: str | None, default: int = 0) -> int:
    return int(value) if value and re.fullmatch(r"-?[0-9]{1,9}", value) else default


def _float(value: str | None, low: float, high: float) -> float | None:
    try:
        number = float(value or "")
    except ValueError:
        return None
    return min(max(number, low), high) if math.isfinite(number) else None


def _on(value: str | None) -> bool:
    return value in ("1", "true")


def _hex(value: str) -> str | None:
    return value[-6:].lower() if re.fullmatch(r"(?:[0-9a-fA-F]{2})?[0-9a-fA-F]{6}", value) else None


def _theme(archive: Archive, part: str) -> list[str]:
    colours = dict(zip(_THEME_ORDER, _THEME))
    name = ""

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal name
        if tag in colours:
            name = tag
        elif name and tag in ("srgbClr", "sysClr"):
            colours[name] = _hex(attrs.get("lastClr") or attrs.get("val", "")) or colours[name]

    def end(tag: str) -> None:
        nonlocal name
        if tag == name:
            name = ""

    archive.parse(part, start, end)
    return [colours[key] for key in _THEME_ORDER]


def _paints(look: dict[str, Any]) -> bool:
    return "fill" in look or "border" in look


def _contrast(*colours: str) -> float:
    """Of two "#rrggbb", as WCAG counts it: 1 to 21."""
    dark, light = sorted(sum(part * ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else part * c / 12.92 for part, c in zip(
        (0.2126, 0.7152, 0.0722), (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)))) for colour in colours)
    return (light + 0.05) / (dark + 0.05)


class _Styles:
    """The cell formats of a workbook, and the list of those that are used."""

    def __init__(self, archive: Archive, parts: dict[str, str], lang: str) -> None:
        self.codes = dict(_BUILTIN_LANG[lang])
        self.theme = _theme(archive, parts.get("theme", ""))
        self.fonts: list[dict] = []
        self.fills: list[dict] = []
        self.borders: list[dict] = []
        self.formats: list[dict] = []
        self.dxfs: list[dict] = []  # looks for the parts of a table style: font, fill, border
        self.table_styles: dict[str, dict[str, tuple[int, int]]] = {}  # name -> part -> (dxf, rows or columns in a stripe)
        self.table_looks: list[dict] = []
        self.used: list[dict] = []
        self._looks: dict[int, dict] = {}
        self._index: dict[Any, int | None] = {}
        self._table_styles: dict[str, dict[str, dict]] = {}
        self._table_index: dict[Any, int | None] = {}
        palette: list[str] = []
        table_style: dict[str, tuple[int, int]] = {}
        item: dict = {}  # the font, fill, border or cell format that is being read
        dxf: dict[str, dict] = {}
        part = kind = side = ""

        def add(items: list[dict]) -> dict:
            new: dict = {}
            if len(items) < MAX_FORMATS:
                items.append(new)
            return new

        def start(tag: str, attrs: dict[str, str]) -> None:
            nonlocal part, kind, side, item, dxf, table_style
            if tag in _PARTS:
                part = kind = tag
            elif part == "dxfs" and tag == "dxf":
                dxf = add(self.dxfs)
            elif part == "dxfs" and tag in ("font", "fill", "border"):
                kind = tag + "s"
                item = dxf[tag] = {}
            elif part == "numFmts" and tag == "numFmt":
                self.codes[_int(attrs.get("numFmtId"))] = attrs.get("formatCode") or "General"
            elif kind == "fonts":
                if tag == "font":
                    item = add(self.fonts)
                elif tag in _FONT and attrs.get("val") not in ("0", "false", "none"):
                    item[_FONT[tag]] = True
                elif tag in ("sz", "color"):
                    item[tag] = attrs
            elif kind == "fills":
                if tag == "fill":
                    item = add(self.fills)
                elif tag == "patternFill":
                    # of a pattern only the ground colour is shown; in a dxf that is also where a solid fill has its colour
                    solid = "bgColor" if part == "dxfs" else "fgColor"
                    item["from"] = {"solid": solid, "none": ""}.get(
                        attrs.get("patternType", "solid" if part == "dxfs" else "none"), "bgColor")
                elif tag == item.get("from", "color"):  # a gradient shows its first colour
                    item.setdefault("color", attrs)
            elif kind == "borders":
                if tag == "border":
                    item = add(self.borders)
                elif tag == "color":
                    item.get(side, {})["color"] = attrs
                else:
                    side = _SIDES.get(tag) or (_INSIDE.get(tag, "") if part == "dxfs" else "")
                    if side and attrs.get("style") in _LINES:
                        item[side] = {"line": _LINES[attrs["style"]]}
            elif part == "cellXfs":
                if tag == "xf":
                    item = add(self.formats)
                    item.update(attrs)
                elif tag == "alignment":
                    item.update(attrs)
            elif part == "tableStyles":
                if tag == "tableStyle":
                    table_style = self.table_styles[attrs.get("name", "")] = {}
                elif tag == "tableStyleElement":
                    table_style[attrs.get("type", "")] = _int(attrs.get("dxfId"), -1), min(max(_int(attrs.get("size"), 1), 1), 9)
            elif part == "colors" and tag == "rgbColor" and len(palette) < 64:
                palette.append(_hex(attrs.get("rgb", "")) or _PALETTE[len(palette)])

        archive.parse(parts.get("styles", ""), start)
        self.palette = palette + _PALETTE[len(palette):]

    def colour(self, attrs: dict[str, str] | None) -> str | None:
        """None for "automatic" and for what is no colour."""
        attrs = attrs or {}
        if "rgb" in attrs:
            colour = _hex(attrs["rgb"])
        else:
            colours, key = (self.theme, "theme") if "theme" in attrs else (self.palette, "indexed")
            number = _int(attrs.get(key), -1)
            colour = colours[number] if 0 <= number < len(colours) else None
        tint = _float(attrs.get("tint"), -1, 1)
        if colour and tint:
            hue, light, full = colorsys.rgb_to_hls(*(int(colour[i:i + 2], 16) / 255 for i in (0, 2, 4)))
            light = light * (1 + tint) if tint < 0 else light * (1 - tint) + tint
            colour = "".join(f"{round(min(max(c, 0), 1) * 255):02x}" for c in colorsys.hls_to_rgb(hue, light, full))
        return f"#{colour}" if colour else None

    def look(self, number: int) -> dict[str, Any]:
        """One cell format as a style of the result."""
        if number in self._looks:
            return self._looks[number]

        def item(items: list[dict], key: str) -> dict:
            index = _int(cell.get(key))
            return items[index] if 0 <= index < len(items) else {}

        cell = self.formats[number] if 0 <= number < len(self.formats) else {}
        style = self._look(item(self.fonts, "fontId"), item(self.fills, "fillId"), item(self.borders, "borderId"))
        if cell.get("horizontal") in _ALIGN:
            style["align"] = _ALIGN[cell["horizontal"]]
        if cell.get("vertical") in _VALIGN:
            style["valign"] = _VALIGN[cell["vertical"]]
        if _on(cell.get("wrapText")):
            style["wrap"] = True
        if (indent := _int(cell.get("indent"))) > 0:
            style["indent"] = min(indent, 250)
        self._looks[number] = style
        return style

    def _look(self, font: dict, fill: dict, border: dict) -> dict[str, Any]:
        style: dict[str, Any] = {key: True for key in _FONT.values() if key in font}
        if colour := self.colour(font.get("color")):
            style["color"] = colour
        if colour := self.colour(fill.get("color")):
            style["fill"] = colour
        size = _float(font.get("sz", {}).get("val"), 1, 409)
        if size and size != 11:
            style["size"] = round(size, 1)
        if border:
            style["border"] = {side: {"w": line["line"][0], "style": line["line"][1],
                                      "color": self.colour(line.get("color")) or "#000000"} for side, line in border.items()}
        return style

    def painted(self, number: int) -> bool:
        """Whether an empty cell with this format can be seen."""
        return _paints(self.look(number))

    def code(self, number: int) -> str:
        cell = self.formats[number] if 0 <= number < len(self.formats) else {}
        return self.codes.get(_int(cell.get("numFmtId")), "General")

    def use(self, cell: _Cell, right: int | None = None, bottom: int | None = None) -> int | None:
        """Index into the styles of the result; `right` and `bottom`: the cell formats at the end of a merged cell."""
        key = (cell.format, cell.align, cell.colour, cell.table, right, bottom)
        if key not in self._index:
            style = dict(self.look(cell.format))
            if cell.table is not None:
                style = self.over(style, self.table_looks[cell.table])
            if cell.align:
                style.setdefault("align", cell.align)
            if cell.colour is not None:
                style["color"] = "#" + self.palette[cell.colour]
            if right is not None or bottom is not None:
                border = {side: line for side, line in style.get("border", {}).items() if side in "tl"}
                for side, number in (("r", right), ("b", bottom)):
                    if number is not None and side in self.look(number).get("border", {}):
                        border[side] = self.look(number)["border"][side]
                style.pop("border", None)
                if border:
                    style["border"] = border
            if style.get("color") == "#000000":
                del style["color"]
            text = json.dumps(style, sort_keys=True)
            if style and text not in self._index:
                self._index[text] = len(self.used)
                self.used.append(style)
            self._index[key] = self._index.get(text)
        return self._index[key]

    def over(self, own: dict[str, Any], table: dict[str, Any]) -> dict[str, Any]:
        """A cell in a table: what it has of its own wins. The colour of the default format is not its own."""
        style = {**table, **own}
        ink = table.get("color")
        if ink and own.get("color", "#000000") == self.look(0).get("color", "#000000") and (
                "fill" not in own or _contrast(ink, own["fill"]) >= 3):  # white of a header on a light fill of the cell's own
            style["color"] = ink
        if border := {**table.get("border", {}), **own.get("border", {})}:
            style["border"] = border
        return style

    def table_style(self, name: str) -> dict[str, dict]:
        """The parts of a table style and their looks; "h" and "v" in a border are the lines inside the part."""
        if name not in self._table_styles:
            parts = {part: self.dxfs[dxf] for part, (dxf, _) in self.table_styles.get(name, {}).items() if 0 <= dxf < len(self.dxfs)}
            self._table_styles[name] = {part: self._look(*(look.get(key, {}) for key in ("font", "fill", "border")))
                                        for part, look in (parts or _preset(name)).items()}
        return self._table_styles[name]

    def table_look(self, name: str, rows: tuple[_Kind, _Kind, _Kind], columns: tuple[_Kind, _Kind, _Kind]) -> int | None:
        """Index into `table_looks` for a cell. `rows`: the parts that the row above, its own and the one below belong to
        (None outside the table), `columns` the same from left to right."""
        key = name, rows, columns
        if key not in self._table_index:
            style = self.table_style(name)

            def parts(row: _Kind, column: _Kind) -> list[str]:
                if row is None or column is None:
                    return []
                return [part for part in _TABLE_PARTS if part == "wholeTable" or part in row or (
                    part in column and not (part.endswith("Stripe") and "totalRow" in row))]

            def line(cell: list[str], beside: list[str], side: str, inside: str) -> dict:
                found: dict = {}
                for part in cell:
                    if part not in ("firstColumn", "lastColumn") or cell[-1] not in ("headerRow", "totalRow"):
                        found = style.get(part, {}).get("border", {}).get(inside if part in beside else side) or found
                return found

            cell = parts(rows[1], columns[1])
            look: dict[str, Any] = {}
            for part in cell:
                look.update({k: v for k, v in style.get(part, {}).items() if k not in ("border", "size")})
            border = {}
            for side, other, inside, beside in (("t", "b", "h", parts(rows[0], columns[1])), ("b", "t", "h", parts(rows[2], columns[1])),
                                                ("l", "r", "v", parts(rows[1], columns[0])), ("r", "l", "v", parts(rows[1], columns[2]))):
                own, theirs = line(cell, beside, side, inside), line(beside, cell, other, inside)
                # two cells share one line: the wider one, drawn by the cell above or to the left if they are the same
                if own and own["w"] + (side in "br") > theirs.get("w", 0):
                    border[side] = own
            if border:
                look["border"] = border
            self._table_index[key] = len(self.table_looks) if look else None
            if look:
                self.table_looks.append(look)
        return self._table_index[key]


# ---- "Format as table" -------------------------------------------------------------------------
_Kind = tuple[str, ...] | None
# a later part covers an earlier one
_TABLE_PARTS = ("wholeTable", "firstColumnStripe", "secondColumnStripe", "firstRowStripe", "secondRowStripe", "lastColumn",
                "firstColumn", "headerRow", "totalRow")


def _preset(name: str) -> dict[str, dict]:
    """A built-in table style in the form of one from the file: part -> font, fill, border."""
    match = re.fullmatch(r"TableStyle(Light|Medium|Dark)([1-9][0-9]?)", name)
    if not match or int(match[2]) > {"Light": 21, "Medium": 28, "Dark": 11}[match[1]]:
        return {}
    group, n = divmod(int(match[2]) - 1, 7)  # seven that differ in colour only: black, then the six accents
    white, black = {"theme": "0"}, {"theme": "1"}

    def grey(tint: float) -> dict[str, str]:
        return {**white, "tint": str(tint)}

    def accent(number: int, tint: float = 0) -> dict[str, str]:
        return {"theme": str(number + 3), "tint": str(tint)}

    def look(ink: dict | None = None, fill: dict | None = None, bold: bool = True, **lines: tuple[str, dict]) -> dict[str, dict]:
        """`lines`: letters of the sides = (kind of line, colour)"""
        return {"font": {**({"bold": True} if bold else {}), "color": ink}, "fill": {"color": fill},
                "border": {side: {"line": _LINES[line], "color": colour} for sides, (line, colour) in lines.items() for side in sides}}

    if match[1] == "Dark" and group:  # 8 to 11: grey, then pairs of accents
        n = max(2 * n - 1, 0)
    main, soft, dark = (accent(n), accent(n, 0.4), accent(n, -0.25)) if n else (black, black, black)
    pale, middle = (accent(n, 0.8), accent(n, 0.6)) if n else (grey(-0.15), grey(-0.35))
    bold = first = last = look()
    stripe = columns = None
    if match[1] == "Light" and group == 0:
        whole = look(dark, bold=False, tb=("thin", main))
        header, total = look(b=("thin", main)), look(t=("thin", main))
    elif match[1] == "Light" and group == 1:
        whole = look(black, bold=False, tblr=("thin", main))
        header, total = look(white, main), look(t=("double", main))
        stripe, columns = look(bold=False, tb=("thin", main)), look(bold=False, lr=("thin", main))
    elif match[1] == "Light":
        whole = look(black, bold=False, tblrhv=("thin", main))
        header, total = look(b=("medium", main)), look(t=("double", main))
    elif match[1] == "Medium" and group == 0:
        whole = look(black, bold=False, tblrh=("thin", soft))
        header, total = look(white, main), look(t=("double", main))
    elif match[1] == "Medium" and group == 1:
        whole = look(black, pale, bold=False, hv=("thin", white))
        header, total = look(white, main, b=("thick", white)), look(white, main, t=("thick", white))
        first = last = look(white, main)
        stripe = look(fill=middle, bold=False)
    elif match[1] == "Medium" and group == 2:
        whole = look(black, bold=False, tb=("medium", black), **({} if n else {"lrhv": ("thin", black)}))
        header, total = look(white, main, b=("medium", black)), look(bold=False, t=("double", black))
        first = last = look(white, main)
        stripe = look(fill=grey(-0.15), bold=False)
    elif match[1] == "Medium":
        whole = look(black, pale, bold=False, tblrhv=("thin", soft))
        header, total = bold, look(t=("medium", main))
        stripe = look(fill=middle, bold=False)
    elif group == 0:
        shades = [accent(n, tint) for tint in (0, -0.25, -0.5)] if n else [{**black, "tint": tint} for tint in ("0.45", "0.25", "0.15")]
        whole = look(white, shades[0], bold=False)
        header, total = look(white, black, b=("medium", white)), look(white, shades[2], t=("medium", white))
        first, last = look(white, shades[1], r=("medium", white)), look(white, shades[1], l=("medium", white))
        stripe = look(fill=shades[1], bold=False)
    else:
        whole = look(black, pale, bold=False)
        header, total = look(white, accent(n + 1) if n else black, bold=False), look(t=("double", black))
        stripe = look(fill=middle, bold=False)
    stripe = stripe or look(fill=pale, bold=False)
    return {"wholeTable": whole, "headerRow": header, "totalRow": total, "firstColumn": first, "lastColumn": last,
            "firstRowStripe": stripe, "firstColumnStripe": columns or stripe}


# ---- Sheets ------------------------------------------------------------------------------------
class _Cell(NamedTuple):
    text: str
    format: int
    align: str | None = None  # where the format says nothing: numbers right, TRUE and errors in the middle
    colour: int | None = None
    table: int | None = None  # look the cell has from its table


class _Table(NamedTuple):
    area: tuple[int, int, int, int]  # top, left, bottom, right
    style: str
    header: bool
    total: bool
    options: frozenset[str]  # showFirstColumn, showLastColumn, showRowStripes, showColumnStripes

    def kinds(self, styles: _Styles, first: int, last: int, hidden: set[int], unit: str) -> dict[int, tuple[_Kind, _Kind, _Kind]]:
        """The visible rows ("Row") or columns ("Column") and the parts of the style they and their neighbours belong to."""
        sizes = [styles.table_styles.get(self.style, {}).get(f"{nth}{unit}Stripe", (0, 1))[1] for nth in ("first", "second")]
        kinds: list[_Kind] = [None]
        shown = [i for i in range(first, last + 1) if i not in hidden]
        count = 0  # Excel counts the stripes without the rows a filter hides
        for i in shown:
            if unit == "Row" and ((i == first and self.header) or (i == self.area[2] and self.total)):
                kinds.append(("headerRow",) if i == first and self.header else ("totalRow",))
                continue
            kind = ()
            if f"show{unit}Stripes" in self.options:
                kind = ("firstRowStripe" if unit == "Row" else "firstColumnStripe",) if count % sum(sizes) < sizes[0] else (
                    "secondRowStripe" if unit == "Row" else "secondColumnStripe",)
            if unit == "Column":
                kind += tuple(name for name, at in (("firstColumn", first), ("lastColumn", self.area[3]))
                              if i == at and f"show{name[0].upper()}{name[1:]}" in self.options)
            kinds.append(kind)
            count += 1
        kinds.append(None)
        return {i: (kinds[k], kinds[k + 1], kinds[k + 2]) for k, i in enumerate(shown)}


def _area(ref: str) -> tuple[int, int, int, int] | None:
    """"B2:D9" -> top, left, bottom, right; the end cut to what is shown."""
    match = re.fullmatch(r"([A-Z]{1,3})([0-9]{1,7}):([A-Z]{1,3})([0-9]{1,7})", ref)
    if not match:
        return None
    area = int(match[2]), _column(match[1]), min(int(match[4]), MAX_ROWS), min(_column(match[3]), MAX_COLUMNS - 1)
    return area if 1 <= area[0] <= area[2] and area[1] <= area[3] else None


def _clean(text: str) -> str:
    if "_x" in text:  # Excel writes characters XML cannot hold as _x000B_
        text = re.sub(r"_x([0-9a-fA-F]{4})_", lambda m: chr(int(m[1], 16)), text)
        text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "ignore")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


def _pixels(width: float) -> int:
    """Column width in characters of the default font (7 px wide) -> px."""
    return int((256 * width + 18) / 256 * 7)


def _ranges(numbers: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for n in numbers:
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


class _Book:
    def __init__(self, data: bytes) -> None:
        self.lang = i18n.current_lang()
        self.archive = Archive(data)
        main = self.archive.main_part()
        related = self.archive.relations(main)
        self.date1904 = self.truncated = self.full = self.conditional = False
        self.cells = self.chars = self.merged = self.dressed = self.blank = 0
        self.seen: set[str] = set()  # table parts; each belongs to one sheet
        parts: list[tuple[str, str]] = []
        worksheets = 0

        def book(tag: str, attrs: dict[str, str]) -> None:
            nonlocal worksheets
            if tag == "workbookPr":
                self.date1904 = _on(attrs.get("date1904"))
            elif tag == "sheet":
                kind, path = related.get(attrs.get("id", ""), ("", ""))
                if kind == "worksheet":
                    worksheets += 1
                    if attrs.get("state", "visible") == "visible":
                        parts.append((_clean(attrs.get("name", ""))[:100], path))

        self.archive.parse(main, book)
        if not worksheets:
            raise OfficeError("no sheets")
        kinds = dict(related.values())
        self.strings = [_clean(text) for text in _shared_strings(self.archive, kinds.get("sharedStrings", ""), lines=True)]
        self.styles = _Styles(self.archive, kinds, self.lang)
        self.sheets = [self.sheet(name, path) for name, path in parts[:MAX_SHEETS]]
        self.truncated |= len(parts) > MAX_SHEETS or any(sheet["truncated"] for sheet in self.sheets)

    def value(self, raw: str, kind: str, number: int) -> _Cell:
        code = self.styles.code(number)
        if kind == "s":
            raw = self.strings[int(raw)] if re.fullmatch(r"[0-9]{1,9}", raw) and int(raw) < len(self.strings) else ""
        elif kind in ("b", "e"):
            text = raw if kind == "e" else "TRUE" if _on(raw) else "FALSE"
            key = f"office_view.{text}"
            return _Cell(msg(key, self.lang) if i18n.has(key) else _clean(text), number, "center")
        elif kind == "n":
            value = _float(raw, -1e308, 1e308)
            if value is not None:
                text, colour = format_number(value, code, self.lang, self.date1904)
                return _Cell(text, number, "right", colour)
        if kind != "s":
            raw = _clean(raw)
        return _Cell(format_text(raw, code)[:MAX_CELL_CHARS], number)

    def fits(self, cell: _Cell) -> bool:
        """Count a cell; False once the limits for the whole file are reached."""
        self.full = self.full or self.cells >= MAX_CELLS or self.chars + len(cell.text) > MAX_CHARS
        if not self.full:
            self.cells += 1
            self.chars += len(cell.text)
        return not self.full

    def tables(self, sheet: str) -> list[_Table]:
        """The tables of a sheet that have a style."""
        out: list[_Table] = []
        area = None
        whole: dict[str, str] = {}

        def start(tag: str, attrs: dict[str, str]) -> None:
            nonlocal area, whole
            if tag == "table":
                whole, area = attrs, _area(attrs.get("ref", ""))
            elif tag == "tableStyleInfo" and area:
                out.append(_Table(area, attrs.get("name", ""), whole.get("headerRowCount") != "0",
                                  _int(whole.get("totalsRowCount")) > 0, frozenset(key for key, value in attrs.items() if _on(value))))

        for kind, path in self.archive.relations(sheet).values():
            if kind == "table" and path not in self.seen:
                self.seen.add(path)
                area = None
                self.archive.parse(path, start)
        return out

    def sheet(self, name: str, path: str) -> dict[str, Any]:
        styles = self.styles
        rows: dict[int, dict[int, _Cell]] = {}
        heights: dict[int, int] = {}
        spacers: set[int] = set()  # empty rows with a height of their own
        row_formats: dict[int, int] = {}
        column_formats: dict[int, int] = {}
        hidden_rows: set[int] = set()
        hidden_columns: set[int] = set()
        widths = [_pixels(9.140625)] * MAX_COLUMNS
        merges: list[tuple[int, int, int, int]] = []
        truncated = False
        gridlines = True
        row_height: int | None = None
        n = c = 0
        cell: dict[str, str] = {}
        value: list[str] = []
        in_value = phonetic = False

        def start(tag: str, attrs: dict[str, str]) -> None:
            nonlocal n, c, cell, in_value, phonetic, gridlines, row_height, widths
            if tag == "c":
                column = _column(attrs.get("r", ""))
                c = column if column >= 0 else c + 1
                cell = attrs
                value.clear()
            elif tag in ("v", "t"):
                in_value = not phonetic
            elif tag == "rPh":
                phonetic = True
            elif tag == "row":
                n = max(_int(attrs.get("r"), n + 1), 1)
                c = -1
                if n > MAX_ROWS:
                    return
                height = _float(attrs.get("ht"), 0, 409)
                if _on(attrs.get("hidden")) or height == 0:
                    hidden_rows.add(n)
                elif height:
                    heights[n] = round(height * 4 / 3)
                    if _on(attrs.get("customHeight")):
                        spacers.add(n)
                if _on(attrs.get("customFormat")):
                    row_formats[n] = _int(attrs.get("s"))
            elif tag == "col":
                width = _float(attrs.get("width"), 0, 255)
                for i in range(max(_int(attrs.get("min")), 1) - 1, min(_int(attrs.get("max")), MAX_COLUMNS)):
                    if width:
                        widths[i] = _pixels(width)
                    if _on(attrs.get("hidden")) or width == 0:
                        hidden_columns.add(i)
                    if "style" in attrs:
                        column_formats[i] = _int(attrs["style"])
            elif tag == "sheetFormatPr":
                if width := _float(attrs.get("defaultColWidth"), 0, 255):
                    widths = [_pixels(width)] * MAX_COLUMNS
                height = _float(attrs.get("defaultRowHeight"), 0, 409)
                if height and _on(attrs.get("customHeight")):
                    row_height = round(height * 4 / 3)
            elif tag == "sheetView":
                gridlines = attrs.get("showGridLines") not in ("0", "false")
            elif tag == "mergeCell" and len(merges) < MAX_CELLS:
                if area := _area(attrs.get("ref", "")):
                    merges.append(area)
            elif tag == "cfRule":
                self.conditional = True

        def end(tag: str) -> None:
            nonlocal in_value, phonetic, truncated
            if tag in ("v", "t"):
                in_value = False
            elif tag == "rPh":
                phonetic = False
            elif tag == "c":
                number = _int(cell.get("s"))
                if n > MAX_ROWS or c >= MAX_COLUMNS or self.full:
                    truncated = truncated or bool(value)
                    return
                new = self.value("".join(value)[:MAX_CELL_CHARS], cell.get("t", "n"), number) if value else _Cell("", number)
                if new.text or "s" in cell:  # an empty cell with a format covers that of its row or column
                    if new.text and not self.fits(new):
                        truncated = True
                    else:
                        rows.setdefault(n, {})[c] = new

        self.archive.parse(path, start, end, lambda text: value.append(text) if in_value else None)

        def visible(cells: dict[int, _Cell]) -> list[int]:
            return [i for i, item in cells.items() if item.text or styles.painted(item.format)]

        used = {number: columns for number, cells in rows.items() if (columns := visible(cells))}
        last_row = max([0, *used, *(m[2] for m in merges)])
        width = max([0, *(max(columns) + 1 for columns in used.values()), *(m[3] + 1 for m in merges)])
        tables = []
        for table in self.tables(path):
            top, left, bottom, right = table.area
            bottom = min(bottom, last_row + EMPTY_ROWS)
            if top <= bottom and styles.table_style(table.style):
                tables.append((table, bottom))
                width = max(width, right + 1)
        last_row = max([last_row, *(bottom for _, bottom in tables)])

        # rows and columns that have a fill or lines as a whole
        painted = {i: number for i, number in column_formats.items() if i < width and styles.painted(number)}
        painted_rows = {i: number for i, number in row_formats.items() if i <= last_row}
        empty = {number: _Cell("", number) for number in {*painted.values(), *painted_rows.values()}}
        for number in range(1, last_row + 1) if painted else list(painted_rows):
            row_format = painted_rows.get(number)
            if row_format is not None and not styles.painted(row_format):
                continue
            cells = rows.setdefault(number, {})
            for i in painted if row_format is None else range(width):
                if i not in cells:
                    cells[i] = empty[painted[i] if row_format is None else row_format]

        for table, bottom in tables:
            top, left, _, right = table.area
            columns = table.kinds(styles, left, right, hidden_columns, "Column")
            looks: dict[Any, list[tuple[int, int | None]]] = {}
            for number, kind in table.kinds(styles, top, bottom, hidden_rows, "Row").items():
                self.dressed += len(columns)
                if self.dressed > 2 * MAX_CELLS:  # more than is shown
                    break
                if kind not in looks:
                    looks[kind] = [(i, look) for i, column in columns.items()
                                   if (look := styles.table_look(table.style, kind, column)) is not None]
                cells = rows.setdefault(number, {})
                for i, look in looks[kind]:
                    own = cells.get(i, _Cell("", 0))
                    if not own.text:
                        if self.blank >= MAX_CELLS // 4 or not _paints(styles.table_looks[look]):
                            continue  # stripes take no room from the text of the sheets that follow
                        self.blank += 1
                    cells[i] = own._replace(table=look)

        spans: dict[tuple[int, int], tuple[int, int, int, int]] = {}
        taken = bytearray((last_row + 1) * width) if merges else bytearray()
        for top, left, bottom, right in merges:
            self.merged += (bottom - top + 1) * (right - left + 1)
            if self.merged > 2 * MAX_ROWS * MAX_COLUMNS:  # more than fits side by side: not made by Excel
                truncated = True
                break
            lines = range(top, bottom + 1)
            if any(taken.find(1, i * width + left, i * width + right + 1) >= 0 for i in lines):
                continue
            first = rows.get(top, {}).get(left, _Cell("", 0))
            far_right = rows.get(top, {}).get(right, first).format
            far_bottom = rows.get(bottom, {}).get(left, first).format
            for i in lines:
                taken[i * width + left:i * width + right + 1] = b"\1" * (right - left + 1)
                if i in rows:
                    for k in range(left, right + 1):
                        rows[i].pop(k, None)
            shown_rows = [i for i in lines if i not in hidden_rows]
            shown_columns = [k for k in range(left, right + 1) if k not in hidden_columns]
            if shown_rows and shown_columns:  # what is left of it shows the text, even if its first cell is hidden
                place = shown_rows[0], shown_columns[0]
                rows.setdefault(place[0], {})[place[1]] = first
                spans[place] = len(shown_rows), len(shown_columns), far_right, far_bottom

        columns = [i for i in range(width) if i not in hidden_columns]
        position = {i: k for k, i in enumerate(columns)}
        out: list[dict[str, Any]] = []
        for number in sorted({*rows, *(i for i in spacers if i <= last_row)} - hidden_rows):
            cells = []
            for i, item in sorted(rows.get(number, {}).items()):
                span = spans.get((number, i))
                if i not in position or not (span or item.text or item.table is not None or styles.painted(item.format)):
                    continue
                if not item.text and not self.fits(item):
                    truncated = True
                    continue
                entry: dict[str, Any] = {"c": position[i], "text": item.text, "s": styles.use(item, *(span or ())[2:])}
                if span and span[1] > 1:
                    entry["cs"] = span[1]
                if span and span[0] > 1:
                    entry["rs"] = span[0]
                cells.append(entry)
            if cells or number in spacers:
                out.append({"n": number, "height": heights.get(number, row_height), "cells": cells})
        result = {"name": name, "columns": [widths[i] for i in columns], "rows": out, "truncated": truncated,
                  "gridlines": gridlines}
        if hidden := sorted(i for i in hidden_rows if i <= last_row):
            result["hidden_rows"] = _ranges(hidden)
        if hidden := sorted(i for i in hidden_columns if i < width):
            result["hidden_columns"] = hidden
        return result


def sheets(data: bytes) -> dict[str, Any]:
    """All visible sheets of an .xlsx in the current language. Raises OfficeError."""
    book = _Book(data)
    names = book.archive.names
    omitted = [key for key, folders in (("charts", ("xl/charts/", "xl/chartsheets/")), ("images", ("xl/media/",)))
               if any(name.startswith(folders) for name in names)]
    if book.conditional:
        omitted.append("conditional")
    return {"sheets": book.sheets, "styles": book.styles.used, "truncated": book.truncated, "omitted": omitted}


async def sheets_isolated(data: bytes, timeout: float = VIEW_TIMEOUT) -> dict[str, Any]:
    """Like `sheets`, in a separate process that is killed after `timeout` (see documents.extract_isolated)."""
    if len(data) > documents.MAX_UPLOAD_BYTES:
        raise documents._error(413, "docs.too_big", mb=documents._MB)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-IB", "-X", "utf8", "-m", "studio_server.office_view", str(int(timeout) + 5), i18n.current_lang(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,  # can quote the document
        **platform_support.no_window_kwargs(),
    )
    try:
        try:
            out, _ = await asyncio.wait_for(proc.communicate(data), timeout)
        except asyncio.TimeoutError:
            raise documents._error(422, "docs.timeout") from None
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
    try:
        return json.loads(out)["view"]
    except (ValueError, KeyError, TypeError):
        log.warning("Excel view ended without a result (code %s)", proc.returncode)
        raise documents._error(422, "docs.broken_office") from None


def _child_main(argv: list[str]) -> int:
    """Child process: the file on stdin, JSON on stdout. argv: [prog, cpu_limit, lang]."""
    try:
        import resource

        limit = int(argv[1])
        resource.setrlimit(resource.RLIMIT_CPU, (limit, limit + 5))
        if platform_support.IS_LINUX:  # macOS does not keep to this limit
            resource.setrlimit(resource.RLIMIT_AS, (documents.EXTRACT_MEMORY, documents.EXTRACT_MEMORY))
    except (ImportError, ValueError, OSError):
        pass
    with i18n.use_lang(argv[2]):
        try:
            payload = {"view": sheets(sys.stdin.buffer.read())}
        except Exception:  # noqa: BLE001 - whatever a damaged file causes
            payload = {}
    sys.stdout.buffer.write(json.dumps(payload).encode("ascii"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(_child_main(sys.argv))
