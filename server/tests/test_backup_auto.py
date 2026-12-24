"""The automatic backup (backup_auto.py): when it runs, what it shares, and what it may delete."""

import asyncio
import os
from datetime import datetime, timedelta, timezone

import pytest

from conftest import wait_for
from test_backup import fill, tree
from test_backup_api import PATH, english, place  # noqa: F401 - fixtures
from studio_server import backup, backup_auto
from studio_server.storage import read_json


@pytest.fixture
def auto(client, settings, place):  # noqa: F811
    """Switched on, with nothing else going on."""
    fill(settings)
    service = client.app.state.studio.backups.auto
    client.app.state.studio.idle_gate.reason = lambda: None

    async def not_now():
        return False
    service.once = not_now  # the loop of the app stands still, the tests call the real one
    view = client.post(PATH + "/auto", json={"every": "day", "path": str(place)}).json()["auto"]
    assert view["every"] == "day" and view["path"] == str(place) and view["connected"] is True and view["last"] is None
    return service


def run(auto):
    return asyncio.run(type(auto).once(auto))


def yesterday(auto, place):  # noqa: F811
    """The backup just made is two days old, also by its name (which counts seconds)."""
    (made,) = place.iterdir()
    auto.last = ago(days=2)
    return made.rename(place / f"{backup_auto.PREFIX}2026-01-01-120000")


def ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


def test_it_is_off_until_a_folder_is_chosen(client, place, tmp_path):  # noqa: F811
    assert client.get(PATH).json()["auto"]["every"] == "off"
    assert client.post(PATH + "/auto", json={"every": "day"}).status_code == 422
    assert client.post(PATH + "/auto", json={"every": "day", "path": str(tmp_path.parent)}).status_code == 422
    assert client.post(PATH + "/auto", json={"every": "hour", "path": str(place)}).status_code == 422
    assert run(client.app.state.studio.backups.auto) is False
    assert list(place.iterdir()) == []


def test_the_app_makes_the_first_one_by_itself(client, settings, place):  # noqa: F811
    fill(settings)
    client.app.state.studio.idle_gate.reason = lambda: None
    client.post(PATH + "/auto", json={"every": "week", "path": str(place)})
    wait_for(lambda: client.get(PATH).json()["auto"]["last"])
    (made,) = place.iterdir()
    backup.verify(made)
    client.post(PATH + "/auto", json={"every": "off"})
    assert client.get(PATH).json()["auto"]["next"] is None


def test_a_day_passes_between_two_and_the_state_survives_a_restart(auto, client, settings, place):  # noqa: F811
    assert run(auto) is True and run(auto) is False
    (made,) = place.iterdir()
    assert backup.verify(made)[1] and backup.made_by(made) == auto.mark
    again = backup_auto.AutoBackup(client.app.state.studio.backups)
    assert (again.every, again.path, again.last, again.mark) == ("day", str(place), auto.last, auto.mark)
    assert run(again) is False
    again.last = ago(hours=25)
    again.file = settings.home / "elsewhere.json"
    assert again.due_at() < datetime.now(timezone.utc)


def test_unchanged_files_are_shared_and_a_changed_one_leaves_the_old_backup_alone(auto, settings, place):  # noqa: F811
    run(auto)
    first = yesterday(auto, place)
    before = tree(first)
    chat = next(settings.data_path("chats").glob("*.json"))
    chat.write_text('{"content": "changed"}')
    assert run(auto)
    second = max(set(place.iterdir()) - {first})
    assert tree(first) == before
    picture = "/".join(settings.images_dir.relative_to(settings.home).parts) + "/old.png"
    assert os.path.samefile(first / picture, second / picture)
    changed = chat.relative_to(settings.home).as_posix()
    assert (second / changed).read_text() == '{"content": "changed"}'
    assert not os.path.samefile(first / changed, second / changed)
    backup.verify(first), backup.verify(second)


def test_a_file_that_changes_after_it_was_shared_does_not_write_into_the_old_backup(settings, tmp_path, monkeypatch):
    fill(settings)
    first, second = tmp_path / "one", tmp_path / "two"
    backup.create(settings, first)
    before = tree(first)
    chat = next(settings.data_path("chats").glob("*.json"))
    link, changed = backup._link_file, []

    def then_change(path, target, old, control):
        result = link(path, target, old, control)
        if path == chat and not changed:
            changed.append(path)
            chat.write_text("changed while the backup was running")
        return result

    monkeypatch.setattr(backup, "_link_file", then_change)
    backup.create(settings, second, previous=first)
    assert changed and tree(first) == before
    assert (second / chat.relative_to(settings.home)).read_text() == "changed while the backup was running"
    backup.verify(first), backup.verify(second)


@pytest.mark.parametrize("damage", ["changed", "missing", "unreadable", "no_links"])
def test_damage_in_the_backup_before_is_not_passed_on(settings, tmp_path, monkeypatch, damage):
    fill(settings)
    first, second = tmp_path / "one", tmp_path / "two"
    count = backup.create(settings, first)
    victim = first / settings.images_dir.relative_to(settings.home) / "old.png"
    if damage == "changed":
        victim.write_bytes(b"x" * victim.stat().st_size)
    elif damage == "missing":
        victim.unlink()
    elif damage == "unreadable":
        checksum = backup.checksum

        def broken(path, control=None):
            if path == victim:
                raise FileNotFoundError(path)
            return checksum(path, control)
        monkeypatch.setattr(backup, "checksum", broken)
    else:
        monkeypatch.setattr(backup.os, "link", lambda *_: (_ for _ in ()).throw(OSError("not supported")))
    assert backup.create(settings, second, previous=first) == count
    monkeypatch.undo()
    assert len(backup.verify(second)[1]) == count


