"""Shared folders (knowledge and @): what is read is what is there now, and one odd file never stops the rest."""

from __future__ import annotations

import asyncio
import os
import threading
from types import SimpleNamespace

import pytest

from studio_server import i18n, knowledge, platform_support, schedule_files, sources
from studio_server.knowledge import Folders, WissenError
from test_knowledge_idle import knowledge_home, wissen_app  # noqa: F401 - fixtures
from test_knowledge_repair import home, low_threshold, names, open_wissen, run_all  # noqa: F401 - fixtures
from test_sources import attach, find, shared  # noqa: F401 - fixtures

ODD = "Rechnung\udcff.txt"  # what Python makes of a name that is no UTF-8


@pytest.fixture
def docs(home):  # noqa: F811
    return home / "Documents"


@pytest.fixture
def outside(tmp_path):
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "rent.md").write_text("The secret password of the bank.", encoding="utf-8")
    return folder


def link(path, target):
    """A link in the place of a file or folder, as somebody who can write there could set it."""
    if path.is_dir():
        path.rename(path.with_name(path.name + " before"))
    else:
        path.unlink(missing_ok=True)
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("this account may not make links")


def scanned(w):
    """The next files to read, as they wait until Studio is idle, by their path in the shared folder."""
    w.todo, _ = w.scan()
    return {item["rel"].partition("/")[2]: item for item in w.todo}


def read_now(w, item):
    asyncio.run(w.index_file(item))
    return w.index.snapshot().get(item["key"])


# ---- Swapped between the list and the reading --------------------------------------------------
def test_a_link_in_place_of_a_file_or_a_folder_is_not_read(tmp_path, home, docs, outside):  # noqa: F811
    (docs / "Contracts").mkdir()
    (docs / "Contracts" / "rent.md").write_text("The lease ends in May.", encoding="utf-8")
    w = open_wissen(tmp_path, home)
    w.add_folder(str(docs))
    files = scanned(w)
    assert set(files) == {"rent.md", "cake.txt", "Contracts/rent.md"}
    link(docs / "rent.md", outside / "rent.md")
    link(docs / "Contracts", outside)
    for rel in ("rent.md", "Contracts/rent.md"):
        entry = read_now(w, files[rel])
        assert entry["fehler"] and not entry["n_chunks"], rel
    assert read_now(w, files["cake.txt"])["n_chunks"] == 1
    assert names(w, "secret password bank") == []


def test_at_does_not_read_what_was_swapped_after_the_check(tmp_path, home, docs, outside):  # noqa: F811
    (docs / "Contracts").mkdir()
    (docs / "Contracts" / "rent.md").write_text("The lease ends in May.", encoding="utf-8")
    folders = Folders(tmp_path / "folders.json", home, [])
    folder = folders.add(str(docs))["id"]
    path, base = sources.locate(folders, folder, "Contracts/rent.md")
    assert sources.read_file(path, base) == b"The lease ends in May."
    link(docs / "Contracts", outside)
    with pytest.raises(FileNotFoundError):
        sources.read_file(path, base)
    path, base = sources.locate(folders, folder, "rent.md")
    link(docs / "rent.md", outside / "rent.md")
    with pytest.raises(OSError):
        sources.read_file(path, base)


@pytest.mark.skipif(platform_support.IS_WINDOWS, reason="POSIX pipes and devices")
def test_a_pipe_or_a_device_in_place_of_a_file_holds_nothing_up(tmp_path, home, docs):  # noqa: F811
    w = open_wissen(tmp_path, home)
    w.add_folder(str(docs))
    files = scanned(w)
    (docs / "rent.md").unlink()
    os.mkfifo(docs / "rent.md")
    link(docs / "cake.txt", type(docs)("/dev/zero"))
    done = threading.Event()
    threading.Thread(target=lambda: (read_now(w, files["rent.md"]), read_now(w, files["cake.txt"]), done.set()), daemon=True).start()
    assert done.wait(20)
    assert all(e["fehler"] and not e["n_chunks"] for e in w.index.snapshot().values())


def test_a_folder_in_place_of_a_file_is_closed_again(docs, monkeypatch):
    (docs / "a.txt").mkdir()
    opened, real = [], knowledge._open_inside

    def noted(path, base):
        opened.append(real(path, base))
        return opened[-1]

    monkeypatch.setattr(knowledge, "_open_inside", noted)
    with pytest.raises(OSError):
        knowledge.read_shared(docs / "a.txt", docs, 1000)
    assert opened or platform_support.IS_WINDOWS  # Windows does not even open it
    for fd in opened:
        with pytest.raises(OSError):
            os.fstat(fd)


def test_a_file_that_grew_is_read_only_up_to_the_limit(tmp_path, home, docs, monkeypatch):  # noqa: F811
    monkeypatch.setattr(knowledge, "TEXT_MAX_BYTES", 1000)
    w = open_wissen(tmp_path, home)
    w.add_folder(str(docs))
    item = scanned(w)["rent.md"]
    (docs / "rent.md").write_text("x " * 5000, encoding="utf-8")
    assert len(knowledge.read_shared(docs / "rent.md", docs, 1000)) == 1001
    assert "MB" in read_now(w, item)["fehler"]


