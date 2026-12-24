"""The chat list reads only changed files, and the search keeps no position lists in memory."""

from __future__ import annotations

import json
import unicodedata

from studio_server import i18n
from studio_server.chat_search import ChatSearch, fold, fold_plain
from studio_server.chats import ChatStore


def _store(tmp_path):
    return ChatStore(tmp_path / "chats", tmp_path / "trash", tmp_path / "broken")


def _count_reads(store, monkeypatch):
    reads: list[str] = []
    real = store._read
    monkeypatch.setattr(store, "_read", lambda path, *a: (reads.append(path.stem), real(path, *a))[1])
    return reads


def test_list_reads_only_changed_chats(tmp_path, monkeypatch):
    store = _store(tmp_path)
    a, b = store.create(title="A")["id"], store.create(title="B")["id"]
    first = store.list()
    reads = _count_reads(store, monkeypatch)
    assert store.list() == first and reads == []
    store.append(a, {"role": "user", "content": "new text"})
    reads.clear()
    rows = {c["id"]: c for c in store.list()}
    assert reads == [a]
    assert rows[a]["preview"] == "new text" and rows[a]["message_count"] == 1
    store.delete(b)
    assert [c["id"] for c in store.list()] == [a] and list(store._rows) == [f"{a}.json"]


def test_list_rows_are_copies(tmp_path):
    store = _store(tmp_path)
    store.create(title="A")
    store.list()[0]["title"] = "changed by a caller"
    store.list()[0]["title"] = "changed by a caller"
    assert store.list()[0]["title"] == "A"


def test_list_shows_the_default_title_in_the_current_language(tmp_path):
    store = _store(tmp_path)
    with i18n.use_lang("en"):
        store.create()
        assert store.list()[0]["title"] == "New chat"
    with i18n.use_lang("de"):
        assert store.list()[0]["title"] == "Neuer Chat"
    with i18n.use_lang("en"):
        assert store.list()[0]["title"] == "New chat"


def test_list_notices_damage_and_repair_from_outside(tmp_path):
    store = _store(tmp_path)
    chat = store.create(title="A")
    path = store.dir / f"{chat['id']}.json"
    good = path.read_text(encoding="utf-8")
    assert len(store.list()) == 1
    path.write_text("{broken", encoding="utf-8")
    assert store.list() == [] and len(store.broken_view()) == 1
    path.write_text(json.dumps({**json.loads(good), "title": "Repaired"}), encoding="utf-8")
    assert store.list()[0]["title"] == "Repaired" and store.broken_view() == []


def _fold_reference(text: str) -> tuple[str, list[int]]:
    """The slow, obvious way: character by character."""
    out, idx = [], []
    for i, ch in enumerate(text):
        folded = " " if ch.isspace() else unicodedata.normalize("NFKD", ch.casefold())
        for c in folded:
            if not unicodedata.combining(c):
                out.append(c)
                idx.append(i)
    return "".join(out), idx


def test_fold_matches_the_reference_for_all_kinds_of_text():
    every = "".join(chr(c) for c in range(0x3000) if not 0xD800 <= c < 0xE000)
    for text in ("", "Straße ÜBER\tÉté …\u00a0ﬁn", "e\u0301 zerlegt", "日本語 한국어 İstanbul 🙂 x", every):
        assert fold(text) == _fold_reference(text)
        assert fold_plain(text) == fold(text)[0]


def test_search_keeps_only_text(tmp_path):
    store = _store(tmp_path)
    cid = store.create(title="Größe")["id"]
    store.append(cid, {"role": "user", "content": "Die Straße ist lang"})
    search = ChatSearch(store)
    hit = search.search("strasse")["results"][0]["hits"][0]
    assert [hit["snippet"][s:e] for s, e in hit["marks"]] == ["Straße"]
    entry = next(iter(search._cache.values()))[1]
    assert all(isinstance(p._folded, str) for p in entry.parts)
