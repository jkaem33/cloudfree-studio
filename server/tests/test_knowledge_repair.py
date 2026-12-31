"""Knowledge: damaged vectors, withdrawn permissions, skipped files, the same folder shared again."""

from __future__ import annotations

import asyncio
import sys

import pytest

from studio_server import knowledge
from studio_server.knowledge import Folders, Wissen, WissenIndex
from test_knowledge_idle import bow


class Embed:
    """Service and backend in one: bag of words instead of a model."""

    available = loaded = True
    model_name = "fake"
    backend_id = "llamacpp"
    name = "fake"

    def __init__(self):
        self.backend = self

    async def call(self, _what, texts, _query):
        import numpy as np

        return np.stack([bow(t.split(":\n", 1)[-1]) for t in texts])


class Gate:
    def reason(self, asked=False):
        return None

    busy_reason = reason

    def worked(self, _seconds):
        pass

    def touch(self):
        pass


@pytest.fixture
def home(tmp_path):
    docs = tmp_path / "home" / "Documents"
    docs.mkdir(parents=True)
    (docs / "rent.md").write_text("The rent is 840 euros a month.", encoding="utf-8")
    (docs / "cake.txt").write_text("The cake needs six apples and cinnamon.", encoding="utf-8")
    return tmp_path / "home"


@pytest.fixture(autouse=True)
def low_threshold(monkeypatch):
    monkeypatch.setattr(knowledge, "MIN_SCORE", 0.1)


def open_wissen(tmp_path, home):
    return Wissen(tmp_path / "wissen", home_root=home, excluded=[], service=Embed(), gate=Gate(),
                  slot=asyncio.Lock(), enabled=lambda: True)


def run_all(w):
    async def main():
        w._next_scan = 0.0
        while await w.step() == 0.0:
            pass

    asyncio.run(main())


def names(w, question):
    return [h["name"] for h in asyncio.run(w.search(question))]


def vector_file(w, name):
    key = next(k for k, e in w.index.snapshot().items() if e["name"] == name)
    return w.index.dir / f"{key}.npy"


@pytest.mark.parametrize("damage", [lambda b: b"", lambda b: b"garbage" * 400, lambda b: b[:-10], lambda b: b"\x93NUMPY" + b[6:40] + b[41:] + b"\0"])
@pytest.mark.parametrize("restart", [True, False])
def test_damaged_vectors_cost_one_file_and_are_repaired(tmp_path, home, damage, restart):
    w = open_wissen(tmp_path, home)
    w.add_folder(str(home / "Documents"))
    run_all(w)
    path = vector_file(w, "rent.md")
    path.write_bytes(damage(path.read_bytes()))
    if restart:
        w = open_wissen(tmp_path, home)
    else:
        w.index._matrix = None
    assert names(w, "apples cinnamon") == ["cake.txt"]  # the other file is still found
    run_all(w)  # nobody asked for a rescan
    assert names(w, "rent euros month")[0] == "rent.md"
    assert w.view()["files"] == 2


def test_vectors_are_on_disk_before_they_replace_the_old_ones(tmp_path, monkeypatch):
    import os

    synced = []
    monkeypatch.setattr(knowledge.os, "fsync", lambda fd: synced.append(os.fstat(fd).st_size))
    WissenIndex(tmp_path / "index").put("a" * 24, {"chunks": [{"text": "x"}]}, [[1.0, 0.0]])
    assert synced and synced[0] > 0


def test_the_same_folder_gets_the_same_id_again(tmp_path, home):
    folders = Folders(tmp_path / "ordner.json", home, [])
    first = folders.add(str(home / "Documents"))["id"]
    folders.remove(first)
    assert folders.add(str(home / "Documents"))["id"] == first
    # ids of 2.2.0 were random: they stay
    folders.items[0]["id"] = "o-08157c13"
    folders._save()
    assert Folders(tmp_path / "ordner.json", home, []).items[0]["id"] == "o-08157c13"


def test_skipped_files_and_other_formats_are_counted(tmp_path, home, monkeypatch):
    monkeypatch.setattr(knowledge, "MAX_FILES_PER_FOLDER", 3)
    for i in range(4):
        (home / "Documents" / f"note{i}.txt").write_text(f"note {i}", encoding="utf-8")
    (home / "Documents" / "drawing.odg").write_bytes(b"PK")
    (home / "Documents" / "old book.XLS").write_bytes(b"\xd0\xcf")
    w = open_wissen(tmp_path, home)
    w.add_folder(str(home / "Documents"))
    run_all(w)
    view = w.folders_view()[0]
    assert (view["dateien"], view["uebersprungen"], view["andere"], view["gesperrt"]) == (3, 3, 2, False)
    assert view["other_office"] == 1  # Studio could read it in another format, and the page says so


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_a_file_that_failed_is_read_again(tmp_path, home):
    rent = home / "Documents" / "rent.md"
    broken = home / "Documents" / "list.xlsx"
    broken.write_bytes(b"not an archive")
    rent.chmod(0)
    w = open_wissen(tmp_path, home)
    w.add_folder(str(home / "Documents"))
    run_all(w)
    assert w.view()["errors"] == 2
    rent.chmod(0o600)
    assert [t["name"] for t in w.scan()[0]] == ["rent.md"]  # the permission is back: every scan tries it
    assert {t["name"] for t in w.scan(retry=True)[0]} == {"rent.md", "list.xlsx"}  # "Look through again"
    w.wake(rescan=True, retry=True)
    run_all(w)
    assert names(w, "rent euros month")[0] == "rent.md"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
@pytest.mark.parametrize("sub", ["", "Contracts"])
def test_a_folder_without_access_keeps_its_index_and_says_so(tmp_path, home, sub):
    docs = home / "Documents"
    (docs / "Contracts").mkdir()
    (docs / "Contracts" / "lease.md").write_text("The lease ends in May.", encoding="utf-8")
    w = open_wissen(tmp_path, home)
    w.add_folder(str(docs))
    run_all(w)
    (docs / sub).chmod(0)
    try:
        w.wake(rescan=True)
        run_all(w)
        assert w.folders_view()[0]["gesperrt"] is True
        assert names(w, "lease ends May")[0] == "lease.md"
    finally:
        (docs / sub).chmod(0o700)
    w.wake(rescan=True)
    run_all(w)
    assert w.folders_view()[0]["gesperrt"] is False and w.view()["files"] == 3


def test_a_question_survives_a_broken_search_and_missing_folders(make_app, home, monkeypatch):
    studio = make_app(start_workers=False, embed_backend=Embed(), wissen_root=home).state.studio
    folder = studio.wissen.add_folder(str(home / "Documents"))["id"]

    async def broken(*_args, **_kw):
        raise EOFError("No data left in file")

    monkeypatch.setattr(studio.wissen, "search", broken)
    hits, note = asyncio.run(studio.find_knowledge("rent?", [folder]))
    assert hits == [] and "nicht geklappt" in note
    hits, note = asyncio.run(studio.find_knowledge("rent?", ["o-00000000"]))
    assert hits == [] and "nicht mehr freigegeben" in note