# ---- A shared folder replaced by a link ----------------------------------------------------------
def test_a_shared_folder_replaced_by_a_link_is_not_followed(tmp_path, home, docs):  # noqa: F811
    private = home / "Diary"
    private.mkdir()
    (private / "rent.md").write_text("The secret password of the bank.", encoding="utf-8")
    w = open_wissen(tmp_path, home)
    folder = w.add_folder(str(docs))["id"]
    run_all(w)
    assert names(w, "rent euros month")[0] == "rent.md"
    link(docs, private)
    w.wake(rescan=True)
    run_all(w)
    [view] = w.folders_view()
    assert view["gesperrt"] is True and view["ersetzt"] is True and view["dateien"] == 0
    assert names(w, "secret password bank") == [] and names(w, "rent euros month") == []
    with pytest.raises(sources.HTTPException) as err:
        sources.locate(w.folders, folder, "rent.md")
    assert err.value.status_code == 409
    # the entry stays, also after a restart: the person decides, and the folder can come back
    w = open_wissen(tmp_path, home)
    assert [i["id"] for i in w.folders.items] == [folder]
    docs.unlink()
    docs.with_name("Documents before").rename(docs)
    run_all(w)
    [view] = w.folders_view()
    assert view["gesperrt"] is False and not view.get("ersetzt") and names(w, "rent euros month")[0] == "rent.md"


# ---- Only in the cloud ---------------------------------------------------------------------------
@pytest.mark.parametrize("flag", [{"st_file_attributes": 0x1000}, {"st_file_attributes": 0x40000}, {"st_file_attributes": 0x400000},
                                  {"st_flags": 0x40000000}])
def test_files_that_are_only_in_the_cloud(flag):
    assert platform_support.only_online(SimpleNamespace(**flag))
    assert not platform_support.only_online(SimpleNamespace(st_file_attributes=0x20 | 0x80000, st_flags=0x8000))  # pinned, hidden


def test_onedrive_downloads_nothing_for_studio(shared, monkeypatch):  # noqa: F811
    """The attributes OneDrive sets, on any system: not read by the index, not read with @."""
    online = type(shared.studio.settings.home).lstat

    def lstat(path):
        st = online(path)
        if path.name == "mietvertrag.md":
            return SimpleNamespace(st_mode=st.st_mode, st_size=st.st_size, st_mtime=st.st_mtime, st_mtime_ns=st.st_mtime_ns, st_file_attributes=0x400000)
        return st

    monkeypatch.setattr(type(shared.studio.settings.home), "lstat", lstat)
    monkeypatch.setattr(knowledge, "_win_hidden", lambda path: False)
    monkeypatch.setattr(knowledge, "_open_inside", lambda path, base: pytest.fail(f"opened {path.name}"))
    w = shared.studio.wissen
    entry = read_now(w, scanned(w)["Verträge/mietvertrag.md"])
    assert entry["fehler"] in i18n.all_langs("wissen.file.dataless")
    assert next(f for f in find(shared)["files"] if f["name"] == "mietvertrag.md")["cloud"] is True
    refused = attach(shared, "Verträge/mietvertrag.md")
    assert refused.status_code == 409 and "OneDrive" in refused.json()["detail"]


# ---- Odd names -----------------------------------------------------------------------------------
@pytest.fixture
def odd_file(monkeypatch, request):
    """A file with a name that is no text. Only Linux can store one; elsewhere `os.walk` and `lstat` name it."""
    def put(folder):
        if platform_support.IS_LINUX:
            (folder / ODD).write_text("The rent is 840 euros a month.", encoding="utf-8")
            return
        walk, lstat, other = os.walk, type(folder).lstat, folder / "rezepte.txt"
        if not other.exists():
            other = next(p for p in folder.iterdir() if p.is_file())
        monkeypatch.setattr(os, "walk", lambda top, **more: ((d, dirs, [*files, ODD] if d == str(folder) else files) for d, dirs, files in walk(top, **more)))
        monkeypatch.setattr(type(folder), "lstat", lambda path: lstat(other if path.name == ODD else path))

    return put


def test_a_name_that_is_no_text_does_not_stop_the_scan(tmp_path, home, docs, odd_file):  # noqa: F811
    odd_file(docs)
    w = open_wissen(tmp_path, home)
    w.add_folder(str(docs))
    run_all(w)
    assert names(w, "rent euros month")[0] == "rent.md" and w.view()["files"] == 2
    [error] = w.errors_view()
    assert error["name"] == "Rechnung\ufffd.txt" and error["grund"] in i18n.all_langs("wissen.file.name")
    before = w.index.snapshot()
    w.wake(rescan=True)
    run_all(w)  # and it is not read again and again
    assert w.index.snapshot() == before


