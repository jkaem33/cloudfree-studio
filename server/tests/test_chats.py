"""Chat-Speicherung, Streaming (SSE), Stop, Prompt-Helfer."""

import json
import threading

from studio_server.chats import auto_title

from conftest import read_sse, wait_for


def send(client, chat_id, content, thinking=False):
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": content, "thinking": thinking}) as r:
        assert r.status_code == 200, r.read()
        assert r.headers["content-type"].startswith("text/event-stream")
        return read_sse(r)


def test_chat_crud_and_persistence(client, settings):
    chat = client.post("/api/chats").json()
    assert chat["title"] == "Neuer Chat" and chat["messages"] == []
    path = settings.chats_dir / f"{chat['id']}.json"
    assert path.exists()

    r = client.patch(f"/api/chats/{chat['id']}", json={"title": "  Urlaub   Planung "})
    assert r.json()["title"] == "Urlaub Planung"
    assert json.loads(path.read_text())["title"] == "Urlaub Planung"
    assert client.patch(f"/api/chats/{chat['id']}", json={"title": ""}).status_code == 422

    listing = client.get("/api/chats").json()
    assert listing[0]["id"] == chat["id"] and "preview" in listing[0] and "updated_at" in listing[0]

    assert client.delete(f"/api/chats/{chat['id']}").status_code == 204
    assert not path.exists()
    assert (settings.chats_trash_dir / f"{chat['id']}.json").exists()
    assert client.get(f"/api/chats/{chat['id']}").status_code == 404
    assert client.get("/api/chats").json() == []
    assert client.get("/api/chats/..%2F..%2Fjobs").status_code == 404


def test_answer_keeps_the_name_of_the_model_that_wrote_it(client, fake_llm):
    """Named above the answer and in exports, also after another chat model was chosen."""
    from studio_server.export import chat_markdown

    fake_llm.display_name = "Gemma 3 12B"
    chat = client.post("/api/chats").json()
    events = send(client, chat["id"], "Hallo")
    assert events[0] == ("loading", {"model": "Gemma 3 12B"})
    assert events[-1][1]["stats"]["model"] == "Gemma 3 12B"
    fake_llm.display_name = "Ministral 8B"
    events = send(client, chat["id"], "Und nun?")
    saved = events[-1][1]["message"]
    assert saved["stats"]["model"] == "Ministral 8B"
    full = client.get(f"/api/chats/{chat['id']}").json()
    md = chat_markdown(full)
    assert "## Gemma 3 12B" in md and "## Ministral 8B" in md and "Qwen" not in md


def test_message_stream_saves_user_and_answer(client, fake_llm, settings):
    chat = client.post("/api/chats").json()
    events = send(client, chat["id"], "Wie wird das Wetter morgen in Berlin, eher sonnig oder regnerisch?")
    kinds = [e for e, _ in events]
    assert kinds[0] == "loading"  # The model was not loaded
    assert kinds.count("token") == 3
    assert kinds[-1] == "done"
    done = events[-1][1]
    assert done["stats"]["tokens"] == 3 and done["stats"]["tokens_per_second"] == 50.0
    assert "seconds" in done["stats"]
    assert done["message"]["content"] == "Hallo Welt!"

    saved = json.loads((settings.chats_dir / f"{chat['id']}.json").read_text())
    assert [m["role"] for m in saved["messages"]] == ["user", "assistant"]
    assert saved["messages"][1]["content"] == "Hallo Welt!"
    assert saved["messages"][1]["stats"]["tokens"] == 3
    # Title automatically from the first message, at most 48 characters
    assert len(saved["title"]) <= 48 and saved["title"].startswith("Wie wird das Wetter")
    assert saved["title"].endswith("…")

    # Second message: the model stays loaded, the history goes to the model, the title stays
    events = send(client, chat["id"], "Und übermorgen?")
    assert "loading" not in [e for e, _ in events]
    sent = fake_llm.messages[-1]
    # First the base instruction (date, German, local), then the history
    assert sent[0]["role"] == "system" and "Deutsch" in sent[0]["content"]
    assert sent[1:] == [
        {"role": "user", "content": "Wie wird das Wetter morgen in Berlin, eher sonnig oder regnerisch?"},
        {"role": "assistant", "content": "Hallo Welt!"},
        {"role": "user", "content": "Und übermorgen?"},
    ]
    chat2 = client.get(f"/api/chats/{chat['id']}").json()
    assert chat2["title"] == saved["title"]
    assert len(chat2["messages"]) == 4
    assert client.get("/api/status").json()["llm"]["state"] == "ready"


def test_thinking_is_streamed_and_stored_separately(client, fake_llm, settings):
    fake_llm.script = ["Erst ", "nachdenken.", "\n</think>\n\n", "Ergebnis: ", "42"]
    chat = client.post("/api/chats").json()
    events = send(client, chat["id"], "Frage", thinking=True)
    thinking = "".join(d["text"] for e, d in events if e == "thinking")
    tokens = "".join(d["text"] for e, d in events if e == "token")
    assert thinking.strip() == "Erst nachdenken."
    assert tokens == "Ergebnis: 42"
    assert fake_llm.prompts[-1].endswith("<think>\n")
    msg = json.loads((settings.chats_dir / f"{chat['id']}.json").read_text())["messages"][-1]
    assert msg["content"] == "Ergebnis: 42"
    assert msg["thinking"] == "Erst nachdenken."
    assert msg["stats"]["thinking_seconds"] >= 0


