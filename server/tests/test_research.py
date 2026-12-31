"""Research in the shared folders before an answer (research.py), with fakes only."""

import json
import threading

import pytest

from conftest import read_sse, wait_for
from studio_server import research
from studio_server.documents import message_text
from studio_server.knowledge import WissenError
from test_chats_33 import Rounds
from test_knowledge_idle import knowledge_home, low_threshold, open_client, run_until, wissen_app  # noqa: F401 - fixtures

PLAN = json.dumps(["Wie hoch ist die Kaltmiete?", "Wie hoch ist die Kaution?"])
READ = "NOTIZEN:\n- Die Kaltmiete beträgt 840 Euro [W1]\n- Erfunden [W77]\nOFFEN:\n- Was braucht man für den Apfelkuchen?"
READ_2 = "**Notizen:**\n- Sechs Äpfel und Zimt [W2]\n**Offen:**\n- nichts"
REPORT = "840 Euro [W1]."


@pytest.fixture
def studio_client(wissen_app, knowledge_home):  # noqa: F811
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    with open_client(app) as client:
        client.folder = studio.wissen.add_folder(str(knowledge_home / "Dokumente"))["id"]
        client.studio = studio
        run_until(studio, "fertig")
        yield client


def ask(client, chat_id, content="Was kostet die Wohnung?", **body):
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": content, "research": True, **body}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def new_chat(client, **body):
    return client.post("/api/chats", json=body).json()["id"]


def messages(client, chat_id):
    return client.get(f"/api/chats/{chat_id}").json()["messages"]


def test_it_plans_searches_notes_and_writes_a_report(studio_client, fake_llm):
    client = studio_client
    Rounds(fake_llm, [PLAN, READ, READ_2, REPORT])
    cid = new_chat(client)
    events = ask(client, cid)
    assert events[-1][0] == "done" and events[-1][1]["message"]["content"] == REPORT
    question, answer = messages(client, cid)
    assert answer["content"] == REPORT
    found = question["research"]
    assert found["state"] == "done" and found["rounds"] == 2 and found["open"] == []
    assert [q["text"] for q in found["questions"]] == [
        "Was kostet die Wohnung?", "Wie hoch ist die Kaltmiete?", "Wie hoch ist die Kaution?", "Was braucht man für den Apfelkuchen?"]
    # the passages the notes cite come first and keep their source; an invented one goes
    assert "840 Euro [W1]" in found["notes"] and "Erfunden" in found["notes"] and "77" not in found["notes"]
    assert [p["n"] for p in question["wissen"]] == list(range(1, len(question["wissen"]) + 1))
    assert "840 Euro" in question["wissen"][0]["text"] and "key" not in question["wissen"][0]
    # steps: every one is told, the last state is the saved one
    steps = [d.get("step") for n, d in events if n == "research"]
    assert steps[0] == "plan" and {"search", "read", "write"} <= set(steps)
    assert [d for n, d in events if n == "research"][-1] == found
    # the report gets passages, notes and the task, and the question at the end; the runs before have no tools
    sent = fake_llm.messages[-1][-1]["content"]
    assert "[W1] Dokumente/Verträge/mietvertrag.md" in sent and "gründlichen Bericht" in sent and sent.endswith("Was kostet die Wohnung?")
    assert fake_llm.tools[:3] == [None] * 3 and all("cache" not in c for c in fake_llm.calls[:3])
    assert "cache" in fake_llm.calls[-1]
    assert client.studio.chats.get(cid)["foreign"] == "text"


def test_regenerate_writes_again_without_searching(studio_client, fake_llm):
    client = studio_client
    Rounds(fake_llm, [PLAN, READ, READ_2, REPORT, "Neu [W1]."])
    cid = new_chat(client)
    ask(client, cid)
    runs = len(fake_llm.calls)
    with client.stream("POST", f"/api/chats/{cid}/regenerate", json={}) as r:
        assert read_sse(r)[-1][1]["message"]["content"] == "Neu [W1]."
    assert len(fake_llm.calls) == runs + 1 and "Deine Notizen daraus" in fake_llm.messages[-1][-1]["content"]


def test_a_changed_question_is_researched_again(studio_client, fake_llm):
    client = studio_client
    Rounds(fake_llm, [PLAN, READ_2, REPORT, "[]", READ_2.replace("[W2]", "[W1]"), "Kuchen."])
    cid = new_chat(client)
    ask(client, cid)
    mid = messages(client, cid)[0]["id"]
    with client.stream("POST", f"/api/chats/{cid}/messages/{mid}/edit", json={"content": "Apfelkuchen mit Zimt?"}) as r:
        assert read_sse(r)[-1][1]["message"]["content"] == "Kuchen."
    question, answer = messages(client, cid)
    assert question["content"] == "Apfelkuchen mit Zimt?" and [q["text"] for q in question["research"]["questions"]] == ["Apfelkuchen mit Zimt?"]
    assert question["wissen"][0]["name"] == "rezepte.txt" and "replaced" not in client.studio.chats.get(cid)


