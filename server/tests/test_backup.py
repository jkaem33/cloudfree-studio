"""Backup and restore (backup.py): what is in it, how it is checked, and the way back."""

import json
import os
import shutil
import subprocess
import sys

import pytest

from studio_server import backup, i18n, workspace_state
from studio_server.config import DATA_NAMES, load_settings
from studio_server.storage import read_json, write_json


@pytest.fixture(autouse=True)
def english():
    with i18n.use_lang("en"):
        yield


def fill(settings, word="old"):
    """Synthetic content in every part of a backup."""
    settings.images_dir.mkdir(parents=True, exist_ok=True)
    (settings.images_dir / f"{word}.png").write_bytes(word.encode() * 100)
    for part in backup.PARTS:
        path = settings.data_path(part)
        path.parent.mkdir(parents=True, exist_ok=True)
        if "." not in path.name:
            path.mkdir(exist_ok=True)
            write_json(path / f"{word}.json", {"content": word})
        elif path.suffix == ".md":
            path.write_text(word, encoding="utf-8")
        else:
            write_json(path, {"content": word})
    write_json(settings.data_path("schedules"), [{"id": word, "enabled": True}, "damaged"])
    write_json(settings.data_path("jobs"), {"next_sheet": 3, "pausiert": False, "jobs": [{"id": word, "state": "wartet"}]})
    write_json(settings.data_path("model_state"), {"licenses": {word: {}}, "active": {"chat": word}, "verified": {word: {}}})
    write_json(settings.data_path("workspace"), workspace_state.fresh({"studio.workflows": word, f"studio.tool.{word}": "{}"}))


def tree(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_every_kind_of_data_is_either_saved_or_named_as_left_out():
    assert set(DATA_NAMES) == set(backup.PARTS) | set(backup.EXCLUDED)
    assert not set(backup.PARTS) & set(backup.EXCLUDED)


def test_a_backup_holds_what_a_person_made_and_no_secrets(settings, tmp_path):
    fill(settings)
    for name in backup.EXCLUDED:
        path = settings.data_path(name)
        if name in ("knowledge", "lock"):
            continue
        path.mkdir(parents=True, exist_ok=True) if "." not in path.name else path.write_text("left out")
    (settings.data_path("chats_trash") / "gone.json").write_text("left out")
    (settings.data_path("knowledge") / "index.sqlite").write_text("left out")
    (settings.data_path("chats") / ".x.json.abc.tmp").write_text("left out")
    count = backup.create(settings, tmp_path / "copy")
    files = tree(tmp_path / "copy")
    assert count == len(files) - 1 == len(backup.PARTS) + 1
    assert not any(b"left out" in data for data in files.values())
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".partial")] == []


def test_files_of_finder_and_external_drives_do_not_matter(settings, tmp_path):
    fill(settings)
    (settings.images_dir / ".DS_Store").write_bytes(b"Finder")
    count = backup.create(settings, tmp_path / "copy")
    images = tmp_path / "copy" / backup.part_name(settings, "images")
    (images / "._old.png").write_bytes(b"AppleDouble")
    (images / ".DS_Store").write_bytes(b"Finder")
    assert len(backup.verify(tmp_path / "copy")[1]) == count
    assert backup.restore_to(tmp_path / "copy", tmp_path / "back") == count
    assert not list((tmp_path / "back").rglob("._*")) + list((tmp_path / "back").rglob(".DS_Store"))


