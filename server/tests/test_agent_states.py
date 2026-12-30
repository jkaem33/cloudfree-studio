"""Restore points: every write of the agent has a way back, and nothing is lost on the way."""

import json
import os
import stat
import subprocess
import struct
import sys

import pytest

from studio_server import agent_states, platform_support
from studio_server.agent_files import Folder, Refused, digest
from studio_server.agent_states import States, Write
from studio_server.knowledge import Folders


@pytest.fixture
def trash(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "Trash"))
    (tmp_path / "Trash").mkdir()
    return tmp_path / "Trash"


@pytest.fixture
def folder(tmp_path, trash):
    (tmp_path / "home" / "Work").mkdir(parents=True)
    folders = Folders(tmp_path / "ordner.json", tmp_path / "home", [])
    return Folder(folders.check(str(tmp_path / "home" / "Work")), folders)


@pytest.fixture
def states(tmp_path):
    return States(tmp_path / "agent")


def write(states, folder, path, text, **more):
    data = None if text is None else text.encode()
    point, problems = states.write_all(folder, [Write(path, data, folder.sha(path), **more)], {"kind": "accept"})
    assert problems == {}
    return point


def go_back(states, folder, point, also=()):
    mark = states.preview(folder, point)["mark"]
    done, problems = states.restore(folder, point, mark, also)
    assert problems == {}
    return done


def content(folder):
    return {p.relative_to(folder.root).as_posix(): p.read_text() for p in sorted(folder.root.rglob("*")) if p.is_file()}


def test_back_to_every_state(states, folder, trash):
    (folder.root / "a.txt").write_text("one")
    first = write(states, folder, "a.txt", "two")
    write(states, folder, "sub/new.txt", "new")
    third = write(states, folder, "a.txt", "three")
    write(states, folder, "a.txt", None)
    assert content(folder) == {"sub/new.txt": "new"} and [p.read_text() for p in trash.iterdir()] == ["three"]
    assert [(p["files"][0]["path"], p["files"][0]["kind"]) for p in states.listing()] == [
        ("a.txt", "remove"), ("a.txt", "edit"), ("sub/new.txt", "create"), ("a.txt", "edit")]

    seen = states.preview(folder, third)
    assert [(f["path"], f["before"], f["after"], f["kind"], f["changed"], f["lost"]) for f in seen["files"]] == [
        ("a.txt", "", "two", "create", False, False)]
    back = go_back(states, folder, third)
    assert content(folder) == {"a.txt": "two", "sub/new.txt": "new"}
    go_back(states, folder, first)
    assert content(folder) == {"a.txt": "one"} and len(list(trash.iterdir())) == 2
    # going back is itself a state one can go back to
    assert states.listing()[0]["reason"]["kind"] == "back"
    go_back(states, folder, back)
    assert content(folder) == {"sub/new.txt": "new"}


def test_a_renamed_file_gets_its_name_back(states, folder, trash):
    (folder.root / "old.jpg").write_bytes(b"\xff\xd8\x00picture")
    (folder.root / "text.txt").write_text("text")
    sha = folder.sha("old.jpg")
    point, problems = states.write_all(folder, [Write("pics/new.jpg", None, None, "old.jpg", sha)], {})
    assert not problems and not (folder.root / "old.jpg").exists() and folder.sha("pics/new.jpg") == sha
    assert states.listing()[0]["files"] == [{"path": "pics/new.jpg", "kind": "rename", "from": "old.jpg"}]
    assert not list(states.copies_dir.glob("*"))  # nothing to copy
    assert states.preview(folder, point)["files"] == [
        {"path": "old.jpg", "before": None, "after": None, "changed": False, "from": "pics/new.jpg", "kind": "rename", "lost": False}]
    go_back(states, folder, point)
    assert folder.sha("old.jpg") == sha and folder.sha("pics/new.jpg") is None and not list(trash.iterdir())

    # renamed and changed at once
    point, _ = states.write_all(folder, [Write("b.txt", b"other", None, "text.txt", digest(b"text"))], {})
    assert (folder.root / "b.txt").read_text() == "other"
    go_back(states, folder, point)
    assert (folder.root / "text.txt").read_text() == "text" and not (folder.root / "b.txt").exists()


