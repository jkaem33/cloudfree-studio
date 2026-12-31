"""What Studio says before it is closed: `closing` in /api/status, shown by the Mac app and the desktop app."""

import re
from types import SimpleNamespace

import studio_server.closing  # noqa: F401 - registers the texts
from conftest import wait_for
from studio_server import creative, i18n
from studio_server.models import Job
from studio_server.videos import Report


def closing(client, lang="de"):
    return client.get("/api/status", headers={"X-Cloudfree-Lang": lang}).json()["closing"]


def picture(client, **more):
    answer = client.post("/api/jobs", json={"prompt": "a fox", "preset": "entwurf", "width": 1216, "height": 896, **more})
    assert answer.status_code < 300, answer.text


def test_nothing_to_say_when_nothing_is_lost(client):
    assert closing(client) == []
    # the model only loads, for example because somebody begins to type
    client.app.state.studio.llm.state = "loading"
    assert closing(client) == []


def test_pictures_go_on_with_the_next_start_and_count_once(client, fake_engine):
    fake_engine.configure(hold_at=2)
    picture(client)
    wait_for(lambda: fake_engine.holding)
    assert closing(client) == ["Ein Bild wird gerade gerechnet. Beim nächsten Start beginnt es von vorn."]
    picture(client, spaeter="nacht")
    assert closing(client)[0].startswith("Ein Bild wird gerade gerechnet, 1 weiteres wartet. ")
    picture(client)
    assert closing(client) == ["Ein Bild wird gerade gerechnet, 2 weitere warten. Beim nächsten Start macht Studio damit weiter; "
                               "das angefangene Bild beginnt von vorn."]
    assert closing(client, "en")[0].startswith("An image is being made and 2 more are waiting.")


def test_a_video_is_named_and_keeps_its_parts(client):
    videos = client.app.state.studio.videos
    row = {"id": "0123456789abcdef", "kind": "clip", "state": "running", "title": "Ein Segelboot am Morgen", "created_at": "2026-12-31T08:00:00Z",
           "parts": 5, "frames": 49, "times": []}
    videos.rows[row["id"]] = row
    assert closing(client) == ["Das Video „Ein Segelboot am Morgen“ ist noch nicht fertig. Beim nächsten Start beginnt es von vorn."]
    report = Report(videos, row, 0, [1.0] * 5)
    report(2, 20)  # the same work
    assert client.app.state.studio.media_job == {"name": "Ein Segelboot am Morgen", "done": 2, "total": 20}
    videos.root.mkdir(parents=True, exist_ok=True)
    for part in (0, 1):
        videos.path(row, f".{part}.part").write_bytes(b"part")
    row["times"] = [100, 90]
    said = closing(client)
    assert len(said) == 1 and "2 von 5 Teilen bleiben erhalten" in said[0]
    report.close()
    row["hold"] = "Zu wenig Platz"  # it waits between two parts: nothing is cut off
    assert closing(client) == []
    del videos.rows[row["id"]]


def test_what_runs_side_by_side_is_all_named(client):
    studio = client.app.state.studio
    for kind, title in (("film", "Urlaub"), ("clip", "Segelboot")):
        studio.videos.rows[kind] = {"id": kind, "kind": kind, "state": "running", "title": title, "created_at": "2026-12-31T08:00:00Z", "times": [], "parts": 1}
    clip = Report(studio.videos, studio.videos.rows["clip"], 0, [1.0])
    voice, picture_tool = creative.Progress(studio, "kokoro-82m"), creative.Progress(studio, "flux")
    voice(0, 0)
    clip(1, 20)  # the clip reports last: the voice still works
    said = closing(client)
    assert [s[:30] for s in said] == ["Das Video „Urlaub“ ist noch ni", "Das Video „Segelboot“ ist noch", "Ein Werkzeug im Arbeitsbereich"]
    picture_tool(0, 0)
    assert closing(client)[2].startswith("2 Werkzeuge im Arbeitsbereich")
    picture_tool.close()
    clip.close()
    studio.videos.rows.clear()
    assert studio.media_job["name"] == "kokoro-82m" and studio._update_busy()  # not forgotten because another one ended
    assert len(closing(client)) == 1
    voice.close()
    assert studio.media_job is None and closing(client) == []


