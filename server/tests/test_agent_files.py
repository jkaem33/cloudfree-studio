"""What the folder agent may read and write: only text files in the chosen folder, no secrets, no links."""

import contextlib
import os
import stat
import struct
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import pytest

from conftest import posix_only
from studio_server import agent_files, platform_support
from studio_server.agent_files import NEW_FILE, Folder, Refused, decode, digest, secret_name, with_line_ends
from studio_server.knowledge import Folders


@pytest.fixture
def home(tmp_path):
    (tmp_path / "home" / "Work" / "sub").mkdir(parents=True)
    (tmp_path / "home" / "Work" / "studio").mkdir()
    return tmp_path / "home"


@pytest.fixture
def folder(home, tmp_path):
    folders = Folders(tmp_path / "ordner.json", home, [home / "Work" / "studio"])
    return Folder(folders.check(str(home / "Work")), folders)


def refused(call, *args, **kwargs) -> str:
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    return error.value.key


@pytest.mark.parametrize("path", ["../other.txt", "sub/../../x", "/etc/passwd", "~/x", "C:\\x", "\\\\server\\x", "..\\x"])
def test_nothing_outside_the_folder(folder, path):
    assert refused(folder.path, path, new=True) == "agent.file.outside"


def test_paths_as_models_write_them(folder):
    file = folder.root / "sub" / "a.txt"
    file.write_text("x")
    for raw in ("sub/a.txt", "./sub//a.txt", "sub\\a.txt", '"sub/a.txt"', str(file), "Work/sub/a.txt"):
        assert folder.path(raw)[0] == "sub/a.txt"
    assert folder.path("")[1] == folder.root == folder.path(".")[1]
    assert refused(folder.path, "sub/b.txt") == "agent.file.missing"
    assert folder.path("new/deep/b.txt", new=True)[0] == "new/deep/b.txt"
    assert refused(folder.path, "a\nb", new=True) == "agent.file.name"


def test_one_file_has_one_name(folder):
    (folder.root / "Übung.txt").write_text("x")
    assert folder.path("U\u0308bung.txt")[0] == "Übung.txt"
    assert folder.path("übung.TXT")[0] == "Übung.txt"


def test_no_second_name(folder, monkeypatch):
    """The short names of Windows are no entry of the folder: STUDIO~1 would go past every check."""
    (folder.root / "studio" / "chats.json").write_text("x")
    real = os.path.lexists
    monkeypatch.setattr(agent_files.os.path, "lexists", lambda p: Path(p).name == "STUDIO~1" or real(p))
    for new in (True, False):
        assert refused(folder.path, "STUDIO~1/chats.json", new=new) == "agent.file.name"


@pytest.mark.skipif(sys.platform != "linux", reason="other systems have no such names")
def test_a_name_that_is_no_text(folder):
    (folder.root / os.fsdecode(b"\xfcber.txt")).write_text("needle")
    left_out = []
    assert "needle" not in str(folder.search("needle")) and [n for n, *_ in folder.walk(note=lambda *row: left_out.append(row))] == ["sub"]
    assert ("\ufffdber.txt", "agent.file.name") in left_out
    assert refused(folder.path, os.fsdecode(b"\xfcber.txt")) == "agent.file.name"


def test_closed_files(folder):
    root = folder.root
    for name in (".hidden", ".git/config", "node_modules/x.js", "studio/chats.json"):
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text("x")
    assert refused(folder.load, ".hidden") == "agent.file.hidden"
    assert refused(folder.load, ".git/config") == "agent.file.hidden"
    assert refused(folder.path, ".new", new=True) == "agent.file.hidden"
    assert refused(folder.load, "node_modules/x.js") == "agent.file.skipped_dir"
    assert refused(folder.load, "studio/chats.json") == "agent.file.studio"
    left_out = {}
    assert [name for name, *_ in folder.walk(note=lambda p, why: left_out.setdefault(p, why))] == ["sub"]
    assert left_out == {".git": "agent.file.hidden", ".hidden": "agent.file.hidden", "node_modules": "agent.file.skipped_dir",
                        "studio": "agent.file.studio"}


def test_links_stay_closed(folder, tmp_path):
    outside = tmp_path / "secret"
    outside.mkdir()
    (outside / "a.txt").write_text("private")
    try:
        (folder.root / "way").symlink_to(outside, target_is_directory=True)
        (folder.root / "file.txt").symlink_to(outside / "a.txt")
    except OSError:
        pytest.skip("no links on this system")
    assert refused(folder.load, "way/a.txt") == "agent.file.link"
    assert refused(folder.load, "file.txt") == "agent.file.link"
    assert refused(folder.write, "way/new.txt", b"x") == "agent.file.link"
    assert folder.search("private")[0] == []