def test_version_1_is_still_verified_and_restored(settings, tmp_path):
    fill(settings)
    old = tmp_path / "v1"
    files = {}
    for name, path in backup.content(settings, backup.PARTS_V1).items():
        (old / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, old / name)
        files[name] = backup.checksum(path)
    # Version 1 took everything it found, also what Finder had added
    (old / backup.part_name(settings, "images") / ".DS_Store").write_bytes(b"x")
    files[backup.part_name(settings, "images") + "/.DS_Store"] = backup.checksum(old / backup.part_name(settings, "images") / ".DS_Store")
    write_json(old / backup.MANIFEST, {"version": 1, "layout": settings.layout, "files": files})
    assert len(backup.verify(old)[1]) == len(files) - 1

    fill(settings, "new")
    backup.stage_restore(settings, old)
    backup.apply_pending(settings)
    assert read_json(settings.data_path("notes")) == {"content": "old"}
    # What version 1 did not know stays as it is instead of disappearing
    assert read_json(settings.data_path("workspace"))["values"]["studio.workflows"] == "new"


@pytest.mark.parametrize("change", ["missing", "changed", "link"])
def test_damage_is_named(settings, tmp_path, change):
    fill(settings)
    backup.create(settings, tmp_path / "copy")
    victim = tmp_path / "copy" / backup.part_name(settings, "notes")
    if change == "changed":
        victim.write_text("changed")
    else:
        victim.unlink()
    if change == "link":
        victim.symlink_to(settings.data_path("notes"))
    with pytest.raises(backup.BackupError, match=victim.name):
        backup.verify(tmp_path / "copy")
    with pytest.raises(backup.BackupError, match=victim.name):
        backup.stage_restore(settings, tmp_path / "copy")
    assert backup.pending(settings) is None


@pytest.mark.parametrize("name", ["../outside.json", "/etc/passwd", "{data}/local-api.json", "{data}/chats/../local-api.json", "other/x"])
def test_a_manifest_cannot_name_other_places(settings, tmp_path, name):
    fill(settings)
    backup.create(settings, tmp_path / "copy")
    path = tmp_path / "copy" / backup.MANIFEST
    data = json.loads(path.read_text())
    data["files"][name.format(data=settings.data_dir.name)] = "0" * 64
    path.write_text(json.dumps(data))
    with pytest.raises(backup.BackupError, match=backup.MANIFEST):
        backup.verify(tmp_path / "copy")


def test_a_backup_of_a_newer_version_is_refused(settings, tmp_path):
    fill(settings)
    backup.create(settings, tmp_path / "copy")
    path = tmp_path / "copy" / backup.MANIFEST
    write_json(path, {**json.loads(path.read_text()), "version": 3})
    with pytest.raises(backup.BackupError, match="newer"):
        backup.verify(tmp_path / "copy")


def test_a_file_that_changes_during_the_copy_is_copied_whole(settings, tmp_path, monkeypatch):
    fill(settings)
    notes = settings.data_path("notes")
    original = backup._copy_file
    calls = []

    def copy(path, target, control):
        result = original(path, target, control)
        if path == notes and not calls:
            calls.append(1)
            write_json(notes, {"content": "written meanwhile"})
            write_json(settings.data_path("chats") / "new.json", {"content": "new chat"})
            settings.data_path("personas").unlink()
        return result

    monkeypatch.setattr(backup, "_copy_file", copy)
    backup.create(settings, tmp_path / "copy")
    source, files = backup.verify(tmp_path / "copy")
    assert read_json(source.data_path("notes")) == {"content": "written meanwhile"}
    assert (source.data_path("chats") / "new.json").is_file()
    assert backup.part_name(settings, "personas") not in files


def test_an_error_leaves_no_half_backup(settings, tmp_path, monkeypatch):
    fill(settings)
    place = tmp_path / "drive"
    place.mkdir()
    control = backup.Control()
    control.stop()
    with pytest.raises(backup.BackupError, match="Canceled"):
        backup.create(settings, place / "copy", control)
    monkeypatch.setattr(backup.platform_support, "disk_free", lambda _path: 1000)
    with pytest.raises(backup.BackupError, match="free"):
        backup.create(settings, place / "copy")
    assert list(place.iterdir()) == []
    with pytest.raises(backup.BackupError, match="inside"):
        backup.create(settings, settings.home / "copy")
    with pytest.raises(backup.BackupError, match="not connected"):
        backup.create(settings, tmp_path / "missing" / "copy")