def test_a_model_file_that_is_copied(client):
    studio = client.app.state.studio
    entry = next(e for e in studio.models.cat.entries if not e.retired)
    studio.models.jobs[entry.id] = Job(entry=entry, kind="verify", state="running", importing=True)
    assert closing(client) == [f"Eine Datei für „{entry.name}“ wird noch kopiert. Das bricht hier ab, und du müsstest die Datei noch einmal auswählen."]
    studio.models.jobs[entry.id].importing = False  # reading a model once more costs nothing
    assert closing(client) == []
    studio.models.jobs.clear()


def test_everything_else_that_would_stop(client, monkeypatch, tmp_path):
    studio = client.app.state.studio
    tool = creative.Progress(studio, "kokoro-82m")
    tool(0, 0)
    said = closing(client)
    assert len(said) == 1 and said[0].startswith("Ein Werkzeug im Arbeitsbereich") and "kokoro" not in said[0]
    tool.close()

    studio.llm.state = "generating"
    assert closing(client) == ["Eine Antwort wird gerade geschrieben. Sie bricht hier ab."]
    studio.llm.state = "unloaded"
    studio.assistant.chat_runs["c"] = SimpleNamespace()  # a question that still waits for its turn
    assert closing(client) == ["Eine Antwort wird gerade geschrieben. Sie bricht hier ab."]
    studio.assistant.chat_runs.clear()

    first, second = [e for e in studio.models.cat.entries if not e.retired][:2]
    studio.models.jobs[first.id] = Job(entry=first, kind="download", state="running")
    assert closing(client) == [f"„{first.name}“ wird noch geladen. Der Download hält an, und du kannst ihn später unter „Modelle“ fortsetzen."]
    studio.models.jobs[second.id] = Job(entry=second, kind="download")
    assert closing(client)[0].startswith("2 Modelle werden noch geladen.")
    for job in studio.models.jobs.values():
        job.state = "paused"
    assert closing(client) == []
    studio.models.jobs.clear()

    studio.backups.kind = "create"
    assert closing(client)[0].startswith("Studio arbeitet noch an einer Sicherung.")
    studio.backups.kind = None
    # until the files are exchanged, nothing goes on by itself
    monkeypatch.setattr(studio.updates, "repo", tmp_path)
    studio.updates.apply_state.update(state="running", step="fetch")
    assert closing(client) == ["Ein Update wird gerade geladen. Das bricht hier ab, und du kannst es später in den Einstellungen neu starten."]
    (tmp_path / ".git").mkdir()
    note = tmp_path / ".git" / "studio-update"
    note.write_text("v4.1.0 v4.0.1 failed\n")  # the start before went back
    assert closing(client)[0].startswith("Ein Update wird gerade geladen.")
    note.write_text("v4.1.0 v4.0.1\n")  # a second try of an update that stopped halfway
    assert closing(client) == ["Ein Update wird gerade installiert. Der nächste Start bringt es zu Ende."]
    note.unlink()
    studio.updates.apply_state["step"] = "checkout"
    assert closing(client) == ["Ein Update wird gerade installiert. Der nächste Start bringt es zu Ende."]
    studio.updates.apply_state.update(state="idle", step=None)


def test_the_texts_are_there_in_both_languages():
    keys = [k for k in i18n.keys() if k.startswith("closing.")]
    assert len(keys) == 17
    for key in keys:
        en, de = i18n.msg(key, "en"), i18n.msg(key, "de")
        assert en != de and set(re.findall(r"{\w+}", en)) == set(re.findall(r"{\w+}", de)), key