@pytest.mark.parametrize("name", [".env", ".env.local", "prod.env", "id_rsa", "id_ed25519.pub", "server.pem", "site.key", "key.p12",
                                  "vault.kdbx", "credentials.json", "aws-credentials", "secrets.yaml", "app.secrets.json", "passwords.txt",
                                  "Passwörter.csv", "my_password.txt", "service-account-1.json", "netrc", "Passwörter.xlsx", "passwords.docx",
                                  "Meine Passwörter.pdf", "passwort.odt", "secrets.rtf", "Passwort.doc"])
def test_names_of_secrets(name):
    assert secret_name(name)
    assert secret_name(unicodedata.normalize("NFD", name))  # as some programs on a Mac write it


@pytest.mark.parametrize("name", ["environment.md", "password.tsx", "secrets.py", "keyboard.ts", "monkey.txt", "passwordless.md", "a.keys.ts",
                                  "public.html", "credentials-form.tsx", "Passwortregeln.docx"])
def test_names_that_only_sound_like_it(name):
    assert not secret_name(name)


def test_secrets_are_not_read_or_written(folder):
    (folder.root / "server.pem").write_text("x")
    (folder.root / "notes.txt").write_text("-----BEGIN RSA PRIVATE KEY-----\nabc\n")
    assert refused(folder.load, "server.pem") == "agent.file.secret"
    assert refused(folder.load, "notes.txt") == "agent.file.secret"
    assert refused(folder.write, "new.pem", b"x") == "agent.file.secret"
    seen = {}
    assert folder.search("abc", note=lambda p, why: seen.setdefault(p, why)) == ([], 0, False)
    assert seen == {"notes.txt": "agent.file.secret", "server.pem": "agent.file.secret", "studio": "agent.file.studio"}


def test_only_text(folder):
    (folder.root / "a.dat").write_bytes(b"\x00\x01\x02text")
    (folder.root / "big.txt").write_bytes(b"x" * (agent_files.FILE_MAX_BYTES + 1))
    assert refused(folder.load, "a.dat") == "agent.file.binary"
    assert refused(folder.load, "big.txt") == "agent.file.too_big"
    assert refused(folder.load, "sub") == "agent.file.not_a_file"


@pytest.mark.parametrize("data", [
    "ä\nb\n".encode(), "ä\r\nb\r\n".encode(), b"\xef\xbb\xbf" + "ä\nb".encode(), "ä\r\nb".encode("cp1252"),
    b"\xff\xfe" + "ä\r\nb\n".encode("utf-16-le"), b"\xfe\xff" + "ä\nb\r".encode("utf-16-be"), b"a\r\nb\nc\r\n", b"", b"no end",
])
def test_encoding_and_line_ends_stay(data):
    file = decode(data, "a.txt")
    assert "\r" not in file.text and file.sha == digest(data)
    assert file.encode(file.text) == data
    changed = file.encode(file.text.replace("b", "bb"))
    assert decode(changed, "a.txt").encoding == (file.encoding if data and not data.isascii() else "utf-8")
    codec = {b"\xff\xfe": "utf-16-le", b"\xfe\xff": "utf-16-be"}.get(data[:2], "utf-8")
    assert changed == data.replace("b".encode(codec), "bb".encode(codec))


def test_mixed_line_ends():
    raw = "a\r\nb\nc\r\nd"
    assert with_line_ends(raw, "a\nb\nnew\nc\nd") == "a\r\nb\nnew\r\nc\r\nd"
    assert with_line_ends("a\r\nb\r\n", "x\n") == "x\r\n"
    assert NEW_FILE.encode("a\nb\n") == b"a\nb\n"


def test_mixed_line_ends_of_a_large_file():
    """Two changes far apart in many equal lines: the lines between them keep their ends, and it takes no hours."""
    raw = "a\r\n" + "x\n" * 300_000 + "x\r\n" + "x\n" * 300_000 + "b"
    began = time.monotonic()
    text = with_line_ends(raw, "A\n" + "x\n" * 600_001 + "B")
    assert text == "A" + raw[1:-1] + "B" and time.monotonic() - began < 15