def test_empty_message_and_unknown_chat(client):
    chat = client.post("/api/chats").json()
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "   "})
    assert r.status_code == 422 and r.json()["detail"] == "Die Nachricht ist leer."
    r = client.post(f"/api/chats/{chat['id']}/messages", json={})
    assert r.status_code == 422 and r.json()["detail"] == "Feld „Nachricht“ fehlt."
    r = client.post("/api/chats/0123456789abcdef0123456789abcdef/messages", json={"content": "x"})
    assert r.status_code == 404 and r.json()["detail"] == "Chat nicht gefunden."


def test_stop_ends_running_answer(client, fake_llm, settings):
    fake_llm.script = [f"w{i} " for i in range(200)]
    fake_llm.token_delay = 0.01
    chat = client.post("/api/chats").json()
    result = {}

    def run():
        result["events"] = send(client, chat["id"], "Erzähl lange")

    t = threading.Thread(target=run)
    t.start()
    wait_for(lambda: client.get(f"/api/chats/{chat['id']}").json()["generating"])
    wait_for(lambda: fake_llm.yielded >= 5)
    r = client.post(f"/api/chats/{chat['id']}/stop")
    assert r.json() == {"stopped": True}
    t.join(5)
    events = result["events"]
    assert events[-1][0] == "done"
    assert events[-1][1]["stats"]["finish_reason"] == "stopped"
    n_tokens = sum(1 for e, _ in events if e == "token")
    assert 0 < n_tokens < 200
    saved = json.loads((settings.chats_dir / f"{chat['id']}.json").read_text())["messages"][-1]
    assert saved["stopped"] is True
    assert client.post(f"/api/chats/{chat['id']}/stop").json() == {"stopped": False}


def test_second_message_while_running_is_rejected(client, fake_llm):
    fake_llm.script = [f"w{i} " for i in range(100)]
    fake_llm.token_delay = 0.01
    chat = client.post("/api/chats").json()
    t = threading.Thread(target=lambda: send(client, chat["id"], "eins"))
    t.start()
    wait_for(lambda: client.get(f"/api/chats/{chat['id']}").json()["generating"])
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "zwei"})
    assert r.status_code == 409
    client.post(f"/api/chats/{chat['id']}/stop")
    t.join(5)


def test_load_error_is_reported_in_german(client, fake_llm):
    fake_llm.fail_load = FileNotFoundError("Modellordner fehlt: /x")
    chat = client.post("/api/chats").json()
    events = send(client, chat["id"], "Hallo")
    assert events[-1][0] == "error"
    # nothing is installed: the way to Models helps, the path of the missing folder does not
    assert events[-1][1]["detail"] == "Noch kein Chatmodell installiert. Füg unter „Modelle“ eins hinzu."
    assert client.get("/api/status").json()["llm"]["state"] == "unloaded"


def test_an_error_while_answering_leaves_its_place_in_the_log(client, fake_llm, caplog):
    fake_llm.fail_load = TypeError("Herzdiagnose")
    chat = client.post("/api/chats").json()
    assert send(client, chat["id"], "Hallo")[-1][0] == "error"
    lines = [r.getMessage() for r in caplog.records if "No answer" in r.getMessage()]
    assert len(lines) == 1 and "TypeError at conftest.py:" in lines[0] and "Herzdiagnose" not in lines[0]


def test_prompt_helper_streams_and_returns_prompt(client, fake_llm, settings):
    fake_llm.script = ["A red fox ", "in fresh snow, ", "golden hour."]
    with client.stream("POST", "/api/prompt-helper", json={"idea": "Fuchs im Schnee"}) as r:
        events = read_sse(r)
    assert [e for e, _ in events if e == "token"] == ["token"] * 3
    assert events[-1][0] == "done"
    assert events[-1][1]["prompt"] == "A red fox in fresh snow, golden hour."
    sent = fake_llm.messages[-1]
    assert sent[0]["role"] == "system" and "Qwen Image" in sent[0]["content"]
    assert sent[1] == {"role": "user", "content": "Fuchs im Schnee"}
    # thinking off
    assert fake_llm.prompts[-1].endswith("</think>\n\n")
    # nothing stored
    assert list(settings.chats_dir.glob("*.json")) == []


def test_auto_title():
    assert auto_title("  Hallo\n Welt ") == "Hallo Welt"
    # a quote is not what the person asks
    assert auto_title("> Die Miete steigt um 5 %.\n> Ab Mai.\n\nIst das erlaubt?") == "Ist das erlaubt?"
    assert auto_title("> Die Miete steigt.\n\n") == "Die Miete steigt."
    t = auto_title("x" * 100)
    assert len(t) == 48 and t.endswith("…")
    t = auto_title("Bitte erkläre mir ausführlich wie Diffusionsmodelle funktionieren")
    assert len(t) <= 48 and t.endswith("…") and " " in t
