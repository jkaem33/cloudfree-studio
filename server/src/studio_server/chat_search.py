"""Chat search: full text over titles, messages and attached documents of all chats.

Case, accents and ß/ss do not matter ("strasse" finds "Straße", "uber" finds "über").
Several words must all occur in the chat, not in the same message; "in quotes" searches
a phrase. Hits come with short snippets and marks (character ranges in the snippet), so
the interface needs no search of its own.

The chats are JSON files. So that not every keystroke reads all files again, the search
remembers read chats with their folded text until a file's size or modification time
changes.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .chats import ID_RE, ChatStore, display_title
from .documents import default_doc_name

QUERY_MIN = 2
QUERY_MAX = 200
RESULT_LIMIT = 50
HITS_PER_CHAT = 3
SNIPPET_CHARS = 150
SNIPPET_BEFORE = 48
TERMS_MAX = 8


def fold(text: str) -> tuple[str, list[int]]:
    """Folded text and, for every character, its position in the original."""
    out: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(text):
        if ch.isspace():
            out.append(" ")
            idx.append(i)
            continue
        if ch.isascii():
            out.append(ch.lower())
            idx.append(i)
            continue
        folded = unicodedata.normalize("NFKD", ch.casefold())
        for c in folded:
            if unicodedata.combining(c):
                continue
            out.append(c)
            idx.append(i)
    return "".join(out), idx


def fold_plain(text: str) -> str:
    return fold(text)[0]


def parse_terms(query: str) -> list[str]:
    """Search words (folded); „…“ or "…" keep a phrase together."""
    query = query.replace("„", '"').replace("“", '"').replace("”", '"')
    terms: list[str] = []
    for phrase, word in re.findall(r'"([^"]+)"|(\S+)', query):
        t = " ".join(fold_plain(phrase or word).split()).strip(".,;:!?()[]{}'")
        if t and t not in terms:
            terms.append(t)
    # shorter words contained in longer ones add nothing
    terms = [t for t in terms if not any(t != o and t in o for o in terms)]
    return terms[:TERMS_MAX]


def spans(folded: str, idx: list[int], terms: list[str]) -> list[tuple[int, int]]:
    """Positions of all words in the original (start, end), sorted and merged."""
    found: list[tuple[int, int]] = []
    for t in terms:
        start = folded.find(t)
        while start >= 0:
            end = start + len(t) - 1
            found.append((idx[start], idx[end] + 1))
            start = folded.find(t, start + len(t))
    found.sort()
    merged: list[tuple[int, int]] = []
    for s, e in found:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def snippet(text: str, found: list[tuple[int, int]], size: int = SNIPPET_CHARS) -> tuple[str, list[list[int]]]:
    """Snippet around the first hit, whitespace collapsed, with marks."""
    if not found:
        return "", []
    first_s, first_e = found[0]
    start = max(0, first_s - SNIPPET_BEFORE)
    if start > 0:
        # start at the beginning of a word
        space = text.rfind(" ", max(0, start - 16), first_s)
        start = space + 1 if space >= 0 else start
    end = min(len(text), max(start + size, first_e))
    if end < len(text):
        space = text.find(" ", end, min(len(text), end + 16))
        end = space if space >= 0 else end
    out: list[str] = []
    pos_map: dict[int, int] = {}
    prev_space = False
    for i in range(start, end):
        ch = text[i]
        if ch.isspace():
            if prev_space or not out:
                pos_map[i] = len(out)
                continue
            ch = " "
            prev_space = True
        else:
            prev_space = False
        pos_map[i] = len(out)
        out.append(ch)
    pos_map[end] = len(out)
    lead = "…" if start > 0 else ""
    tail = "…" if end < len(text) else ""
    body = "".join(out).rstrip()
    marks: list[list[int]] = []
    for s, e in found:
        if e <= start or s >= end:
            continue
        s2 = pos_map.get(max(s, start), 0) + len(lead)
        e2 = pos_map.get(min(e, end), len(out)) + len(lead)
        e2 = min(e2, len(lead) + len(body))
        if e2 > s2:
            marks.append([s2, e2])
    return lead + body + tail, marks


@dataclass
class _Part:
    kind: str  # "message" | "document"
    text: str
    message_id: str | None
    role: str | None
    document: dict[str, Any] | None = None
    _folded: tuple[str, list[int]] | None = field(default=None, repr=False)

    def folded(self) -> tuple[str, list[int]]:
        if self._folded is None:
            self._folded = fold(self.text)
        return self._folded


@dataclass
class _Entry:
    id: str
    title: str
    updated_at: str
    pinned: bool
    parts: list[_Part]
    _title_folded: tuple[str, list[int]] | None = None

    def title_folded(self) -> tuple[str, list[int]]:
        if self._title_folded is None:
            self._title_folded = fold(self.title)
        return self._title_folded


def _entry(chat: dict[str, Any]) -> _Entry:
    parts: list[_Part] = []
    for m in chat.get("messages") or []:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        if m.get("content"):
            parts.append(_Part("message", m["content"], m.get("id"), role))
        for d in m.get("documents") or []:
            if not isinstance(d, dict):
                continue
            name = str(d.get("name") or default_doc_name())
            ref = {"id": d.get("id"), "name": name}
            parts.append(_Part("document", name, m.get("id"), role, {**ref, "page": None}))
            pdf = d.get("kind") == "pdf"
            for p in d.get("pages") or []:
                if isinstance(p, dict) and p.get("text"):
                    parts.append(
                        _Part("document", str(p["text"]), m.get("id"), role, {**ref, "page": p.get("n") if pdf else None})
                    )
    return _Entry(
        id=chat["id"],
        title=chat.get("title") or "",
        updated_at=chat.get("updated_at") or "",
        pinned=bool(chat.get("pinned")),
        parts=parts,
    )


class ChatSearch:
    def __init__(self, store: ChatStore) -> None:
        self.store = store
        self._cache: dict[str, tuple[tuple[int, int], _Entry]] = {}
        self._lock = threading.Lock()

    def _entries(self) -> list[_Entry]:
        out: list[_Entry] = []
        seen: set[str] = set()
        for path in self.store.dir.glob("*.json"):
            if not ID_RE.match(path.stem):
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            key = (st.st_size, st.st_mtime_ns)
            seen.add(path.name)
            cached = self._cache.get(path.name)
            if cached and cached[0] == key:
                out.append(cached[1])
                continue
            chat = self.store._read(path)
            if chat is None:
                self._cache.pop(path.name, None)
                continue
            entry = _entry(chat)
            self._cache[path.name] = (key, entry)
            out.append(entry)
        for name in list(self._cache):
            if name not in seen:
                del self._cache[name]
        return out

    def search(self, query: str, limit: int = RESULT_LIMIT) -> dict[str, Any]:
        terms = parse_terms(query[:QUERY_MAX])
        if not terms or sum(len(t) for t in terms) < QUERY_MIN:
            return {"query": query, "terms": terms, "results": [], "total": 0, "truncated": False}
        with self._lock:
            entries = self._entries()
        results: list[tuple[tuple[int, str], dict[str, Any]]] = []
        for e in entries:
            title_f, title_idx = e.title_folded()
            covered = {t for t in terms if t in title_f}
            matched: list[_Part] = []
            for p in e.parts:
                f, _ = p.folded()
                here = [t for t in terms if t in f]
                if here:
                    matched.append(p)
                    covered.update(here)
            if len(covered) < len(terms):
                continue
            hits = []
            for p in matched[:HITS_PER_CHAT]:
                f, idx = p.folded()
                text, marks = snippet(p.text, spans(f, idx, terms))
                hit: dict[str, Any] = {
                    "message_id": p.message_id,
                    "role": p.role,
                    "snippet": text,
                    "marks": marks,
                }
                if p.document is not None:
                    hit["document"] = p.document
                hits.append(hit)
            title_marks = [[s, en] for s, en in spans(title_f, title_idx, terms)]
            title_score = sum(1 for t in terms if t in title_f)
            results.append(
                (
                    (title_score, e.updated_at),
                    {
                        "id": e.id,
                        "title": display_title(e.title),
                        "updated_at": e.updated_at,
                        "pinned": e.pinned,
                        "title_marks": title_marks,
                        "hits": hits,
                        "hit_count": len(matched),
                    },
                )
            )
        results.sort(key=lambda r: r[0], reverse=True)
        total = len(results)
        return {
            "query": query,
            "terms": terms,
            "results": [r[1] for r in results[:limit]],
            "total": total,
            "truncated": total > limit,
        }
