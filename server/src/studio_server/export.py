"""Export archive: a ZIP with chats and images plus metadata, local only.

The ZIP is streamed while it downloads (no temporary file, no double space on
the SSD). Only what is on an allow list goes in:

- `chats/<id>.json` (stored chat) and `chats/<id>.md` (readable),
- `images/<file>` and `images/<id>.json` (gallery metadata; German: `bilder/`),
- `README.txt` (German: `LIESMICH.txt`).

Never included: access code, session keys, log files, manifests, jobs.json,
trash folders or anything else from the data folder. No folder is walked as a
whole, only chat IDs and gallery entries.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
from datetime import datetime
from typing import Any, Iterator

from . import choices, i18n
from .chat_sources import export_line
from .chats import ChatStore
from .i18n import msg
from .images import ImageStore
from .knowledge import where as passage_place

CHUNK = 1024 * 1024

i18n.register({
    # Readable chat export (Markdown)
    "export.document": {"en": "Document", "de": "Dokument"},
    "export.pages.one": {"en": "{name} ({count} page)", "de": "{name} ({count} Seite)"},
    "export.pages.other": {"en": "{name} ({count} pages)", "de": "{name} ({count} Seiten)"},
    "export.slides.one": {"en": "{name} ({count} slide)", "de": "{name} ({count} Folie)"},
    "export.slides.other": {"en": "{name} ({count} slides)", "de": "{name} ({count} Folien)"},
    "export.earlier_chat": {"en": "an earlier chat", "de": "einem früheren Chat"},
    "export.continues": {
        "en": "> Continues “{origin}”. Summary:",
        "de": "> Fortsetzung von „{origin}“. Zusammenfassung:",
    },
    "export.you": {"en": "You", "de": "Du"},
    "export.answer": {"en": "Answer", "de": "Antwort"},
    "export.attached": {"en": "_Attached: {names}_", "de": "_Angehängt: {names}_"},
    "export.image": {"en": "Image", "de": "Bild"},
    "export.images.one": {"en": "_Image: {names}_", "de": "_Bild: {names}_"},
    "export.images.other": {"en": "_Images: {names}_", "de": "_Bilder: {names}_"},
    "export.sources": {"en": "_Sources: {sources}_", "de": "_Fundstellen: {sources}_"},
    "export.stopped": {"en": "_(Stopped)_", "de": "_(Abgebrochen)_"},
    "export.truncated": {"en": "_(Answer cut short)_", "de": "_(Antwort gekürzt)_"},
    "export.file": {"en": "File", "de": "Datei"},
    # Archive
    "export.readme_name": {"en": "README.txt", "de": "LIESMICH.txt"},
    "export.images_dir": {"en": "images", "de": "bilder"},
    "export.incomplete": {"en": "{name} (incomplete)", "de": "{name} (unvollständig)"},
    "export.skipped": {
        "en": "Skipped (not readable during the export):\n",
        "de": "Übersprungen (beim Export nicht lesbar):\n",
    },
    "export.readme": {
        "en": "Cloudfree Studio export from {stamp}\n\n"
              "Chats: {chats} (chats/*.json to restore, chats/*.md to read)\n"
              "Images: {images} ({dir}/*.png, metadata in {dir}/*.json)\n\n",
        "de": "Cloudfree-Studio-Export vom {stamp}\n\n"
              "Chats: {chats} (chats/*.json zum Wiederherstellen, chats/*.md zum Lesen)\n"
              "Bilder: {images} ({dir}/*.png, Metadaten in {dir}/*.json)\n\n",
    },
    "export.not_included": {
        "en": "Not included: trash folders, log files, models and no access data of any kind.\n",
        "de": "Nicht enthalten: Papierkörbe, Logdateien, Modelle und keinerlei Zugangsdaten.\n",
    },
})


class _Sink:
    """Takes the ZIP bytes; the generator hands them out piece by piece."""

    def __init__(self) -> None:
        self.buf = bytearray()

    def write(self, data: bytes) -> int:
        self.buf += data
        return len(data)

    def flush(self) -> None:
        return None

    def take(self) -> bytes:
        out = bytes(self.buf)
        self.buf.clear()
        return out


def document_label(doc: dict[str, Any], lang: str | None = None) -> str:
    """"Lease.pdf (12 pages)" for the Markdown export and copies."""
    name = str(doc.get("name") or msg("export.document", lang))
    total = doc.get("pages_total")
    unit = {"pdf": "pages", "pptx": "slides"}.get(str(doc.get("kind")))
    if unit and isinstance(total, int):
        return msg(f"export.{unit}.{'one' if total == 1 else 'other'}", lang, name=name, count=str(total))
    return name


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def date_text(day: datetime, lang: str | None = None) -> str:
    """"31.12.2026", in English "Dec 31, 2026": as the web interface writes it into its exports."""
    if (i18n.normalize(lang) or i18n.current_lang()) == "de":
        return day.strftime("%d.%m.%Y")
    return f"{_MONTHS[day.month - 1]} {day.day}, {day.year}"


def time_text(value: Any, lang: str | None = None) -> str:
    """A stored or a local time for people: "31.12.2026, 14:24" or "Dec 31, 2026, 2:24 PM"; "" when it is none."""
    if isinstance(value, str) and value:
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return ""
    if not isinstance(value, datetime):
        return ""
    local = value.astimezone() if value.tzinfo else value
    if (i18n.normalize(lang) or i18n.current_lang()) == "de":
        clock = local.strftime("%H:%M")
    else:
        clock = f"{local.hour % 12 or 12}:{local.minute:02} {'PM' if local.hour >= 12 else 'AM'}"
    return f"{date_text(local, lang)}, {clock}"


SENTENCE_MAX = 200
_SENTENCE_END = re.compile(r"(?<=\w\w\w)[.?!:](?=\s+[^\Wa-zäöüß]|$)|(?=\n)|$")


def full_title(chat: dict[str, Any]) -> str:
    """The title of a chat, not cut off when Studio made it from the first question (`chats.auto_title`)."""
    title = str(chat.get("title") or "")
    asked = next((str(m.get("content") or "") for m in chat.get("messages") or [] if m.get("role") == "user"), "")
    asked = "\n".join(" ".join(line.split()) for line in asked.splitlines() if line.strip())
    start = title.removesuffix("…")
    if start == title or not start or not asked.replace("\n", " ").startswith(start):
        return title
    end = _SENTENCE_END.search(asked, len(start))
    return " ".join(asked[:end.end()].split()).rstrip(".:") if end and end.end() <= SENTENCE_MAX else title


def answer_model(m: dict[str, Any]) -> str | None:
    """Name of the model that wrote this answer; older chats did not store it (None)."""
    stats = m.get("stats")
    name = stats.get("model") if isinstance(stats, dict) else None
    return name if isinstance(name, str) and name.strip() else None


def chat_markdown(chat: dict[str, Any], lang: str | None = None) -> str:
    """A chat as readable Markdown. Labels in `lang` (default: the current language);
    what the person and the chat model wrote stays as it is."""
    lines = [f"# {chat.get('title') or 'Chat'}", ""]
    summary = chat.get("summary")
    if isinstance(summary, str) and summary.strip():
        origin = (chat.get("summary_of") or {}).get("title") or msg("export.earlier_chat", lang)
        lines.append(msg("export.continues", lang, origin=origin))
        lines.extend(f"> {ln}" if ln else ">" for ln in summary.strip().split("\n"))
        lines.append("")
    for m in chat.get("messages") or []:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        who = msg("export.you", lang) if role == "user" else answer_model(m) or msg("export.answer", lang)
        stamp = time_text(m.get("created_at"), lang)
        lines.append(f"## {who}{' · ' + stamp if stamp else ''}")
        lines.append("")
        docs = [d for d in m.get("documents") or [] if isinstance(d, dict)]
        if docs:
            lines.append(msg("export.attached", lang, names=", ".join(document_label(d, lang) for d in docs)))
            lines.append("")
        images = [i for i in m.get("images") or [] if isinstance(i, dict)]
        if images:
            # Names only: the images themselves live in the chat images folder (not in the export)
            names = ", ".join(str(i.get("name") or msg("export.image", lang)) for i in images)
            lines.append(msg("export.images.one" if len(images) == 1 else "export.images.other", lang, names=names))
            lines.append("")
        if chats := export_line(m, lang):
            lines.extend([f"_{chats}_", ""])
        found = [p for p in m.get("wissen") or [] if isinstance(p, dict)]
        if found:
            # Sources from your folders: so that [W1] in the answer stays readable
            lines.append(msg("export.sources", lang, sources="; ".join(source_label(p, lang) for p in found)))
            lines.append("")
        lines.append(choices.plain(m.get("content") or "", role == "assistant").rstrip())
        if m.get("interrupted"):
            lines.append("")
            lines.append(msg("export.stopped", lang))
        elif (m.get("stats") or {}).get("finish_reason") == "length":
            lines.append("")
            lines.append(msg("export.truncated", lang))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def export_name(now: datetime | None = None) -> str:
    return f"studio-export-{(now or datetime.now()).strftime('%Y-%m-%d')}.zip"


def iter_export(
    *,
    chats: ChatStore | None,
    images: ImageStore | None,
    now: datetime | None = None,
    lang: str | None = None,
) -> Iterator[bytes]:
    """ZIP bytes in pieces. Runs synchronously (in the server's thread pool).

    The language (README, Markdown labels, image folder name) is fixed when this is
    called, i.e. inside the request: the generator itself runs later in another thread.
    """
    return _iter_export(chats=chats, images=images, now=now, lang=i18n.normalize(lang) or i18n.current_lang())


def _iter_export(
    *,
    chats: ChatStore | None,
    images: ImageStore | None,
    now: datetime | None,
    lang: str,
) -> Iterator[bytes]:
    images_dir = msg("export.images_dir", lang)
    sink = _Sink()
    stamp = (now or datetime.now()).strftime("%d.%m.%Y %H:%M")
    n_chats = 0
    n_images = 0
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:  # type: ignore[arg-type]
        if chats is not None:
            for summary in chats.list():
                chat = chats.get(summary["id"])
                if chat is None:
                    continue
                zf.writestr(f"chats/{chat['id']}.json", json.dumps(chat, ensure_ascii=False, indent=2))
                zf.writestr(f"chats/{chat['id']}.md", chat_markdown(chat, lang))
                n_chats += 1
                yield sink.take()
        skipped: list[str] = []
        if images is not None:
            for meta in images.all():
                name = meta.get("file") or ""
                path = images.media_path(name)
                if path is None:
                    continue
                # Open first: if the image is gone by now (Trash, renamed) or unreadable,
                # only this one is missing instead of the whole download breaking off.
                try:
                    src = path.open("rb")
                except OSError:
                    skipped.append(path.name)
                    continue
                with src:
                    try:
                        st = os.fstat(src.fileno())
                    except OSError:
                        skipped.append(path.name)
                        continue
                    record = {k: v for k, v in meta.items() if k not in ("url", "thumb_url")}
                    zf.writestr(f"{images_dir}/{meta['id']}.json", json.dumps(record, ensure_ascii=False, indent=2))
                    info = zipfile.ZipInfo(f"{images_dir}/{path.name}", date_time=_zip_time(st.st_mtime))
                    info.compress_type = zipfile.ZIP_STORED  # PNG is already compressed
                    complete = True
                    with zf.open(info, "w", force_zip64=st.st_size > 2**31) as dst:
                        while True:
                            try:
                                block = src.read(CHUNK)
                            except OSError:
                                complete = False
                                break
                            if not block:
                                break
                            dst.write(block)
                            if len(sink.buf) >= CHUNK:
                                yield sink.take()
                if complete:
                    n_images += 1
                else:
                    skipped.append(msg("export.incomplete", lang, name=path.name))
                yield sink.take()
        note = ""
        if skipped:
            note = msg("export.skipped", lang) + "".join(f"- {n}\n" for n in skipped) + "\n"
        zf.writestr(
            msg("export.readme_name", lang),
            msg("export.readme", lang, stamp=stamp, chats=str(n_chats), images=str(n_images), dir=images_dir)
            + note
            + msg("export.not_included", lang),
        )
    yield sink.take()


def _zip_time(mtime: float) -> tuple[int, int, int, int, int, int]:
    t = datetime.fromtimestamp(mtime)
    if t.year < 1980:
        t = datetime(1980, 1, 1)
    return (t.year, t.month, t.day, t.hour, t.minute, t.second)


def source_label(p: dict, lang: str | None = None) -> str:
    """"W1 Contracts/lease.pdf, p. 3" for the Markdown export."""
    place = passage_place(p)
    return f"W{p.get('n')} {p.get('rel') or p.get('name') or msg('export.file', lang)}{', ' + place if place else ''}"