def test_a_file_somebody_else_changed(states, folder):
    (folder.root / "a.txt").write_text("one")
    (folder.root / "b.txt").write_text("b")
    old = folder.sha("a.txt")
    (folder.root / "a.txt").write_text("mine")
    point, problems = states.write_all(folder, [Write("a.txt", b"agent", old), Write("b.txt", b"B", folder.sha("b.txt"))], {})
    assert problems["a.txt"].key == "agent.state.changed" and content(folder) == {"a.txt": "mine", "b.txt": "B"}
    assert [f["path"] for f in states.listing()[0]["files"]] == ["b.txt"]
    (folder.root / "new.txt").write_text("already there")
    assert states.write_all(folder, [Write("new.txt", b"x", None)], {})[1]["new.txt"].key == "agent.file.exists"

    (folder.root / "b.txt").write_text("mine too")
    assert [f["changed"] for f in states.preview(folder, point)["files"]] == [True]
    assert go_back(states, folder, point) is None and content(folder)["b.txt"] == "mine too"
    go_back(states, folder, point, also=["b.txt"])
    assert content(folder)["b.txt"] == "b"


def test_going_back_only_to_what_was_shown(states, folder):
    (folder.root / "a.txt").write_text("one")
    point = write(states, folder, "a.txt", "two")
    mark = states.preview(folder, point)["mark"]
    (folder.root / "a.txt").write_text("later")
    with pytest.raises(Refused) as error:
        states.restore(folder, point, mark)
    assert error.value.key == "agent.state.moved_on"


def test_no_copy_no_write(states, folder, monkeypatch):
    (folder.root / "a.txt").write_text("one")

    def full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(agent_states, "replace", full)
    point, problems = states.write_all(folder, [Write("a.txt", b"two", folder.sha("a.txt"))], {})
    assert point is None and problems["a.txt"].key == "agent.state.no_copy" and content(folder) == {"a.txt": "one"}


def test_old_points_go(states, folder, monkeypatch):
    monkeypatch.setattr(agent_states, "POINTS_MAX", 3)
    (folder.root / "a.txt").write_text("0")
    for n in range(1, 6):
        write(states, folder, "a.txt", str(n))
    assert len(states.listing()) == 3
    assert sorted(p.read_text() for p in states.copies_dir.iterdir()) == ["2", "3", "4"]
    monkeypatch.setattr(agent_states, "COPIES_MAX_BYTES", 10)
    write(states, folder, "a.txt", "x" * 20)
    write(states, folder, "a.txt", "y")
    assert len(states.listing()) == 1  # the newest stays, even if it is too large
    states.drop_all()
    assert states.listing() == [] and content(folder) == {"a.txt": "y"} and not list(states.copies_dir.iterdir())


def test_a_large_file_has_no_copy(states, folder, trash, monkeypatch):
    monkeypatch.setattr(agent_states, "COPY_MAX_BYTES", 3)
    (folder.root / "film.txt").write_text("long film")
    point = write(states, folder, "film.txt", None)
    assert [p.read_text() for p in trash.iterdir()] == ["long film"]
    seen = states.preview(folder, point)
    assert seen["files"][0]["lost"] is True
    assert states.restore(folder, point, seen["mark"])[1]["film.txt"].key == "agent.state.copy_lost"


def test_what_has_no_copy_goes_to_the_trash_first(states, folder, trash, monkeypatch):
    """Going back over a file that is too large for a copy: nothing the person wrote is gone."""
    (folder.root / "a.csv").write_text("one")
    point = write(states, folder, "a.csv", "two")
    monkeypatch.setattr(agent_states, "COPY_MAX_BYTES", 5)
    (folder.root / "a.csv").write_text("a lot of my own work")
    go_back(states, folder, point, also=["a.csv"])
    assert content(folder) == {"a.csv": "one"} and [p.read_text() for p in trash.iterdir()] == ["a lot of my own work"]


