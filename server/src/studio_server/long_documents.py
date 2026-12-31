"""Documents that are too long for one question: the whole text stays on the disk, every question gets what fits it.

`DocumentStore` keeps the text of such a document in `<id>.whole`. On sending, `LongDocuments.attach` puts the parts that
fit the question into the message in place of the first pages, and shares the room of one question among several documents.
A later question in the same chat can be about another part: `follow` looks through the long documents of the chat again and
gives the message `document_parts`, without what the model already has in front of it.

A part is a page (PDF) or a slide, else a block of lines. What fits is found by its words (as in chat_search.py, so endings
and German compounds do not matter much) and, where the model for the knowledge search is installed, also by its meaning:
that finds another wording and another language. The meaning is worked out from the moment the file is attached; a
question waits `MEANING_WAIT` seconds for it at most and then goes on with the words. A question about the whole ("Summarize
it") gets the beginning of every part. `read` in the message names the parts that went along completely.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import OrderedDict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

from . import condense, documents
from .chat_search import _excerpt, _stems, fold_plain
from .documents import PAGED, WHOLE_CHARS, DocumentError, text_tokens
from .knowledge import EMBED_BATCH, MIN_SCORE, chunk_text

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio

log = logging.getLogger("studio.documents")

GAP = "[…]"
# A block of a text without pages
BLOCK_CHARS = 2_000
# A later question gets so much more of the long documents
FOLLOW_CHARS = 16_000
FOLLOW_TOKENS = 10_000
FOLLOW_PARTS = 6
# Less room than this is of no use
ROOM_MIN = 1_000
# The least a question gets of its documents, even if the chat then has to make room
ATTACH_MIN = 4_000
# What stands before and after a document, in tokens
NOTES = 200
# The marker of a page and its line breaks, in tokens
MARKER = 10
# The beginning of a part, when it stands for the whole of it
BEGINNING = 240
# So much of the words of a question a part must hold to answer it (the rare ones count more)
COVERED = 0.4
MEANING_WAIT = 8.0
KEPT_MEANINGS = 6

_NAMED = re.compile(
    r"\b(?:seiten?|s\.|pages?|pp?\.|folien?|slides?)\s*(\d{1,4})(?:\s*(?:-|–|bis|to|und|and|,)\s*(\d{1,4}))?", re.I)
# A question about the whole, folded
_BROAD = re.compile(
    r"\b(zusammenfass\w*|fass\w*\b.{0,80}\bzusammen|uberblick|worum geht|wovon handelt|hauptpunkt\w*|kernaussag\w*|kernpunkt\w*|"
    r"das wichtigste|die wichtigsten|gliederung|inhaltsangabe|stichpunkt\w*|summar\w+|overview|main points?|key points?|most important|"
    r"what is (?:this|it) about|what are these|outline|table of contents)\b")
# Words of a question (as `_stems` leaves them) that say what to do, not what about
_NOT_SUBJECT = frozenset("""
zusammenfass zusammenfasst fass zusamm zusammen uberblick geht handelt hauptpunkt kernaussag kernpunkt wichtigst wichtig stichpunkt inhalt
gliederung kurz kurz kurzer lang langer knapp genau genauer genauso einfach einfacher ausfuhrlich ausfuhrlicher weiter anders besser
schreib formulier ubersetz erklar erlauter erzahl beschreib zeig nenn find such list sagt sag steht gibt antwort frag danke okay
dokument datei pdf text seit foli deutsch englisch
summar summary summariz overview main point key important most briefly short shorter long longer simpler detail outline
translat rewrit explain describ show find list tell mention answer question thank document file page slid pages german english
""".split())
# A later question means the document, not the last answer
_DOCUMENT = re.compile(
    r"\b(dokument\w*|pdf\w*|datei\w*|handbuch\w*|anleitung\w*|vertrag\w*|bericht\w*|buch\w*|skript\w*|prasentation\w*|tabelle\w*|"
    r"document\w*|file|manual|contract|report|book|paper|presentation|spreadsheet|slides)\b")


@dataclass(frozen=True)
class Part:
    n: int
    text: str
    head: str = ""  # the heading and the first row of the table it begins inside of


@dataclass
class Room:
    chars: int
    tokens: int

    def take(self, text: str) -> bool:
        if len(text) > self.chars:
            return False
        tokens = text_tokens(text) + MARKER
        if tokens > self.tokens:
            return False
        self.chars -= len(text)
        self.tokens -= tokens
        return True

    def split(self, share: float) -> Room:
        """A share of it apart. `give_back` returns what is left of that."""
        part = Room(int(self.chars * share), int(self.tokens * share))
        self.chars -= part.chars
        self.tokens -= part.tokens
        return part

    def give_back(self, part: Room) -> None:
        self.chars += part.chars
        self.tokens += part.tokens


def _table_row(line: str, table: bool) -> bool:
    return table or line.startswith("| ")


def parts_of(kind: str, name: str, pages: list[dict[str, Any]]) -> list[Part]:
    """The pages of a document, or blocks of whole lines of a text without pages. The same text gives the same parts."""
    if kind in PAGED:
        return [Part(int(p["n"]), str(p.get("text") or "")) for p in pages]
    csv = PurePath(name).suffix.lower() in (".csv", ".tsv")
    out: list[Part] = []
    lines: list[str] = []
    size = 0
    heading = first_row = head = ""
    in_table = False

    def close() -> None:
        nonlocal size
        if lines:
            out.append(Part(len(out) + 1, "\n".join(lines).strip("\n"), head))
        lines.clear()
        size = 0

    for line in str(pages[0].get("text") or "").split("\n"):
        if size + len(line) > BLOCK_CHARS and lines:
            close()
        while len(line) > 2 * BLOCK_CHARS:  # a text without line breaks
            lines.append(line[:BLOCK_CHARS])
            line = line[BLOCK_CHARS:]
            close()
        if not lines:
            head = "\n".join(filter(None, (heading if not line.startswith("#") else "", first_row if in_table else "")))
        if line.startswith("#") and not csv:
            heading, first_row, in_table = line, "", False
        elif _table_row(line, csv):
            first_row = first_row if in_table else line[:1_000]
            in_table = True
        elif line.strip() or kind != "xlsx":
            in_table = False
        lines.append(line)
        size += len(line) + 1
    close()
    return out


def _count(stem: str, text: str) -> int:
    """As in the search of chats, but a number only counts as a whole one."""
    if stem.isdigit():
        return len(re.findall(rf"(?<!\d){stem}(?!\d)", text)) if stem in text else 0
    if len(stem) >= 5:
        return text.count(stem)
    return len(re.findall(rf"\b{re.escape(stem)}", text)) if stem in text else 0


def by_words(parts: list[Part], stems: list[str]) -> dict[int, tuple[float, float]]:
    """Part -> (score, how much of the question it holds from 0 to 1), for the parts with any word of the question (BM25)."""
    if not stems or not parts:
        return {}
    counts = {}
    for part in parts:
        text = fold_plain(part.text)
        if any(found := [_count(s, text) for s in stems]):
            counts[part.n] = found
    total = len(parts)
    weights = []
    for i in range(len(stems)):
        df = sum(1 for c in counts.values() if c[i])
        # a word that is nowhere says little: a verb of the question, or what the document calls differently
        weights.append(math.log(1 + (total - df + 0.5) / (df + 0.5)) if df else math.log(2 * total + 2) / 2)
    average = sum(len(p.text) for p in parts) / total or 1.0
    sizes = {p.n: len(p.text) for p in parts}
    out = {}
    for n, found in counts.items():
        flat = 1.2 * (0.25 + 0.75 * sizes[n] / average)
        out[n] = (sum(w * c * 2.2 / (c + flat) for w, c in zip(weights, found)),
                  sum(w for w, c in zip(weights, found) if c) / sum(weights))
    return out


def named_parts(question: str, parts: list[Part]) -> list[int]:
    """The pages a question names: "page 80", "S. 12-14"."""
    there = {p.n for p in parts}
    out: list[int] = []
    for first, last in _NAMED.findall(question):
        lo, hi = int(first), int(last or first)
        out += [n for n in (range(lo, min(hi, lo + 20) + 1) if hi >= lo else (lo, hi)) if n in there and n not in out]
    return out


def is_broad(question: str) -> bool:
    return bool(_BROAD.search(" ".join(fold_plain(question).split())))


def subject(question: str) -> list[str]:
    """The words of a question that can stand in the document."""
    stems = [s for s in _stems(question) if s not in _NOT_SUBJECT]
    named = {n for pair in _NAMED.findall(question) for n in pair if n}
    return [s for s in stems if s not in named]


def _ranked(words: dict[int, tuple[float, float]], meaning: dict[int, float]) -> list[int]:
    """The parts, best first: the place in either list counts, so neither kind of score has to be like the other."""
    score: dict[int, float] = {}
    for order in (sorted(words, key=lambda n: -words[n][0]), sorted(meaning, key=lambda n: -meaning[n])):
        for place, n in enumerate(order):
            score[n] = score.get(n, 0.0) + 1 / (8 + place)
    return sorted(score, key=lambda n: (-score[n], n))


def _beginning(text: str, size: int) -> str:
    cut = text[:size]
    end = max(cut.rfind(" "), cut.rfind("\n"))
    return (cut[:end] if end > size // 2 else cut).rstrip() + f" {GAP}"


def choose(
    parts: list[Part], question: str, room: Room, *, meaning: dict[int, float] | None = None,
    known: Collection[int] = (), follow: bool = False,
) -> dict[int, tuple[str, bool]]:
    """Part -> (its text, complete?) for a question. `known`: what the model has already.

    `follow`: a later question. It gets only what clearly fits, because it can be about something else."""
    stems = subject(question)
    words = by_words(parts, stems)
    meaning = {n: s for n, s in (meaning or {}).items() if s >= MIN_SCORE}
    broad = is_broad(question) and (not follow or bool(_DOCUMENT.search(fold_plain(question))))
    by_n = {p.n: p for p in parts}
    out: dict[int, tuple[str, bool]] = {}

    def add(n: int, room: Room, cut: bool = False) -> bool:
        """`cut`: of a part that is too long, its best place."""
        if n in known or n not in by_n or out.get(n, ("", False))[1]:
            return True
        text = by_n[n].text
        if room.take(text):
            out[n] = (text, True)
            return True
        # digits make many tokens
        size = min(room.chars, int(len(text) * room.tokens / (text_tokens(text) + MARKER)))
        if not cut or n in out or size < BEGINNING:
            return False
        text = _excerpt(text, stems, size - 2)
        if room.take(text):
            out[n] = (text, False)
        return True

    named = named_parts(question, parts)
    for n in named:
        add(n, room, cut=True)
    found = _ranked(words, meaning)
    if follow:
        found = [n for n in found if n in meaning or words[n][1] >= COVERED][:FOLLOW_PARTS]
        if not found and not named and not broad:
            return {}
    else:
        # its title and what it is about
        front = room.split(0.15)
        for part in parts:
            if not add(part.n, front):
                break
        room.give_back(front)
        if not out and parts:
            text = _beginning(parts[0].text, max(BEGINNING, room.chars // 6))
            if room.take(text):
                out[parts[0].n] = (text, False)
    weak = not named and not meaning and max((c for _, c in words.values()), default=0.0) < COVERED
    rest = room.split(0.5) if broad or weak else None
    best = max((s for s, _ in words.values()), default=0.0)
    least = best * (0.35 if follow else 0.2)
    for place, n in enumerate(found):
        if n not in meaning and words[n][0] < least:
            continue
        if not add(n, room, cut=place == 0) and room.chars < BLOCK_CHARS:
            break
        if place < 3 and not follow:  # an answer goes on over the end of a page
            add(n + 1, room)
            add(n - 1, room)
    if rest is not None:
        room.give_back(rest)
        _beginnings([p for p in parts if p.n not in out and p.n not in known and p.text], room, out)
    return dict(sorted(out.items()))


def _beginnings(parts: list[Part], room: Room, out: dict[int, tuple[str, bool]]) -> None:
    """Something of every part, as far as the room goes: the model then sees what the whole is about."""
    if not parts:
        return
    size = room.chars // len(parts)
    if size < BEGINNING:  # too many: every second, every third …
        parts = parts[::math.ceil(len(parts) * BEGINNING / max(BEGINNING, room.chars))]
        size = BEGINNING
    for part in parts:
        text = part.text if len(part.text) <= size else _beginning(part.text, size - len(GAP) - 1)
        if not room.take(text):
            break
        out[part.n] = (text, text == part.text)


def _pages(kind: str, parts: list[Part], chosen: dict[int, tuple[str, bool]]) -> list[dict[str, Any]]:
    """What was chosen, as the pages of a message."""
    if kind in PAGED:
        return [{"n": n, "text": text if whole or text.endswith(GAP) else f"{GAP} {text} {GAP}", **({} if whole else {"part": True})}
                for n, (text, whole) in chosen.items()]
    heads = {p.n: p.head for p in parts}
    out: list[str] = []
    last = 0
    for n, (text, _) in chosen.items():
        if n != last + 1:
            out += filter(None, [GAP if not out or not out[-1].endswith(GAP) else "", heads[n]])
        out.append(text)
        last = n
    if last < len(parts) and out and not out[-1].endswith(GAP):
        out.append(GAP)
    return [{"n": 1, "text": "\n".join(out)}]


def _share(needs: list[int], total: int) -> list[int]:
    """Divides `total`: who needs less than an equal share leaves the rest to the others."""
    out = [0] * len(needs)
    left = total
    order = sorted(range(len(needs)), key=lambda i: needs[i])
    for place, i in enumerate(order):
        out[i] = min(needs[i], left // (len(order) - place))
        left -= out[i]
    return out


@dataclass
class _Meaning:
    """Vectors of the pieces of a document, as far as they are worked out."""

    pieces: list[tuple[int, str]]  # (part, text)
    model: str
    vectors: list[Any] = field(default_factory=list)

    @property
    def done(self) -> bool:
        return len(self.vectors) * EMBED_BATCH >= len(self.pieces)


class LongDocuments:
    def __init__(self, studio: Studio) -> None:
        self.studio = studio
        self._meanings: OrderedDict[str, _Meaning] = OrderedDict()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._unreadable: set[str] = set()

    @property
    def store(self) -> documents.DocumentStore:
        return self.studio.documents

    # ---- The whole text ------------------------------------------------------------------------
    async def _whole(self, doc: dict[str, Any]) -> list[dict[str, Any]] | None:
        """All pages of a document that is too long for one question. One from 4.0.1 or older, which kept only the
        beginning, is read again from its file."""
        doc_id = str(doc.get("id") or "")
        if not doc.get("truncated") or doc_id in self._unreadable:
            return None
        if not doc.get("by_question") and doc.get("chars") == doc.get("chars_total"):
            return None  # every page Studio reads of it is there
        pages = await asyncio.to_thread(self.store.whole, doc_id)
        if pages is not None or doc.get("by_question"):
            return pages
        try:
            data = await asyncio.to_thread(self.store.read_original, doc_id)
            read = await documents.extract_isolated(str(doc.get("name") or ""), data, max_chars=WHOLE_CHARS)
            await asyncio.to_thread(self.store.keep_whole, doc_id, read["pages"])
            return read["pages"]
        except (DocumentError, OSError):
            log.info("The rest of a long document could not be read")
            self._unreadable.add(doc_id)
            return None

    # ---- By meaning ------------------------------------------------------------------------------
    def prepare(self, doc: dict[str, Any]) -> None:
        """A long document was attached: work out the meaning of its parts while the person writes the question."""
        if doc.get("by_question") and self.studio.wissen.available:
            self._start(doc)

    def _start(self, doc: dict[str, Any]) -> asyncio.Task[None]:
        doc_id = str(doc["id"])
        task = self._tasks.get(doc_id)
        if task is None:
            task = self._tasks[doc_id] = asyncio.create_task(self._embed(doc))
            task.add_done_callback(lambda _: self._tasks.pop(doc_id, None))
        return task

    async def _embed(self, doc: dict[str, Any]) -> None:
        wissen, doc_id = self.studio.wissen, str(doc["id"])
        try:
            meaning = self._meanings.get(doc_id)
            if meaning is None or meaning.model != wissen.embed_model_name:
                pages = await self._whole(doc)
                if not pages:
                    return
                kind, name = str(doc.get("kind")), str(doc.get("name") or "")
                pieces = await asyncio.to_thread(
                    lambda: [(p.n, c["text"]) for p in parts_of(kind, name, pages) for c in chunk_text(p.text)])
                meaning = self._meanings[doc_id] = _Meaning(pieces, wissen.embed_model_name)
                while len(self._meanings) > KEPT_MEANINGS:
                    self._meanings.popitem(last=False)
            self._meanings.move_to_end(doc_id)
            while not meaning.done:
                # never at the cost of the chat model, not even of one that was only loaded because somebody types
                if self.studio.llm.busy or await wissen._no_memory(False):
                    return
                at = len(meaning.vectors) * EMBED_BATCH
                meaning.vectors.append(await wissen.service.call("embed", [t for _, t in meaning.pieces[at:at + EMBED_BATCH]], False))
        except Exception:  # noqa: BLE001 - the words still find a lot
            log.warning("The meaning of a long document could not be worked out", exc_info=True)

    async def _by_meaning(self, docs: list[dict[str, Any]], question: str) -> dict[str, dict[int, float]]:
        """Document -> part -> how close it is to the question. Empty if that takes too long or cannot be known here."""
        wissen = self.studio.wissen
        if not docs or not wissen.available or not subject(question):
            return {}
        tasks = [self._start(d) for d in docs]
        waiting = asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.wait({waiting}, timeout=MEANING_WAIT)
        if not waiting.done():
            waiting.cancel()  # what is worked out stays for the next question; now the answer needs the computer
            await asyncio.gather(waiting, return_exceptions=True)
        ready = {str(d["id"]): m for d in docs if (m := self._meanings.get(str(d["id"]))) is not None and m.done and m.vectors}
        if not ready:
            return {}
        try:
            import numpy as np

            query = np.asarray((await wissen.service.call("embed", [" ".join(question.split())[:2000]], True))[0], dtype=np.float32)
            out: dict[str, dict[int, float]] = {}
            for doc_id, meaning in ready.items():
                scores = np.concatenate([np.asarray(v, dtype=np.float32) for v in meaning.vectors]) @ query
                best: dict[int, float] = {}
                for (n, _), score in zip(meaning.pieces, scores.tolist()):
                    best[n] = max(best.get(n, -1.0), score)
                out[doc_id] = best
            return out
        except Exception:  # noqa: BLE001
            log.warning("A question could not be compared with a long document", exc_info=True)
            return {}

    # ---- For a question ----------------------------------------------------------------------------
    async def attach(self, docs: list[dict[str, Any]], question: str, tokens: int) -> list[dict[str, Any]]:
        """The attached documents as the question gets them. `tokens`: the room in the chat for them."""
        wholes = [await self._whole(d) or d["pages"] for d in docs]
        chars = [sum(len(str(p.get("text") or "")) for p in pages) for pages in wholes]
        needs = [sum(text_tokens(str(p.get("text") or "")) + MARKER for p in pages) for pages in wholes]
        most = [min(n, documents.MAX_DOC_CHARS) for n in chars]
        # a long chat makes room for them (condense.py) or says that it is full
        room = max(tokens - NOTES * len(docs), ATTACH_MIN * len(docs))
        shares = list(zip(_share(most, documents.MAX_MESSAGE_DOC_CHARS),
                          _share([min(n, documents.MAX_DOC_TOKENS) for n in needs], room)))
        cut = [d for d, c, n, (cs, ns) in zip(docs, chars, needs, shares) if c > cs or n > ns]
        for doc, pages in zip(docs, wholes):
            if doc in cut and not doc.get("by_question"):  # long only beside the others: a later question can need the rest
                await asyncio.to_thread(self.store.keep_whole, str(doc["id"]), pages)
                doc.update(truncated=True, by_question=True)
        meaning = await self._by_meaning(cut, question)
        out = []
        for doc, pages, (c, n) in zip(docs, wholes, shares):
            if doc not in cut:
                out.append(doc)
                continue
            out.append(await asyncio.to_thread(self._cut, doc, pages, question, Room(c, n), meaning.get(str(doc["id"]))))
        return out

    @staticmethod
    def _cut(doc: dict[str, Any], whole: list[dict[str, Any]], question: str, room: Room,
             meaning: dict[int, float] | None) -> dict[str, Any]:
        kind = str(doc.get("kind"))
        parts = parts_of(kind, str(doc.get("name") or ""), whole)
        chosen = choose(parts, question, room, meaning=meaning)
        pages = _pages(kind, parts, chosen)
        text = [p["text"] for p in pages]
        return {
            **doc,
            "pages": pages,
            "page_count": len(pages) if kind in PAGED else None,
            "chars": sum(map(len, text)),
            "tokens": sum(map(text_tokens, text)),
            "truncated": True,
            "by_question": True,
            "read": [n for n, (_, complete) in chosen.items() if complete],
        }

    async def follow(self, chat: dict[str, Any], before: list[dict[str, Any]], question: str, tokens: int) -> list[dict[str, Any]]:
        """More of the long documents in the messages `before`, for a later question there. Often nothing."""
        long = long_ones(before)
        tokens -= NOTES
        if not long or tokens < ROOM_MIN or not (subject(question) or named_in(question) or is_broad(question)):
            return []
        wholes = {doc_id: pages for doc_id, d in long.items() if (pages := await self._whole(d))}
        if not wholes:
            return []
        known = _in_context({"messages": before, "condensed": chat.get("condensed")})
        meaning = await self._by_meaning([long[i] for i in wholes], question)
        room = Room(documents.MAX_DOC_CHARS, tokens) if is_broad(question) else Room(FOLLOW_CHARS, min(tokens, FOLLOW_TOKENS))

        def look() -> list[dict[str, Any]]:
            out = []
            for place, (doc_id, pages) in enumerate(wholes.items()):
                doc = long[doc_id]
                kind = str(doc.get("kind"))
                parts = parts_of(kind, str(doc.get("name") or ""), pages)
                own = room.split(1 / (len(wholes) - place))
                chosen = choose(parts, question, own, meaning=meaning.get(doc_id), known=known.get(doc_id, set()), follow=True)
                room.give_back(own)
                if chosen:
                    out.append({"id": doc_id, "name": doc.get("name"), "kind": kind, "pages_total": doc.get("pages_total"),
                                "pages": _pages(kind, parts, chosen), "read": [n for n, (_, complete) in chosen.items() if complete]})
            return out

        return await asyncio.to_thread(look)

    def forget(self, ids: Iterable[str]) -> None:
        for doc_id in ids:
            self._meanings.pop(doc_id, None)


def long_ones(messages: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The documents in these messages of which the model did not get everything."""
    return {str(d["id"]): d for m in messages for d in m.get("documents") or [] if isinstance(d, dict) and d.get("id") and d.get("truncated")}


