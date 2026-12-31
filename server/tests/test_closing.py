"""What Studio says before it is closed: `closing` in /api/status, shown by the Mac app and the desktop app."""

import re
from types import SimpleNamespace

import studio_server.closing  # noqa: F401 - registers the texts
from conftest import wait_for
from studio_server import i18n
from studio_server.models import Job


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
    client.app.state.studio.media_job = {"name": "Ein Segelboot am Morgen", "done": 2, "total": 20}  # the same work
    videos.root.mkdir(parents=True, exist_ok=True)
    for part in (0, 1):
        videos.path(row, f".{part}.part").write_bytes(b"part")
    row["times"] = [100, 90]
    said = closing(client)
    assert len(said) == 1 and "2 von 5 Teilen bleiben erhalten" in said[0]
    client.app.state.studio.media_job = None
    row["hold"] = "Zu wenig Platz"  # it waits between two parts: nothing is cut off
    assert closing(client) == []
    del videos.rows[row["id"]]


def test_everything_else_that_would_stop(client):
    studio = client.app.state.studio
    studio.media_job = {"name": "kokoro-82m", "done": 0, "total": 0}
    said = closing(client)
    assert len(said) == 1 and said[0].startswith("Ein Werkzeug im Arbeitsbereich") and "kokoro" not in said[0]
    studio.media_job = None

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
    studio.updates.apply_state["state"] = "running"
    assert closing(client) == ["Ein Update wird gerade installiert. Der nächste Start bringt es zu Ende."]
    studio.updates.apply_state["state"] = "idle"


def test_the_texts_are_there_in_both_languages():
    keys = [k for k in i18n.keys() if k.startswith("closing.")]
    assert len(keys) == 14
    for key in keys:
        en, de = i18n.msg(key, "en"), i18n.msg(key, "de")
        assert en != de and set(re.findall(r"{\w+}", en)) == set(re.findall(r"{\w+}", de)), key
