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
# More series or numbers than this are no chart anybody reads (the page has the same limits)
LABELS_MAX, CELLS_MAX = 200, 5_000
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


def read(code: str) -> dict[str, Any] | None:
    """The chart: "type" as written, "title", "unit", "labels" and "series" as (name, values); None if it is not one."""
    try:
        data = json.loads(code)
        labels, series = data["labels"], data["series"]
        if data["type"].lower() not in TYPES or not isinstance(labels, list) or not 0 < len(labels) <= LABELS_MAX:
            return None
        if not isinstance(series, list) or not 0 < len(series) * len(labels) <= CELLS_MAX:
            return None
        rows = [(_line(s.get("name"), 80), [number(v) for v in (s["values"] + [None] * len(labels))[: len(labels)]]) for s in series]
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
    if any(all(v is None for v in values) for _, values in rows):
        return None
    return {"type": data["type"].lower(), "title": _line(data.get("title")), "unit": _line(data.get("unit"), 20),
            "labels": [_line(label, 80) for label in labels], "series": rows}


def table_html(chart: dict[str, Any]) -> str:
    """The numbers of a chart as an HTML table."""
    series, unit = chart["series"], chart["unit"]
    head = "".join(f"<th>{escape(name)}</th>" for name, _ in series)
    body = "".join(
        f"<tr><td>{escape(label)}</td>" + "".join(f"<td>{escape(_shown(values[i], unit))}</td>" for _, values in series) + "</tr>"
        for i, label in enumerate(chart["labels"])
    )
    return (
        (f"<p><strong>{escape(chart['title'])}</strong></p>\n" if chart["title"] else "")
        + '<div class="table"><table>'
        + (f"<thead><tr><th></th>{head}</tr></thead>" if any(name for name, _ in series) else "")
        + f"<tbody>{body}</tbody></table></div>"
    )