def test_it_ends_after_the_last_round_and_never_asks_twice(studio_client, fake_llm):
    client = studio_client
    again = "NOTIZEN:\n- nichts\nOFFEN:\n- {}\n- Wie hoch ist die Kaltmiete?"
    Rounds(fake_llm, [PLAN, *(again.format(f"Frage {i}?") for i in range(9))])
    cid = new_chat(client)
    ask(client, cid)
    assert len(fake_llm.calls) == 1 + research.ROUNDS + 1
    found = messages(client, cid)[0]["research"]
    asked = [q["text"] for q in found["questions"]]
    assert found["rounds"] == research.ROUNDS and len(asked) == len(set(asked)) and found["open"]


def test_nothing_found_is_said(studio_client, fake_llm, monkeypatch):
    client = studio_client

    async def nothing(*_a, **_kw):
        return []

    monkeypatch.setattr(client.studio.wissen, "search", nothing)
    Rounds(fake_llm, [PLAN, "NOTIZEN:\n- nichts\nOFFEN:\n- nichts", "Dazu steht nichts in deinen Dateien."])
    cid = new_chat(client)
    ask(client, cid)
    question, answer = messages(client, cid)
    assert question["wissen"] == [] and question["wissen_hinweis"] and answer["content"].startswith("Dazu steht nichts")


def test_stop_keeps_what_was_found(studio_client, fake_llm):
    client = studio_client
    waiting, go = threading.Event(), threading.Event()
    rounds = Rounds(fake_llm, [PLAN, READ])
    inner = rounds.stream

    def slow(prompt, max_tokens, **opts):
        if len(fake_llm.calls) == 2:  # the second reading
            waiting.set()
            assert go.wait(5)
        return inner(prompt, max_tokens, **opts)

    rounds.stream = slow
    cid = new_chat(client)
    result = {}
    thread = threading.Thread(target=lambda: result.update(events=ask(client, cid)))
    thread.start()
    assert waiting.wait(5)
    assert client.get("/api/chats").json()[0]["generating"] is True
    assert client.post(f"/api/chats/{cid}/messages", json={"content": "x"}).status_code == 409
    assert client.post(f"/api/chats/{cid}/stop").json() == {"stopped": True}
    go.set()
    thread.join(5)
    assert result["events"][-1][0] == "done" and result["events"][-1][1]["message"] is None
    [question] = messages(client, cid)
    assert question["research"]["state"] == "stopped" and question["wissen"] and "840 Euro [W1]" in question["research"]["notes"]
    assert client.get("/api/chats").json()[0]["generating"] is False
    # the report can still be written from it
    fake_llm.stream, fake_llm.script = inner, [REPORT]
    with client.stream("POST", f"/api/chats/{cid}/regenerate", json={}) as r:
        assert read_sse(r)[-1][1]["message"]["content"] == REPORT
    assert "840 Euro" in fake_llm.messages[-1][-1]["content"]


def test_an_error_stays_with_the_question(studio_client, fake_llm):
    client = studio_client
    fake_llm.fail_load = RuntimeError("kaputt")
    cid = new_chat(client)
    events = ask(client, cid)
    assert events[-1][0] == "error" and "kaputt" in events[-1][1]["detail"]
    [question] = messages(client, cid)
    assert "kaputt" in question["answer_error"] and question["research"]["state"] == "stopped"


def test_a_failed_change_brings_the_old_answer_back(studio_client, fake_llm, monkeypatch):
    client = studio_client
    Rounds(fake_llm, [PLAN, READ_2, REPORT])
    cid = new_chat(client)
    ask(client, cid)

    async def broken(*_a, **_kw):
        raise WissenError(503, "Suche kaputt")

    monkeypatch.setattr(client.studio.wissen, "search", broken)
    mid = messages(client, cid)[0]["id"]
    with client.stream("POST", f"/api/chats/{cid}/messages/{mid}/edit", json={"content": "Neu?"}) as r:
        assert "Suche kaputt" in read_sse(r)[-1][1]["detail"]
    question, answer = messages(client, cid)
    assert question["content"] == "Was kostet die Wohnung?" and answer["content"] == REPORT


def test_the_chat_model_makes_room_for_the_search_model(studio_client, fake_llm, monkeypatch):
    client = studio_client
    wissen, llm = client.studio.wissen, client.studio.llm
    search = wissen.search
    monkeypatch.setattr(wissen, "memory_gate", lambda: "zu wenig Speicher" if llm.loaded else None)

    async def picky(*a, **kw):
        if llm.loaded:
            raise WissenError(503, "zu wenig Speicher")
        return await search(*a, **kw)

    monkeypatch.setattr(wissen, "search", picky)
    Rounds(fake_llm, [PLAN, READ_2, REPORT])
    cid = new_chat(client)
    assert ask(client, cid)[-1][1]["message"]["content"] == REPORT
    assert fake_llm.log.count("llm.load") == 2 and messages(client, cid)[0]["wissen"]