def test_a_file_that_makes_trouble_costs_only_itself(tmp_path, home, docs, monkeypatch):  # noqa: F811
    lstat = type(docs).lstat

    def odd(path):
        if path.name == "cake.txt":
            raise ValueError("embedded null character")
        return lstat(path)

    monkeypatch.setattr(type(docs), "lstat", odd)
    w = open_wissen(tmp_path, home)
    w.add_folder(str(docs))
    run_all(w)
    assert names(w, "rent euros month")[0] == "rent.md"


def test_at_still_finds_the_other_files(shared, knowledge_home, odd_file):  # noqa: F811
    odd_file(knowledge_home / "Dokumente")
    assert {f["name"] for f in find(shared)["files"]} == {"mietvertrag.md", "rezepte.txt"}


@pytest.mark.skipif(not platform_support.IS_LINUX, reason="only Linux stores such a name")
def test_a_folder_whose_name_is_no_text(shared, tmp_path, home, docs):  # noqa: F811
    (docs / "Alt\udcff").mkdir()
    (docs / "Neu").mkdir()
    folders = Folders(tmp_path / "folders.json", home, [])
    assert [d["name"] for d in folders.browse(str(docs))["ordner"]] == ["Neu"]
    with pytest.raises(WissenError) as err:
        folders.add(str(docs / "Alt\udcff"))
    assert err.value.status == 422 and folders.items == []
    assert shared.post("/api/wissen/ordner", json={"pfad": "a\0b"}).status_code == 404


# ---- How much a search holds ---------------------------------------------------------------------
def test_the_index_has_a_limit_and_says_so(tmp_path, home, docs, monkeypatch):  # noqa: F811
    monkeypatch.setattr(knowledge, "MAX_CHUNKS_PER_FOLDER", 3)
    (docs / "a long.md").write_text("\n\n".join("paragraph zebras " * 150 for _ in range(20)), encoding="utf-8")
    w = open_wissen(tmp_path, home)
    w.add_folder(str(docs))
    run_all(w)
    assert names(w, "rent euros month")[0] == "rent.md" and names(w, "paragraph zebras") == []
    [view] = w.folders_view()
    assert (view["dateien"], view["uebersprungen"], view["fehler"]) == (2, 1, 0)
    [reason] = w.errors_view()
    assert "not searched" in reason["grund"] or "nicht durchsucht" in reason["grund"]
    assert scanned(w) == {}  # not read again and again
    monkeypatch.setattr(knowledge, "MAX_CHUNKS_PER_FOLDER", 1000)
    w.wake(rescan=True)
    run_all(w)
    assert names(w, "paragraph zebras")[0] == "a long.md" and w.folders_view()[0]["uebersprungen"] == 0
    # the same for all folders together
    (home / "More").mkdir()
    (home / "More" / "tax.md").write_text("The tax office wants the form in June.", encoding="utf-8")
    monkeypatch.setattr(knowledge, "MAX_CHUNKS", w.index.stats()["chunks"])
    w.add_folder(str(home / "More"))
    run_all(w)
    assert [(v["dateien"], v["uebersprungen"]) for v in w.folders_view()] == [(3, 0), (0, 1)] and names(w, "tax office form") == []


def test_ordinary_folders_never_reach_the_limit():
    """100,000 notes of a page each, or a folder full of long papers."""
    page = "\n\n".join("word " * 60 for _ in range(6))
    assert 100_000 * len(knowledge.chunk_text(page)) <= knowledge.MAX_CHUNKS
    assert knowledge.MAX_FILES_PER_FOLDER * len(knowledge.chunk_text(page)) * 15 <= knowledge.MAX_CHUNKS_PER_FOLDER


def test_the_reason_of_a_full_index_is_shown_in_both_languages():
    for key, most in (("folder_full", knowledge.MAX_CHUNKS_PER_FOLDER), ("index_full", knowledge.MAX_CHUNKS)):
        stored = i18n.msg(f"wissen.file.{key}", "de", max=knowledge._limit(most))
        with i18n.use_lang("en"):
            assert knowledge.reason_text(stored).startswith("not searched") and "000" in knowledge.reason_text(stored)


def test_the_vectors_are_never_there_twice(tmp_path):
    import tracemalloc

    import numpy as np

    index = knowledge.WissenIndex(tmp_path / "index")
    for n in range(10):
        head = {"pfad": f"/{n}", "name": str(n), "ordner": "o-00000000", "chunks": [{"text": "x"}] * 1000}
        index.put(f"{n:024x}", head, np.full((1000, 1024), n, dtype=np.float32))
    tracemalloc.start()
    try:
        mat, keys, rows = index._build_matrix()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert mat.shape == (10_000, 1024) and [int(mat[i, 0]) for i in (0, 1000, 9999)] == [0, 1, 9] and len(keys) == len(rows) == 10_000
    assert peak < mat.nbytes * 1.5


def test_a_watched_folder_waits_until_a_file_is_on_this_computer(docs, monkeypatch):
    assert set(schedule_files._present(docs, ["text"])) == {"rent.md", "cake.txt"}
    monkeypatch.setattr(platform_support, "only_online", lambda st: st.st_size == (docs / "rent.md").stat().st_size)
    assert set(schedule_files._present(docs, ["text"])) == {"cake.txt"}
