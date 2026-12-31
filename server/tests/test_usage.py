"""The overview of the own use: what counts, what does not, and that nothing is kept."""

import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from studio_server import usage

HOUR = timedelta(hours=1)


def iso(at):
    return at.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def q(key, at, text="Wie geht das", **more):
    return {"id": key, "role": "user", "content": text, "created_at": iso(at), **more}


def a(key, at, text="So geht das hier", model="Qwen", tps=20.0, thinking=2.0, **more):
    stats = {"model": model, "tokens": 9, "tokens_per_second": tps, "seconds": 5.0, "thinking_seconds": thinking}
    return {"id": key, "role": "assistant", "content": text, "created_at": iso(at), "stats": stats, **more}


@pytest.fixture
def put(settings, client):
    def write(number, messages, **more):
        key = f"{number:032x}"
        created = messages[0]["created_at"]
        (settings.chats_dir / f"{key}.json").write_text(json.dumps(
            {"id": key, "title": f"Chat {number}", "auto_title": False, "created_at": created, "updated_at": created, "messages": messages, **more}))
        return key
    return write


def view(client, period="weeks12"):
    r = client.get("/api/usage", params={"period": period})
    assert r.status_code == 200, r.text
    return r.json()


def test_an_empty_studio_gives_zeros_and_one_week(client):
    body = view(client, "all")
    assert body["totals"]["questions"] == 0 and len(body["spans"]) == 1 and body["models"] == body["longest"] == []


def test_questions_answers_words_models_and_hours(client, put):
    now = datetime.now().replace(minute=0, second=0, microsecond=0)
    noon = now.replace(hour=12) - timedelta(days=1)
    first = put(1, [q("1a", noon), a("1b", noon), q("1c", noon + HOUR, "Und nun"), a("1d", noon + HOUR, tps=40.0, model="Gemma")])
    put(2, [q("2a", noon - timedelta(weeks=2)), a("2b", noon - timedelta(weeks=2), tps=30.0)])
    put(3, [q("3a", noon - timedelta(weeks=30)), a("3b", noon - timedelta(weeks=30), stats={})])
    body = view(client)
    assert body["totals"] == {"chats": 2, "questions": 3, "answers": 3, "images": 0, "videos": 0, "words_asked": 8, "words_answered": 12,
                              "answer_seconds": 15, "thinking_seconds": 6}
    assert len(body["spans"]) == 12 and sum(s["questions"] for s in body["spans"]) == 3
    assert [s["chats"] for s in body["spans"] if s["chats"]] == [1, 1]
    assert body["models"] == [{"name": "Qwen", "answers": 2, "thinking_seconds": 4, "tokens_per_second": 25.0},
                              {"name": "Gemma", "answers": 1, "thinking_seconds": 2, "tokens_per_second": 40.0}]
    assert body["hours"][12] == 2 and body["hours"][13] == 1 and sum(body["weekdays"]) == 3
    assert body["longest"][0] == {"id": first, "title": "Chat 1", "messages": 4, "words": 13}
    everything = view(client, "all")
    assert everything["totals"]["chats"] == 3 and everything["models_unknown"] == 1 and everything["unit"] == "week"


def test_every_finished_video_in_the_list_counts(client):
    now = datetime.now().astimezone()
    rows = client.app.state.studio.videos.rows
    for number, (kind, state, deleted, weeks) in enumerate([
            ("clip", "done", None, 0), ("film", "done", None, 3), ("file", "done", None, 40), ("clip", "failed", None, 0), ("clip", "done", now, 0)]):
        rows[f"{number:016x}"] = {"id": f"{number:016x}", "kind": kind, "state": state, "title": "", "created_at": iso(now - timedelta(weeks=weeks)),
                                  "deleted_at": deleted and iso(deleted)}
    body = view(client)
    assert body["totals"]["videos"] == 2 and [s["videos"] for s in body["spans"] if s["videos"]] == [1, 1]
    assert view(client, "all")["totals"]["videos"] == 3


def test_a_long_time_is_shown_by_month(client, put):
    now = datetime.now()
    put(1, [q("a", now - timedelta(days=800)), q("b", now)])
    body = view(client, "all")
    assert body["unit"] == "month" and 26 <= len(body["spans"]) <= 28 and body["spans"][-1]["questions"] == 1
    assert len(view(client, "year")["spans"]) == 52