def test_back_after_the_old_name_was_taken(states, folder, trash):
    """Renamed, then a new file with the old name: the text is only in the renamed file."""
    (folder.root / "a.txt").write_text("original")
    point, _ = states.write_all(folder, [Write("b.txt", None, None, "a.txt", folder.sha("a.txt"))], {})
    write(states, folder, "a.txt", "new")
    seen = states.preview(folder, point)["files"]
    assert {(f["path"], f["kind"], f["after"], f["lost"]) for f in seen} == {("a.txt", "edit", "original", False), ("b.txt", "remove", "", False)}
    again = go_back(states, folder, point)
    assert content(folder) == {"a.txt": "original"}
    go_back(states, folder, again)
    assert content(folder) == {"a.txt": "new", "b.txt": "original"}


def test_checked_again_right_before_each_write(states, folder, monkeypatch):
    for name in ("a.txt", "b.txt"):
        (folder.root / name).write_text("old")
    real = Folder.write

    def slow(self, rel, data, *more):
        real(self, rel, data, *more)
        (folder.root / "b.txt").write_text("saved by the person")

    monkeypatch.setattr(Folder, "write", slow)
    _, problems = states.write_all(folder, [Write(n, b"agent", digest(b"old")) for n in ("a.txt", "b.txt")], {})
    assert problems["b.txt"].key == "agent.state.changed" and content(folder) == {"a.txt": "agent", "b.txt": "saved by the person"}
    assert [f["path"] for f in states.listing()[0]["files"]] == ["a.txt"]


def test_renamed_and_changed_or_neither(states, folder, monkeypatch):
    (folder.root / "a.txt").write_text("old")

    def full(*_args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Folder, "write", full)
    point, problems = states.write_all(folder, [Write("b.txt", b"new", None, "a.txt", digest(b"old"))], {})
    assert point is None and problems["b.txt"].key == "agent.file.denied" and content(folder) == {"a.txt": "old"} and states.listing() == []


def test_a_damaged_note_or_copy_does_no_harm(states, folder):
    (folder.root / "a.txt").write_text("one")
    point = write(states, folder, "a.txt", "two")
    states.points_dir.joinpath("1234567890123.json").write_text("{broken")
    states.points_dir.joinpath("1234567890124.json").write_text(json.dumps({"folder": 3, "files": []}))
    assert len(states.listing()) == 1
    next(states.copies_dir.iterdir()).write_text("other")
    seen = states.preview(folder, point)
    assert seen["files"][0]["lost"] is True and content(folder) == {"a.txt": "two"}
    for bad in ("../x", "1", "9999999999999"):
        with pytest.raises(Refused):
            states.preview(folder, bad)


# ---- Rights, tags and the date of creation -------------------------------------------------------------------
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights; a new file has those of its folder")


def rights(folder):
    return {p.name: oct(stat.S_IMODE(p.stat().st_mode)) for p in folder.root.iterdir()}


def make(folder, name, text, mode):
    (folder.root / name).write_text(text)
    (folder.root / name).chmod(mode)


@posix_only
@pytest.mark.parametrize("mode", [0o600, 0o640, 0o664, 0o400])
@pytest.mark.parametrize("change", ["deleted", "renamed and changed"])
def test_a_file_that_comes_back_has_its_rights(states, folder, trash, change, mode):
    make(folder, "a.txt", "private", mode)
    if change == "deleted":
        point = write(states, folder, "a.txt", None)
    else:
        point, problems = states.write_all(folder, [Write("b.txt", b"other", None, "a.txt", folder.sha("a.txt"))], {})
        assert problems == {}
    for _ in range(2):  # and again, after going back was taken back
        back = go_back(states, folder, point)
        assert rights(folder) == {"a.txt": oct(mode)} and content(folder) == {"a.txt": "private"}
        point = go_back(states, folder, back)
        assert rights(folder) == ({} if change == "deleted" else {"b.txt": oct(mode)})