def test_a_character_the_encoding_does_not_know():
    file = decode("Grüße".encode("cp1252"), "a.txt")
    with pytest.raises(Refused) as error:
        file.encode("Grüße 漢", "a.txt")
    assert "漢" in str(error.value)


def test_search(folder):
    (folder.root / "a.txt").write_text("Invoice 12\nother\nPAID\n")
    (folder.root / "sub" / "b.txt").write_text("the invoice of May\n")
    (folder.root / "p.png").write_bytes(b"invoice")
    assert folder.search("invoice") == ([("a.txt", 1, "Invoice 12"), ("sub/b.txt", 1, "the invoice of May")], 2, False)
    assert folder.search("paid|may", "sub")[0] == [("sub/b.txt", 1, "the invoice of May")]
    assert folder.search("invoice", "a.txt")[1] == 1
    # with what the agent proposed
    assert folder.search("invoice", overlay={"a.txt": None, "sub/new.txt": "Invoice"})[0] == [
        ("sub/b.txt", 1, "the invoice of May"), ("sub/new.txt", 1, "Invoice")]
    (folder.root / "many.txt").write_text("needle\n" * 100)
    hits, _, early = folder.search("needle")
    assert len(hits) == agent_files.SEARCH_HITS and early


def test_write(folder):
    folder.write("new/a.txt", b"x")
    file = folder.root / "new" / "a.txt"
    assert file.read_bytes() == b"x"
    if os.name == "posix":
        file.chmod(0o640)
        folder.write("new/a.txt", b"y")
        assert file.stat().st_mode & 0o777 == 0o640
    assert [p.name for p in file.parent.iterdir()] == ["a.txt"]
    assert folder.sha("new/a.txt") == digest(file.read_bytes()) and folder.sha("nothing.txt") is None


class OtherGroup:
    """What the system says about a file, but it belongs to another group."""

    def __init__(self, found):
        self.found, self.st_gid = found, found.st_gid + 1

    def __getattr__(self, name):
        return getattr(self.found, name)


@pytest.fixture
def new_rights(folder, monkeypatch):
    """The rights of the new version of `file`, whose group the person belongs to or not."""
    fstat = os.fstat

    def rights(file, member):
        def fchown(fd, uid, gid):
            if not member:
                raise PermissionError(1, "not a member")

        old, new = os.open(file, os.O_RDONLY), os.open(folder.root / "new", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            monkeypatch.setattr(os, "fchown", fchown)
            monkeypatch.setattr(os, "fstat", lambda fd: OtherGroup(fstat(fd)) if fd == old else fstat(fd))
            platform_support.keep_traits(old, new)
            return stat.S_IMODE(fstat(new).st_mode)
        finally:
            os.close(old)
            os.close(new)

    return rights


@posix_only
@pytest.mark.parametrize("before, kept, without_group", [
    (0o640, 0o640, 0o600), (0o664, 0o664, 0o644), (0o660, 0o660, 0o600), (0o604, 0o604, 0o600), (0o4755, 0o755, 0o755)])
def test_a_new_version_opens_the_file_to_no_other_group(folder, new_rights, before, kept, without_group):
    file = folder.root / "a.txt"
    file.write_text("old")
    file.chmod(before)
    assert [new_rights(file, member) for member in (True, False)] == [kept, without_group]


@pytest.mark.skipif(sys.platform != "linux", reason="the access lists of Linux")
def test_an_access_list_does_not_open_it_either(folder, new_rights):
    file = folder.root / "a.txt"
    file.write_text("old")
    # user::rw- user:1234:r-- group::rw- mask::rw- other::---
    entries = ((1, 6, 0xffffffff), (2, 4, 1234), (4, 6, 0xffffffff), (16, 6, 0xffffffff), (32, 0, 0xffffffff))
    try:
        os.setxattr(file, "system.posix_acl_access", struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *one) for one in entries))
    except OSError:
        pytest.skip("this drive has no access lists")
    assert [new_rights(file, member) for member in (True, False)] == [0o660, 0o600]