def pull(settings, monkeypatch, tmp_path, folder, after):
    """The drive that holds `folder` goes away once `after` files are copied."""
    original, count = backup._copy_file, []

    def copy(path, target, control):
        if len(count) == after:
            folder.rename(tmp_path / "gone")
        count.append(path)
        return original(path, target, control)

    monkeypatch.setattr(backup, "_copy_file", copy)


@pytest.mark.parametrize("after", [0, 8, len(backup.PARTS)])  # the last one: only one file is missing
@pytest.mark.parametrize("linked", [False, True])
def test_a_drive_that_goes_away_is_an_error_and_not_a_smaller_backup(settings, tmp_path, monkeypatch, linked, after):
    fill(settings)
    drive = settings.home
    if linked:  # only the images are on the other drive
        drive = tmp_path / "drive"
        shutil.move(settings.media_dir, drive)
        settings.media_dir.symlink_to(drive)
        backup.create(settings, tmp_path / "copy")
        shutil.rmtree(tmp_path / "copy")
    pull(settings, monkeypatch, tmp_path, drive, after)
    with pytest.raises(backup.BackupError, match="no longer connected"):
        backup.create(settings, tmp_path / "copy")
    assert not (tmp_path / "copy").exists() and not list(tmp_path.glob(".cloudfree-*"))


@pytest.mark.parametrize("name", ["data_dir", "media_dir", "images_dir", "knowledge"])
def test_a_link_to_a_drive_that_is_not_connected_is_an_error(settings, tmp_path, name):
    fill(settings)
    backup.create(settings, tmp_path / "copy")
    folder = settings.data_path("knowledge") if name == "knowledge" else getattr(settings, name)
    shutil.rmtree(folder)
    folder.symlink_to(tmp_path / "not connected")
    for work in (lambda: backup.create(settings, tmp_path / "second"), lambda: backup.measure(settings, tmp_path),
                 lambda: backup.stage_restore(settings, tmp_path / "copy")):
        with pytest.raises(backup.BackupError, match="no longer connected"):
            work()
    assert not (tmp_path / "second").exists() and backup.pending(settings) is None


def test_a_backup_without_files_is_neither_made_nor_restored(settings, tmp_path):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with pytest.raises(backup.BackupError, match="no Studio data"):
        backup.create(settings, tmp_path / "copy")
    fill(settings)
    backup.create(settings, tmp_path / "copy")
    path = tmp_path / "copy" / backup.MANIFEST
    write_json(path, {**read_json(path), "files": {}})
    for work in (lambda: backup.verify(tmp_path / "copy"), lambda: backup.stage_restore(settings, tmp_path / "copy"),
                 lambda: backup.restore_to(tmp_path / "copy", tmp_path / "back")):
        with pytest.raises(backup.BackupError, match="holds no files"):
            work()


@pytest.mark.skipif(sys.platform == "win32", reason="no file modes")
def test_restored_content_is_readable_only_by_its_owner(settings, tmp_path):
    fill(settings)
    deep = settings.data_path("documents") / "one" / "two"
    deep.mkdir(parents=True)
    (deep / "text.md").write_text("x")
    old = os.umask(0o022)
    try:
        backup.create(settings, tmp_path / "copy")
        backup.stage_restore(settings, tmp_path / "copy")
        backup.apply_pending(settings)
        backup.restore_to(tmp_path / "copy", tmp_path / "back")
    finally:
        os.umask(old)
    files = [*backup.content(settings).values(), *(tmp_path / "copy").rglob("*"), *(tmp_path / "back").rglob("*")]
    folders = [settings.data_path("chats"), settings.data_path("documents"), deep.parent, deep, settings.images_dir]
    assert [p for p in [*files, *folders] if p.stat().st_mode & 0o077] == []


