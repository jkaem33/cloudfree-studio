"""One chat as a single, self-contained HTML file (offline export).

`GET /api/chats/{id}/export.html` and the chat menu ("Download as HTML") use this. The file
has one inline `<style>` (light and dark through `prefers-color-scheme`, print styles), no
script, no remote resource: images are data URIs, Markdown, code and math are rendered to
static HTML on the server (`markdown_html.py`). A strict Content-Security-Policy meta tag
(`default-src 'none'`) makes a browser refuse anything else, even if a later change slipped
something in.

What goes in follows the Markdown export (`export.chat_markdown`): title, model, persona,
created and export date, every question and answer with its time, attached documents
(names only), passages from your folders (sources), notes for stopped and cut-off answers.
Thinking text is never exported. Images attached to a question are embedded as the stored
JPEG copies; images ordered from the chat (`auftraege`) as their gallery preview, else by
name. All images together may take `IMAGE_BUDGET` bytes; past that an image is named only.
"""

from __future__ import annotations

import base64
import logging
import re
from datetime import datetime
from typing import Any, Callable

from . import i18n
from .chat_sources import export_line
from .export import answer_model, document_label, numbered, source_label, time_text
from .i18n import msg
from .markdown_html import Room, esc, render

log = logging.getLogger("studio.chat_html")

IMAGE_BUDGET = 25 * 1024 * 1024
CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

i18n.register({
    "chathtml.you": {"en": "You", "de": "Du"},
    "chathtml.exported": {"en": "Exported {date}", "de": "Exportiert am {date}"},
    "chathtml.created": {"en": "Created {date}", "de": "Erstellt am {date}"},
    "chathtml.model": {"en": "Model: {model}", "de": "Modell: {model}"},
    "chathtml.persona": {"en": "Persona: {persona}", "de": "Rolle: {persona}"},
    "chathtml.version_line": {
        "en": "Exported from Cloudfree Studio {version}, offline on this computer.",
        "de": "Exportiert aus Cloudfree Studio {version}, offline auf diesem Computer.",
    },
    "chathtml.image_omitted": {
        "en": "Image “{name}” not embedded (the export is already large).",
        "de": "Bild „{name}“ nicht eingebettet (der Export ist schon groß).",
    },
    "chathtml.image_missing": {"en": "Image “{name}” (no longer available)", "de": "Bild „{name}“ (nicht mehr vorhanden)"},
    "chathtml.image_ordered": {"en": "Image ordered: {prompt}", "de": "Bestelltes Bild: {prompt}"},
    "chathtml.document": {"en": "Attached: {names}", "de": "Angehängt: {names}"},
    "chathtml.sources": {"en": "Sources: {sources}", "de": "Fundstellen: {sources}"},
    "chathtml.stopped": {"en": "(Stopped)", "de": "(Abgebrochen)"},
    "chathtml.truncated": {"en": "(Answer cut short)", "de": "(Antwort gekürzt)"},
    "chathtml.continues": {"en": "Continues “{origin}”. Summary:", "de": "Fortsetzung von „{origin}“. Zusammenfassung:"},
    "chathtml.earlier_chat": {"en": "an earlier chat", "de": "einem früheren Chat"},
    "chathtml.image": {"en": "Image", "de": "Bild"},
})