@posix_only
@pytest.mark.parametrize("back", [False, True])
def test_nobody_else_opens_the_new_version_before_its_rights_are_final(folder, monkeypatch, back):
    file, names = folder.root / "a.txt", ("a.txt", "new")
    file.write_text("old")
    file.chmod(0o664)
    if sys.platform == "linux":
        with contextlib.suppress(OSError):  # a drive without access lists
            entries = ((1, 6, 0xffffffff), (2, 6, 1234), (4, 6, 0xffffffff), (16, 6, 0xffffffff), (32, 4, 0xffffffff))
            os.setxattr(file, "system.posix_acl_access", struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *one) for one in entries))
    old, new = (os.open(folder.root / name, os.O_RDWR | os.O_CREAT, 0o600) for name in names)
    seen, fchmod = [], os.fchmod
    try:
        monkeypatch.setattr(os, "fchmod", lambda fd, mode: (seen.append(stat.S_IMODE(os.fstat(fd).st_mode)), fchmod(fd, mode)))
        platform_support.keep_traits(old, new, back=back, now=old if back else None)
        assert seen == [0o600] and stat.S_IMODE(os.fstat(new).st_mode) == 0o664
    finally:
        os.close(old)
        os.close(new)


def test_a_new_version_keeps_what_belongs_to_the_file(folder):
    file = folder.root / "a.txt"
    file.write_text("old")
    os.utime(file, (1_000_000_000, 1_000_000_000))
    before = file.stat()
    if sys.platform == "win32":
        Path(f"{file}:mark").write_text("from the internet")
    elif sys.platform == "darwin":
        subprocess.run(["/usr/bin/xattr", "-w", "com.apple.metadata:_kMDItemUserTags", "red", str(file)], check=True)
    else:
        try:
            os.setxattr(file, "user.tag", b"red")
        except OSError:
            pytest.skip("no extended attributes on this drive")
    time.sleep(0.1)
    folder.write("a.txt", b"new")
    after = file.stat()
    assert file.read_bytes() == b"new" and after.st_mtime > time.time() - 3600
    assert [p.name for p in folder.root.iterdir() if p.is_file()] == ["a.txt"]
    if sys.platform == "win32":
        assert Path(f"{file}:mark").read_text() == "from the internet" and after.st_birthtime == before.st_birthtime
    elif sys.platform == "darwin":
        tags = subprocess.run(["/usr/bin/xattr", "-p", "com.apple.metadata:_kMDItemUserTags", str(file)], check=True, capture_output=True)
        assert tags.stdout.strip() == b"red" and abs(after.st_birthtime - before.st_birthtime) < 0.001
    else:
        assert os.getxattr(file, "user.tag") == b"red"


# ---- Links put in place of a folder after the check -----------------------------------------------------
@pytest.fixture(params=["by folder", "by path"])
def opened(request, monkeypatch):
    """Both ways to open a file; Windows only has the second."""
    if request.param == "by path":
        monkeypatch.setattr(agent_files, "_BY_FOLDER", False)
        monkeypatch.setattr(platform_support, "replace_text", lambda path, new: os.replace(new, path))
    elif not agent_files._BY_FOLDER:
        pytest.skip("not on this system")