@posix_only
def test_files_with_the_same_text_keep_their_own_rights(states, folder, trash):
    """They share one copy."""
    for name, mode in (("a.txt", 0o644), ("b.txt", 0o600), ("c.txt", 0o640)):
        make(folder, name, "same", mode)
    before, sha = rights(folder), digest(b"same")
    point, problems = states.write_all(folder, [Write(name, None, sha) for name in ("a.txt", "b.txt", "c.txt")], {})
    assert problems == {} and rights(folder) == {}
    go_back(states, folder, point)
    assert rights(folder) == before


@posix_only
def test_another_file_of_that_name_does_not_open_it(states, folder, trash):
    make(folder, "a.txt", "private", 0o600)
    point = write(states, folder, "a.txt", None)
    write(states, folder, "a.txt", "for everybody")
    (folder.root / "a.txt").chmod(0o755)
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "private"} and rights(folder) == {"a.txt": "0o700"}


@posix_only
def test_a_file_the_person_closed_since_then_stays_closed(states, folder, trash):
    make(folder, "a.txt", "one", 0o644)
    point = write(states, folder, "a.txt", "two")
    (folder.root / "a.txt").chmod(0o600)
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o600"}


def shut_out_group(path):
    others = [gid for gid in os.getgroups() if gid != path.stat().st_gid] or ([path.stat().st_gid + 1] if os.getuid() == 0 else [])
    if not others:
        pytest.skip("this account is in one group only")
    os.chown(path, -1, others[0])


def entries(*named, group, other):
    """An access list of Linux: rw for the person, `named` = (account, rights)."""
    whole = [(1, 6, 0xffffffff), *((2, may, who) for who, may in named), (4, group, 0xffffffff), (16, 4, 0xffffffff), (32, other, 0xffffffff)]
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *one) for one in whole)


def set_list(path, name, value):
    try:
        os.setxattr(path, f"system.posix_acl_{name}", value)
    except OSError:
        pytest.skip("this drive has no access lists")


def let_in(path):
    if sys.platform == "darwin":
        subprocess.run(["chmod", "+a", "everyone allow read", str(path)], check=True)
    else:
        set_list(path, "access", entries((1234, 4), group=0, other=0))


def keep_out(path):
    if sys.platform == "darwin":
        subprocess.run(["chmod", "+a", "nobody deny read", str(path)], check=True)
    else:
        set_list(path, "access", entries((1234, 0), group=4, other=4))


def hand_on(root):
    """What lies in this folder from now on can be read by others as well."""
    if sys.platform == "darwin":
        subprocess.run(["chmod", "+a", "everyone allow read,file_inherit", str(root)], check=True)
    else:
        set_list(root, "default", entries((1234, 4), group=4, other=0))


def drop_list(path, mode=0o640):
    if sys.platform == "darwin":
        subprocess.run(["chmod", "-N", str(path)], check=True)
    else:
        os.removexattr(path, "system.posix_acl_access")
        path.chmod(mode)  # the same bits as with the list: they say nothing about it


def named_accounts(path):
    with open(path, "rb") as f:
        return platform_support._access_list(f.fileno())


@posix_only
@pytest.mark.parametrize("how", ["group", "access list"])
def test_whom_the_person_shut_out_since_then_stays_out(states, folder, trash, how):
    """The bits of the mode are the same before and after."""
    path = folder.root / "a.txt"
    make(folder, "a.txt", "one", 0o640)
    if how == "access list":
        let_in(path)
        assert named_accounts(path)
    point = write(states, folder, "a.txt", "two")
    assert rights(folder) == {"a.txt": "0o640"} and bool(named_accounts(path)) == (how == "access list")
    (shut_out_group if how == "group" else drop_list)(path)
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o600"} and not named_accounts(path)


