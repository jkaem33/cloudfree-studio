"""Charts of answers in the exports (HTML, Word): the numbers as a table.

The page draws a ```chart block (web/src/lib/chart.ts). An export has no script, so it shows the
same table the page offers next to the picture. What the page would leave as code stays code here.
"""

from __future__ import annotations

import json
import re
from html import escape
from typing import Any

from .i18n import current_lang

# Longer text is no number; larger numbers cannot be drawn
NUMBER_CHARS, LARGEST = 60, 1e100
TYPES = ("bar", "column", "line", "area", "pie", "donut", "doughnut")
_NUMBER = re.compile(r"[^\d+\-−.,]*([+\-−]?[\d.,'’\s]*\d)[^\d]*")


def number(value: Any) -> float | None:
    """Same reading as chartNumber() of the page: 12, "1.200", "12,5 %"; None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if abs(value) <= LARGEST else None  # False for NaN too
    m = _NUMBER.fullmatch(value.strip()) if isinstance(value, str) and len(value) <= NUMBER_CHARS else None
    if not m:
        return None
    text = re.sub(r"[\s'’]", "", m[1]).replace("−", "-")
    comma, dot = text.rfind(","), text.rfind(".")
    if comma >= 0 and dot >= 0:
        text = text.replace(".", "").replace(",", ".") if comma > dot else text.replace(",", "")
    elif re.fullmatch(r"[+-]?[1-9]\d{0,2}([.,]\d{3})+", text):
        text = re.sub(r"[.,]", "", text)
    else:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _shown(value: float | None, unit: str) -> str:
    if value is None:
        return "–"
    text = f"{value:,.2f}".rstrip("0").rstrip(".").replace("-", "−")
    german = current_lang() == "de"
    if german:
        text = text.translate(str.maketrans(",.", ".,"))
    return text + (unit if unit == "%" and not german else f"\u00a0{unit}" if unit else "")


def _line(value: Any, limit: int = 200) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, (str, int, float)) else ""


def table_html(code: str) -> str | None:
    """The chart as an HTML table; None if it is not one."""
    try:
        data = json.loads(code)
        labels, series = data["labels"], data["series"]
        if data["type"].lower() not in TYPES or not isinstance(labels, list) or not 0 < len(labels) <= 200:
            return None
        rows = [[number(v) for v in (s["values"] + [None] * len(labels))[: len(labels)]] for s in series]
        names = [_line(s.get("name"), 80) for s in series]
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
    if not rows or any(all(v is None for v in r) for r in rows):
        return None
    unit = _line(data.get("unit"), 20)
    title = _line(data.get("title"))
    head = "".join(f"<th>{escape(n)}</th>" for n in names)
    body = "".join(
        f"<tr><td>{escape(_line(label, 80))}</td>" + "".join(f"<td>{escape(_shown(r[i], unit))}</td>" for r in rows) + "</tr>"
        for i, label in enumerate(labels)
    )
    return (
        (f"<p><strong>{escape(title)}</strong></p>\n" if title else "")
        + '<div class="table"><table>'
        + (f"<thead><tr><th></th>{head}</tr></thead>" if any(names) else "")
        + f"<tbody>{body}</tbody></table></div>"
    )