def swap(folder, tmp_path):
    """Somebody else puts a link to another folder in place of "sub"."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.txt").write_text("private")
    (folder.root / "sub").rename(tmp_path / "away")
    try:
        (folder.root / "sub").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("no links on this system")
    return outside


def after_the_check(folder, monkeypatch, then):
    real = Folder.path

    def path(self, *args, **kwargs):
        found = real(self, *args, **kwargs)
        monkeypatch.setattr(Folder, "path", real)
        then()
        return found

    monkeypatch.setattr(Folder, "path", path)


def test_a_folder_swapped_while_looking_around(folder, tmp_path, opened):
    (folder.root / "sub" / "a.txt").write_text("mine")
    walk, left_out = folder.walk(note=lambda *row: left_out.append(row)), []
    assert next(walk)[0] == "sub"
    swap(folder, tmp_path)
    assert [name for name, *_ in walk if name.startswith("sub/")] == [] and ("sub", "agent.file.link") in left_out


@pytest.mark.parametrize("call", [
    lambda f: f.load("sub/a.txt"), lambda f: f.sha("sub/a.txt"), lambda f: f.write("sub/a.txt", b"x"), lambda f: f.write("sub/new/b.txt", b"x"),
    lambda f: f.rename("b.txt", "sub/b.txt"), lambda f: f.rename("sub/a.txt", "a.txt"), lambda f: f.trash("sub/a.txt")],
    ids=["read", "sha", "write", "new folder", "move in", "move out", "trash"])
def test_a_folder_swapped_right_after_the_check(folder, tmp_path, monkeypatch, opened, call):
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "Trash"))
    (folder.root / "sub" / "a.txt").write_text("mine")
    (folder.root / "b.txt").write_text("b")
    after_the_check(folder, monkeypatch, lambda: swap(folder, tmp_path))
    assert refused(call, folder) == "agent.file.link"
    assert [(p.name, p.read_text()) for p in (tmp_path / "outside").iterdir()] == [("a.txt", "private")]
    assert sorted(p.name for p in folder.root.iterdir()) == ["b.txt", "studio", "sub"]


def test_a_link_above_the_chosen_folder(folder, tmp_path, opened):
    """Not the folder itself is swapped but one above it, also after the check of the folder."""
    (folder.root / "a.txt").write_text("mine")
    (tmp_path / "other" / "Work").mkdir(parents=True)
    (tmp_path / "other" / "Work" / "a.txt").write_text("private")
    home = folder.root.parent
    home.rename(tmp_path / "away")
    try:
        home.symlink_to(tmp_path / "other", target_is_directory=True)
    except OSError:
        pytest.skip("no links on this system")
    assert refused(folder.load, "a.txt") in ("agent.file.folder_gone", "agent.file.link")
    assert refused(folder.write, "a.txt", b"x") in ("agent.file.folder_gone", "agent.file.link")
    assert (tmp_path / "other" / "Work" / "a.txt").read_text() == "private"


def test_both_ways_do_the_same(folder, opened):
    folder.write("new/a.txt", b"x")
    folder.write("new/a.txt", b"y")
    folder.rename("new/a.txt", "other/b.txt")
    assert folder.load("other/b.txt")[1].text == "y" and folder.sha("new/a.txt") is None and folder.search("y")[0] == [("other/b.txt", 1, "y")]
    assert refused(folder.load, "sub") == "agent.file.not_a_file"
    folder.write("c.txt", b"c")
    assert refused(folder.rename, "c.txt", "other/b.txt") == "agent.file.exists"
    assert sorted(p.name for p in folder.root.rglob("*")) == ["b.txt", "c.txt", "new", "other", "studio", "sub"]


# ---- Upper and lower case ----------------------------------------------------------------------------
def test_a_new_spelling_is_a_new_name(folder, ignores_case):
    folder.write("readme.md", b"x")
    assert folder.path("README.md")[0] == "readme.md" and folder.target("README.md", "readme.md") == "README.md"
    assert not folder.taken("README.md", "readme.md") and folder.taken("README.md")
    folder.rename("readme.md", "README.md")
    assert [p.name for p in folder.root.iterdir() if p.is_file()] == ["README.md"]
    # the same umlaut in another form is no new name
    folder.write(unicodedata.normalize("NFD", "Übung.txt"), b"x")
    assert folder.target("Übung.txt", folder.path("Übung.txt")[0]) == folder.path("Übung.txt")[0]


def test_a_folder_gets_no_new_spelling(folder, ignores_case):
    folder.write("Notes/a.txt", b"x")
    for target in ("notes/a.txt", f"{folder.root.name}/notes/a.txt"):
        assert refused(folder.target, target, "Notes/a.txt") == "agent.file.folder_name"
    assert folder.target("notes/A.txt", "Notes/a.txt") == "Notes/A.txt" and folder.target("notes/b.txt", "Notes/a.txt") == "Notes/b.txt"
    assert folder.target("Notes/a.txt", "Notes/a.txt") == "Notes/a.txt"


def test_two_files_that_differ_only_in_case(folder):
    folder.write("a.txt", b"1")
    if (folder.root / "A.txt").exists():
        pytest.skip("this disk ignores case")
    folder.write("A.txt", b"2")
    assert folder.taken("A.txt", "a.txt") and refused(folder.rename, "a.txt", "A.txt") == "agent.file.exists"
    assert (folder.root / "A.txt").read_bytes() == b"2"


def test_the_folder_itself_is_checked_again(folder, tmp_path):
    folder.still_there()
    moved = folder.root.rename(tmp_path / "away")
    assert refused(folder.still_there) == "agent.file.folder_gone"
    try:
        folder.root.symlink_to(moved, target_is_directory=True)
    except OSError:
        pytest.skip("no links on this system")
    assert refused(folder.still_there) == "agent.file.folder_gone"


def test_never_studios_own_program():
    own = agent_files.own_program()[0]
    assert Path(sys.modules["studio_server.agent_files"].__file__).resolve().is_relative_to(own)


def test_a_hit_far_into_a_long_line_is_shown(folder):
    (folder.root / "lang.txt").write_text("wort " * 200 + "Kaution " + "wort " * 200)
    (_, line, part), = folder.search("kaution", "lang.txt")[0]
    assert line == 1 and "Kaution" in part and len(part) <= 201