@posix_only
def test_an_access_list_nobody_touched_comes_back(states, folder, trash):
    path = folder.root / "a.txt"
    make(folder, "a.txt", "one", 0o640)
    let_in(path)
    before = named_accounts(path)
    point = write(states, folder, "a.txt", "two")
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o640"} and named_accounts(path) == before != []


@posix_only
def test_a_list_from_the_folder_stays_as_well(states, folder, trash):
    hand_on(folder.root)
    make(folder, "a.txt", "one", 0o640)
    before = named_accounts(folder.root / "a.txt")
    point = write(states, folder, "a.txt", "two")
    assert named_accounts(folder.root / "a.txt") == before != []
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o640"}
    assert named_accounts(folder.root / "a.txt") == before


@posix_only
def test_a_list_the_person_took_from_a_file_does_not_come_from_the_folder(states, folder, trash):
    path = folder.root / "a.txt"
    hand_on(folder.root)
    make(folder, "a.txt", "one", 0o640)
    first = write(states, folder, "a.txt", "two")
    drop_list(path)
    second = write(states, folder, "a.txt", "three")
    assert rights(folder) == {"a.txt": "0o640"} and not named_accounts(path)
    go_back(states, folder, second)
    assert content(folder) == {"a.txt": "two"} and rights(folder) == {"a.txt": "0o640"} and not named_accounts(path)
    go_back(states, folder, first)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o600"} and not named_accounts(path)


@posix_only
def test_whom_a_list_keeps_out_since_then_does_not_get_in_as_one_of_all_others(states, folder, trash):
    path = folder.root / "a.txt"
    make(folder, "a.txt", "one", 0o644)
    point = write(states, folder, "a.txt", "two")
    keep_out(path)
    third = write(states, folder, "a.txt", "three")
    assert rights(folder) == {"a.txt": "0o644"} and named_accounts(path)
    go_back(states, folder, third)
    assert rights(folder) == {"a.txt": "0o644"} and named_accounts(path)
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o600"} and not named_accounts(path)


@posix_only
@pytest.mark.parametrize("before, since, after", [(0o644, 0o644, 0o644), (0o644, 0o640, 0o600), (0o604, 0o644, 0o600)])
def test_another_group_gets_no_more_than_everybody(states, folder, trash, before, since, after):
    path = folder.root / "a.txt"
    make(folder, "a.txt", "one", before)
    point = write(states, folder, "a.txt", "two")
    shut_out_group(path)
    path.chmod(since)
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": oct(after)}


@posix_only
def test_a_deleted_file_comes_back_with_the_list_its_folder_still_hands_on(states, folder, trash):
    hand_on(folder.root)
    make(folder, "a.txt", "one", 0o640)
    before = named_accounts(folder.root / "a.txt")
    point = write(states, folder, "a.txt", None)
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o640"}
    assert named_accounts(folder.root / "a.txt") == before != []


@posix_only
def test_whom_the_folder_keeps_out_by_now_does_not_read_a_deleted_file(states, folder, trash):
    make(folder, "a.txt", "one", 0o644)
    point = write(states, folder, "a.txt", None)
    if sys.platform == "darwin":
        subprocess.run(["chmod", "+a", "nobody deny read,file_inherit", str(folder.root)], check=True)
    else:
        set_list(folder.root, "default", entries((1234, 0), group=4, other=4))
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o600"} and not named_accounts(folder.root / "a.txt")


@pytest.mark.skipif(sys.platform != "linux", reason="only there the mode hides what the group may do")
def test_the_group_of_a_file_with_a_list_is_not_judged_by_its_mode(states, folder, trash):
    path = folder.root / "a.txt"
    make(folder, "a.txt", "one", 0o644)
    set_list(path, "access", entries((1234, 4), group=0, other=4))
    point = write(states, folder, "a.txt", "two")
    assert rights(folder) == {"a.txt": "0o644"}
    shut_out_group(path)
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o600"}


