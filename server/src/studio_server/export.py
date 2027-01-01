"""Export archive: a ZIP with chats, their files, images and videos plus metadata, local only.

The ZIP is streamed while it downloads (no temporary file, no double space on
the SSD). Only what is on an allow list goes in:

- `chats/<id>.json` (stored chat) and `chats/<id>.md` (readable),
- `files/<chat>/<name>` (documents and photos sent in a chat; German: `dateien/`),
- `images/<file>` and `images/<id>.json` (gallery metadata; German: `bilder/`),
- `videos/<title>.mp4` and `videos/<title>.json` (finished videos and films),
- `README.txt` (German: `LIESMICH.txt`).

Never included: access code, session keys, log files, manifests, jobs.json,
trash folders or anything else from the data folder. No folder is walked as a
whole, only chats, what they show, gallery entries and the list of videos.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Generator, Iterable, Iterator

from . import choices, i18n, image_tools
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
    "export.files_dir": {"en": "files", "de": "dateien"},
    "export.incomplete": {"en": "{name} (incomplete)", "de": "{name} (unvollständig)"},
    "export.skipped": {
        "en": "Skipped (not readable during the export):\n",
        "de": "Übersprungen (beim Export nicht lesbar):\n",
    },
    "export.readme": {
        "en": "Cloudfree Studio export from {stamp}\n\n"
              "Chats: {chats} (chats/*.json to restore, chats/*.md to read)\n"
              "The .json files of the chats also hold earlier answers and earlier versions of questions you changed.\n"
              "Files and photos from the chats: {files} ({files_dir}/, one folder for each chat)\n"
              "Images: {images} ({dir}/*.png, metadata in {dir}/*.json)\n"
              "Videos: {videos} (videos/, metadata in videos/*.json)\n\n",
        "de": "Cloudfree-Studio-Export vom {stamp}\n\n"
              "Chats: {chats} (chats/*.json zum Wiederherstellen, chats/*.md zum Lesen)\n"
              "In den .json-Dateien der Chats stehen auch frühere Antworten und frühere Fassungen von Fragen, die du geändert hast.\n"
              "Dateien und Fotos aus den Chats: {files} ({files_dir}/, ein Ordner je Chat)\n"
              "Bilder: {images} ({dir}/*.png, Metadaten in {dir}/*.json)\n"
              "Videos: {videos} (videos/, Metadaten in videos/*.json)\n\n",
    },
    "export.unchosen": {"en": "Not chosen for this archive: {names}\n", "de": "Für dieses Archiv nicht ausgewählt: {names}\n"},
    "export.part.chats": {"en": "chats", "de": "Chats"},
    "export.part.files": {"en": "files and photos from the chats", "de": "Dateien und Fotos aus den Chats"},
    "export.part.images": {"en": "images", "de": "Bilder"},
    "export.part.videos": {"en": "videos", "de": "Videos"},
    "export.text_only": {
        "en": "Studio kept only the text of these files, it is in the chat:\n",
        "de": "Von diesen Dateien hat Studio nur den Text aufgehoben, er steht im Chat:\n",
    },
    "export.not_included": {
        "en": "Not included: everything else in Studio, for example storyboards, templates, notes and settings, "
              "and also trash folders, log files and models. Access data is never included.\n"
              "For everything together, for example to move to another computer, make a backup: Settings > Backup.\n",
        "de": "Nicht enthalten: alles andere in Studio, zum Beispiel Storyboards, Vorlagen, Notizen und Einstellungen, "
              "dazu Papierkörbe, Logdateien und Modelle. Zugangsdaten sind nie dabei.\n"
              "Für alles zusammen, etwa für den Umzug auf einen anderen Computer, mach eine Sicherung: "
              "Einstellungen > Sicherung.\n",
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
    passages: list[dict[str, Any]] = []  # of the last question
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
            # Names only: in the export ZIP the images lie in the folder of this chat
            names = ", ".join(str(i.get("name") or msg("export.image", lang)) for i in images)
            lines.append(msg("export.images.one" if len(images) == 1 else "export.images.other", lang, names=names))
            lines.append("")
        if chats := export_line(m, lang):
            lines.extend([f"_{chats}_", ""])
        found = [p for p in m.get("wissen") or [] if isinstance(p, dict)]
        if found:
            # Sources from your folders: so that [1] in the answer stays readable
            lines.append(msg("export.sources", lang, sources="; ".join(source_label(p, lang) for p in found)))
            lines.append("")
        content = m.get("content") or ""
        if role == "user":
            passages = found
        else:
            content = numbered(content, passages)[0]
        lines.append(choices.plain(content, role == "assistant").rstrip())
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


def images_name(now: datetime | None = None, lang: str | None = None) -> str:
    return f"{msg('app.trash_folder', lang)} {(now or datetime.now()).strftime('%Y-%m-%d')}.zip"


def iter_images(images: list[tuple[dict[str, Any], Path]], details: bool, lang: str | None = None) -> Iterator[bytes]:
    """The chosen images as a ZIP in pieces, each named and prepared like a single download."""
    return _iter_images(images, details, i18n.normalize(lang) or i18n.current_lang())


def _iter_images(images: list[tuple[dict[str, Any], Path]], details: bool, lang: str) -> Iterator[bytes]:
    sink, names, skipped = _Sink(), _names(), []
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:  # type: ignore[arg-type]
        for meta, path in images:
            name = os.path.splitext(image_tools.download_name(meta))[0]
            try:
                data, at = image_tools.download_bytes(meta, path, details), path.stat().st_mtime
            except (OSError, image_tools.BildwerkError):
                skipped.append(name)
                continue
            zf.writestr(zipfile.ZipInfo(names(name, path.suffix.lower() if details else ".png"), date_time=_zip_time(at)), data)
            yield sink.take()
        if skipped:
            zf.writestr(msg("export.readme_name", lang), msg("export.skipped", lang) + "".join(f"- {n}\n" for n in skipped))
    yield sink.take()


def iter_export(
    *,
    chats: ChatStore | None,
    images: ImageStore | None,
    files: Callable[[str], Path | None] | None = None,
    videos: Iterable[tuple[dict[str, Any], Path]] | None = None,
    now: datetime | None = None,
    lang: str | None = None,
) -> Iterator[bytes]:
    """ZIP bytes in pieces. Runs synchronously (in the server's thread pool). None: not chosen by the person.

    `files`: the file of a document or photo in a chat by its id, None when there is none. `videos`: note and film.

    The language (README, Markdown labels, folder names) is fixed when this is
    called, i.e. inside the request: the generator itself runs later in another thread.
    """
    return _iter_export(chats=chats, images=images, files=files if chats is not None else None, videos=videos, now=now,
                        lang=i18n.normalize(lang) or i18n.current_lang())


def _names() -> Callable[[str, str], str]:
    """Names for a folder in the ZIP that work on every system. The same name twice gets " (2)"."""
    taken: set[str] = set()

    def free(name: str, suffix: str = "") -> str:
        clean = " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name).split())[:80].strip(" .") or "Studio"
        if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", clean):
            clean += "_"
        out, n = clean + suffix, 1
        while out.lower() in taken:
            n += 1
            out = f"{clean} ({n}){suffix}"
        taken.add(out.lower())
        return out

    return free


def _chat_files(chat: dict[str, Any], lang: str) -> Iterator[tuple[str, str]]:
    """(id, name) of the documents and photos in a chat, each one once."""
    seen: set[str] = set()
    for message in chat.get("messages") or []:
        for kind, fallback in (("documents", "export.document"), ("images", "export.image")):
            for item in message.get(kind) or []:
                if not isinstance(item, dict) or not item.get("id") or str(item["id"]) in seen:
                    continue
                seen.add(str(item["id"]))
                name = str(item.get("name") or msg(fallback, lang))
                if kind == "images" and not name.lower().endswith((".jpg", ".jpeg")):  # stored as JPEG, whatever it was
                    name = os.path.splitext(name)[0] + ".jpg"
                yield str(item["id"]), name


def _iter_export(
    *,
    chats: ChatStore | None,
    images: ImageStore | None,
    files: Callable[[str], Path | None] | None,
    videos: Iterable[tuple[dict[str, Any], Path]] | None,
    now: datetime | None,
    lang: str,
) -> Iterator[bytes]:
    images_dir, files_dir = msg("export.images_dir", lang), msg("export.files_dir", lang)
    sink = _Sink()
    count = dict.fromkeys(("chats", "files", "images", "videos"), 0)
    skipped: list[str] = []
    text_only: list[str] = []

    def put(kind: str, arcname: str, path: Path, note: tuple[str, dict[str, Any]] | None = None,
            compress: int = zipfile.ZIP_STORED) -> Generator[bytes]:
        """One file, with its metadata before it. What cannot be read is named in the README."""
        label = arcname.partition("/")[2]
        # Open first: if the file is gone by now (Trash, renamed) or unreadable,
        # only this one is missing instead of the whole download breaking off.
        try:
            src = path.open("rb")
        except OSError:
            skipped.append(label)
            return
        with src:
            try:
                st = os.fstat(src.fileno())
            except OSError:
                skipped.append(label)
                return
            if note:
                zf.writestr(note[0], json.dumps(note[1], ensure_ascii=False, indent=2))
            info = zipfile.ZipInfo(arcname, date_time=_zip_time(st.st_mtime))
            info.compress_type = compress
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
            count[kind] += 1
        else:
            skipped.append(msg("export.incomplete", lang, name=label))
        yield sink.take()

    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:  # type: ignore[arg-type]
        folders = _names()
        for summary in chats.list() if chats is not None else ():
            chat = chats.get(summary["id"])  # type: ignore[union-attr]
            if chat is None:
                continue
            zf.writestr(f"chats/{chat['id']}.json", json.dumps(chat, ensure_ascii=False, indent=2))
            zf.writestr(f"chats/{chat['id']}.md", chat_markdown(chat, lang))
            count["chats"] += 1
            yield sink.take()
            if files is None:
                continue
            folder, inside = "", _names()
            for file_id, name in _chat_files(chat, lang):
                path = files(file_id)
                if path is None:
                    text_only.append(name)
                    continue
                folder = folder or folders(str(chat.get("title") or "Chat"))
                stem, dot, suffix = name.rpartition(".")
                yield from put("files", f"{files_dir}/{folder}/{inside(stem or name, dot + suffix if stem else '')}", path,
                               compress=zipfile.ZIP_DEFLATED)
        for meta in images.all() if images is not None else ():
            path = images.media_path(meta.get("file") or "")  # type: ignore[union-attr]
            if path is not None:
                record = {k: v for k, v in meta.items() if k not in ("url", "thumb_url")}
                yield from put("images", f"{images_dir}/{path.name}", path, (f"{images_dir}/{meta['id']}.json", record))
        titles = _names()
        for row, path in videos or ():
            name = titles(str(row.get("title") or "Video"))
            yield from put("videos", f"videos/{name}{path.suffix}", path, (f"videos/{name}.json", row))
        left_out = [part for part, given in (("chats", chats), ("files", files), ("images", images), ("videos", videos)) if given is None]
        zf.writestr(
            msg("export.readme_name", lang),
            msg("export.readme", lang, stamp=time_text(now or datetime.now(), lang), dir=images_dir, files_dir=files_dir,
                **{kind: str(n) for kind, n in count.items()})
            + "".join(msg(key, lang) + "".join(f"- {n}\n" for n in names) + "\n"
                      for key, names in (("export.skipped", skipped), ("export.text_only", text_only)) if names)
            + (msg("export.unchosen", lang, names=", ".join(msg(f"export.part.{part}", lang) for part in left_out)) if left_out else "")
            + msg("export.not_included", lang),
        )
    yield sink.take()


def _zip_time(mtime: float) -> tuple[int, int, int, int, int, int]:
    t = datetime.fromtimestamp(mtime)
    if t.year < 1980:
        t = datetime(1980, 1, 1)
    return (t.year, t.month, t.day, t.hour, t.minute, t.second)


def source_label(p: dict, lang: str | None = None) -> str:
    """"[1] Contracts/lease.pdf, p. 3" for lists of sources in files."""
    place = passage_place(p)
    return f"[{p.get('n')}] {p.get('rel') or p.get('name') or msg('export.file', lang)}{', ' + place if place else ''}"


# A piece of code in its line, or the mark of a passage with the round brackets the chat model often puts around it:
# "[W1]", "[W1, W3]", "([W1])" (web: lib/knowledgeLinks.ts)
_CODE_OR_MARK = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|(\(\s*)?\[\s*(W\d{1,3}(?:\s*[,;]\s*W?\d{1,3})*)\s*\](\s*\))?")
_FENCE = re.compile(r"[\s>*+-]{0,40}(?:\d{1,9}[.)]\s{1,4})?(`{3,}|~{3,})(.*)")


def numbered(content: str, passages: Iterable[Any]) -> tuple[str, list[dict[str, Any]]]:
    """An answer for people outside the chat: "[W1, W3]" becomes "[1] [3]", the numbers on the screen; and the passages
    it names. Code and a number without a passage stay as they are."""
    there = {p["n"]: p for p in passages if isinstance(p, dict) and isinstance(p.get("n"), int)}
    named: set[int] = set()

    def plain(m: re.Match[str]) -> str:
        numbers = [int(n) for n in re.findall(r"\d+", m[3] or "")]
        if there.keys().isdisjoint(numbers):
            return m[0]
        named.update(there.keys() & numbers)
        marks = " ".join(f"[{n}]" if n in there else f"[W{n}]" for n in numbers)
        return marks if m[2] and m[4] else f"{m[2] or ''}{marks}{m[4] or ''}"

    if not there or "[" not in content:
        return content, []
    lines, fence = content.split("\n"), ""
    for i, line in enumerate(lines):
        mark = _FENCE.match(line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = ""
        elif mark and not (mark[1][0] == "`" and "`" in mark[2]):
            fence = mark[1]
        else:
            lines[i] = _CODE_OR_MARK.sub(plain, line)
    return "\n".join(lines), [p for n, p in there.items() if n in named]