def test_branches_count_once_and_imported_messages_never(client, put):
    now = datetime.now() - 3 * HOUR
    put(1, [q("a", now), a("b", now)])
    put(2, [q("a", now), a("b", now), q("c", now + HOUR)], created_at=iso(now + HOUR))
    old = now - timedelta(days=3)
    put(3, [q("x", old), a("y", old), q("z", now + HOUR)], imported={"from": "chatgpt", "at": iso(now), "updated_at": iso(old)})
    totals = view(client)["totals"]
    assert (totals["questions"], totals["answers"]) == (3, 1)


def test_temporary_chats_and_unfinished_answers_do_not_count(client, put):
    made = client.post("/api/chats", json={"temporary": True}).json()
    assert client.app.state.studio.chats.append(made["id"], q("t", datetime.now()))
    put(1, [q("a", datetime.now()), a("b", datetime.now(), partial=True)])
    body = view(client)
    assert body["totals"]["questions"] == 1 and body["totals"]["answers"] == 0
    assert made["id"] not in json.dumps(body)


def test_skills_personas_and_projects_have_todays_names(client, put):
    now = datetime.now()
    persona = client.get("/api/personas").json()["personas"][0]
    project = client.post("/api/projekte", json={"name": "Garten"}).json()
    put(1, [q("a", now, skill={"id": "s", "name": "Mail", "text": "secret text"}), a("b", now, skills=[{"id": "t", "name": "Tabelle"}])],
        persona_id=persona["id"], projekt_id=project["id"])
    put(2, [q("c", now)], persona_id="gone0000", projekt_id="0" * 16)
    body = view(client)
    assert {s["name"] for s in body["skills"]} == {"Mail", "Tabelle"}
    assert body["personas"] == [{"name": persona["name"], "count": 1}] and body["projects"] == [{"name": "Garten", "count": 1}]
    assert "secret text" not in json.dumps(body)


def test_a_changed_and_a_deleted_chat_are_noticed_and_nothing_is_written(client, put, settings):
    now = datetime.now()
    key = put(1, [q("a", now)])
    before = {p.name for p in settings.data_dir.iterdir()}
    assert view(client)["totals"]["questions"] == 1
    put(1, [q("a", now), q("b", now)])
    assert view(client)["totals"]["questions"] == 2
    assert client.delete(f"/api/chats/{key}").status_code == 204
    assert view(client)["totals"]["questions"] == 0
    # Both come from the start of Studio; the manifest is written in the background, first beside its place.
    own = {"workspace.json", "modell-manifest.json"}
    deadline = time.monotonic() + 5
    while (new := {p.name for p in settings.data_dir.iterdir()} - before) - own and time.monotonic() < deadline:
        time.sleep(0.02)
    assert new <= own


def test_switched_off_it_counts_nothing_and_forgets(client, put):
    put(1, [q("a", datetime.now())])
    view(client)
    counter = client.app.state.studio.usage_overview
    assert counter._seen
    assert client.patch("/api/einstellungen", json={"usage_overview": False}).json()["usage_overview"] is False
    assert not counter._seen and client.get("/api/usage").status_code == 409 and not counter._seen
    assert client.get("/api/usage", params={"period": "day"}).status_code == 422


def test_odd_values_in_a_chat_file_do_no_harm():
    chat = usage.read_chat({"id": "x", "persona_id": 7, "messages": [
        {"role": "user", "content": "a b", "created_at": 12}, {"role": "user", "created_at": "2026-01-01T00:00:00Z", "skill": "no"},
        {"role": "assistant", "content": "x", "created_at": "2026-01-01T00:00:00Z", "stats": {"model": 3, "seconds": float("nan"), "thinking_seconds": True}},
        {"role": "assistant", "content": "x", "created_at": "2026-01-01T00:00:00Z", "stats": [], "skills": {"a": 1}}]})
    assert len(chat.asked) == 1 and chat.persona is None and chat.answered[0][3:] == (None, None, 0.0, 0.0, ())