STYLE = """
:root{color-scheme:light dark;--bg:#ffffff;--fg:#1c1c1e;--muted:#5b5b60;--line:#d4d4d8;--card:#f4f4f5;
--you:#e2f1e9;--accent:#0a5f42;--code:#f4f4f5;--quote:#52525b}
@media (prefers-color-scheme:dark){:root{--bg:#18181b;--fg:#ffffff;--muted:#a1a1aa;--line:#3f3f46;
--card:#27272a;--you:#17392d;--accent:#7fe0b9;--code:#27272a;--quote:#c4c4cc}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",
Roboto,"Helvetica Neue",Arial,sans-serif}
main{max-width:46rem;margin:0 auto;padding:2rem 1.25rem 4rem}
header{border-bottom:1px solid var(--line);margin-bottom:1.5rem;padding-bottom:1rem}
h1{font-size:1.6rem;line-height:1.25;margin:0 0 .5rem;overflow-wrap:anywhere}
.meta{color:var(--muted);font-size:.9rem;margin:.15rem 0}
article{border:1px solid var(--line);border-radius:12px;padding:.75rem 1rem;margin:0 0 1rem;background:var(--bg)}
article.you{background:var(--you)}
article h2{font-size:.95rem;margin:0 0 .4rem;display:flex;flex-wrap:wrap;gap:.25rem .75rem;align-items:baseline}
article h2 time{color:var(--muted);font-weight:400;font-size:.85rem}
.body{overflow-wrap:anywhere}
.body>:first-child{margin-top:0}.body>:last-child{margin-bottom:0}
.note{color:var(--muted);font-size:.9rem;font-style:italic;margin:.4rem 0}
.summary{border-left:3px solid var(--line);padding:.25rem 0 .25rem 1rem;margin:0 0 1.5rem;color:var(--quote)}
a{color:var(--accent);text-decoration:underline}
code{font:.9em/1.4 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;background:var(--code);border-radius:4px;
padding:.1em .3em}
pre{background:var(--code);border:1px solid var(--line);border-radius:8px;padding:.75rem;overflow-x:auto;
white-space:pre-wrap;overflow-wrap:anywhere}
pre code{background:none;padding:0;font-size:.85rem}
blockquote{border-left:3px solid var(--line);margin:.75rem 0;padding:0 0 0 1rem;color:var(--quote)}
.table{overflow-x:auto;margin:.75rem 0}
table{border-collapse:collapse;min-width:50%}
th,td{border:1px solid var(--line);padding:.35rem .6rem;vertical-align:top}
th{background:var(--card)}
hr{border:0;border-top:1px solid var(--line);margin:1.25rem 0}
h3,h4,h5,h6{line-height:1.3;margin:1rem 0 .4rem}
h3{font-size:1.2rem}h4{font-size:1.08rem}h5,h6{font-size:1rem}
figure{margin:.5rem 0}
figure img{display:block;max-width:100%;height:auto;border-radius:8px;border:1px solid var(--line)}
sup{font-size:.75em;line-height:0}
li:has(>input){list-style:none}li>input{margin:0 .4em 0 -1.4em}
.footnotes{border-top:1px solid var(--line);margin-top:1rem;font-size:.9rem;color:var(--quote)}.footnotes p{margin:0}
figcaption{color:var(--muted);font-size:.85rem;margin-top:.25rem;overflow-wrap:anywhere}
.math-block{overflow-x:auto;margin:.75rem 0}
math[display=block]{overflow-x:auto;margin:.75rem 0}
.img-alt{color:var(--muted)}
footer{color:var(--muted);font-size:.85rem;border-top:1px solid var(--line);margin-top:2rem;padding-top:1rem}
@media print{:root{--bg:#fff;--fg:#000;--muted:#444;--line:#bbb;--card:#f2f2f2;--you:#f5f5f5;--code:#f2f2f2;
--accent:#000;--quote:#333}main{max-width:none;padding:0}
tr,figure,.math-block{break-inside:avoid}h2,h3,h4,h5,h6{break-after:avoid}p,li{orphans:3;widows:3}
.table{overflow:visible}table{font-size:9pt;hyphens:auto}table:has(tr>:nth-child(6)){font-size:7.5pt}
table:has(tr>:nth-child(9)){font-size:6pt}pre{white-space:pre-wrap}a{color:inherit}}
""".strip()


def _time(value: Any, lang: str) -> str:
    """A stored time as <time>, "" when it is none."""
    text = time_text(value, lang)
    return f'<time datetime="{esc(str(value))}">{esc(text)}</time>' if text else ""