@pytest.mark.skipif(sys.platform != "darwin", reason="an access list that forbids to delete")
@pytest.mark.parametrize("on", ["file", "folder"])
def test_a_change_that_is_not_possible_leaves_nothing_behind(states, folder, trash, on):
    if on == "file":
        make(folder, "a.txt", "one", 0o644)
    entry, where = ("everyone deny delete", folder.root / "a.txt") if on == "file" else ("everyone deny delete,file_inherit,only_inherit", folder.root)
    subprocess.run(["chmod", "+a", entry, str(where)], check=True)
    _, problems = states.write_all(folder, [Write("a.txt", b"two", folder.sha("a.txt"))], {})
    assert problems and content(folder) == ({"a.txt": "one"} if on == "file" else {})
    states.drop_all()
    assert not list(states.traits_dir.glob("*"))
    subprocess.run(["chmod", "-N", str(where)], check=True)  # so that pytest can clean up


@pytest.mark.skipif(sys.platform != "darwin", reason="only a Mac notes what comes from the folder")
def test_a_deleted_file_does_not_bring_back_what_the_folder_no_longer_hands_on(states, folder, trash):
    hand_on(folder.root)
    make(folder, "a.txt", "one", 0o640)
    point = write(states, folder, "a.txt", None)
    drop_list(folder.root)
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "one"} and rights(folder) == {"a.txt": "0o600"} and not named_accounts(folder.root / "a.txt")


@posix_only
def test_a_copy_that_is_moved_back_has_no_list_of_its_own(states, folder, trash):
    make(folder, "a.txt", "private", 0o640)
    first = write(states, folder, "b.txt", "private")
    write(states, folder, "a.txt", None)
    let_in(folder.root / "b.txt")
    go_back(states, folder, first)
    assert content(folder) == {"a.txt": "private"} and rights(folder) == {"a.txt": "0o600"}
    assert not named_accounts(folder.root / "a.txt")


@posix_only
def test_a_file_that_was_copied_and_deleted_comes_back_as_private_as_it_was(states, folder, trash):
    """Going back moves the copy, which has the rights of any new file."""
    make(folder, "a.txt", "private", 0o600)
    first = write(states, folder, "b.txt", "private")
    write(states, folder, "a.txt", None)
    assert rights(folder) == {"b.txt": "0o644"}
    go_back(states, folder, first)
    assert content(folder) == {"a.txt": "private"} and rights(folder) == {"a.txt": "0o600"}


@posix_only
def test_very_large_attributes_are_not_kept(states, folder, trash, monkeypatch):
    """The note about a resource fork counts like a copy."""
    sizes = {"a.txt": agent_states.COPY_MAX_BYTES + 1, "b.txt": 40}
    names = {}
    monkeypatch.setattr(platform_support, "traits_size", lambda fd: sizes[names.get(os.fstat(fd).st_ino, "b.txt")])
    for name in sizes:
        make(folder, name, name, 0o644)
        names[(folder.root / name).stat().st_ino] = name
    write(states, folder, "a.txt", None)
    assert not list(states.traits_dir.glob("*"))
    monkeypatch.setattr(agent_states, "_traits_size", lambda _path: 40)
    write(states, folder, "b.txt", None)
    assert len(list(states.traits_dir.glob("*"))) == 1
    monkeypatch.setattr(agent_states, "COPIES_MAX_BYTES", 30)
    make(folder, "c.txt", "c", 0o644)
    write(states, folder, "c.txt", None)
    assert len(states.listing()) == len(list(states.traits_dir.glob("*"))) == 1


@posix_only
def test_a_file_too_large_for_a_copy_does_not_open_it_either(states, folder, trash, monkeypatch):
    make(folder, "a.csv", "one", 0o600)
    point = write(states, folder, "a.csv", "two")
    monkeypatch.setattr(agent_states, "COPY_MAX_BYTES", 5)
    make(folder, "a.csv", "a lot of my own work", 0o644)
    go_back(states, folder, point, also=["a.csv"])
    assert content(folder) == {"a.csv": "one"} and rights(folder) == {"a.csv": "0o600"}


