"""Chat search: full text over titles, messages and attached documents of all chats.

Case, accents and ß/ss do not matter ("strasse" finds "Straße", "uber" finds "über").
Several words must all occur in the chat, not in the same message; "in quotes" searches
a phrase. The hits of a chat begin with the messages that hold the most of the words, whole
words before parts of words. Hits come with short snippets and marks (character ranges in
the snippet), so the interface needs no search of its own.

The chats are JSON files. So that not every keystroke reads all files again, the search
remembers read chats with their folded text until a file's size or modification time
changes.

`recall` finds passages of earlier chats for a question ("What did we decide about the
heating?"), so the model can answer with them. It ranks instead of filtering: rare words
count more (BM25), endings and German compounds do not matter much ("Heizung" finds
"Gasheizung" and "Heizungen"). It needs no model and no index. A question that asks about
earlier chats is recognised by `asks_back`.
"""

from __future__ import annotations

import math
import re
import threading
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from . import i18n
from .chats import ID_RE, ChatStore, display_title
from .documents import PAGED, default_doc_name
from .i18n import msg

i18n.register({
    "search.said.user": {"en": "User:", "de": "Nutzer:"},
    "search.said.assistant": {"en": "Assistant:", "de": "Assistent:"},
})

QUERY_MIN = 2
QUERY_MAX = 200
RESULT_LIMIT = 50
HITS_PER_CHAT = 3
SNIPPET_CHARS = 150
SNIPPET_BEFORE = 48
PIECE_CHARS = 4096
TERMS_MAX = 8
NEAR_CHARS = SNIPPET_CHARS - SNIPPET_BEFORE
PLACES_MAX = 200  # places of a word that are looked at for the best snippet: a long text can hold millions


class _FoldTable(dict):
    """Code point -> folded text, filled on first use (for `str.translate`)."""

    def __missing__(self, code: int) -> str:
        ch = chr(code)
        if ch.isspace():
            folded = " "
        elif ch.isascii():
            folded = ch.lower()
        else:
            folded = "".join(c for c in unicodedata.normalize("NFKD", ch.casefold()) if not unicodedata.combining(c))
        self[code] = folded
        return folded


_FOLD = _FoldTable()


def fold_plain(text: str) -> str:
    """Folded text without positions: this is what the search keeps in memory."""
    return text.translate(_FOLD)


def fold(text: str) -> tuple[str, list[int]]:
    """Folded text and, for every character, its position in the original.

    The positions need far more memory than the text. They are worked out only for the few
    texts whose snippet is shown, and never kept."""
    idx: list[int] = []
    for i, ch in enumerate(text):
        idx.extend([i] * len(_FOLD[ord(ch)]))
    return fold_plain(text), idx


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
    # the first hit as a whole; hits that touch are one, and that one can be as long as the text
    end = min(len(text), max(start + size, min(first_e, start + 2 * size)))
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
        if s >= end:
            break
        if e <= start:
            continue
        s2 = pos_map.get(max(s, start), 0) + len(lead)
        e2 = pos_map.get(min(e, end), len(out)) + len(lead)
        e2 = min(e2, len(lead) + len(body))
        if e2 > s2:
            marks.append([s2, e2])
    return lead + body + tail, marks


def _is_word(folded: str, start: int, end: int) -> bool:
    return not (start and folded[start - 1].isalnum()) and not folded[end:end + 1].isalnum()