def test_only_its_own_old_backups_go(auto, client, settings, place):  # noqa: F811
    client.post(PATH + "/auto", json={"every": "day", "keep": 3})
    names = [f"{backup_auto.PREFIX}2026-01-0{n}-120000" for n in range(1, 7)]
    for name in names:
        backup.create(settings, place / name, auto=auto.mark)
    (place / names[1] / "my notes.txt").write_text("put here by the person")
    backup.create(settings, place / f"{backup_auto.PREFIX}2026-01-01-000000", auto="another computer")
    backup.create(settings, place / "Cloudfree-Backup-2026-01-01-0000")
    (place / f"{backup_auto.PREFIX}2020-holiday").mkdir()
    kept = f"{backup_auto.PREFIX}2025-01-01-120000 before moving"  # renamed by the person
    backup.create(settings, place / kept, auto=auto.mark)
    assert run(auto)
    left = {p.name for p in place.iterdir()}
    newest = max(p.name for p in auto.made(place))
    assert left == {newest, names[5], names[4], names[1], f"{backup_auto.PREFIX}2026-01-01-000000",
                    "Cloudfree-Backup-2026-01-01-0000", f"{backup_auto.PREFIX}2020-holiday", kept}


def test_a_failure_deletes_nothing_is_shown_and_waits_an_hour(auto, client, place, monkeypatch):  # noqa: F811
    run(auto)
    yesterday(auto, place)
    kept = tree(place)
    monkeypatch.setattr(backup, "create", lambda *a, **k: (_ for _ in ()).throw(backup.BackupError("no room")))
    assert run(auto) is True
    assert tree(place) == kept and client.get(PATH).json()["auto"]["error"] == "no room"
    assert run(auto) is False
    monkeypatch.undo()
    client.app.state.studio.idle_gate.reason = lambda: None
    auto.failed = ago(hours=2)
    assert run(auto) is True and auto.error is None


def test_it_waits_for_the_drive_and_for_quiet_but_not_forever(auto, client, place):  # noqa: F811
    studio = client.app.state.studio
    studio.idle_gate.reason = lambda: "The chat model is working"
    assert run(auto) is False
    away = place.rename(place.with_name("unplugged"))
    auto.since = ago(days=4)
    assert auto.overdue() is True and client.get("/api/status").json()["backup_overdue"] is True
    assert run(auto) is False and auto.error is None
    assert client.get(PATH).json()["auto"]["connected"] is False
    away.rename(place)
    assert run(auto) is True  # a day late: quiet or not
    assert auto.overdue() is False


def test_a_clock_that_was_wrong_neither_stops_backups_nor_costs_the_new_one(auto, client, settings, place):  # noqa: F811
    client.post(PATH + "/auto", json={"every": "day", "keep": 3})
    future = [f"{backup_auto.PREFIX}2099-01-0{n}-120000" for n in (1, 2, 3)]
    for name in future:
        backup.create(settings, place / name, auto=auto.mark)
    auto.last = auto.failed = "2099-01-03T12:00:00+00:00"
    assert run(auto) is True and auto.error is None
    assert auto.due_at() < datetime.now(timezone.utc) + timedelta(days=2)
    left = {p.name for p in place.iterdir()}
    assert len(left) == 3 and len(left - set(future)) == 1
    yesterday_name = (left - set(future)).pop()
    (place / yesterday_name).rename(place / f"{backup_auto.PREFIX}2026-01-01-120000")
    auto.last = ago(days=2)
    assert run(auto)
    names = [p.name for p in auto.made(place)]
    assert len(names) == 3 and names[1] == f"{backup_auto.PREFIX}2026-01-01-120000", "the real ones count as newer"


def test_another_folder_chosen_during_a_backup_gets_its_own(auto, place, monkeypatch):  # noqa: F811
    other = place.with_name("other-place")
    other.mkdir()
    create = backup.create

    def slow(*args, **kwargs):
        monkeypatch.setattr(backup, "create", create)
        auto.change(backup_auto.AutoIn(every="day", path=str(other)))
        return create(*args, **kwargs)

    monkeypatch.setattr(backup, "create", slow)
    assert run(auto) is True and auto.last is None
    assert run(auto) is True and len(list(other.iterdir())) == 1 and auto.last


def test_no_backup_inside_a_linked_picture_folder(client, settings, place):  # noqa: F811
    fill(settings)
    real = place / "pictures"
    settings.media_dir.rename(real)
    settings.media_dir.symlink_to(real)
    inside = settings.images_dir.resolve() / "backups"
    inside.mkdir()
    assert client.post(PATH + "/auto", json={"every": "day", "path": str(inside)}).status_code == 422
    with pytest.raises(backup.BackupError):
        backup.create(settings, inside / "one")


def test_enterprise_never_makes_one(client, place, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from studio_server import backup_api
    monkeypatch.setattr(backup_api, "enterprise", SimpleNamespace(enabled=lambda: True, managed=lambda: True))
    assert client.post(PATH + "/auto", json={"every": "day", "path": str(place)}).status_code == 403


def test_a_damaged_state_file_means_off(client, settings):
    settings.data_path("backup_auto").write_text('{"every": "day", "path": 5, "keep": "many", "last": "yesterday"}')
    broken = backup_auto.AutoBackup(client.app.state.studio.backups)
    assert (broken.every, broken.path, broken.keep, broken.last) == ("off", None, 5, None)
    assert read_json(settings.data_path("backup_auto"))["every"] == "day"  # untouched until the person changes it