@posix_only
def test_a_file_too_large_for_a_copy_keeps_out_whom_the_person_shut_out(states, folder, trash, monkeypatch):
    make(folder, "a.csv", "one", 0o644)
    point = write(states, folder, "a.csv", "two")
    monkeypatch.setattr(agent_states, "COPY_MAX_BYTES", 5)
    make(folder, "a.csv", "a lot of my own work", 0o600)
    go_back(states, folder, point, also=["a.csv"])
    assert content(folder) == {"a.csv": "one"} and rights(folder) == {"a.csv": "0o600"}


@posix_only
@pytest.mark.parametrize("lost", ["earlier version", "removed", "drive without rights"])
def test_unknown_rights_are_those_of_a_private_file(states, folder, trash, monkeypatch, lost):
    if lost == "removed":
        hand_on(folder.root)
    make(folder, "a.txt", "text", 0o644)
    with monkeypatch.context() as m:
        if lost == "drive without rights":
            m.setattr(platform_support, "keep_traits", lambda _old, new: os.fchmod(new, 0o777))
        point = write(states, folder, "a.txt", None)
    note = states.points_dir / f"{point}.json"
    data = json.loads(note.read_text("utf-8"))
    if lost == "earlier version":
        del data["files"][0]["traits"]
        note.write_text(json.dumps(data), "utf-8")
    elif lost == "removed":
        next(states.traits_dir.iterdir()).unlink()
    else:
        assert data["files"][0]["traits"] is None and not list(states.traits_dir.iterdir())
    go_back(states, folder, point)
    assert content(folder) == {"a.txt": "text"} and rights(folder) == {"a.txt": "0o600"}
    assert not named_accounts(folder.root / "a.txt")


@posix_only
def test_a_new_file_has_the_usual_rights(states, folder):
    (folder.root / "other.txt").write_text("x")
    write(states, folder, "new.txt", "x")
    assert len(set(rights(folder).values())) == 1 and not list(states.traits_dir.glob("*"))


@posix_only
def test_tags_and_the_date_of_creation_come_back(states, folder, trash):
    make(folder, "a.txt", "text", 0o640)
    file, tag = folder.root / "a.txt", "com.apple.metadata:_kMDItemUserTags"
    os.utime(file, (1_000_000_000, 1_000_000_000))  # a Mac moves the date of creation back with it
    if sys.platform == "darwin":
        subprocess.run(["/usr/bin/xattr", "-w", tag, "red", str(file)], check=True)
    else:
        try:
            os.setxattr(file, "user.tag", b"red")
        except (OSError, AttributeError):
            pytest.skip("no extended attributes on this drive")
    before = file.stat()
    go_back(states, folder, write(states, folder, "a.txt", None))
    if sys.platform == "darwin":
        found = subprocess.run(["/usr/bin/xattr", "-p", tag, str(file)], check=True, capture_output=True).stdout.strip()
        assert abs(file.stat().st_birthtime - before.st_birthtime) < 0.001
    else:
        found = os.getxattr(file, "user.tag")
    assert found == b"red" and rights(folder) == {"a.txt": "0o640"}


@posix_only
def test_kept_rights_go_with_their_state(states, folder, trash, monkeypatch):
    monkeypatch.setattr(agent_states, "POINTS_MAX", 2)
    (folder.root / "a.txt").write_text("0")
    for n in range(1, 5):
        write(states, folder, "a.txt", str(n))
    kept = {json.loads(p.read_text("utf-8"))["files"][0]["traits"] for p in states.points_dir.iterdir()}
    assert len(kept) == 2 and {p.name for p in states.traits_dir.iterdir()} == kept
    assert "traits" not in json.dumps(states.listing())
    states.drop_all()
    assert not list(states.traits_dir.iterdir())


