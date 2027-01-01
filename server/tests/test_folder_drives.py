"""Folders on a second or external drive: what may be shared there, and what happens when the drive is unplugged,
gets another letter or another drive takes its place."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from studio_server import enterprise, folder_agent, folder_drives, i18n, knowledge, platform_support
from studio_server.agent_files import Folder, Refused
from studio_server.agent_states import States, Write
from studio_server.folder_drives import is_foreign
from studio_server.knowledge import Folders, WissenError
from studio_server.platform_support import Drive
from studio_server.schedules import Spec
from test_schedule_runs import add, answers, change, tick, view
from test_knowledge_repair import home, low_threshold, names, open_wissen, run_all  # noqa: F401


@pytest.fixture(autouse=True)
def english():
    with i18n.use_lang("en"):
        yield


class Plug:
    """Drives as folders in `base`: a connected one is there and in the list, an unplugged one neither."""

    def __init__(self, base: Path, away: Path) -> None:
        self.base, self.away, self.list = base, away, {}

    def add(self, name: str, uid: str | None = "A-1", network: bool = False) -> Path:
        (self.base / name).mkdir(parents=True, exist_ok=True)
        self.list[name] = Drive(self.base / name, name, uid, network)
        return self.base / name

    def out(self, name: str, leftover: bool = False) -> None:
        self.away.mkdir(exist_ok=True)
        (self.base / name).rename(self.away / name)
        self.gone = self.list.pop(name)
        if leftover:
            (self.base / name).mkdir()

    def back(self, name: str, place: str | None = None) -> Path:
        place = place or name
        if (self.base / place).is_dir():
            (self.base / place).rmdir()
        (self.away / name).rename(self.base / place)
        self.list[place] = self.gone._replace(path=self.base / place, name=place)
        return self.base / place

    def place(self, path: Path | str) -> Path | None:
        path = Path(path)
        return self.base / path.relative_to(self.base).parts[0] if self.base in path.parents else None


@pytest.fixture
def plug(tmp_path, monkeypatch):
    plug = Plug(tmp_path / "media", tmp_path / "unplugged")
    monkeypatch.setattr(platform_support, "drives", lambda: list(plug.list.values()))
    monkeypatch.setattr(platform_support, "drive_place", plug.place)
    monkeypatch.setattr(folder_drives, "FRESH_SECONDS", -1)
    monkeypatch.setattr(folder_drives.Drives.all, "__defaults__", (-1,))
    monkeypatch.setattr(folder_drives, "AGAIN_SECONDS", -1)
    return plug


@pytest.fixture
def papers(plug):
    """A drive with a folder to share."""
    folder = plug.add("Archive") / "Contracts"
    (folder / "2024").mkdir(parents=True)
    (folder / "lease.md").write_text("The lease ends in March.", encoding="utf-8")
    (folder / "2024" / "car.txt").write_text("The car insurance costs 612 euros.", encoding="utf-8")
    return folder


def folders_in(tmp_path, home, **more) -> Folders:  # noqa: F811
    return Folders(tmp_path / "wissen" / "ordner.json", home, more.get("excluded", []))


def refused(call, *args) -> str:
    with pytest.raises(WissenError) as error:
        call(*args)
    return error.value.detail


# ---- What may be shared -------------------------------------------------------------------------
def test_a_folder_on_a_drive_is_shared_and_shown_by_the_name_of_the_drive(tmp_path, home, plug, papers):  # noqa: F811
    w = open_wissen(tmp_path, home)
    item = w.add_folder(str(papers))
    assert item["name"] == "Contracts" and item["pfad"] == str(papers)
    run_all(w)
    row = w.folders_view()[0]
    assert (row["anzeige"], row["dateien"], row["fehlt"], row["warum"]) == ("Archive/Contracts", 2, False, None)
    assert names(w, "When does the lease end?")[0] == "lease.md"
    # and Studio knows it after the next start
    assert [i["pfad"] for i in open_wissen(tmp_path, home).folders.items] == [str(papers)]


@pytest.mark.parametrize("where, why", [
    (".", "A whole drive is too much"), (".private", "hidden folders"), ("Mine/.git", "hidden folders"),
    ("Windows/System32", "belongs to a system"), ("Users/anna/Documents", "belongs to a system"), ("lost+found", "belongs to a system"),
    ("old disk/home/ben/Papers", "belongs to a system"), ("2024-11-02/Library/Mail", "belongs to a system"),
    ("Profiles/ben", "somebody else"), ("Profiles/ben/Papers", "somebody else"),
    ("Studio/data", "own data"), ("Backups/2024-11-02", "own data"), ("Backups/2024-11-02/data/documents", "own data"),
])
def test_what_stays_closed_on_a_drive(tmp_path, home, plug, where, why):  # noqa: F811
    drive = plug.add("Archive")
    for name in ("old disk/etc", "old disk/usr", "2024-11-02/Users", "Users/anna"):
        (drive / name).mkdir(parents=True)
    (drive / where).mkdir(parents=True, exist_ok=True)
    (drive / "Profiles" / "ben").mkdir(parents=True, exist_ok=True)
    (drive / "Profiles" / "ben" / "NTUSER.DAT").touch()
    (drive / "Backups" / "2024-11-02").mkdir(parents=True, exist_ok=True)
    (drive / "Backups" / "2024-11-02" / "cloudfree-backup.json").touch()
    folders = folders_in(tmp_path, home, excluded=[drive / "Studio"])
    assert why in refused(folders.check, str(drive / where))
    assert folders.browse(str(drive))["grund"].startswith("A whole drive is too much") if where == "." else refused(folders.browse, str(drive / where))
    # the picker does not offer it, and Studio does not look into it from a folder above
    shown = [row["name"] for row in folders.browse(str(drive))["ordner"]]
    assert not {"Windows", "Users", "lost+found", "Studio", ".private"} & set(shown)
    if "/" in where and not where.startswith(("Windows", "Users")):
        above = drive
        for part in Path(where).parts:
            above = above / part
            if not folders.opens(above):
                break
        else:
            pytest.fail("every folder on the way is open")


@pytest.mark.skipif(platform_support.IS_WINDOWS, reason="owners as on macOS and Linux")
def test_a_home_folder_of_another_account_is_told_by_its_owner(tmp_path, monkeypatch):
    (tmp_path / "ben" / ".config").mkdir(parents=True)
    (tmp_path / "scans").mkdir()
    assert not is_foreign(tmp_path / "ben")  # my own, for example a copy of my home folder
    me = os.getuid()
    monkeypatch.setattr(folder_drives.os, "getuid", lambda: me + 1)
    assert is_foreign(tmp_path / "ben")
    assert not is_foreign(tmp_path / "scans")  # another owner alone says nothing: a disk from another computer


def test_only_on_a_drive_that_hangs_on_this_computer(tmp_path, home, plug, papers):  # noqa: F811
    folders = folders_in(tmp_path, home)
    (tmp_path / "elsewhere").mkdir()
    assert "on another drive" in refused(folders.check, str(tmp_path / "elsewhere"))
    assert "on another drive" in refused(folders.browse, str(tmp_path / "elsewhere"))
    nas = plug.add("NAS", None, network=True) / "Papers"
    nas.mkdir()
    assert "“NAS” is a network drive" in refused(folders.check, str(nas))
    if not platform_support.IS_WINDOWS:
        (papers.parent / "link").symlink_to(tmp_path / "elsewhere")
        assert "on another drive" in refused(folders.check, str(papers.parent / "link"))
        assert "link" not in [row["name"] for row in folders.browse(str(papers.parent))["ordner"]]
    # a folder that holds the home folder is no way around the rule for it
    outer = plug.add("Big") / "People"
    inner = Folders(tmp_path / "x.json", outer / "me", [])
    (outer / "me").mkdir(parents=True)
    assert "Your whole home folder" in refused(inner.check, str(outer))


def test_the_picker_offers_the_drives(tmp_path, home, plug, papers):  # noqa: F811
    folders = folders_in(tmp_path, home)
    plug.add("NAS", None, network=True)
    start = folders.browse(None)
    assert start["laufwerke"] == [{"name": "Archive", "pfad": str(papers.parent), "netz": False},
                                  {"name": "NAS", "pfad": str(plug.base / "NAS"), "netz": True}]
    top = folders.browse(str(papers.parent))
    assert (top["name"], top["anzeige"], top["eltern"], top["waehlbar"]) == ("Archive", "Archive", None, False)
    assert top["ordner"] == [{"name": "Contracts", "pfad": str(papers)}]
    inside = folders.browse(str(papers))
    assert (inside["anzeige"], inside["eltern"], inside["waehlbar"], inside["grund"]) == ("Archive/Contracts", str(papers.parent), True, None)


# ---- Unplugged ----------------------------------------------------------------------------------
@pytest.mark.parametrize("leftover", [False, True])
def test_an_unplugged_drive_costs_nothing(tmp_path, home, plug, papers, leftover):  # noqa: F811
    w = open_wissen(tmp_path, home)
    item = w.add_folder(str(papers))
    run_all(w)
    plug.out("Archive", leftover)
    for w in (w, open_wissen(tmp_path, home)):  # also after a new start without the drive
        w.wake(rescan=True)
        run_all(w)
        row = w.folders_view()[0]
        assert row["id"] == item["id"] and row["fehlt"] is True and row["dateien"] == 2 and row["fehler"] == 0
        assert row["warum"].startswith("The drive “Archive” is not connected.") and row["anzeige"] == "Archive/Contracts"
        assert names(w, "When does the lease end?")[0] == "lease.md"
    (plug.away / "Archive" / "Contracts" / "boat.txt").write_text("The boat lies in Kiel.")
    plug.back("Archive")
    assert w.folders_view()[0]["fehlt"] is False  # the page notices it by itself, and Studio goes on
    run_all(w)
    assert names(w, "Where is the boat?")[0] == "boat.txt"


def test_studio_looks_again_soon_while_a_drive_is_away(tmp_path, home, plug, papers):  # noqa: F811
    w = open_wissen(tmp_path, home)
    w.add_folder(str(papers))
    run_all(w)
    assert asyncio.run(w.step()) > knowledge.AWAY_SECONDS
    plug.out("Archive")
    w.wake(rescan=True)
    run_all(w)
    assert asyncio.run(w.step()) <= knowledge.AWAY_SECONDS
    plug.back("Archive")
    assert asyncio.run(w.step()) == 0.0


def test_unplugged_while_studio_looks_or_reads(tmp_path, home, plug, papers, monkeypatch):  # noqa: F811
    w = open_wissen(tmp_path, home)
    w.add_folder(str(papers))
    run_all(w)
    (papers / "lease.md").write_text("The lease ends in April.", encoding="utf-8")
    walk = os.walk

    def pulled(base, **options):
        for n, row in enumerate(walk(base, **options)):
            yield row
            if n == 0:
                plug.out("Archive")
                return

    monkeypatch.setattr(knowledge.os, "walk", pulled)
    w.wake(rescan=True)
    run_all(w)
    monkeypatch.setattr(knowledge.os, "walk", walk)
    assert w.folders_view()[0]["dateien"] == 2 and not w.errors_view()
    plug.back("Archive")
    read = knowledge.read_file

    async def gone(*args):
        plug.out("Archive")
        return await read(*args)

    monkeypatch.setattr(knowledge, "read_file", gone)
    w.wake(rescan=True)
    run_all(w)
    assert w.folders_view()[0]["dateien"] == 2 and not w.errors_view()  # the changed file keeps what was read of it
    monkeypatch.setattr(knowledge, "read_file", read)
    plug.back("Archive")
    w.folders_view()
    run_all(w)
    assert "April" in asyncio.run(w.search("When does the lease end?"))[0]["text"]


def test_another_drive_in_its_place_is_not_read(tmp_path, home, plug, papers):  # noqa: F811
    w = open_wissen(tmp_path, home)
    w.add_folder(str(papers))
    run_all(w)
    plug.out("Archive")
    other = plug.add("Archive", "B-2") / "Contracts"
    other.mkdir()
    (other / "secret.md").write_text("A letter of somebody else.")
    w.wake(rescan=True)
    run_all(w)
    row = w.folders_view()[0]
    assert row["fehlt"] and row["warum"].startswith("Another drive is connected in place of “Archive”.") and row["dateien"] == 2
    assert w.folders.allowed(w.folders.items[0]) is None
    # a network drive that took the letter is another one as well
    plug.add("Archive", None, network=True)
    assert w.folders_view()[0]["fehlt"] and w.folders_view()[0]["dateien"] == 2


def test_a_folder_keeps_the_name_and_the_mark_of_its_own_drive(tmp_path, home, plug, papers):  # noqa: F811
    folders = folders_in(tmp_path, home)
    item = folders.add(str(papers))
    drive = plug.list["Archive"]
    # today the system does not say which drive it is: Studio still knows it
    plug.list["Archive"] = drive._replace(id=None)
    folders.move(item, str(papers))
    assert folders.disks[knowledge._fold(papers)]["id"] == "A-1" and folders.allowed(item) == papers
    # another drive under this letter has another name; the folder still belongs to the first one
    plug.list["Archive"] = drive._replace(id="B-2", name="Holiday")
    assert folders.display(papers) == "Archive/Contracts" and "“Archive”" in folders.away(item)
    assert folders.browse(str(papers))["anzeige"] == "Holiday/Contracts"


def test_the_drives_are_only_missing_when_the_system_does_not_answer(monkeypatch):
    with platform_support.simulate_os("windows"):
        monkeypatch.setattr(platform_support, "_winapi", lambda: (_ for _ in ()).throw(AttributeError("windll")))
        assert platform_support.drives() == []


def test_the_same_drive_under_another_letter_is_found_again(tmp_path, home, plug, papers, monkeypatch):  # noqa: F811
    w = open_wissen(tmp_path, home)
    item_id = w.add_folder(str(papers))["id"]
    run_all(w)
    plug.out("Archive")
    now = plug.back("Archive", "Archive1") / "Contracts"

    async def nothing(*_):
        raise AssertionError("read again")

    monkeypatch.setattr(w.service, "call", nothing)
    row = w.folders_view()[0]
    assert (row["id"], row["pfad"], row["fehlt"], row["dateien"]) == (item_id, str(now), False, 2)
    run_all(w)
    monkeypatch.undo()
    assert {e["pfad"] for e in w.index.snapshot().values()} == {str(now / "lease.md"), str(now / "2024" / "car.txt")}
    assert not w.errors_view()


# ---- A new place --------------------------------------------------------------------------------
def test_a_moved_folder_keeps_its_id_and_what_was_read(tmp_path, home, plug, papers):  # noqa: F811
    w = open_wissen(tmp_path, home)
    (home / "Documents" / "rent.md").rename(home / "Documents" / "old rent.md")
    item = w.add_folder(str(home / "Documents"))
    item_id = item["id"]
    run_all(w)
    (home / "Documents").rename(papers.parent / "Papers")
    row = w.folders_view()[0]
    assert row["fehlt"] and row["warum"].startswith("This folder is no longer in its place.")
    (papers.parent / "Papers" / "cake.txt").write_text("The cake needs seven pears.")
    asked = []
    call = w.service.call

    async def counted(what, texts, query):
        asked.extend(texts)
        return await call(what, texts, query)

    w.service.call = counted
    assert w.move_folder(item_id, str(papers.parent / "Papers"))["id"] == item_id
    run_all(w)
    assert len(asked) == 1 and "pears" in asked[0]  # only the file that changed was read again
    row = w.folders_view()[0]
    assert (row["id"], row["name"], row["anzeige"], row["dateien"], row["fehlt"]) == (item_id, "Papers", "Archive/Papers", 2, False)
    assert names(w, "How much is the rent?")[0] == "old rent.md"
    assert next(e for e in w.index.snapshot().values() if e["name"] == "old rent.md")["rel"] == "Papers/old rent.md"
    assert [i["pfad"] for i in open_wissen(tmp_path, home).folders.items] == [str(papers.parent / "Papers")]
    assert w.move_folder("o-00000000", str(papers)) is None
    w.add_folder(str(papers))
    assert "already shared" in refused(w.move_folder, item_id, str(papers))
    assert "hidden folders" in refused(w.move_folder, item_id, str(_made(papers.parent / ".x")))


def _made(path: Path) -> Path:
    path.mkdir()
    return path


# ---- The list on disk ---------------------------------------------------------------------------
def test_an_older_studio_does_not_lose_the_folders_on_drives(tmp_path, home, plug, papers):  # noqa: F811
    folders = folders_in(tmp_path, home)
    folders.add(str(home / "Documents"))
    folders.add(str(papers))
    saved = json.loads(folders.path.read_text())
    # 4.0.1 knows only this list, and takes out what is outside the home folder
    assert [row["pfad"] for row in saved["ordner"]] == [str(home / "Documents")]
    folders.path.write_text(json.dumps({"ordner": saved["ordner"]}))  # it shared or removed one: the rest of the file is gone
    again = folders_in(tmp_path, home)
    assert [i["pfad"] for i in again.items] == [str(home / "Documents"), str(papers)]
    assert again.disks == folders.disks and again.disks
    again.remove(again.items[1]["id"])
    assert [i["pfad"] for i in folders_in(tmp_path, home).items] == [str(home / "Documents")]


def test_a_folder_of_another_home_stays_in_the_first_list(tmp_path, home, plug, papers):  # noqa: F811
    folders = folders_in(tmp_path, home)
    folders.add(str(home / "Documents"))
    folders.add(str(papers))
    folders.root = tmp_path / "unplugged"  # as if the home folder had another path today
    folders._save()
    saved = json.loads(folders.path.read_text())
    assert [row["pfad"] for row in saved["ordner"]] == [str(home / "Documents")]
    assert [row["pfad"] for row in saved["drives"]] == [str(papers)]


def test_a_list_from_a_backup_opens_nothing_else(tmp_path, home, plug, papers):  # noqa: F811
    (tmp_path / "elsewhere").mkdir()
    (papers.parent / "Users" / "ben").mkdir(parents=True)
    rows = [{"id": f"o-0000000{n}", "pfad": str(path), "name": "x"} for n, path in enumerate(
        (tmp_path / "elsewhere", papers.parent, papers.parent / "Users" / "ben", papers))]
    path = tmp_path / "wissen" / "ordner.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"ordner": [], "drives": rows, "disks": {"x": {"path": 3}, "y": 4}}))
    folders = folders_in(tmp_path, home)
    assert [i["pfad"] for i in folders.items] == [str(papers)] and folders.disks == {}


# ---- The agent for a folder ---------------------------------------------------------------------
def test_the_agent_works_on_a_drive_under_the_same_rules(tmp_path, home, plug, papers):  # noqa: F811
    folders = folders_in(tmp_path, home)
    (papers / "copy" / "home" / "ben").mkdir(parents=True)
    for part in ("etc", "usr"):
        (papers / "copy" / part).mkdir()
    (papers / "Studio backup").mkdir()
    (papers / "Studio backup" / "cloudfree-backup.json").touch()
    root = folders.check(str(papers))
    rules = folders.own(root, folders.disk(root))
    folder = Folder(root, rules)
    folder.still_there()
    assert folder.read("lease.md").text.startswith("The lease")
    left = {}
    seen = [name for name, *_ in folder.walk(note=lambda path, why: left.setdefault(path, why))]
    assert "2024/car.txt" in seen and left["copy/home"] == "agent.file.foreign" and left["Studio backup"] == "agent.file.studio"
    for path, why in (("copy/home/ben", "agent.file.foreign"), ("Studio backup/a.txt", "agent.file.studio")):
        with pytest.raises(Refused) as error:
            folder.path(path, new=True)
        assert error.value.key == why
    plug.out("Archive")
    with pytest.raises(Refused) as error:
        folder.still_there()
    assert error.value.text() == "The drive “Archive” with this folder is not connected."
    # the same drive has another letter now: its folder is found for going back to an earlier state
    now = plug.back("Archive", "Archive1") / "Contracts"
    later = Folder(papers, rules)
    later.still_there()
    assert later.root == now
    # another one that took its new letter while the agent worked is not that folder
    plug.out("Archive1")
    (plug.add("Archive1", "B-2") / "Contracts").mkdir()
    with pytest.raises(Refused) as error:
        later.still_there()
    assert error.value.key == "agent.file.drive_gone"


# ---- Schedules and routes -----------------------------------------------------------------------
@pytest.fixture
def client(make_app, home):  # noqa: F811
    with TestClient(make_app(wissen_root=home), base_url="http://localhost:8790", client=("127.0.0.1", 50000),
                    headers={"X-Cloudfree-Lang": "en"}) as c:
        yield c


@pytest.fixture
def tasks(client):
    schedules = client.app.state.schedules
    schedules.wake = asyncio.Event()  # the server's own loop must not run what the tests start by hand
    return schedules


def test_a_schedule_reads_and_saves_on_a_drive_and_says_when_it_is_away(client, tasks, plug, papers):
    answers(tasks, {"text": "Summary"})
    uid = add(client, tasks, save={"folder": str(papers), "format": "txt"})
    assert view(client, uid)["shown"]["save"] == "Archive/Contracts"
    tick(client, tasks)
    assert view(client, uid)["history"][0]["saved"].startswith("Archive/Contracts/")
    assert len(list(papers.glob("*.txt"))) == 1
    watch = add(client, tasks, due=False, minutes=None, text="", watch={"folder": str(papers), "types": ["text"]})
    plug.out("Archive", leftover=True)
    change(tasks, uid, next=time.time() - 1)
    tick(client, tasks)
    last = view(client, uid)["history"][0]
    assert last["text"] == "Summary" and last["save_error"] == (
        "Not saved: the folder Archive/Contracts is on the drive “Archive”, which is not connected.")
    assert not list((plug.base / "Archive").iterdir())  # nothing was written into the folder the drive left behind
    tasks.inbox.looked.clear()
    tick(client, tasks)
    assert view(client, watch)["note"]["error"] == "The folder Archive/Contracts is on the drive “Archive”, which is not connected."
    # another drive with a folder of this name: its files are not new files
    other = plug.add("Archive", "B-2") / "Contracts"
    other.mkdir()
    (other / "strange.txt").write_text("x")
    tasks.inbox.looked.clear()
    tick(client, tasks)
    assert "not connected" in view(client, watch)["note"]["error"]
    # and the right one under another letter
    now = plug.back("Archive", "Archive1") / "Contracts"
    (now / "new.txt").write_text("A new file.")
    for _ in range(3):
        tasks.inbox.looked.clear()
        tick(client, tasks)
    assert [run["file"] for run in view(client, watch)["history"]] == ["new.txt"]


def test_a_schedule_is_changed_only_with_its_own_drive(client, tasks, plug, papers):
    uid = add(client, tasks, save={"folder": str(papers), "format": "txt"})
    spec = {**{key: view(client, uid)[key] for key in Spec.model_fields if key in view(client, uid)}, "name": "Another name"}
    reads = add(client, tasks, due=False, name="Reads", text="", read={"folder": str(papers)})
    plug.out("Archive")
    refused = client.put(f"/api/workspace/schedules/{uid}", json=spec)
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Not saved: the folder Archive/Contracts is on the drive “Archive”, which is not connected."
    gone = client.get("/api/workspace/schedules/files", params={"folder": str(papers), "schedule": reads})
    assert "“Archive”, which is not connected" in gone.json()["detail"]
    # a drive of somebody else in its place: the schedule does not simply go on there
    other = plug.add("Archive", "B-2") / "Contracts"
    other.mkdir()
    (other / "strange.txt").write_text("x")
    assert client.put(f"/api/workspace/schedules/{uid}", json=spec).status_code == 404
    # but the person can choose a folder on it: the files are listed before, and choosing it counts
    plug.back("Archive", "Archive1")  # also while the first drive is there under another letter
    assert [f["name"] for f in client.get("/api/workspace/schedules/files", params={"folder": str(papers)}).json()["files"]] == ["strange.txt"]
    other_uid = add(client, tasks, name="Other", save={"folder": str(other), "format": "txt"})
    assert view(client, other_uid)["shown"]["save"] == "Archive/Contracts"
    # also in the schedule that is there already
    assert client.put(f"/api/workspace/schedules/{uid}", json={**spec, "picked": ["save"]}).status_code == 200
    answers(tasks, {"text": "Summary"})
    change(tasks, uid, next=time.time() - 1)
    change(tasks, other_uid, next=time.time() + 999)
    tick(client, tasks)
    assert "save_error" not in view(client, uid)["history"][0] and len(list(other.glob("Another name*.txt"))) == 1


def test_a_schedule_is_changed_while_its_drive_has_another_letter(client, tasks, plug, papers):
    uid = add(client, tasks, save={"folder": str(papers), "format": "txt"})
    plug.out("Archive")
    plug.back("Archive", "Archive1")
    spec = {**{key: view(client, uid)[key] for key in Spec.model_fields if key in view(client, uid)}, "name": "Another name"}
    assert client.put(f"/api/workspace/schedules/{uid}", json=spec).status_code == 200
    assert view(client, uid)["name"] == "Another name"
    uid = add(client, tasks, name="Reads", text="", read={"folder": str(plug.base / "Archive1" / "Contracts")})
    plug.out("Archive1")
    plug.back("Archive1", "Archive")
    files = {"folder": str(plug.base / "Archive1" / "Contracts"), "schedule": uid}
    assert client.get("/api/workspace/schedules/files", params=files).json()["count"] == 1


def test_a_schedule_keeps_its_drive_when_knowledge_follows_it(client, tasks, plug, papers):
    """The folder is shared and used by a schedule. Knowledge takes the new letter of the drive, the schedule keeps the old one."""
    client.post("/api/wissen/ordner", json={"pfad": str(papers)})
    answers(tasks, {"text": "Summary"})
    uid = add(client, tasks, read={"folder": str(papers)}, save={"folder": str(papers), "format": "txt"}, text="")

    def run() -> dict:
        change(tasks, uid, next=time.time() - 1)
        tick(client, tasks)
        return view(client, uid)["history"][0]

    assert run()["read"] == ["lease.md"] and len(list(papers.glob("*.txt"))) == 1
    plug.out("Archive")
    now = plug.back("Archive", "Archive1") / "Contracts"
    wissen = client.app.state.studio.wissen
    assert wissen.follow() and wissen.folders.items[0]["pfad"] == str(now)
    # what it saved under the old letter is still its own result, no material
    assert run()["read"] == ["lease.md"] and len(list(now.glob("*.txt"))) == 2
    # another drive under the old name: nothing of it is read, nothing is saved there
    other = plug.add("Archive", "B-2") / "Contracts"
    other.mkdir()
    (other / "strange.txt").write_text("x")
    assert run()["read"] == ["lease.md"]
    plug.out("Archive1")
    assert "“Archive”, which is not connected" in str(run())
    assert [path.name for path in other.iterdir()] == ["strange.txt"]
    # and after a restart
    row = next(row for row in json.loads(tasks.path.read_text()) if row["id"] == uid)
    assert {key: disk["id"] for key, disk in row["disks"].items()} == {"read": "A-1", "save": "A-1"}


def test_the_agent_starts_in_the_folder_that_was_chosen(client, plug, papers, monkeypatch):
    client.post("/api/wissen/ordner", json={"pfad": str(papers)})
    plug.out("Archive")
    (plug.add("Archive", "B-2") / "Contracts").mkdir()
    plug.back("Archive", "Archive1")  # the first drive has another letter, and another one has its letter
    roots = []

    def folder(root, folders):
        roots.append(folders.current(root))
        raise HTTPException(409, "far enough")

    monkeypatch.setattr(folder_agent, "Folder", folder)
    assert client.post("/api/agent/runs", json={"folder": str(papers), "goal": "Tidy up"}).status_code == 409
    assert roots == [papers]


def test_a_folder_on_another_stick_changes_nothing_for_the_others(client, tasks, plug, papers, monkeypatch):
    """Two sticks with the same letter and the same folder: each user of the folder stays with the stick it was chosen on."""
    wissen = client.app.state.studio.wissen
    client.post("/api/wissen/ordner", json={"pfad": str(papers)})
    answers(tasks, {"text": "Summary"})
    uid = add(client, tasks, save={"folder": str(papers), "format": "txt"})
    plug.out("Archive")
    first = (plug.away / "Archive").rename(plug.away / "first"), plug.gone
    other = plug.add("Archive", "B-2") / "Contracts"
    other.mkdir()
    (other / "strange.txt").write_text("x")
    item = wissen.folders.items[0]

    # the agent starts on the second stick
    monkeypatch.setattr(folder_agent.FolderAgent, "_model_there", lambda self: None)
    monkeypatch.setattr(folder_agent.FolderAgent, "_go", lambda self, job, work: work.close() or job.save())
    started = client.post("/api/agent/runs", json={"folder": str(papers), "goal": "Tidy up"})
    assert started.status_code == 201 and started.json()["folder_shown"] == "Archive/Contracts" and "disk" not in started.json()
    agent = client.app.state.studio.folder_agent
    work = agent._folder(agent.job(started.json()["id"]))
    work.still_there()
    # and a new schedule reads there
    new = add(client, tasks, name="New", text="", read={"folder": str(papers)})
    tick(client, tasks)
    tick(client, tasks)
    assert view(client, new)["history"][0]["read"] == ["strange.txt"]

    assert wissen.folders.allowed(item) is None and wissen.folders.away(item).startswith("Another drive is connected")
    assert "which is not connected" in view(client, uid)["history"][0]["save_error"] and [p.name for p in other.iterdir()] == ["strange.txt"]
    # the first stick is back: what was chosen on it goes on, what was chosen on the second one waits for that
    plug.out("Archive")
    first[0].rename(plug.base / "Archive")
    plug.list["Archive"] = first[1]
    assert wissen.folders.allowed(item) == papers
    for one in (uid, new):
        change(tasks, one, next=time.time() - 1)
        tick(client, tasks)
    assert view(client, uid)["history"][0]["saved"].startswith("Archive/Contracts/")
    assert "“Archive”, which is not connected" in view(client, new)["history"][0]["error"]
    with pytest.raises(Refused) as error:
        work.still_there()
    assert error.value.key == "agent.file.drive_gone"


def test_a_new_task_stays_on_the_drive_of_the_run_its_folder_comes_from(client, plug, papers, monkeypatch):
    """The form shows the folder of the last run. Nobody chose the same one on another stick."""
    monkeypatch.setattr(folder_agent.FolderAgent, "_model_there", lambda self: None)
    monkeypatch.setattr(folder_agent.FolderAgent, "_go", lambda self, job, work: work.close() or job.save())
    agent = client.app.state.studio.folder_agent

    def start(**more):
        return client.post("/api/agent/runs", json={"folder": str(papers), "goal": "Tidy up", **more})

    def look(**more):
        return client.get("/api/agent/folder", params={"path": str(papers), **more})

    first = start().json()["id"]
    plug.out("Archive")
    other = plug.add("Archive", "B-2") / "Contracts"
    other.mkdir()
    for refused in (start(run=first), look(run=first)):
        assert (refused.status_code, refused.json()["detail"]) == (409, "The drive “Archive” with this folder is not connected.")
    # choosing it counts for the other stick
    assert look().json()["change"] == 0 and start().status_code == 201
    # its own stick is back, under another letter
    now = plug.back("Archive", "Archive1") / "Contracts"
    assert look(run=first).json()["change"] == 2
    new = start(run=first).json()
    assert new["folder"] == str(papers) and agent._folder(agent.job(new["id"])).root == now
    # without its run nobody knows the stick any more; in the home folder the path is enough
    client.delete(f"/api/agent/runs/{first}")
    assert "Choose it again" in start(run=first).json()["detail"]
    work = client.app.state.studio.wissen.folders.root / "Work"
    work.mkdir(exist_ok=True)
    assert start(run=first, folder=str(work)).status_code == 201


def test_earlier_states_of_two_sticks_do_not_mix(tmp_path, home, plug, papers):  # noqa: F811
    folders = folders_in(tmp_path, home)
    states = States(tmp_path / "agent")

    def write(text: str) -> tuple[str, Folder]:
        folder = Folder(papers, folders.own(papers, folders.disk(papers)))
        point, problems = states.write_all(folder, [Write("note.txt", text.encode(), None)], {"kind": "run"})
        assert point and not problems
        return point, folder

    first, _ = write("first stick")
    plug.out("Archive")
    (plug.add("Archive", "B-2") / "Contracts").mkdir()
    second, _ = write("second stick")
    preview = states.preview(states.folder_of(second, folders), second)
    assert [(f["before"], f["after"], f["changed"]) for f in preview["files"]] == [("second stick", "", False)]
    with pytest.raises(Refused):  # its stick is not there
        states.preview(states.folder_of(first, folders), first)
    now = plug.back("Archive", "Archive1") / "Contracts"  # under another letter it is
    folder = states.folder_of(first, folders)
    preview = states.preview(folder, first)
    assert folder.root == now and [(f["before"], f["after"], f["changed"]) for f in preview["files"]] == [("first stick", "", False)]


def test_the_new_place_of_a_folder_over_the_api(client, plug, papers, home, monkeypatch):  # noqa: F811
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    assert enterprise.blocked("POST", "/api/wissen/ordner/x/ort") and not enterprise.blocked("DELETE", "/api/wissen/ordner/x")
    monkeypatch.delenv("STUDIO_ENTERPRISE")
    added = client.post("/api/wissen/ordner", json={"pfad": str(home / "Documents")}).json()
    url = f"/api/wissen/ordner/{added['id']}/ort"
    assert client.post(url, json={"pfad": str(papers.parent)}).json()["detail"].startswith("A whole drive is too much.")
    moved = client.post(url, json={"pfad": str(papers)})
    assert moved.status_code == 200 and moved.json()["id"] == added["id"]
    assert client.get("/api/wissen").json()["ordner"][0]["anzeige"] == "Archive/Contracts"
    assert client.post("/api/wissen/ordner/o-00000000/ort", json={"pfad": str(papers)}).status_code == 404
    found = client.post("/api/sources/files", json={"folder": added["id"], "path": "lease.md"})
    assert found.status_code == 201, found.text
    plug.out("Archive")
    gone = client.post("/api/sources/files", json={"folder": added["id"], "path": "lease.md"})
    assert gone.status_code == 409 and gone.json()["detail"].startswith("The drive “Archive” is not connected.")


# ---- What the system says about drives ------------------------------------------------------------
LINUX = """24 1 8:2 / / rw,relatime shared:1 - ext4 /dev/sda2 rw
88 24 8:5 / /home rw - ext4 /dev/sda5 rw
90 24 8:17 / /run/media/anna/My\\040stick rw,nosuid - vfat /dev/sdb1 rw
91 24 0:50 / /run/media/anna/nas rw,relatime - cifs //box/share rw
92 24 0:51 / /mnt/far rw - fuse.sshfs me@host:/ rw
93 24 0:52 / /mnt/windows rw - fuseblk /dev/sdc1 rw
94 24 0:53 / /mnt/c rw - 9p C:\\134 rw
95 24 0:54 / /mnt/auto rw - autofs systemd-1 rw
"""


@pytest.fixture
def anna(monkeypatch):
    monkeypatch.setattr(platform_support.Path, "home", classmethod(lambda cls: Path("/home/anna")))
    monkeypatch.setenv("SystemDrive", "C:")


def test_linux_tells_network_drives_apart(monkeypatch, anna):
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: LINUX if self == Path("/proc/self/mountinfo") else real(self, *a, **k))
    monkeypatch.setattr(platform_support, "_linux_ids", lambda: {7: "12AB-34CD"})
    monkeypatch.setattr(platform_support.os, "stat", lambda device: SimpleNamespace(st_rdev=7 if device == "/dev/sdb1" else 8))
    with platform_support.simulate_os("linux"):
        found = platform_support.drives()
    monkeypatch.undo()
    assert [(d.name, d.id, d.network) for d in found] == [
        ("c", None, True), ("far", None, True), ("My stick", "12AB-34CD", False), ("nas", None, True), ("windows", None, False)]
    assert found[2].path == Path("/run/media/anna/My stick")


def test_macos_tells_network_drives_apart(monkeypatch):
    out = ("/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)\n/dev/disk4s1 on /Volumes/Archive (exfat, local, nodev)\n"
           "//anna@box/share on /Volumes/share (smbfs, nodev, nosuid, mounted by anna)\n"
           "/dev/disk3s3 on /Volumes/Recovery (apfs, local, nobrowse)\n")
    monkeypatch.setattr(platform_support.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=out))
    monkeypatch.setattr(platform_support, "_mac_volume_id", lambda path: "UUID")
    with platform_support.simulate_os("macos"):
        assert platform_support.drives() == [Drive(Path("/Volumes/Archive"), "Archive", "UUID", False), Drive(Path("/Volumes/share"), "share", None, True)]


def test_windows_names_a_drive_like_the_explorer(monkeypatch, anna):
    kinds = {"C:\\": 3, "D:\\": 3, "E:\\": 2, "F:\\": 5, "Z:\\": 4}
    api = SimpleNamespace(drive_type=lambda path: kinds.get(path, 1), volume=lambda path: ("Archive", "1A2B3C4D") if path.startswith("D") else (None, None))
    touched = []
    monkeypatch.setattr(platform_support, "_winapi", lambda: api)
    monkeypatch.setattr(platform_support.os.path, "isdir", lambda path: touched.append(path) or path != "F:\\")
    with platform_support.simulate_os("windows"):
        found = platform_support.drives()
    monkeypatch.undo()
    assert [(d.name, d.id, d.network) for d in found] == [("Archive (D:)", "1A2B3C4D", False), ("E:", None, False), ("Z:", None, True)]
    assert "Z:\\" not in touched  # a network drive that is switched off would hold up the page


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="the real list of macOS")
def test_macos_says_an_id_for_its_own_drive():
    assert len(platform_support._mac_volume_id(Path("/")) or "") == 36
    assert platform_support._mac_volume_id(Path("/no such folder")) is None


@pytest.mark.skipif(not platform_support.IS_WINDOWS, reason="the real list of Windows")
def test_windows_says_an_id_for_its_own_drive():
    name, serial = platform_support._winapi().volume(os.environ["SystemDrive"] + "\\")
    assert len(serial or "") == 8


@pytest.mark.parametrize("system, path, place", [
    ("macos", "/Volumes/Archive/Contracts", "/Volumes/Archive"), ("macos", "/Users/Shared/x", None), ("macos", "/Volumes", None),
    ("linux", "/mnt/disk/Contracts", "/mnt/disk"), ("linux", "/run/media/anna/Stick/x", "/run/media/anna/Stick"),
    ("linux", "/media/anna/Stick/x", "/media/anna/Stick"), ("linux", "/media/cdrom/x", "/media/cdrom"), ("linux", "/media/anna", None), ("linux", "/srv/x", None),
    ("windows", "E:\\Contracts", "E:\\"), ("windows", "C:\\Contracts", None), ("windows", "\\\\box\\share\\x", None),
])
def test_where_a_drive_belongs(anna, system, path, place):
    with platform_support.simulate_os(system):
        found = platform_support.drive_place(path)
    assert found == (place and Path(place))