def test_a_restore_keeps_the_lists_of_model_files_of_this_computer(settings, tmp_path):
    fill(settings)
    first, second, third = ({"name": name, "sha256": digest * 64} for name, digest in (("Ink", "a"), ("Ink", "b"), ("Oil", "c")))
    write_json(settings.data_path("hub_models"), {"hf-old": {"size": 1}, "hf-both": {"size": 1}})
    write_json(settings.data_path("adapters"), [first, third])
    backup.create(settings, tmp_path / "copy")
    # Added after the backup; one LoRA has the name of another file in the backup
    write_json(settings.data_path("hub_models"), {"hf-new": {"size": 2}, "hf-both": {"size": 2}})
    write_json(settings.data_path("adapters"), [second, third])
    backup.stage_restore(settings, tmp_path / "copy")
    backup.apply_pending(settings)
    assert read_json(settings.data_path("hub_models")) == {"hf-old": {"size": 1}, "hf-new": {"size": 2}, "hf-both": {"size": 2}}
    assert read_json(settings.data_path("adapters")) == [second, third, {**first, "name": "Ink-2"}]


def test_a_backup_without_lists_of_model_files_does_not_remove_them(settings, tmp_path):
    fill(settings)
    lists = ("hub_models", "adapters", "model_state")
    for part in lists:
        settings.data_path(part).unlink()
    backup.create(settings, tmp_path / "copy")
    fill(settings, "new")
    before = [read_json(settings.data_path(part)) for part in lists]
    backup.stage_restore(settings, tmp_path / "copy")
    backup.apply_pending(settings)
    assert [read_json(settings.data_path(part)) for part in lists] == before


@pytest.mark.parametrize("empty", [False, True])
def test_the_trash_stays_where_it_is_during_a_restore(settings, tmp_path, empty):
    """Chats, storyboards and night shifts have their Trash inside their own folder."""
    fill(settings, "old")
    if empty:  # the backup knows no chats at all
        shutil.rmtree(settings.data_path("chats"))
    backup.create(settings, tmp_path / "copy")
    fill(settings, "new")
    trash = [settings.chats_trash_dir, settings.data_path("storyboards") / "papierkorb", settings.data_path("night_shift") / "papierkorb"]
    for folder in trash:
        folder.mkdir(exist_ok=True)
        write_json(folder / "deleted.json", {"content": "deleted"})
    backup.stage_restore(settings, tmp_path / "copy")
    backup.apply_pending(settings)
    assert not (settings.data_path("chats") / "new.json").exists()
    assert [[p.name for p in folder.iterdir()] for folder in trash] == [["deleted.json"]] * 3
    backup.finish_kept(settings)
    kept, = backup.kept_folders(settings)
    backup.stage_restore(settings, kept)
    backup.apply_pending(settings)
    assert (settings.data_path("chats") / "new.json").is_file()
    assert [[p.name for p in folder.iterdir()] for folder in trash] == [["deleted.json"]] * 3


def test_all_kept_content_becomes_a_backup_also_after_another_restore(settings, tmp_path, monkeypatch):
    fill(settings, "old")
    backup.create(settings, tmp_path / "copy")
    for word in ("new", "newer"):  # Studio quits each time before the checksums are finished
        fill(settings, word)
        backup.stage_restore(settings, tmp_path / "copy")
        backup.apply_pending(settings)
    # A third one that fails must not get in the way, and one of an earlier build has no note
    earlier = settings.home / f"{backup.KEPT}2026-01-01-000000"
    write_json(earlier / backup.part_name(settings, "notes"), {"content": "earlier"})
    fill(settings, "newest")
    backup.stage_restore(settings, tmp_path / "copy")
    rename = backup.Path.rename

    def fail(self, target):
        if self == settings.images_dir:
            raise OSError(5, "Input/output error")
        return rename(self, target)

    monkeypatch.setattr(backup.Path, "rename", fail)
    backup.apply_pending(settings)
    monkeypatch.setattr(backup.Path, "rename", rename)
    assert read_json(settings.data_path("restored"))["ok"] is False
    folders = backup.kept_folders(settings)
    assert len(folders) == 3
    backup.finish_kept(settings)
    assert all(backup.is_backup(folder) for folder in folders)
    assert [read_json(folder / backup.part_name(settings, "notes"))["content"] for folder in folders] == ["newer", "new", "earlier"]
    # What the restored backup had added goes away again, unless nobody knows any more
    assert backup.read_manifest(folders[0])[1]["parts"] == backup.PARTS
    assert backup.read_manifest(folders[2])[1]["parts"] == ("notes",)


