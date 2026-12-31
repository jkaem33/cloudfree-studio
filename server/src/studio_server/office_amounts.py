"""Which texts of a table are numbers for Excel, and how they are shown: "1.064,60 €", "74 %", "$1,200".

Only what can be read in one way becomes a number. "1.234" is a thousand in German and a decimal in English: it stays
text unless its column says which one is meant (another value with cents, an amount of money, the unit in the heading).
Phone numbers, dates, ranges and rough values ("ca. 400 €") stay text.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import NamedTuple

_MONEY = r"€|US\$|\$|£|¥|(?:EUR|USD|GBP|CHF|Euro|Fr\.)(?![A-Za-z])"
_NUMBER = r"\d(?:[\d.,'’\u00a0\u202f ]*\d)?"
_AMOUNT = re.compile(rf"(?P<sign>[+\-−–])?[ \u00a0]?(?P<before>{_MONEY})?[ \u00a0]*(?P<sign2>[+\-−])?(?P<number>{_NUMBER})(?P<space>[ \u00a0\u202f]*)(?P<after>{_MONEY}|%)?", re.ASCII)
_HEAD_MONEY = re.compile(rf"{_MONEY}|\b(?:Euros?|Dollars?|Franken)\b", re.I)
DIGITS = 15  # as many as Excel keeps


class Number(NamedTuple):
    value: Decimal
    code: str  # number format of Excel


class Column(NamedTuple):
    """What the values of a column say together."""

    decimal: str | None  # "," or "."
    money: bool


def column(cells: Sequence[str], lang: str) -> Column:
    """`cells`: heading first."""
    head, *values = cells or [""]
    marks = {mark for text in values if (found := _AMOUNT.fullmatch(text.strip())) and (mark := _mark(found["number"]))}
    money = bool(_HEAD_MONEY.search(head))
    decimal = marks.pop() if len(marks) == 1 else None
    if decimal is None and not marks and money:
        decimal = "," if lang == "de" else "."
        # amounts with three decimals exist (petrol): one like that is not proof enough for the other reading
        if any(re.fullmatch(rf"\D*\d+\{decimal}\d{{3}}\D*", text) for text in values):
            decimal = None
    return Column(decimal, money)


def _mark(number: str) -> str | None:
    """The decimal mark this number shows without doubt."""
    dots, commas = number.count("."), number.count(",")
    if dots and commas:
        return max(".,", key=number.rfind)
    mark, count = (".", dots) if dots else (",", commas)
    if not count:
        return None
    if count > 1:
        return "," if mark == "." else "."
    return None if len(number) - number.index(mark) == 4 and not number.startswith("0") else mark


def _value(number: str, decimal: str | None, bare: bool) -> tuple[Decimal, int, bool] | None:
    """(value, decimals, grouped), None: it can be read in more than one way or is no number."""
    own = _mark(number)
    decimal = own or decimal
    if own is None and re.search(r"[.,]", number) and decimal is None:
        return None
    whole, _, part = number.rpartition(decimal) if decimal and decimal in number else (number, "", "")
    if decimal and decimal in whole or not part.isdigit() and part:
        return None
    grouped = re.fullmatch(r"\d{1,3}(?:([.,'’\u00a0\u202f ])\d{3})(?:\1\d{3})*", whole)
    if not grouped and not whole.isdigit():
        return None
    if len(whole) > 1 and whole.startswith("0"):
        return None  # "007"
    if bare:
        if grouped and grouped[1] in "\u00a0\u202f " and not part or whole.count(".") > 2:
            return None  # "030 123 456" and "192.168.100.200" are no amounts
        if len(part) == 4 and re.fullmatch(r"(?:1[0-2]|[1-9])\.(?:19|20)\d\d", number):
            return None  # "12.2026"
    digits = re.sub(r"\D", "", whole)
    if len(digits) + len(part) > DIGITS:
        return None
    return Decimal(f"{digits}.{part}" if part else digits), len(part), bool(grouped)


def number(text: str, near: Column | None = None) -> Number | None:
    found = _AMOUNT.fullmatch(text.strip())
    if not found or found["before"] and found["after"] or found["sign"] and found["sign2"]:
        return None
    unit = found["before"] or found["after"] or ""
    decimal = near.decimal if near else None
    if decimal is None and unit and unit != "%":
        # "1.234 €" can only be German and "$1,234" only English; "1,799 €" and "$3.459" may be prices of petrol
        decimal = {"after.": ",", "before,": "."}.get(("after" if found["after"] else "before") + re.sub(r"[^.,]", "", found["number"]))
    read = _value(found["number"], decimal, not unit)
    if read is None:
        return None
    value, decimals, grouped = read
    sign = found["sign"] or found["sign2"] or ""
    if unit == "%":
        value = value.scaleb(-2)
    if sign and sign != "+":
        value = -value
    code = ("#,##0" if grouped or (unit and unit != "%") else "0") + ("." + "0" * decimals if decimals else "")
    space = '" "' if found["space"] or found["before"] and found["before"][-1:].isalpha() else ""
    if unit == "%":
        code += f"{space}%"
    elif found["after"]:
        code += f'"{" " if space else ""}{unit}"'
    elif unit:
        code = f'"{unit}{" " if space else ""}"{code}'
    if sign == "+":
        code = f"+{code};-{code};{code}"
    return Number(value, code)