def _has_word(folded: str, term: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", folded) is not None


def _best_place(folded: str, terms: list[str]) -> int:
    """Where the most of the words stand close together, whole words before parts of words; -1 without any."""
    counts = [(n, t) for t in terms if (n := folded.count(t))]
    if not counts:
        return -1
    rarest = min(counts)[1]
    best, place = (0, 0), -1
    start = folded.find(rarest)
    for _ in range(PLACES_MAX):
        if start < 0:
            break
        # after this word, around it and before it: as much as one snippet shows
        for begin in (start, start - NEAR_CHARS // 2, start + len(rarest) - NEAR_CHARS):
            begin = max(0, min(begin, start))
            near = {t: at for _, t in counts if (at := folded.find(t, begin, max(begin + NEAR_CHARS, start + len(t)))) >= 0}
            score = (len(near), sum(_is_word(folded, at, at + len(t)) for t, at in near.items()))
            if score > best:
                best, place = score, min(near.values())
        if best == (len(terms), len(terms)):
            break
        start = folded.find(rarest, start + len(rarest))
    return place


def hit_snippet(text: str, folded: str, terms: list[str]) -> tuple[str, list[list[int]]]:
    """`snippet` of a text whose folded form is known, around the best place. Only what stands there is worked out."""
    first = _best_place(folded, terms)
    if first < 0:
        return "", []
    # folding goes character by character: the pieces of the text give the pieces of the folded text
    at = done = 0
    while (more := done + len(fold_plain(text[at:at + PIECE_CHARS]))) <= first:
        at, done = at + PIECE_CHARS, more
    begin = max(0, at - PIECE_CHARS)
    near = [(s + begin, e + begin) for s, e in spans(*fold(text[begin:at + 2 * PIECE_CHARS]), terms)]
    # `done` is the folded length up to `at`: the place itself, in the original
    place = at + next((i for i, _ in enumerate(text[at:at + PIECE_CHARS]) if done + len(fold_plain(text[at:at + i + 1])) > first), 0)
    return snippet(text, [(s, e) for s, e in near if e > place] or [(at, at)])


@dataclass
class _Part:
    kind: str  # "message" | "document"
    text: str
    message_id: str | None
    role: str | None
    document: dict[str, Any] | None = None
    _folded: str | None = field(default=None, repr=False)

    def folded(self) -> str:
        if self._folded is None:
            self._folded = fold_plain(self.text)
        return self._folded


@dataclass
class _Entry:
    id: str
    title: str
    updated_at: str
    pinned: bool
    archived: bool
    parts: list[_Part]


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
            paged = d.get("kind") in PAGED
            for p in d.get("pages") or []:
                if isinstance(p, dict) and p.get("text"):
                    parts.append(
                        _Part("document", str(p["text"]), m.get("id"), role, {**ref, "page": p.get("n") if paged else None})
                    )
    return _Entry(
        id=chat["id"],
        title=chat.get("title") or "",
        updated_at=chat.get("updated_at") or "",
        pinned=bool(chat.get("pinned")),
        archived=bool(chat.get("archived_at")),
        parts=parts,
    )


RECALL_LIMIT = 5
RECALL_PER_CHAT = 2
RECALL_CHARS = 1200

# Words that say nothing about the subject (folded), also the ones of the question itself
_STOP = frozenset("""
aber alle allem allen aller alles als also am an auch auf aus bei beim bin bis bist da dabei damit dann das dass dazu dein
deine dem den denn der des die dies diese diesem diesen dieser dieses doch dort du durch ein eine einem einen einer eines
einmal er es etwas euch fuer fur gab ganz gerade gibt habe haben hat hatte hatten hattest ich ihr im in ist ja jetzt kann
kannst kein keine letzte letzten letztes mal man mein meine mich mir mit mochte nach nicht noch nochmal nun nur ob oder
schon sein seine sich sie sind so soll sollte ueber uber um und uns unser unsere vom von vor war waren warum was weil
welche welchen welcher welches wenn wer werden wie wir wird wo wollte wollten wurde zu zum zur
beschlossen besprochen entschieden vereinbart geredet gesprochen gesagt gemeint geschrieben fruher fruheren chat chats
gesprach gesprachen thema weisst erinnerst erinnere bitte sag
a about again all an and any are as at be been but by can could decide decided did discuss discussed do does earlier for
from had has have how i if in is it its last let me my of on or our previous remember said say should so talk talked tell
that the their them then there these they this time to us was we were what when where which who why will with would write
wrote you your please agree agreed conversation conversations
""".split())

_ASKS_BACK = re.compile(
    r"\b(was|wie|wann|wo|welche[nrs]?|warum|wofur|worauf|worüber|woruber)\b.{0,40}\b(hatten|haben|hatte|habe)\s+(wir|ich)\b"
    r".{0,120}\b(beschlossen|besprochen|entschieden|vereinbart|ausgemacht|geredet|gesprochen|festgelegt|festgehalten|geeinigt|gesagt|geschrieben|geplant)\b"
    r"|\b(letztes|voriges|letzte)\s+(mal|woche|monat)\b.{0,80}\b(wir|besprochen|gesagt|chat)\b"
    r"|\b(frueheren?|fruheren?|alten|letzten|anderen|vorigen)\s+(chats?|gesprach(en)?|unterhaltung(en)?)\b"
    r"|\b(erinnerst du dich|weisst du noch)\b"
    r"|\bwhat\s+(did|had|have)\s+(we|i)\b.{0,120}\b(decide|decided|discuss|discussed|agree|agreed|say|said|talk|talked|plan|planned|settle|settled|write|wrote)\b"
    r"|\b(did|have)\s+we\s+(already\s+)?(decide|discuss|agree|settle|talk)(d|ed)?\b"
    r"|\blast\s+time\s+we\b"
    r"|\b(earlier|previous|past|old|last|other)\s+(chats?|conversations?)\b"
    r"|\bdo you remember\b"
)

_ENDINGS = ("ungen", "ung", "ern", "en", "er", "es", "em", "ing", "ed", "e", "n", "s")


def asks_back(question: str) -> bool:
    """True if the question itself refers to earlier chats."""
    return bool(_ASKS_BACK.search(" ".join(fold_plain(question).split())))


def _stems(question: str) -> list[str]:
    """The subject words of a question, folded and without their ending."""
    out: list[str] = []
    for word in re.findall(r"\w+", fold_plain(question)):
        if word in _STOP or (len(word) < 3 and not word.isdigit()):
            continue
        for ending in _ENDINGS:
            if word.endswith(ending) and len(word) - len(ending) >= 4:
                word = word[: -len(ending)]
                break
        if word not in out:
            out.append(word)
    return out[:24]


def _count(stem: str, text: str) -> int:
    """How often it occurs; short words only as a whole word ("eis" is not in "Preis")."""
    if len(stem) >= 5:
        return text.count(stem)
    return len(re.findall(rf"\b{re.escape(stem)}", text)) if stem in text else 0


def _excerpt(text: str, stems: list[str], size: int) -> str:
    """The part of a long text that holds the most of the wanted words."""
    if len(text) <= size:
        return text
    folded, idx = fold(text)
    at: list[tuple[int, str]] = []
    for stem in stems:
        start = folded.find(stem)
        while start >= 0:
            at.append((idx[start], stem))
            start = folded.find(stem, start + len(stem))
    at.sort()
    begin = best = end = 0
    inside: Counter[str] = Counter()  # the words from `pos` on that fit into one excerpt
    for pos, stem in at:
        while end < len(at) and at[end][0] < pos + size - 100:
            inside[at[end][1]] += 1
            end += 1
        if len(inside) > best:
            best, begin = len(inside), pos
        inside[stem] -= 1
        if not inside[stem]:
            del inside[stem]
    begin = max(0, begin - 100)
    if begin:
        space = text.find(" ", begin, begin + 40)
        begin = space + 1 if space >= 0 else begin
    part = text[begin:begin + size].rstrip()
    return ("…" if begin else "") + part + ("…" if begin + size < len(text) else "")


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
        found: list[tuple[tuple[int, str], _Entry, list[_Part]]] = []
        for e in entries:
            title = fold_plain(e.title)
            covered = {t for t in terms if t in title}
            title_score = len(covered)
            matched: list[tuple[int, int, _Part]] = []
            for p in e.parts:
                text = p.folded()
                here = [t for t in terms if t in text]
                if here:
                    matched.append((len(here), sum(_has_word(text, t) for t in here) if len(terms) > 1 else 0, p))
                    covered.update(here)
            if len(covered) == len(terms):
                # with all words in one message, those with a part of them are no hits any more
                whole = [m for m in matched if m[0] == len(terms)]
                matched = sorted(whole or matched, key=lambda m: m[:2], reverse=True)
                found.append(((title_score, e.updated_at), e, [m[2] for m in matched]))
        found.sort(key=lambda r: r[0], reverse=True)
        total = len(found)
        return {
            "query": query,
            "terms": terms,
            "results": [self._result(e, matched, terms) for _, e, matched in found[:limit]],
            "total": total,
            "truncated": total > limit,
        }

    def recall(self, question: str, *, exclude: str | None = None, limit: int = RECALL_LIMIT) -> list[dict[str, Any]]:
        """Passages of earlier chats for a question, best first, in the shape of folder passages.

        One passage is an own message with its answer. Without a subject word there is nothing
        to look for: []."""
        stems = _stems(question)
        if not stems:
            return []
        with self._lock:
            entries = self._entries()
        turns: list[tuple[_Entry, list[_Part], list[int], int]] = []
        for e in entries:
            if e.id == exclude:
                continue
            title = fold_plain(e.title)
            in_title = [1 if _count(s, title) else 0 for s in stems]
            turn: list[_Part] = []
            groups: list[list[_Part]] = []
            for p in e.parts:
                if p.kind != "message":
                    continue
                if p.role == "user" or not turn:
                    turn = []
                    groups.append(turn)
                turn.append(p)
            for group in groups:
                texts = [p.folded() for p in group]
                counts = [sum(_count(s, t) for t in texts) for s in stems]
                if any(counts):
                    # the title names the subject of every turn: it counts like one mention
                    turns.append((e, group, [c + t for c, t in zip(counts, in_title)], sum(map(len, texts))))
        if not turns:
            return []
        n = len(turns)
        average = sum(t[3] for t in turns) / n or 1
        df = [sum(1 for t in turns if t[2][i]) for i in range(len(stems))]
        idf = [math.log(1 + (n - d + 0.5) / (d + 0.5)) for d in df]
        # half of the subject words must be there: one common word is no answer to a long question
        needed = max(1, len([d for d in df if d]) // 2)
        scored = []
        for e, group, counts, length in turns:
            if sum(1 for c in counts if c) < needed:
                continue
            score = sum(w * c * 2.2 / (c + 1.2 * (0.25 + 0.75 * length / average)) for w, c in zip(idf, counts) if c)
            scored.append((score, e.updated_at, e, group))
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        out: list[dict[str, Any]] = []
        per_chat: dict[str, int] = {}
        for score, _, e, group in scored:
            if per_chat.get(e.id, 0) >= RECALL_PER_CHAT:
                continue
            per_chat[e.id] = per_chat.get(e.id, 0) + 1
            size = RECALL_CHARS // len(group)
            text = "\n".join(
                msg("search.said." + ("user" if p.role == "user" else "assistant")) + " " + _excerpt(p.text, stems, size)
                for p in group
            )
            title = display_title(e.title)
            out.append({
                "n": len(out) + 1, "name": title, "rel": title, "pfad": None, "seite": None, "zeile": None, "text": text,
                "score": round(score, 3), "chat_id": e.id, "message_id": group[0].message_id, "date": e.updated_at,
            })
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _result(e: _Entry, matched: list[_Part], terms: list[str]) -> dict[str, Any]:
        hits = []
        for p in matched[:HITS_PER_CHAT]:
            text, marks = hit_snippet(p.text, p.folded(), terms)
            hit: dict[str, Any] = {"message_id": p.message_id, "role": p.role, "snippet": text, "marks": marks}
            if p.document is not None:
                hit["document"] = p.document
            hits.append(hit)
        return {
            "id": e.id,
            "title": display_title(e.title),
            "updated_at": e.updated_at,
            "pinned": e.pinned,
            "archived": e.archived,
            "title_marks": [[s, en] for s, en in spans(*fold(e.title), terms)],
            "hits": hits,
            "hit_count": len(matched),
        }
