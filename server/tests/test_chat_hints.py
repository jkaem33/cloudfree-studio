"""Short extra runs beside a chat (chat_hints.py): next questions, recap, "What am I missing?"."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from conftest import read_sse, wait_for

from studio_server import chat_hints
from studio_server.chat_hints import check_in, follow_ups_in, recap_in

LONG = "Das ist ein ziemlich langer Satz über Heizungen und Pumpen. " * 30


@pytest.fixture
def studio(client, monkeypatch):
    monkeypatch.setattr(chat_hints.ChatHints, "delay", 0.0)
    monkeypatch.setattr(chat_hints.ChatHints, "poll_seconds", 0.02)
    return client.app.state.studio


def settings_(client, **values):
    assert client.patch("/api/einstellungen", json=values).status_code == 200


def ask(client, chat_id: str, text: str = "Welche Pumpe?") -> dict:
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": text}) as r:
        events = read_sse(r)
    return next(d for e, d in events if e == "done")["message"]


def new_chat(client, **body) -> str:
    return client.post("/api/chats", json=body).json()["id"]


def hints(client, chat_id: str) -> dict:
    return client.get(f"/api/chats/{chat_id}/hints").json()


def says(fake_llm, answer: str, extra: str) -> None:
    """The model answers questions with `answer` and everything the app asks with `extra`."""
    stream = fake_llm.plain = getattr(fake_llm, "plain", fake_llm.stream)

    def play(prompt: str, max_tokens: int, **opts):
        fake_llm.script = [extra] if "von der App" in prompt else [answer]
        return stream(prompt, max_tokens, **opts)

    fake_llm.stream = play


# ---- Reading the replies ---------------------------------------------------------
def test_follow_ups_in_a_reply():
    raw = "Hier sind drei Fragen:\n1. Was kostet das?\n- „Wie lange dauert der Einbau?“\n\n3) Was kostet das?\nJa\n* Und im Winter dann?\nNoch eine vierte?"
    assert follow_ups_in(raw) == ["Was kostet das?", "Wie lange dauert der Einbau?", "Und im Winter dann?"]
    assert follow_ups_in("<think>hm</think>\nWelche Pumpe?\nWas nun genau?", "welche  Pumpe?") == ["Was nun genau?"]
    assert follow_ups_in("x " * 200) == [] and follow_ups_in("") == []


def test_recap_and_check_in_a_reply():
    assert recap_in("„Es ging um\ndie Pumpe.“\n\nSoll ich weitermachen?") == "Es ging um die Pumpe."
    assert recap_in("**Ziel:** vier Tage in `Lissabon`.") == "Ziel: vier Tage in Lissabon."
    assert len(recap_in("Ein Satz mit Worten. " * 60)) <= chat_hints.RECAP_CHARS
    assert [check_in(t) for t in ("NICHTS", "Nothing.", "**NICHTS**", "")] == ["", "", "", None]
    assert check_in("Nichts spricht dagegen, aber die Frist endet am 1. März.") == "Nichts spricht dagegen, aber die Frist endet am 1. März."


# ---- Next questions ----------------------------------------------------------------
def test_follow_ups_come_after_the_answer_and_go_with_the_next_one(client, studio, fake_llm, settings):
    settings_(client, chat_follow_ups=True)
    says(fake_llm, "Eine kleine.", "Was kostet sie?\nWer baut sie ein?")
    chat = new_chat(client)
    ask(client, chat)
    wait_for(lambda: hints(client, chat)["follow_ups"] == ["Was kostet sie?", "Wer baut sie ein?"])
    # no part of the history, and no change of the chat
    saved = json.loads((settings.data_path("chats") / f"{chat}.json").read_text("utf-8"))
    assert [m["role"] for m in saved["messages"]] == ["user", "assistant"]
    fake_llm.script = ["Zweite."]
    client.patch("/api/einstellungen", json={"chat_follow_ups": False})
    ask(client, chat, "Und dann?")
    assert "Was kostet sie?" not in fake_llm.prompts[-1]
    assert hints(client, chat)["follow_ups"] == []


def test_a_side_run_begins_word_for_word_like_the_answer(client, studio, fake_llm):
    """llama.cpp keeps one prompt: the extra run may only add to it."""
    settings_(client, chat_follow_ups=True)
    says(fake_llm, "Eine kleine.", "Was kostet sie?")
    chat = new_chat(client)
    ask(client, chat)
    wait_for(lambda: hints(client, chat)["follow_ups"])
    answered, side = fake_llm.prompts[-2:]
    start = answered.removesuffix("<assistant><think>\n\n</think>\n\n")
    assert side.startswith(start + "<assistant>Eine kleine.<user>")
    assert fake_llm.tools[-1] == fake_llm.tools[-2]


def test_on_mlx_the_prompt_is_a_short_one_of_its_own(client, studio, fake_llm):
    """MLX keeps the state of the chat beside such a run: it must not name the chat."""
    fake_llm.read_ahead = lambda *a, **k: None
    settings_(client, chat_follow_ups=True)
    stream = fake_llm.stream

    def play(prompt, max_tokens, **opts):
        fake_llm.script = ["Was kostet sie?"] if "ein Teil eines Chats" in prompt else ["Eine kleine."]
        return stream(prompt, max_tokens, **opts)

    fake_llm.stream = play
    chat = new_chat(client)
    ask(client, chat)
    wait_for(lambda: hints(client, chat)["follow_ups"])
    assert "cache" not in fake_llm.calls[-1] and fake_llm.tools[-1] is None


@pytest.mark.parametrize("why", ["off", "battery", "slow", "stopped"])
def test_no_follow_ups(client, studio, fake_llm, why):
    settings_(client, chat_follow_ups=why != "off")
    if why == "battery":
        studio.betrieb.power = {**studio.betrieb.power, "source": "akku"}
    if why == "slow":
        assert not studio.hints._worth_it({"tokens_per_second": 2.0})
        return
    if why == "stopped":
        fake_llm.finish_reason = "length"
    chat = new_chat(client)
    ask(client, chat)
    time.sleep(0.15)
    assert not studio.hints.pending and len(fake_llm.calls) == 1


def test_a_new_question_does_not_wait_for_a_side_run(client, studio, fake_llm):
    settings_(client, chat_follow_ups=True)
    chat = new_chat(client)
    ask(client, chat)
    wait_for(lambda: len(fake_llm.calls) == 2)
    wait_for(lambda: studio.hints._quiet is None and not studio.hints.pending)
    # now one that takes very long
    stream = fake_llm.stream
    said = []

    def play(prompt, max_tokens, **opts):
        fake_llm.script = ["Wort "] * 400 if "von der App" in prompt else ["Kurz."]
        fake_llm.token_delay = 0.02 if "von der App" in prompt else 0.0
        said.append("von der App" in prompt)
        return stream(prompt, max_tokens, **opts)

    fake_llm.stream = play
    ask(client, chat, "Zwei?")
    wait_for(lambda: said[-1:] == [True])
    started = time.monotonic()
    settings_(client, chat_follow_ups=False)
    answer = ask(client, chat, "Drei?")
    assert answer["content"] == "Kurz." and time.monotonic() - started < 2.0
    assert hints(client, chat)["follow_ups"] == []
    assert studio.workbench.holder is None


def test_a_side_run_never_loads_the_model(client, studio, fake_llm):
    settings_(client, chat_follow_ups=True)
    studio.hints.delay = 0.3
    chat = new_chat(client)
    ask(client, chat)
    client.post("/api/llm/unload")
    wait_for(lambda: studio.llm.state == "unloaded")
    loads = fake_llm.log.count("llm.load")
    time.sleep(0.6)
    assert fake_llm.log.count("llm.load") == loads and hints(client, chat)["follow_ups"] == []


# ---- Recap ---------------------------------------------------------------------------
def aged(settings, chat: str, minutes: int) -> None:
    path = settings.data_path("chats") / f"{chat}.json"
    data = json.loads(path.read_text("utf-8"))
    stamp = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    data["messages"][-1]["created_at"] = stamp
    path.write_text(json.dumps({**data, "updated_at": stamp}), "utf-8")


def opened(client, chat: str):
    return client.post(f"/api/chats/{chat}/hints", json={"opened": True})


def test_recap_after_a_break(client, studio, fake_llm, settings):
    says(fake_llm, "Gut.", "Es ging um die Pumpe, offen ist der Preis.")
    chat = new_chat(client)
    for text in ("Eins?", "Zwei?", "Drei?"):
        ask(client, chat, text)
    before = len(fake_llm.calls)
    opened(client, chat)  # no break yet
    aged(settings, chat, 90)
    client.get(f"/api/chats/{chat}/hints")  # only looked at
    time.sleep(0.1)
    assert len(fake_llm.calls) == before
    opened(client, chat)
    wait_for(lambda: hints(client, chat)["recap"])
    assert hints(client, chat)["recap"]["text"] == "Es ging um die Pumpe, offen ist der Preis."
    # closed: it stays closed and is not written again
    assert client.delete(f"/api/chats/{chat}/recap").status_code == 204
    assert hints(client, chat)["recap"] is None
    opened(client, chat)
    time.sleep(0.1)
    assert len(fake_llm.calls) == before + 1


def test_recap_is_written_while_the_model_is_loaded_and_shown_after_the_break(client, studio, fake_llm, settings):
    """An hour later the chat model is mostly unloaded, and nobody loads it for one sentence."""
    studio.hints.recap_ahead = 0.05
    says(fake_llm, "Gut.", "Es ging um die Pumpe, offen ist der Preis.")
    chat = new_chat(client)
    for text in ("Eins?", "Zwei?", "Drei?"):
        ask(client, chat, text)
    wait_for(lambda: (studio.chats.get(chat).get("recap") or {}).get("text"))
    assert hints(client, chat)["recap"] is None  # the person is still here
    client.post("/api/llm/unload")
    wait_for(lambda: studio.llm.state == "unloaded")
    aged(settings, chat, 90)
    calls = len(fake_llm.calls)
    assert opened(client, chat).json()["recap"]["text"] == "Es ging um die Pumpe, offen ist der Preis."
    time.sleep(0.1)
    assert len(fake_llm.calls) == calls


def test_opening_does_not_wait_for_the_recap_planned_ahead(client, studio, fake_llm, settings):
    says(fake_llm, "Gut.", "Es ging um die Pumpe.")
    chat = new_chat(client)
    for text in ("Eins?", "Zwei?", "Drei?"):
        ask(client, chat, text)
    assert [t.kind for t in studio.hints.pending] == ["recap"]  # due in a few minutes
    aged(settings, chat, 90)
    opened(client, chat)
    wait_for(lambda: hints(client, chat)["recap"])


def test_no_recap_for_a_short_chat_or_when_switched_off(client, studio, fake_llm, settings):
    chat = new_chat(client)
    ask(client, chat)
    aged(settings, chat, 90)
    opened(client, chat)
    for text in ("Zwei?", "Drei?"):
        ask(client, chat, text)
    aged(settings, chat, 90)
    settings_(client, chat_recap=False)
    opened(client, chat)
    time.sleep(0.1)
    assert len(fake_llm.calls) == 3


# ---- "What am I missing?" ---------------------------------------------------------------
def check(client, chat: str, message: str):
    return client.post(f"/api/chats/{chat}/messages/{message}/check")


def test_check_by_a_click(client, studio, fake_llm):
    says(fake_llm, "Kauf die Pumpe.", "Die Förderung endet im März.")
    chat = new_chat(client)
    answer = ask(client, chat)
    assert check(client, chat, answer["id"]).status_code == 202
    wait_for(lambda: hints(client, chat)["checks"].get(answer["id"], {}).get("state") == "done")
    assert hints(client, chat)["checks"][answer["id"]] == {"state": "done", "text": "Die Förderung endet im März.", "auto": False}
    # no part of the history
    fake_llm.script = ["Ja."]
    ask(client, chat, "Gut?")
    assert "Förderung" not in fake_llm.prompts[-1]
    assert client.delete(f"/api/chats/{chat}/messages/{answer['id']}/check").status_code == 204
    assert hints(client, chat)["checks"] == {}


def test_check_loads_the_model_and_says_why_it_failed(client, studio, fake_llm):
    chat = new_chat(client)
    answer = ask(client, chat)
    client.post("/api/llm/unload")
    wait_for(lambda: studio.llm.state == "unloaded")
    fake_llm.script = ["NICHTS"]
    check(client, chat, answer["id"])
    wait_for(lambda: hints(client, chat)["checks"].get(answer["id"], {}).get("state") == "done")
    assert hints(client, chat)["checks"][answer["id"]]["text"] == ""
    client.post("/api/llm/unload")
    wait_for(lambda: studio.llm.state == "unloaded")
    fake_llm.fail_load = RuntimeError("kein Platz")
    check(client, chat, answer["id"])
    wait_for(lambda: hints(client, chat)["checks"][answer["id"]]["state"] == "failed")
    assert hints(client, chat)["checks"][answer["id"]]["detail"]
    client.delete(f"/api/chats/{chat}/messages/{answer['id']}/check")


def test_check_of_an_earlier_answer_names_it(client, studio, fake_llm):
    says(fake_llm, "Antwort eins zwei.", "Achtung.")
    chat = new_chat(client)
    first = ask(client, chat, "Meine erste Frage?")
    ask(client, chat, "Meine zweite Frage?")
    check(client, chat, first["id"])
    wait_for(lambda: hints(client, chat)["checks"].get(first["id"], {}).get("state") == "done")
    assert "die mit „Meine erste Frage?“ beginnt" in fake_llm.prompts[-1]


def test_check_can_be_stopped(client, studio, fake_llm):
    chat = new_chat(client)
    answer = ask(client, chat)
    fake_llm.script, fake_llm.token_delay = ["Wort "] * 300, 0.02
    check(client, chat, answer["id"])
    wait_for(lambda: studio.workbench.holder is not None)
    client.delete(f"/api/chats/{chat}/messages/{answer['id']}/check")
    wait_for(lambda: not studio.hints._asked)
    assert hints(client, chat)["checks"] == {}


def test_check_refuses_what_is_no_answer(client, studio):
    chat = new_chat(client)
    ask(client, chat)
    question = client.get(f"/api/chats/{chat}").json()["messages"][0]
    assert check(client, chat, question["id"]).status_code == 404
    assert check(client, "0" * 32, question["id"]).status_code == 404


def test_automatic_check_only_for_long_answers(client, studio, fake_llm):
    settings_(client, chat_check=True)
    says(fake_llm, "Kurz.", "Achtung, die Frist.")
    chat = new_chat(client)
    ask(client, chat)
    time.sleep(0.1)
    assert len(fake_llm.calls) == 1
    says(fake_llm, LONG, "Achtung, die Frist.")
    answer = ask(client, chat, "Ausführlich bitte")
    wait_for(lambda: answer["id"] in hints(client, chat)["checks"])
    assert hints(client, chat)["checks"][answer["id"]]["auto"] is True


def test_nothing_of_a_temporary_chat_on_the_disk(client, studio, fake_llm, settings):
    settings_(client, chat_follow_ups=True)
    says(fake_llm, "Geheime Antwort.", "Was kostet das Geheimnis?")
    chat = new_chat(client, temporary=True)
    answer = ask(client, chat, "Geheime Frage")
    wait_for(lambda: hints(client, chat)["follow_ups"])
    check(client, chat, answer["id"])
    wait_for(lambda: hints(client, chat)["checks"].get(answer["id"], {}).get("state") == "done")
    for path in settings.data_dir.rglob("*"):
        if path.is_file():
            raw = path.read_bytes()
            assert b"Geheim" not in raw and chat.encode() not in raw
