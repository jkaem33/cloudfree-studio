"""Export-Archiv: ein ZIP mit Chats und Bildern samt Metadaten, nur lokal.

Das ZIP wird beim Herunterladen gestreamt (keine Zwischendatei, kein doppelter
Platz auf der SSD). Hinein kommt nur, was auf einer Positivliste steht:

- `chats/<id>.json` (gespeicherter Chat) und `chats/<id>.md` (lesbar),
- `bilder/<datei>` und `bilder/<id>.json` (Metadaten aus der Galerie),
- `LIESMICH.txt`.

Nie dabei: Zugangscode, Sitzungsschlüssel, Logdateien, Manifeste, jobs.json,
Papierkörbe oder sonst etwas aus `daten/`. Es wird kein Ordner pauschal
durchlaufen, nur Chat-IDs und Galerie-Einträge.
"""

from __future__ import annotations

import json
import os
import zipfile
from datetime import datetime
from typing import Any, Iterator

from .chats import ChatStore
from .images import ImageStore
from .wissen import where as passage_place

CHUNK = 1024 * 1024


class _Sink:
    """Nimmt die ZIP-Bytes auf; der Generator gibt sie stückweise ab."""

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


def document_label(doc: dict[str, Any]) -> str:
    """„Mietvertrag.pdf (12 Seiten)“ für Markdown-Export und Kopie."""
    name = str(doc.get("name") or "Dokument")
    total = doc.get("pages_total")
    if doc.get("kind") == "pdf" and isinstance(total, int):
        return f"{name} ({total} {'Seite' if total == 1 else 'Seiten'})"
    return name


def chat_markdown(chat: dict[str, Any]) -> str:
    lines = [f"# {chat.get('title') or 'Chat'}", ""]
    summary = chat.get("summary")
    if isinstance(summary, str) and summary.strip():
        origin = (chat.get("summary_of") or {}).get("title") or "einem früheren Chat"
        lines.append(f"> Fortsetzung von „{origin}“. Zusammenfassung:")
        lines.extend(f"> {ln}" if ln else ">" for ln in summary.strip().split("\n"))
        lines.append("")
    for m in chat.get("messages") or []:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        who = "Du" if role == "user" else "Qwen"
        stamp = m.get("created_at") or ""
        lines.append(f"## {who}{' · ' + stamp if stamp else ''}")
        lines.append("")
        docs = [d for d in m.get("documents") or [] if isinstance(d, dict)]
        if docs:
            lines.append("_Angehängt: " + ", ".join(document_label(d) for d in docs) + "_")
            lines.append("")
        images = [i for i in m.get("images") or [] if isinstance(i, dict)]
        if images:
            # Nur die Namen: die Bilder selbst liegen in daten/chatbilder (nicht im Export)
            word = "Bild" if len(images) == 1 else "Bilder"
            lines.append(f"_{word}: " + ", ".join(str(i.get("name") or "Bild") for i in images) + "_")
            lines.append("")
        found = [p for p in m.get("wissen") or [] if isinstance(p, dict)]
        if found:
            # Fundstellen aus deinen Ordnern: damit [W1] in der Antwort lesbar bleibt
            lines.append("_Fundstellen: " + "; ".join(source_label(p) for p in found) + "_")
            lines.append("")
        lines.append((m.get("content") or "").rstrip())
        if m.get("interrupted"):
            lines.append("")
            lines.append("_(Abgebrochen)_")
        elif (m.get("stats") or {}).get("finish_reason") == "length":
            lines.append("")
            lines.append("_(Antwort gekürzt)_")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def export_name(now: datetime | None = None) -> str:
    return f"studio-export-{(now or datetime.now()).strftime('%Y-%m-%d')}.zip"


def iter_export(
    *,
    chats: ChatStore | None,
    images: ImageStore | None,
    now: datetime | None = None,
) -> Iterator[bytes]:
    """ZIP-Bytes in Stücken. Läuft synchron (im Threadpool des Servers)."""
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
                zf.writestr(f"chats/{chat['id']}.md", chat_markdown(chat))
                n_chats += 1
                yield sink.take()
        skipped: list[str] = []
        if images is not None:
            for meta in images.all():
                name = meta.get("file") or ""
                path = images.media_path(name)
                if path is None:
                    continue
                # Erst öffnen: Ist das Bild inzwischen weg (Papierkorb, umbenannt) oder
                # unlesbar, fehlt nur dieses eine, statt dass der ganze Download abreißt.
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
                    zf.writestr(f"bilder/{meta['id']}.json", json.dumps(record, ensure_ascii=False, indent=2))
                    info = zipfile.ZipInfo(f"bilder/{path.name}", date_time=_zip_time(st.st_mtime))
                    info.compress_type = zipfile.ZIP_STORED  # PNG ist schon komprimiert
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
                    skipped.append(f"{path.name} (unvollständig)")
                yield sink.take()
        note = ""
        if skipped:
            note = "Übersprungen (beim Export nicht lesbar):\n" + "".join(f"- {n}\n" for n in skipped) + "\n"
        zf.writestr(
            "LIESMICH.txt",
            (
                f"Cloudfree-Studio-Export vom {stamp}\n\n"
                f"Chats: {n_chats} (chats/*.json zum Wiederherstellen, chats/*.md zum Lesen)\n"
                f"Bilder: {n_images} (bilder/*.png, Metadaten in bilder/*.json)\n\n"
                + note
                + "Nicht enthalten: Papierkörbe, Logdateien, Modelle und keinerlei Zugangsdaten.\n"
            ),
        )
    yield sink.take()


def _zip_time(mtime: float) -> tuple[int, int, int, int, int, int]:
    t = datetime.fromtimestamp(mtime)
    if t.year < 1980:
        t = datetime(1980, 1, 1)
    return (t.year, t.month, t.day, t.hour, t.minute, t.second)


def source_label(p: dict) -> str:
    """„W1 Verträge/miete.pdf, S. 3“ für den Markdown-Export."""
    place = passage_place(p)
    return f"W{p.get('n')} {p.get('rel') or p.get('name') or 'Datei'}{', ' + place if place else ''}"