def test_what_cannot_be_researched_is_refused_before_it_is_sent(wissen_app, knowledge_home):  # noqa: F811
    app = wissen_app(start_workers=False)
    with open_client(app) as client:
        cid = new_chat(client)
        r = client.post(f"/api/chats/{cid}/messages", json={"content": "x", "research": True})
        assert r.status_code == 409 and "keine Ordner" in r.json()["detail"]
        app.state.studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
        r = client.post(f"/api/chats/{cid}/messages", json={"content": "x", "research": True, "folders": ["o-00000000"]})
        assert r.status_code == 409
        assert messages(client, cid) == []


def test_only_in_the_folders_of_the_project(studio_client, fake_llm, knowledge_home):  # noqa: F811
    client = studio_client
    other = client.studio.wissen.add_folder(str(knowledge_home / "Bilder"))["id"]
    pid = client.post("/api/projekte", json={"name": "P", "folders": [other]}).json()["id"]
    Rounds(fake_llm, [PLAN, "NOTIZEN:\nOFFEN:", "Nichts."])
    cid = new_chat(client, projekt_id=pid)
    ask(client, cid)
    question = messages(client, cid)[0]
    assert question["wissen"] == [] and question["knowledge_folders"] == [other]


def test_a_temporary_chat_leaves_nothing_behind(studio_client, fake_llm, settings):
    client = studio_client
    Rounds(fake_llm, [json.dumps(["Zitronenfalter im Mietvertrag"]), "NOTIZEN:\n- Zitronenfalter [W1]\nOFFEN:\n- nichts", REPORT])
    cid = new_chat(client, temporary=True)
    ask(client, cid, "Was steht über den Zitronenfalter?")
    assert messages(client, cid)[0]["research"]["state"] == "done"
    for path in settings.home.rglob("*"):
        if path.is_file():
            assert b"Zitronenfalter" not in path.read_bytes(), path


def test_a_waiting_image_job_is_shown_and_the_run_can_be_resumed(studio_client, fake_llm):
    client = studio_client
    from studio_server.workbench import Holder

    bench = client.studio.workbench
    assert bench.try_acquire(Holder(kind="bild", label="Bild"))
    Rounds(fake_llm, [PLAN, READ_2, REPORT])
    cid = new_chat(client)
    result = {}
    thread = threading.Thread(target=lambda: result.update(events=ask(client, cid)))
    thread.start()
    assert wait_for(lambda: any(e[1] == "waiting" for r in client.studio.assistant.chat_runs.values() for e in r.events))
    client.portal.call(bench.release)
    thread.join(10)
    names = [n for n, _ in result["events"]]
    assert "waiting" in names and "loading" in names and names[-1] == "done"
    with client.stream("GET", f"/api/chats/{cid}/stream") as r:
        assert [n for n, _ in read_sse(r)] == names


# ---- What the model writes ---------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ('["Wie hoch?", "Seit wann?"]', ["Wie hoch?", "Seit wann?"]),
    ('```json\n["Wie hoch?",\n "Wie hoch?"]\n```', ["Wie hoch?"]),
    ('[{"question": "Wie hoch?"}]', ["Wie hoch?"]),
    ("1. Wie hoch?\n2) Seit wann?\n- „Wo?“", ["Wie hoch?", "Seit wann?", "Wo?"]),
    ('["Wie hoch?", kaputt', ['["Wie hoch?", kaputt'][:0]),
    ("", []), ("- nichts", []),
])
def test_parse_questions(text, expected):
    assert research.parse_questions(text, 4) == expected


def test_parse_notes_and_sources():
    facts, points = research.parse_notes("### NOTES:\n1. Rent 840 [W1, W3]\n- nothing\n\nOPEN: - Since when?\n")
    assert facts == ["Rent 840 [W1, W3]"] and points == ["Since when?"]
    assert research.parse_notes("Just text") == (["Just text"], [])
    assert research.cited("a [W3] b [W1; W3] c [W 2]") == [3, 1, 2]
    assert research.renumber("a [W3, W9] b [W9].", {3: 1}) == "a [W1] b."


def test_choose_keeps_cited_passages_first():
    passages = [{"n": i, "score": i / 10, "text": str(i)} for i in range(1, 6)]
    kept, notes = research.choose(passages, "- x [W2]", most=3)
    assert [p["text"] for p in kept] == ["2", "5", "4"] and [p["n"] for p in kept] == [1, 2, 3] and notes == "- x [W1]"


def test_a_question_without_findings_adds_nothing():
    assert message_text({"role": "user", "content": "x", "research": {"state": "running", "questions": []}}) == "x"