def parts_read(chat: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    """`pages` and `read` of a document in a chat, with what later questions brought of it."""
    more = [p for m in chat.get("messages") or [] for p in m.get("document_parts") or []
            if isinstance(p, dict) and p.get("id") == doc.get("id") and isinstance(p.get("pages"), list)]
    if not more:
        return {}
    pages = [*(doc.get("pages") or []), *(page for part in more for page in part["pages"] if isinstance(page, dict))]
    if doc.get("kind") not in PAGED:
        return {"pages": [{"n": n, "text": page.get("text") or ""} for n, page in enumerate(pages, 1)]}
    best: dict[Any, dict[str, Any]] = {}
    for page in pages:
        n = page.get("n")
        if n not in best or best[n].get("part") and not page.get("part"):
            best[n] = page
    return {"pages": [best[n] for n in sorted(best)], "read": sorted(n for n, page in best.items() if not page.get("part"))}


def named_in(question: str) -> bool:
    return bool(_NAMED.search(question))


def _in_context(chat: dict[str, Any]) -> dict[str, set[int]]:
    """Document -> the parts the model still has in front of it: a condensed part of the chat took its own away."""
    out: dict[str, set[int]] = {}
    for message in condense.for_model(chat):
        for doc in [*(message.get("documents") or []), *(message.get("document_parts") or [])]:
            if not isinstance(doc, dict):
                continue
            read = doc.get("read")
            if not isinstance(read, list):  # from 4.0.1: the first pages
                read = [p.get("n") for p in doc.get("pages") or []] if doc.get("kind") in PAGED else []
            out.setdefault(str(doc.get("id")), set()).update(n for n in read if isinstance(n, int))
    return out
