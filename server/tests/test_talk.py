"""Spoken conversation in the chat: the short style belongs to the spoken question and to nothing else."""

from test_chats_33 import new_chat, send
from studio_server import i18n, talk
from studio_server.documents import message_text


def test_style_stands_before_a_spoken_question_only():
    assert talk.style({"content": "Hi"}) == "" == talk.style(None) == talk.style({"spoken": "yes"})
    with i18n.use_lang("en"):
        text = message_text({"role": "user", "content": "What is the time?", "spoken": True})
        assert text.endswith("What I said:\n\nWhat is the time?") and "at most three short sentences" in text
    # an answer never gets it
    assert message_text({"role": "assistant", "content": "Noon.", "spoken": True}) == "Noon."


def test_spoken_message_is_a_normal_one_with_a_short_style(client, fake_llm):
    cid = new_chat(client)
    send(client, cid, "Erste Frage")
    send(client, cid, "Und jetzt gesprochen", spoken=True)
    send(client, cid, "Wieder getippt")
    messages = client.get(f"/api/chats/{cid}").json()["messages"]
    questions = [m for m in messages if m["role"] == "user"]
    assert [m["content"] for m in questions] == ["Erste Frage", "Und jetzt gesprochen", "Wieder getippt"]
    assert [bool(m.get("spoken")) for m in questions] == [False, True, False]
    # the model reads the style with the spoken question, also later: the prompt cache stays valid
    runs = [[str(m["content"]) for m in run] for run in fake_llm.messages]
    first, spoken, typed = (next(r for r in runs if question in r[-1]) for question in
                            ("Erste Frage", "Und jetzt gesprochen", "Wieder getippt"))
    style = talk.style({"spoken": True})
    assert style in spoken[-1] and not any(style in text for text in first)
    assert spoken[0] == typed[0] and typed[: len(spoken)] == spoken and style not in typed[-1]


def test_a_spoken_question_changed_in_writing_is_an_ordinary_one(client):
    cid = new_chat(client)
    send(client, cid, "Gesprochen", spoken=True)
    question = client.get(f"/api/chats/{cid}").json()["messages"][0]
    with client.stream("POST", f"/api/chats/{cid}/messages/{question['id']}/edit", json={"content": "Getippt"}) as r:
        assert r.status_code == 200, r.read()
        r.read()
    question = client.get(f"/api/chats/{cid}").json()["messages"][0]
    assert question["content"] == "Getippt" and not question.get("spoken")