# ---- Only the spelling changes ---------------------------------------------------------------------------
def names(folder):
    return sorted(p.name for p in folder.root.iterdir())


def spell(states, folder, source, target, data=None):
    point, problems = states.write_all(folder, [Write(target, data, None, source, folder.sha(source))], {})
    assert problems == {}
    return point


def test_a_new_spelling_and_back(states, folder, trash, ignores_case):
    (folder.root / "readme.md").write_text("text")
    point = spell(states, folder, "readme.md", "README.md")
    assert names(folder) == ["README.md"]
    assert states.preview(folder, point)["files"] == [
        {"path": "readme.md", "before": "text", "after": "text", "changed": False, "from": "README.md", "kind": "rename", "lost": False}]
    again = go_back(states, folder, point)
    assert names(folder) == ["readme.md"] and content(folder) == {"readme.md": "text"}
    go_back(states, folder, again)
    assert names(folder) == ["README.md"] and not list(trash.iterdir())


def test_a_new_spelling_then_other_changes(states, folder, trash, ignores_case):
    (folder.root / "readme.md").write_text("one")
    point = spell(states, folder, "readme.md", "README.md", b"two")
    write(states, folder, "README.md", "three")
    seen = states.preview(folder, point)["files"]
    assert [(f["path"], f["from"], f["before"], f["after"], f["lost"]) for f in seen] == [("readme.md", "README.md", "three", "one", False)]
    # somebody else changed it since: it only goes back if the person says so
    (folder.root / "README.md").write_text("mine")
    assert [f["changed"] for f in states.preview(folder, point)["files"]] == [True]
    assert go_back(states, folder, point) is None and content(folder) == {"README.md": "mine"}
    after = go_back(states, folder, point, also=["readme.md"])
    assert content(folder) == {"readme.md": "one"} and not list(trash.iterdir())
    go_back(states, folder, after)
    assert content(folder) == {"README.md": "mine"}


# ---- A file too large for a copy, under the other spelling of a name that is wanted back ----------------------
@pytest.fixture(params=["two files", "one file"])
def any_disk(request):
    """A disk on which "a.txt" and "A.txt" are two files, and one on which they are the same."""
    if request.param == "one file":
        request.getfixturevalue("ignores_case")


def test_a_large_file_moves_back_from_the_name_of_a_deleted_one(states, folder, trash, monkeypatch, any_disk):
    monkeypatch.setattr(agent_states, "COPY_MAX_BYTES", 5)
    (folder.root / "a.txt").write_text("note")
    (folder.root / "film.mp4").write_text("a long film")
    point = write(states, folder, "a.txt", None)
    assert states.write_all(folder, [Write("A.txt", None, None, "film.mp4", folder.sha("film.mp4"))], {})[1] == {}
    seen = states.preview(folder, point)["files"]
    assert {(f["path"], f["kind"], f.get("from"), f["lost"]) for f in seen} == {
        ("a.txt", "create", None, False), ("film.mp4", "rename", "A.txt", False)}
    back = go_back(states, folder, point)
    assert content(folder) == {"a.txt": "note", "film.mp4": "a long film"} and [p.read_text() for p in trash.iterdir()] == ["note"]
    go_back(states, folder, back)
    assert content(folder) == {"A.txt": "a long film"}


def test_a_large_file_goes_to_the_trash_before_a_text_takes_its_place(states, folder, trash, monkeypatch, any_disk):
    monkeypatch.setattr(agent_states, "COPY_MAX_BYTES", 5)
    (folder.root / "a.txt").write_text("note")
    point = write(states, folder, "a.txt", None)
    write(states, folder, "A.txt", "new")
    (folder.root / "A.txt").write_text("a long film of the person")
    assert go_back(states, folder, point) is None and content(folder) == {"A.txt": "a long film of the person"}
    go_back(states, folder, point, also=["a.txt"])
    assert content(folder) == {"a.txt": "note"} and "a long film of the person" in [p.read_text() for p in trash.iterdir()]