def test_restore_replaces_everything_and_keeps_what_was_there(settings, tmp_path):
    fill(settings, "old")
    backup.create(settings, tmp_path / "copy")
    for part in ("chats", "storyboards"):
        shutil.rmtree(settings.data_path(part))
    (settings.images_dir / "old.png").unlink()
    fill(settings, "new")
    settings.data_path("local_api").write_text("token of this Mac")
    before = {name: path.read_bytes() for name, path in backup.content(settings).items()}
    page = read_json(settings.data_path("workspace"))

    backup.stage_restore(settings, tmp_path / "copy")
    # Nothing changes before the restart
    assert {name: path.read_bytes() for name, path in backup.content(settings).items()} == before
    backup.apply_pending(settings)

    assert [p.name for p in settings.images_dir.iterdir()] == ["old.png"]
    assert [p.name for p in settings.data_path("chats").iterdir()] == ["old.json"]
    assert read_json(settings.data_path("schedules")) == [{"id": "old", "enabled": False}, "damaged"]
    assert read_json(settings.data_path("jobs"))["pausiert"] is True
    models = read_json(settings.data_path("model_state"))
    assert models["active"] == {"chat": "old"} and models["verified"] == {"new": {}}
    space = read_json(settings.data_path("workspace"))
    assert space["values"] == {"studio.workflows": "old", "studio.tool.old": "{}", "studio.tool.new": None}
    assert space["id"] != page["id"]
    assert settings.data_path("local_api").read_text() == "token of this Mac"
    assert backup.pending(settings) is None and not (settings.home / backup.STAGE).exists()

    note = read_json(settings.data_path("restored"))
    kept, = backup.kept_folders(settings)
    assert note["ok"] is True and note["kept"] == str(kept)
    assert {name: (kept / name).read_bytes() for name in before} == before
    # The replaced content is a backup itself: the way back
    backup.finish_kept(settings)
    backup.stage_restore(settings, kept)
    backup.apply_pending(settings)
    assert read_json(settings.data_path("notes")) == {"content": "new"}
    assert (settings.images_dir / "new.png").is_file() and not (settings.images_dir / "old.png").exists()


def test_a_restore_that_is_cut_off_anywhere_continues_at_the_next_start(settings, tmp_path, monkeypatch):
    """Stop after every single rename, start again, and compare the result."""
    fill(settings, "old")
    backup.create(settings, tmp_path / "copy")
    clean = tmp_path / "clean"
    shutil.copytree(settings.home, clean)
    rename = backup.Path.rename

    class Cut(BaseException):
        pass

    stop_after = 0
    while True:
        shutil.rmtree(settings.home)
        shutil.copytree(clean, settings.home)
        fill(settings, "new")
        write_json(settings.chats_trash_dir / "deleted.json", {})
        backup.stage_restore(settings, tmp_path / "copy")
        left = [stop_after]

        def cut(self, target, left=left):
            if left[0] == 0:
                raise Cut
            left[0] -= 1
            return rename(self, target)

        monkeypatch.setattr(backup.Path, "rename", cut)
        try:
            backup.apply_pending(settings)
            finished = True
        except Cut:
            finished = False
        monkeypatch.setattr(backup.Path, "rename", rename)
        backup.apply_pending(settings)
        assert read_json(settings.data_path("notes")) == {"content": "old"}
        assert read_json(settings.data_path("workspace"))["values"]["studio.workflows"] == "old"
        assert read_json(settings.data_path("model_state"))["verified"] == {"new": {}}
        kept, = backup.kept_folders(settings)
        assert read_json(kept / backup.part_name(settings, "notes")) == {"content": "new"}
        assert (kept / backup.part_name(settings, "images") / "new.png").is_file()
        assert (settings.chats_trash_dir / "deleted.json").is_file()
        if finished:
            break
        stop_after += 1
    assert stop_after > 30


