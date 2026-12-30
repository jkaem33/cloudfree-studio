"""What the folder agent may read and write: only text files in the chosen folder, no secrets, no links."""

import os
import sys
from pathlib import Path

import pytest

from studio_server import agent_files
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
                                  "Passwörter.xlsx".replace("xlsx", "csv"), "my_password.txt", "service-account-1.json", "netrc"])
def test_names_of_secrets(name):
    assert secret_name(name)


@pytest.mark.parametrize("name", ["environment.md", "password.tsx", "secrets.py", "keyboard.ts", "monkey.txt", "passwordless.md", "a.keys.ts",
                                  "public.html", "credentials-form.tsx"])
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
