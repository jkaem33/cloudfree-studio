"""Text from PowerPoint (.pptx) files, slide by slide, with the standard library only.

The archive and XML rules, and the limits for what one file may unpack, are those of office_text.py.
Nothing in the file is executed: macros, links, sounds and embedded objects are not looked at.

`slides()` gives plain data, never HTML: `{"slides": [{"n", "title", "blocks", "notes", "pictures"}], "total"}`; `total` counts the slides of the file, more
than are listed when it holds more text than Studio reads.
A block is a paragraph (`{"text", "level", "bullet"}`) or a table (`{"rows": [[str]]}`); a chart becomes the table
of its numbers and SmartArt a list. `hidden` is true for a slide the presentation skips. `slide_texts()` is the
same as one text per slide, for the chat model. Slides come in the order of the presentation, and what stands on
a slide in the order PowerPoint keeps it. Date, footer and slide number are left out.

`slides_isolated()` reads in a separate process with a time limit, like office_view.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from typing import Any

from . import documents, i18n, platform_support
from .i18n import msg
from .office_text import MAX_CHARS, Archive, OfficeError

log = logging.getLogger("studio.documents")

MAX_SLIDES = 2_000
VIEW_TIMEOUT = 60.0
SKIPPED = {"sldNum", "dt", "ftr", "hdr"}  # placeholders that repeat on every slide
TITLES = {"title", "ctrTitle"}

i18n.register({
    # stands before the notes, in the text the chat model gets
    "pptx.notes": {"en": "Speaker notes: {text}", "de": "Notizen zum Vortrag: {text}"},
})


class _Full(Exception):
    """MAX_CHARS reached: the rest is left out."""


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.archive = Archive(data)
        self.size = 0

    def count(self, text: str) -> str:
        self.room(len(text) + 1)
        return text

    def room(self, size: int) -> None:
        self.size += size
        if self.size > MAX_CHARS:
            raise _Full

    def order(self) -> list[str]:
        """Parts of the slides in the order of the presentation."""
        main = self.archive.main_part()
        related = self.archive.relations(main)
        found: list[str] = []

        def start(tag: str, attrs: dict[str, str]) -> None:
            if tag == "sldId":  # <p:sldId id="256" r:id="rId2"/>
                target = next((value for key, value in attrs.items() if key.endswith("/relationships id")), "")
                kind, path = related.get(target, ("", ""))
                if kind == "slide" and len(found) < MAX_SLIDES:
                    found.append(path)

        self.archive.parse(main, start, full=True)
        if not found:
            raise OfficeError("no slides")
        return found

    def shapes(self, part: str, notes: bool = False) -> dict[str, Any]:
        """What stands on one slide (or its notes page)."""
        related = self.archive.relations(part)
        out: dict[str, Any] = {"title": "", "blocks": [], "pictures": 0, "hidden": False}
        shape: list[str | None] = []  # type of the placeholder of the open shapes; None: a text box
        paragraph: dict[str, Any] | None = None
        table: list[list[str]] | None = None
        skipped = 0
        in_text = in_cell = False

        def start(tag: str, attrs: dict[str, str]) -> None:
            nonlocal paragraph, table, skipped, in_text, in_cell
            if tag == "Fallback":  # the same content once more, for old programs
                skipped += 1
            if skipped:
                return
            if tag == "sld":
                out["hidden"] = attrs.get("show") in ("0", "false")
            elif tag == "sp":
                shape.append(None)
            elif tag == "ph" and shape:
                shape[-1] = attrs.get("type", "obj")
            elif tag == "pic":
                out["pictures"] += 1
            elif tag == "tbl":
                table = []
            elif tag == "tr" and table is not None:
                table.append([])
            elif tag == "tc" and table:
                table[-1].append("")
                in_cell = True
            elif tag == "chart" and related.get(attrs.get("id", ""), ("",))[0] == "chart":
                out["blocks"] += self.chart(related[attrs["id"]][1])
            elif tag == "relIds" and related.get(attrs.get("dm", ""), ("",))[0] == "diagramData":
                out["blocks"] += self.diagram(related[attrs["dm"]][1])
            elif tag == "p" and (in_cell or shape and shape[-1] not in SKIPPED):
                kind = shape[-1] if shape else None
                paragraph = {"text": [], "level": 0, "bullet": not in_cell and kind in ("body", "obj") and not notes}
            elif paragraph is None:
                return
            elif tag == "pPr":
                level = attrs.get("lvl", "0")
                paragraph["level"] = min(int(level), 8) if level.isdigit() else 0
            elif tag == "buNone":
                paragraph["bullet"] = False
            elif tag in ("buChar", "buAutoNum", "buBlip"):
                paragraph["bullet"] = not in_cell
            elif tag == "t":
                in_text = True
            elif tag == "br":
                paragraph["text"].append("\n")

        def end(tag: str) -> None:
            nonlocal paragraph, table, skipped, in_text, in_cell
            if tag == "Fallback":
                skipped -= 1
            elif skipped:
                return
            elif tag == "t":
                in_text = False
            elif tag == "p" and paragraph is not None:
                text = "\n".join(" ".join(line.split()) for line in "".join(paragraph["text"]).split("\n")).strip()
                kind = shape[-1] if shape and not in_cell else None
                if text and in_cell and table:
                    table[-1][-1] = f"{table[-1][-1]} {' '.join(self.count(text).split())}".strip()
                elif text and kind in TITLES:
                    out["title"] = f"{out['title']} {' '.join(self.count(text).split())}".strip()
                elif text and (not notes or kind == "body"):
                    out["blocks"].append({"text": self.count(text), "level": paragraph["level"], "bullet": paragraph["bullet"]})
                paragraph = None
            elif tag == "tc":
                in_cell = False
            elif tag == "tbl" and table is not None:
                if any(any(row) for row in table):
                    out["blocks"].append({"rows": table})
                table = None
            elif tag == "sp" and shape:
                shape.pop()

        self.archive.parse(part, start, end, lambda text: paragraph["text"].append(text) if in_text and paragraph else None)
        return out

    def chart(self, part: str) -> list[dict[str, Any]]:
        """The numbers of a chart as Excel saved them in the slide."""
        title: list[str] = []
        series: list[dict[str, dict[int, str]]] = []
        path: list[str] = []
        at = 0
        value: list[str] = []

        def start(tag: str, attrs: dict[str, str]) -> None:
            nonlocal at
            path.append(tag)
            if tag == "ser":
                series.append({"tx": {}, "cat": {}, "val": {}})
            elif tag == "pt":
                index = attrs.get("idx", "")
                at = int(index) if index.isdigit() else 0
            elif tag == "v":
                value.clear()

        def end(tag: str) -> None:
            path.pop()
            if tag == "v" and series and "ser" in path:
                group = next((g for name, g in (("tx", "tx"), ("cat", "cat"), ("xVal", "cat"), ("val", "val"), ("yVal", "val"))
                              if name in path), None)
                if group:
                    series[-1][group].setdefault(at if group != "tx" else 0, self.count("".join(value)))

        def chars(text: str) -> None:
            if path and path[-1] == "v":
                value.append(text)
            elif path and path[-1] == "t" and "ser" not in path and "plotArea" not in path:
                title.append(self.count(text))

        self.archive.parse(part, start, end, chars)
        out: list[dict[str, Any]] = []
        if text := " ".join("".join(title).split()):
            out.append({"text": text, "level": 0, "bullet": False})
        labels = {i: text for s in reversed(series) for i, text in s["cat"].items()}
        points = sorted({i for s in series for i in s["val"]} | set(labels))
        if points and series:
            self.room(len(points) * len(series))  # also the empty cells: one number per series makes a square of them
            out.append({"rows": [["", *(s["tx"].get(0, "") for s in series)],
                                 *([labels.get(i, str(i + 1)), *(_plain_number(s["val"].get(i, "")) for s in series)] for i in points)]})
        return out

    def diagram(self, part: str) -> list[dict[str, Any]]:
        """The entries of a SmartArt graphic."""
        out: list[dict[str, Any]] = []
        text: list[str] = []
        kind = ""
        in_text = False

        def start(tag: str, attrs: dict[str, str]) -> None:
            nonlocal kind, in_text
            if tag == "pt":
                kind = attrs.get("type", "node")
                text.clear()
            elif tag == "p" and text:
                text.append(" ")
            elif tag == "t":
                in_text = True

        def end(tag: str) -> None:
            nonlocal in_text
            if tag == "t":
                in_text = False
            elif tag == "pt" and kind in ("node", "asst") and (line := " ".join("".join(text).split())):
                out.append({"text": self.count(line), "level": 0, "bullet": True})

        self.archive.parse(part, start, end, lambda t: text.append(t) if in_text else None)
        return out


def _plain_number(raw: str) -> str:
    """0.1 + 0.2 is stored as 0.30000000000000004."""
    if not re.fullmatch(r"-?\d+(\.\d+)?([eE][+-]?\d+)?", raw) or raw.lstrip("-").isdigit():
        return raw
    return f"{float(raw):.15g}"


def slides(data: bytes) -> dict[str, Any]:
    """All slides of a .pptx. Raises OfficeError."""
    reader = _Reader(data)
    found: list[dict[str, Any]] = []
    order = reader.order()
    for n, part in enumerate(order, 1):
        try:
            slide = reader.shapes(part)
            notes = next((path for kind, path in reader.archive.relations(part).values() if kind == "notesSlide"), "")
            text = "\n".join(b["text"] for b in reader.shapes(notes, notes=True)["blocks"] if "text" in b) if notes else ""
        except _Full:
            break
        hidden = {"hidden": True} if slide.pop("hidden") else {}
        found.append({"n": n, **slide, "notes": text, **hidden})
    return {"slides": found, "total": len(order)}


def slide_text(slide: dict[str, Any]) -> str:
    """One slide as the chat model reads it: "# Title", list items "- …", table rows "| a | b |", then the notes."""
    parts = [f"# {slide['title']}"] if slide["title"] else []
    for block in slide["blocks"]:
        if "rows" in block:
            parts += ["| " + " | ".join(row) + " |" for row in block["rows"] if any(row)]
        else:
            parts.append(("  " * block["level"] + "- " if block["bullet"] else "") + block["text"])
    if slide["notes"]:
        parts.append(msg("pptx.notes", text=slide["notes"]))
    return "\n".join(parts)


def slide_texts(data: bytes) -> tuple[list[str], int]:
    """The text of each slide, and how many slides the file has."""
    view = slides(data)
    return [slide_text(slide) for slide in view["slides"]], view["total"]


async def slides_isolated(data: bytes, timeout: float = VIEW_TIMEOUT) -> dict[str, Any]:
    """Like `slides`, in a separate process that is killed after `timeout` (see documents.extract_isolated)."""
    if len(data) > documents.MAX_UPLOAD_BYTES:
        raise documents._error(413, "docs.too_big", mb=documents._MB)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-IB", "-X", "utf8", "-m", "studio_server.pptx_text", str(int(timeout) + 5),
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
        log.warning("PowerPoint view ended without a result (code %s)", proc.returncode)
        raise documents._error(422, "docs.broken_office") from None


def _child_main(argv: list[str]) -> int:
    """Child process: the file on stdin, JSON on stdout. argv: [prog, cpu_limit]."""
    try:
        import resource

        limit = int(argv[1])
        resource.setrlimit(resource.RLIMIT_CPU, (limit, limit + 5))
        if platform_support.IS_LINUX:  # macOS does not keep to this limit
            resource.setrlimit(resource.RLIMIT_AS, (documents.EXTRACT_MEMORY, documents.EXTRACT_MEMORY))
    except (ImportError, ValueError, OSError):
        pass
    try:
        payload = {"view": slides(sys.stdin.buffer.read())}
    except Exception:  # noqa: BLE001 - whatever a damaged file causes
        payload = {}
    sys.stdout.buffer.write(json.dumps(payload).encode("ascii"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(_child_main(sys.argv))