@pytest.mark.parametrize("crash_first", [None, 0, 1, 2, 7])
def test_a_restore_that_fails_puts_everything_back(settings, tmp_path, monkeypatch, crash_first):
    fill(settings, "old")
    backup.create(settings, tmp_path / "copy")
    fill(settings, "new")
    write_json(settings.chats_trash_dir / "deleted.json", {})
    before = tree(settings.home)
    backup.stage_restore(settings, tmp_path / "copy")
    rename = backup.Path.rename
    if crash_first is not None:
        # A first start moved some parts and crashed; the second one fails
        class Cut(BaseException):
            pass

        count = []

        def cut(self, target):
            count.append(1)
            if len(count) > crash_first:
                raise Cut
            return rename(self, target)

        monkeypatch.setattr(backup.Path, "rename", cut)
        with pytest.raises(Cut):
            backup.apply_pending(settings)

    def fail(self, target):
        if self == settings.images_dir:
            raise OSError(5, "Input/output error")
        return rename(self, target)

    monkeypatch.setattr(backup.Path, "rename", fail)
    backup.apply_pending(settings)
    note = read_json(settings.data_path("restored"))
    assert note["ok"] is False and "Input/output error" in note["detail"]
    settings.data_path("restored").unlink()
    assert tree(settings.home) == before
    assert backup.kept_folders(settings) == []


def test_restore_between_the_two_folder_layouts(tmp_path):
    german = load_settings(home=tmp_path / "a", layout="legacy")
    english = load_settings(home=tmp_path / "b", layout="en")
    fill(german, "old")
    backup.create(german, tmp_path / "copy")
    fill(english, "new")
    backup.stage_restore(english, tmp_path / "copy")
    backup.apply_pending(english)
    assert read_json(english.data_path("notes")) == {"content": "old"}
    assert (english.images_dir / "old.png").is_file()
    assert german.data_dir.name not in os.listdir(english.home)


def run(home, *args):
    env = {**os.environ, "STUDIO_HOME": str(home)}
    return subprocess.run([sys.executable, "-m", "studio_server.backup", *map(str, args)], env=env,
                          capture_output=True, text=True, timeout=60)


def test_the_command_line_answers_mistakes_with_a_sentence(settings, tmp_path):
    fill(settings)
    done = run(settings.home, "create", tmp_path / "copy")
    assert (done.returncode, done.stderr) == (0, "") and "files verified" in done.stdout
    assert run(settings.home, "verify", tmp_path / "copy").returncode == 0
    mistakes = [
        ("create", tmp_path / "copy"), ("create", tmp_path / "missing" / "copy"), ("verify", tmp_path),
        ("verify", tmp_path / "missing"), ("restore", tmp_path / "copy", tmp_path / "copy"),
    ]
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / backup.MANIFEST).write_text("{")
    for args in [*mistakes, ("verify", tmp_path / "broken")]:
        wrong = run(settings.home, *args)
        assert wrong.returncode == 1 and len(wrong.stderr.strip().splitlines()) == 1, (args, wrong.stderr)
    lock = backup.acquire_instance_lock(settings.lock_file)
    running = run(settings.home, "create", tmp_path / "second")
    os.close(lock)
    assert running.returncode == 1 and "running" in running.stderr and "Traceback" not in running.stderr