def _data_uri(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


ImageLoader = Callable[[str], "tuple[bytes, str] | None"]


class _Budget:
    def __init__(self, limit: int) -> None:
        self.left = limit

    def take(self, size: int) -> bool:
        if size > self.left:
            return False
        self.left -= size
        return True


def chat_html(chat: dict[str, Any], *, lang: str | None = None, **more: Any) -> str:
    """The whole HTML document for one chat, everything in it in `lang` (`_page` has the other arguments)."""
    with i18n.use_lang(i18n.normalize(lang) or i18n.current_lang()) as language:
        return _page(chat, lang=language, **more)


def _page(
    chat: dict[str, Any],
    *,
    lang: str,
    version: str = "",
    persona: str | None = None,
    chat_image: ImageLoader | None = None,
    gallery_image: ImageLoader | None = None,
    now: datetime | None = None,
    image_budget: int = IMAGE_BUDGET,
) -> str:
    """`chat_image(id)` / `gallery_image(image_id)` return `(bytes, mime)` or None; they run
    in the caller's thread (the route calls this in a worker thread).
    """
    budget, room = _Budget(image_budget), Room()
    title = str(chat.get("title") or "Chat")
    now = now or datetime.now()
    parts: list[str] = []
    meta: list[str] = []
    # only the names stored with the answers: the model that is active now may have written none of them
    names = dict.fromkeys(n for m in chat.get("messages") or [] if isinstance(m, dict) and (n := answer_model(m)))
    if names:
        meta.append(msg("chathtml.model", lang, model=esc(", ".join(names))))
    if persona:
        meta.append(msg("chathtml.persona", lang, persona=esc(persona)))
    if created := _time(chat.get("created_at"), lang):
        meta.append(msg("chathtml.created", lang, date=created))
    meta.append(msg("chathtml.exported", lang, date=f'<time datetime="{esc(now.isoformat(timespec="seconds"))}">'
                                                    f'{esc(time_text(now, lang))}</time>'))
    parts.append(f"<header><h1>{esc(title)}</h1>" + "".join(f'<p class="meta">{m}</p>' for m in meta) + "</header>")

    summary = chat.get("summary")
    if isinstance(summary, str) and summary.strip():
        origin = (chat.get("summary_of") or {}).get("title") or msg("chathtml.earlier_chat", lang)
        parts.append(
            f'<section class="summary"><p class="note">{esc(msg("chathtml.continues", lang, origin=str(origin)))}</p>'
            f'<div class="body">{render(summary.strip(), room=room)}</div></section>'
        )

    passages: list[dict[str, Any]] = []  # of the last question
    for m in chat.get("messages") or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role not in ("user", "assistant") or m.get("partial"):
            continue
        if role == "user":
            passages = m.get("wissen") or []
        elif passages:
            m = {**m, "content": numbered(str(m.get("content") or ""), passages)[0]}
        parts.append(_message(m, lang, chat_image, gallery_image, budget, room))

    parts.append(f"<footer><p>{esc(msg('chathtml.version_line', lang, version=version or ''))}</p></footer>")
    head = (
        "<!doctype html>\n"
        f'<html lang="{lang}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        '<meta name="referrer" content="no-referrer">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">\n'
        f'<meta name="generator" content="Cloudfree Studio {esc(version)}">\n'
        f"<title>{esc(title)}</title>\n<style>\n{STYLE}\n</style>\n</head>\n"
    )
    return head + "<body>\n<main>\n" + "\n".join(parts) + "\n</main>\n</body>\n</html>\n"


def _message(
    m: dict[str, Any],
    lang: str,
    chat_image: ImageLoader | None,
    gallery_image: ImageLoader | None,
    budget: _Budget,
    room: Room,
) -> str:
    you = m.get("role") == "user"
    who = msg("chathtml.you", lang) if you else answer_model(m) or msg("export.answer", lang)
    stamp = _time(m.get("created_at"), lang)
    time_html = f" {stamp}" if stamp else ""
    out = [f'<article class="{"you" if you else "model"}">', f"<h2><span>{esc(who)}</span>{time_html}</h2>"]

    docs = [d for d in m.get("documents") or [] if isinstance(d, dict)]
    if docs:
        names = ", ".join(document_label(d, lang) for d in docs)
        out.append(f'<p class="note">{esc(msg("chathtml.document", lang, names=names))}</p>')
    if chats := export_line(m, lang):
        out.append(f'<p class="note">{esc(chats)}</p>')
    found = [p for p in m.get("wissen") or [] if isinstance(p, dict)]
    if found:
        sources = "; ".join(source_label(p, lang) for p in found)
        out.append(f'<p class="note">{esc(msg("chathtml.sources", lang, sources=sources))}</p>')

    for img in [i for i in m.get("images") or [] if isinstance(i, dict)]:
        name = str(img.get("name") or msg("chathtml.image", lang))
        loaded = load_image(chat_image, str(img.get("id") or ""))
        out.append(_figure(loaded, name, lang, budget))

    content = str(m.get("content") or "")
    if content.strip():
        out.append(f'<div class="body">{render(content, answer=not you, room=room)}</div>')

    for a in [a for a in m.get("auftraege") or [] if isinstance(a, dict)] if not you else []:
        prompt = str(a.get("prompt") or "")
        name = str(a.get("sheet") or msg("chathtml.image", lang))
        loaded = load_image(gallery_image, str(a.get("image_id") or "")) if a.get("image_id") else None
        caption = msg("chathtml.image_ordered", lang, prompt=prompt) if prompt else name
        out.append(_figure(loaded, name, lang, budget, caption=caption, missing_note=False))

    if m.get("interrupted") or m.get("stopped"):
        out.append(f'<p class="note">{esc(msg("chathtml.stopped", lang))}</p>')
    elif (m.get("stats") or {}).get("finish_reason") == "length":
        out.append(f'<p class="note">{esc(msg("chathtml.truncated", lang))}</p>')
    out.append("</article>")
    return "\n".join(out)


def load_image(loader: ImageLoader | None, key: str) -> tuple[bytes, str] | None:
    if loader is None or not key:
        return None
    try:
        return loader(key)
    except Exception:  # noqa: BLE001 - a missing image never breaks the export
        log.warning("Image for the HTML export not readable", exc_info=True)
        return None


def _figure(
    loaded: tuple[bytes, str] | None,
    name: str,
    lang: str,
    budget: _Budget,
    *,
    caption: str | None = None,
    missing_note: bool = True,
) -> str:
    label = caption or name
    if loaded is None:
        text = msg("chathtml.image_missing", lang, name=name) if missing_note else label
        return f'<p class="note">{esc(text)}</p>'
    data, mime = loaded
    if mime not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
        return f'<p class="note">{esc(label)}</p>'
    if not budget.take(len(data) * 4 // 3 + 64):
        return f'<p class="note">{esc(msg("chathtml.image_omitted", lang, name=name))}</p>'
    return (
        f'<figure><img src="{_data_uri(data, mime)}" alt="{esc(label)}" loading="lazy">'
        f"<figcaption>{esc(label)}</figcaption></figure>"
    )


def file_names(title: str, day: datetime, suffix: str = "html") -> tuple[str, str]:
    """(ASCII fallback, UTF-8 name) for Content-Disposition, cleaned like the web's markdownFileName."""
    base = " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title or "").split())
    if len(base) > 80:  # not in the middle of a word
        base = base[:80].rpartition(" ")[0] or base[:80]
    base = base.rstrip(" .…,;–-") or "Chat"
    stamp = day.strftime("%Y-%m-%d")
    return f"chat-{stamp}.{suffix}", f"{base} {stamp}.{suffix}"
