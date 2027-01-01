"""Chats from other AI apps: reading the exports, choosing, storing, importing twice."""

from __future__ import annotations

import errno
import io
import json
import time
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pytest

from studio_server import chat_import, chat_import_api, condense, enterprise
from studio_server.chat_import import Skip, chatgpt, claude, convert, markdown, simple
from studio_server.chats import has_foreign_text
from studio_server.export import chat_markdown
from test_chats_33 import new_chat, send

T = 1_700_000_000.5  # 2023-11-14T22:13:20.500Z


def node(key, parent, role, text=None, *, at=T, meta=None, content=None, **more):
    message = {"id": key, "author": {"role": role}, "create_time": at, "recipient": "all", "metadata": meta or {},
               "content": content or {"content_type": "text", "parts": [text]}, **more}
    return {"id": key, "parent": parent, "children": [], "message": message}


def gpt(*nodes, current=None, cid="c-1", **more):
    mapping = {"root": {"id": "root", "message": None, "parent": None, "children": []}}
    for n in nodes:
        mapping[n["id"]] = n
        mapping[n["parent"]]["children"].append(n["id"])
    return {"title": "Rom", "create_time": T, "update_time": T + 60, "mapping": mapping, "current_node": current or nodes[-1]["id"],
            "conversation_id": cid, "default_model_slug": "gpt-5", **more}


PLAIN = gpt(node("s", "root", "system", "hidden"), node("q", "s", "user", "Was kostet Rom?"),
            node("a", "q", "assistant", "Etwa **900 €**.", meta={"model_slug": "gpt-5-mini"}))
CLAUDE = {"uuid": "u-1", "name": "Brief", "created_at": "2025-03-01T10:00:00.123456Z", "updated_at": "2025-03-01T10:05:00Z", "chat_messages": [
    {"sender": "human", "text": "Prüf das", "content": [{"type": "text", "text": "Prüf das"}], "created_at": "2025-03-01T10:00:00Z",
     "attachments": [{"file_name": "vertrag.pdf", "extracted_content": "geheim"}], "files": [{"file_name": "foto.png"}, {"file_name": "vertrag.pdf"}]},
    {"sender": "assistant", "text": "Gern.", "content": [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "Gern."},
     {"type": "tool_use", "name": "artifacts", "input": {"command": "create", "id": "x", "type": "application/vnd.ant.code", "language": "python",
                                                         "title": "Skript", "content": "print(1)\n"}},
     {"type": "tool_result", "content": []}, {"type": "text", "text": "Fertig."}], "created_at": "2025-03-01T10:01:00Z"}]}


def packed(files) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data if isinstance(data, (str, bytes)) else json.dumps(data))
    return out.getvalue()


# ---- ChatGPT -----------------------------------------------------------------------------------
def test_a_chatgpt_chat():
    chat = chatgpt(PLAIN)
    assert chat["title"] == "Rom" and chat["source"] == "chatgpt" and chat_import.ID.fullmatch(chat["key"])
    assert (chat["created_at"], chat["updated_at"]) == ("2023-11-14T22:13:20.500Z", "2023-11-14T22:14:20.500Z")
    assert [(m["role"], m["content"], m.get("model")) for m in chat["messages"]] == [
        ("user", "Was kostet Rom?", None), ("assistant", "Etwa **900 €**.", "gpt-5-mini")]


def test_only_the_branch_that_was_open():
    nodes = [node("q", "root", "user", "Frage"), node("a1", "q", "assistant", "alt"), node("a2", "q", "assistant", "neu", at=T + 5)]
    assert [m["content"] for m in chatgpt(gpt(*nodes, current="a1"))["messages"]] == ["Frage", "alt"]
    assert [m["content"] for m in chatgpt({**gpt(*nodes), "current_node": None})["messages"]] == ["Frage", "neu"]
    loop = gpt(*nodes)
    loop["mapping"]["q"]["parent"] = "a2"  # a damaged file does not hang
    assert len(chatgpt(loop)["messages"]) == 2


def test_tools_thoughts_and_hidden_texts_stay_out():
    chat = chatgpt(gpt(
        node("u", "root", "user", content={"content_type": "user_editable_context", "user_profile": "Ich bin Arzt"}),
        node("q", "u", "user", "Zeichne und rechne"),
        node("t1", "q", "assistant", content={"content_type": "thoughts", "thoughts": [{"content": "hm"}]}),
        node("c", "t1", "assistant", content={"content_type": "code", "text": "1+1"}, recipient="python"),
        node("r", "c", "tool", content={"content_type": "execution_output", "text": "2"}),
        node("a1", "r", "assistant", "Das ist 2."),
        node("i", "a1", "tool", content={"content_type": "multimodal_text", "parts": [{"content_type": "image_asset_pointer"}]}),
        node("d", "i", "assistant", recipient="canmore.create_textdoc", content={"content_type": "code", "text": json.dumps(
            {"name": "Rechner", "type": "code/python", "content": "print(2)"})}),
        node("a2", "d", "assistant", "Dazu ein Skript."),
        node("h", "a2", "user", "versteckt", meta={"is_visually_hidden_from_conversation": True})))
    [question, answer] = chat["messages"]
    assert question["content"] == "Zeichne und rechne"
    assert answer["content"] == "Das ist 2.\n\n**Rechner**\n\n```python\nprint(2)\n```\n\nDazu ein Skript."
    assert answer["attached"] == ["image"] and chat["attachments"] == 1


def test_attachments_voice_and_sources():
    chat = chatgpt(gpt(
        node("q", "root", "user", meta={"attachments": [{"name": "foto.jpg"}, {"name": "plan.pdf"}]}, content={"content_type": "multimodal_text", "parts": [
            {"content_type": "image_asset_pointer"}, {"content_type": "audio_transcription", "text": "Was ist das?"}, "Und das?"]}),
        node("a", "q", "assistant", "Ein Dom \ue200cite\ue202turn0search1\ue201. Mehr \ue200x\ue201 dazu【4†source】.", meta={"content_references": [
            {"matched_text": "\ue200cite\ue202turn0search1\ue201", "items": [{"title": "Dom [Rom]", "url": "https://a.de/x"}]},
            {"matched_text": " ", "type": "sources_footnote"}]})))
    assert chat["messages"][0]["attached"] == ["foto.jpg", "plan.pdf"] and chat["messages"][0]["content"] == "Und das?\n\nWas ist das?"
    assert chat["messages"][1]["content"] == "Ein Dom ([Dom [Rom]](https://a.de/x)). Mehr  dazu."


# ---- Claude, simple JSON, Markdown -------------------------------------------------------------
def test_a_claude_chat():
    chat = claude(CLAUDE)
    assert chat["title"] == "Brief" and chat["created_at"] == "2025-03-01T10:00:00.123Z"
    [question, answer] = chat["messages"]
    assert question["attached"] == ["vertrag.pdf", "foto.png"] and "geheim" not in json.dumps(chat)
    assert answer["content"] == "Gern.\n\n**Skript**\n\n```python\nprint(1)\n```\n\nFertig."
    old = claude({**CLAUDE, "chat_messages": [CLAUDE["chat_messages"][0], {"sender": "assistant", "text": '<antThinking>hm</antThinking>\nHier: '
                 '<antArtifact identifier="a" type="text/markdown" title="Plan">\n# Eins\n</antArtifact>'}]})
    assert old["messages"][1]["content"] == "Hier: **Plan**\n\n# Eins"


def test_simple_json_and_what_is_no_chat():
    chat = simple({"title": "T", "messages": [{"role": "human", "content": [{"type": "text", "text": "Hi"}]}, {"role": "ai", "content": "Ja"},
                                              {"role": "tool", "content": "x"}, "Unsinn", {"role": "user", "content": {"a": 1}}]})
    assert [(m["role"], m["content"]) for m in chat["messages"]] == [("user", "Hi"), ("assistant", "Ja")] and chat["created_at"] is None
    for data, reason in (({"a": 1}, "unknown"), (["x"], "unknown"), ({"messages": []}, "empty"), ({"mapping": {"a": 7}, "current_node": "a"}, "empty"),
                         ({"chat_messages": [{"sender": "human", "attachments": 5}]}, "broken")):
        with pytest.raises(Skip) as err:
            convert(data)
        assert err.value.reason == reason, data


def test_studios_own_markdown_comes_back(client, fake_llm):
    fake_llm.script = ["## Kein Sprecher\n\n```\n## Du\n```\n\nEnde."]
    cid = new_chat(client)
    send(client, cid, "Erste Frage")
    chat = client.get(f"/api/chats/{cid}").json()
    back = markdown(chat_markdown(chat))
    assert back["title"] == chat["title"] and back["source"] == "file"
    assert [(m["role"], m["content"]) for m in back["messages"]] == [(m["role"], m["content"]) for m in chat["messages"]]
    assert back["messages"][0]["created_at"][:16] == chat["messages"][0]["created_at"][:16]  # a file for people has no seconds


@pytest.mark.parametrize("you, answer, asked, answered", [
    ("Du", "Antwort", "31.12.2026, 14:24", "01.01.2027, 00:05"), ("You", "Answer", "Dec 31, 2026, 2:24\u202fPM", "Jan 1, 2027, 12:05 AM"),
    ("You", "Answer", "12/31/2026, 02:24 PM", "01/01/2027, 12:05 AM"), ("Du", "qwen3_6:35b", "31.12.2026, 14:24", "01.01.2027, 00:05"),
])
def test_the_markdown_of_one_chat_comes_back(you, answer, asked, answered):
    """The file of "Export as Markdown" (web/src/lib/chatExport.ts), also from older versions."""
    said = "# Plan\n\n**Frage:** Was nun?\n\n## Antwort\n\nJa.\n\n```\nnie zu"
    chat = markdown(f"# Hilfe mit C#\n\n_Rolle: Coder_\n\n## {you} · {asked}\n\n_Angehängt: a.pdf_\n\nErste\n\n## {answer} · {answered}\n\n{said}\n\n"
                    f"## {you} · {answered}\n\nZweite\n\n## {answer} · {answered}\n\nEnde\n")
    assert chat["title"] == "Hilfe mit C#"
    assert [(m["role"], m["content"]) for m in chat["messages"]] == [
        ("user", "_Angehängt: a.pdf_\n\nErste"), ("assistant", said), ("user", "Zweite"), ("assistant", "Ende")]
    times = [datetime.fromisoformat(m["created_at"]).astimezone().replace(tzinfo=None) for m in chat["messages"]]
    assert times[:2] == [datetime(2026, 12, 31, 14, 24), datetime(2027, 1, 1, 0, 5)]
    assert chat["messages"][1].get("model") == (answer if "qwen" in answer else None)


def test_dates_in_other_headings_are_no_speakers():
    with pytest.raises(Skip):
        markdown("# Protokolle\n\n## Besprechung · 31.12.2026, 14:24\n\nText")
    # brought in without times and gone on with in Studio
    chat = markdown("# T\n\n## Du\n\nAlt\n\n## Antwort\n\nJa\n\n## Du · 31.12.2026, 14:24\n\nNeu\n\n## Antwort · 99.99.2026, 14:24\n\nGut")
    assert [m["content"] for m in chat["messages"]] == ["Alt", "Ja", "Neu", "Gut"] and chat["messages"][3]["created_at"] is None


def test_markdown_of_other_apps():
    chat = markdown("# Titel\n\n**You:** Hallo\n\n**ChatGPT:**\nHi!\n\n### Punkt\nx\n\n**Wichtig:** bleibt", "datei", "2024-01-01T00:00:00.000Z")
    assert [(m["role"], m["content"]) for m in chat["messages"]] == [("user", "Hallo"), ("assistant", "Hi!\n\n### Punkt\nx\n\n**Wichtig:** bleibt")]
    assert chat["updated_at"] == "2024-01-01T00:00:00.000Z" and chat["messages"][1]["model"] == "ChatGPT"
    with pytest.raises(Skip):
        markdown("# Rezept\n\nMehl und **Zucker:** 200 g")


# ---- Whole files -------------------------------------------------------------------------------
def scan(tmp_path, data: bytes, name: str):
    folder = tmp_path / "work"
    folder.mkdir(exist_ok=True)
    (tmp_path / "file").write_bytes(data)
    rows: list = []
    chat_import.scan(tmp_path / "file", name, folder, rows.append)
    raw = (folder / "chats.jsonl").read_bytes()
    chats = [json.loads(raw[r["chat"]["at"]:r["chat"]["at"] + r["chat"]["size"]]) for r in rows if "chat" in r]
    return chats, [r["skipped"] for r in rows if "skipped" in r], next(r["end"] for r in rows if "end" in r)


def test_a_chat_longer_than_one_block_and_one_too_long(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_import, "BLOCK", 100)
    monkeypatch.setattr(chat_import, "CHAT_CHARS", 6000)
    long = gpt(node("q", "root", "user", 'viel "Text" \\ {[ ' * 40), cid="long")
    huge = gpt(node("q", "root", "user", 'sehr "viel" \\ {[ ]' * 900), cid="huge", title="Zu lang")
    chats, skipped, _ = scan(tmp_path, json.dumps([PLAIN, long, huge, {"x": 1}, gpt(node("q", "root", "user", "Letzter 😀"), cid="last")],
                                                  ensure_ascii=False).encode(), "conversations.json")
    assert [c["messages"][0]["content"][:10] for c in chats] == ["Was kostet", 'viel "Text', "Letzter 😀"]
    assert [s["reason"] for s in skipped] == ["big", "unknown"]


@pytest.mark.parametrize(("data", "reasons"), [
    (b"", ["broken"]), (b"[", ["broken"]), (b"no json", ["broken"]), (json.dumps([PLAIN]).encode()[:-40], ["broken"]),
    (json.dumps([PLAIN, PLAIN]).encode(), ["double"]), (b"[" * 20_000, ["broken"]),
])
def test_damaged_files(tmp_path, data, reasons):
    chats, skipped, _ = scan(tmp_path, data, "conversations.json")
    assert [s["reason"] for s in skipped] == reasons and len(chats) == (reasons == ["double"])


def test_the_chats_of_an_archive(tmp_path):
    chats, skipped, end = scan(tmp_path, packed({
        "conversations-001.json": [gpt(node("q", "root", "user", "zwei"), cid="2")], "conversations-000.json": [PLAIN], "user.json": {"id": 1},
        "shared_conversations.json": [{"id": "x"}], "chat.html": "<html>", "__MACOSX/._conversations.json": "x", "file-1.png": b"\x89PNG"}), "export.zip")
    assert [c["title"] for c in chats] == ["Rom", "Rom"] and chats[1]["messages"][0]["content"] == "zwei" and not skipped
    assert end["others"] == 4 and "chat.html" in end["names"]
    # Studio's own export: each chat once, and no picture information
    own = {"id": "a" * 32, "title": "Eigener", "auto_title": False, "created_at": "2026-01-01T00:00:00.000Z", "updated_at": "2026-01-02T00:00:00.000Z",
           "messages": [{"role": "user", "content": "Hi", "documents": [{"name": "a.pdf"}]}, {"role": "assistant", "content": "Ja", "stats": {"model": "M"}}]}
    chats, skipped, _ = scan(tmp_path, packed({f"chats/{'a' * 32}.json": own, f"chats/{'a' * 32}.md": "# Eigener\n\n## Du\n\nHi",
                                               f"chats/{'b' * 32}.md": "# Nur Text\n\n## Du\n\nHallo", "images/i1.json": {"prompt": "x"}, "README.txt": "x",
                                               # what was sent in the chats, and a clip: none of it is a chat
                                               "dateien/Eigener/conversations.json": [PLAIN], "dateien/Eigener/daten.json": {"a": 1},
                                               "dateien/Eigener/interview.md": "**Frage:** Wer?\n\n**Antwort:** Ich.", "videos/Boot.json": {"title": "Boot"}}),
                              "studio-export.zip")
    assert [(c["key"], c["source"]) for c in chats][0] == ("a" * 32, "studio") and chats[0]["messages"][1]["model"] == "M"
    assert [c["title"] for c in chats] == ["Eigener", "Nur Text"] and not skipped


# ---- Limits ------------------------------------------------------------------------------------
def test_marks_cannot_make_a_text_explode():
    ref = {"matched_text": "a", "items": [{"title": "a" * 80, "url": "https://a.de/" + "a" * 900}]}
    with pytest.raises(Skip) as err:  # each link holds the mark of the next one hundreds of times
        chatgpt(gpt(node("q", "root", "user", "Frage"), node("a", "q", "assistant", "a", meta={"content_references": [ref] * 6})))
    assert err.value.reason == "big"
    # as many links as a long answer really has
    text = "\n".join(f"Satz \ue200cite{n}\ue201." for n in range(2000))
    refs = [{"matched_text": f"\ue200cite{n}\ue201", "items": [{"title": f"Quelle {n}", "url": f"https://a.de/{n}"}]} for n in range(2000)]
    answer = chatgpt(gpt(node("a", "root", "assistant", text, meta={"content_references": refs})))["messages"][0]["content"]
    assert answer.count("https://a.de/") == 2000 and answer.endswith("Satz ([Quelle 1999](https://a.de/1999)).")


def test_a_document_that_is_changed_very_often():
    def chat(size, changes):
        first = {"command": "create", "id": "x", "type": "text/markdown", "title": "Plan", "content": "a" * size}
        more = [{"command": "update", "id": "x", "old_str": "a", "new_str": "b"}] * changes
        return {**CLAUDE, "chat_messages": [{"sender": "assistant", "content": [{"type": "tool_use", "name": "artifacts", "input": i} for i in (first, *more)]}]}

    with pytest.raises(Skip) as err:  # 20 MB in the file, 40 GB if each state were built first
        claude(chat(1024 * 1024, 40_000))
    assert err.value.reason == "big"
    assert claude(chat(10_000, 50))["messages"][0]["content"].count("**Plan**") == 51


def test_many_small_messages(tmp_path, monkeypatch):
    def talk(n, cid, **more):
        nodes = [node(f"n{i}", f"n{i - 1}" if i else "root", ("user", "assistant")[i % 2], "x") for i in range(n)]
        return gpt(*nodes, cid=cid, **more)

    monkeypatch.setattr(chat_import, "MESSAGES_MAX", 6)
    monkeypatch.setattr(chat_import, "ALL_MESSAGES_MAX", 10)
    chats, skipped, _ = scan(tmp_path, json.dumps([talk(6, "1"), talk(7, "2", title="Lang"), talk(5, "3", title="Zu viel"), talk(4, "4")]).encode(), "conversations.json")
    assert [len(c["messages"]) for c in chats] == [6, 4]
    assert skipped == [{"reason": "big", "title": "Lang"}, {"reason": "many", "title": "Zu viel"}]


def test_names_count_as_text_too(monkeypatch):
    monkeypatch.setattr(chat_import, "TEXT_CHARS", 10_000)
    attached = {"attachments": [{"name": f"{n:04}" + "x" * 180} for n in range(60)]}
    with pytest.raises(Skip) as err:
        chatgpt(gpt(node("q", "root", "user", "Hi", meta=attached)))
    assert err.value.reason == "big"


def test_all_chats_together_have_a_limit_and_nothing_stays_behind(client, settings, monkeypatch):
    start = chat_import_api.asyncio.create_subprocess_exec

    async def small(program, *args, **more):  # the reader, only with a smaller limit
        at = args.index("-m")
        code = f"import sys; from studio_server import chat_import as c; c.{limit} = 3000; c._main(sys.argv)"
        return await start(program, *args[:at], "-c", code, *args[at + 2:], **more)

    monkeypatch.setattr(chat_import_api.asyncio, "create_subprocess_exec", small)
    export = [gpt(node("q", "root", "user", "a" * 2000), cid=f"c-{n}") for n in range(3)]
    limit = "ALL_BYTES"
    view = upload(client, export)
    assert view["state"] == "failed" and "4 GB" in view["error"] and not list(settings.work_dir.glob("chat-import-*"))
    limit = "LOOK_BYTES"  # a limit that this file does not reach: the same way reads it
    assert len(upload(client, export)["chats"]) == 3


# ---- Routes ------------------------------------------------------------------------------------
def upload(client, data, name="conversations.json"):
    r = client.post("/api/chat-import", params={"name": name}, content=data if isinstance(data, bytes) else json.dumps(data).encode())
    assert r.status_code == 202, r.text
    return wait(client, r.json()["id"])


def wait(client, job):
    for _ in range(400):
        view = client.get(f"/api/chat-import/{job}").json()
        if view["state"] not in ("reading", "importing"):
            return view
        time.sleep(0.02)
    raise AssertionError(view)


def take(client, view, keys=None):
    keys = keys if keys is not None else [c["key"] for c in view["chats"]]
    assert client.post(f"/api/chat-import/{view['id']}", json={"keys": keys}).status_code == 202
    return wait(client, view["id"])["result"]


def test_import_choose_and_import_again(client, settings):
    other = gpt(node("q", "root", "user", "Zwei", meta={"attachments": [{"name": "a.pdf"}]}), cid="c-2", title="", update_time=T + 9999)
    view = upload(client, [PLAIN, other, gpt(node("s", "root", "system", "x"), cid="c-3", title="Leer")])
    assert view["state"] == "ready" and [(c["title"], c["status"], c["messages"]) for c in view["chats"]] == [("Zwei", "new", 1), ("Rom", "new", 2)]
    assert view["skipped"] == [{"reason": "empty", "count": 1, "titles": ["Leer"]}] and client.get("/api/chats").json() == []
    rome = view["chats"][1]["key"]
    assert take(client, view, [rome])["imported"] == 1
    chat = client.get(f"/api/chats/{rome}").json()
    assert chat["title"] == "Rom" and chat["updated_at"] == "2023-11-14T22:14:20.500Z" and chat["imported"]["from"] == "chatgpt"
    assert has_foreign_text(chat) and chat["messages"][1]["stats"] == {"model": "gpt-5-mini"}
    assert [c["id"] for c in client.get("/api/chats").json()] == [rome]

    # the same file again, then a newer one, then one after the person wrote on
    again = upload(client, [PLAIN, other])
    assert [c["status"] for c in again["chats"]] == ["new", "here"] and take(client, again)["left"] == 1
    assert "[Angehängt: a.pdf]\n\nZwei" == client.get(f"/api/chats/{again['chats'][0]['key']}").json()["messages"][0]["content"]
    client.patch(f"/api/chats/{rome}", json={"pinned": True})
    newer = {**PLAIN, "update_time": T + 120}
    view = upload(client, [newer])
    assert view["chats"][0]["status"] == "newer" and take(client, view)["updated"] == 1
    assert client.get(f"/api/chats/{rome}").json()["pinned"] is True
    assert send(client, rome, "Und im Mai?")[-1][0] == "done"
    view = upload(client, [{**PLAIN, "update_time": T + 500}])
    assert view["chats"][0]["status"] == "changed"
    assert take(client, view) == {"imported": 0, "updated": 0, "replaced": 0, "left": 1, "failed": 0, "first": None}
    assert len(client.get(f"/api/chats/{rome}").json()["messages"]) == 4
    client.delete(f"/api/chats/{rome}")
    assert upload(client, [PLAIN])["chats"][0]["status"] == "deleted"
    assert not list(settings.chats_dir.glob("*.tmp"))


def test_a_newer_export_keeps_bookmarks_and_summaries(client):
    view = upload(client, [PLAIN])
    take(client, view)
    key, chats = view["chats"][0]["key"], client.app.state.studio.chats
    question, answer = (m["id"] for m in chats.get(key)["messages"])
    assert client.put(f"/api/chats/{key}/messages/{answer}/bookmark", json={"on": True}).status_code == 200
    chats.patch(key, {"condensed": [{"id": "x", "first": question, "last": answer, "text": "Rom kostet 900 €", "saved": 9, "auto": False}]})
    longer = gpt(*[node(n["id"], n["parent"], n["message"]["author"]["role"], n["message"]["content"]["parts"][0])
                   for n in list(PLAIN["mapping"].values())[1:]], node("q2", "a", "user", "Und Paris?"), update_time=T + 100)
    assert take(client, upload(client, [longer]))["updated"] == 1
    chat = chats.get(key)
    assert [m["id"] for m in chat["messages"]][:2] == [question, answer] and chat["messages"][2]["content"] == "Und Paris?"
    assert [b["message_id"] for b in client.get("/api/bookmarks").json()["bookmarks"]] == [answer]
    assert len(condense.active(chat)) == 1


def test_a_newer_export_with_other_messages_keeps_the_earlier_ones(client):
    """What the person chose is taken over, and nothing they had is gone."""
    def state(at, *texts):
        nodes = [node(f"n{i}", f"n{i - 1}" if i else "root", ("user", "assistant")[i % 2], text) for i, text in enumerate(texts)]
        return gpt(*nodes, update_time=T + at)

    first = upload(client, [state(1, "Was kostet Rom?", "Etwa 900 €")])
    key = first["chats"][0]["key"]
    take(client, first)
    trash = lambda: client.get("/api/chats/papierkorb").json()["chats"]  # noqa: E731
    # the chat went on, and its last answer grew: nothing is lost, so nothing goes to the trash
    done = take(client, upload(client, [state(2, "Was kostet Rom?", "Etwa 900 € im Mai", "Und Paris?", "Mehr")]))
    assert (done["updated"], done["replaced"]) == (1, 0) and trash() == []
    # the same id with other messages: another branch, or a file that somebody else made
    done = take(client, upload(client, [state(3, "Was kostet Rom?", "Kauf hier")]))
    assert (done["updated"], done["replaced"]) == (1, 1)
    assert [m["content"] for m in client.get(f"/api/chats/{key}").json()["messages"]] == ["Was kostet Rom?", "Kauf hier"]
    [kept] = trash()
    assert kept["deleted_at"] and client.post(f"/api/chats/papierkorb/{kept['key']}/wiederherstellen").status_code == 200
    back = [client.get(f"/api/chats/{c['id']}").json() for c in client.get("/api/chats").json()]
    assert sorted(len(c["messages"]) for c in back) == [2, 4]


def test_a_small_archive_cannot_fill_the_drive(client, tmp_path, monkeypatch):
    path = tmp_path / "export.json"
    path.write_text(json.dumps([gpt(node("q", "root", "user", "a" * 2000), cid=f"c-{n}") for n in range(3)]))
    with monkeypatch.context() as patch, pytest.raises(OSError) as full:
        patch.setattr(chat_import, "LOOK_BYTES", 1000)
        patch.setattr(chat_import.shutil, "disk_usage", lambda path: SimpleNamespace(free=chat_import.FREE_BYTES + 500))
        chat_import.scan(path, "export.json", tmp_path, lambda row: None)
    assert full.value.errno == errno.ENOSPC and not (tmp_path / "chats.jsonl").stat().st_size
    # and there has to be room for the chosen chats as well
    view = upload(client, [PLAIN])
    with monkeypatch.context() as patch:
        patch.setattr(chat_import.shutil, "disk_usage", lambda path: SimpleNamespace(free=chat_import.FREE_BYTES))
        assert client.post(f"/api/chat-import/{view['id']}", json={"keys": [view["chats"][0]["key"]]}).status_code == 507
    assert take(client, view)["imported"] == 1


def test_what_is_refused(client, settings):
    assert client.post("/api/chat-import", params={"name": "a.pdf"}, content=b"%PDF").status_code == 415
    assert client.post("/api/chat-import", params={"name": "a.json"}, content=iter([b"[", b"]"])).status_code == 411
    view = upload(client, [{"x": 1}])
    assert view["state"] == "failed" and "ChatGPT" in view["error"]
    assert upload(client, b"PK\x03\x04 broken", "a.zip")["state"] == "failed"
    assert client.post(f"/api/chat-import/{view['id']}", json={"keys": []}).status_code == 404  # the next file took its place
    view = upload(client, [PLAIN])
    assert list(settings.work_dir.glob("chat-import-*"))
    assert client.delete(f"/api/chat-import/{view['id']}").status_code == 204
    assert client.get(f"/api/chat-import/{view['id']}").status_code == 404 and not list(settings.work_dir.glob("chat-import-*"))


def test_a_strict_policy_forbids_it(monkeypatch):
    monkeypatch.setattr(enterprise, "managed", lambda: True)
    for profile, blocked in (("high", True), ("enterprise", False)):
        monkeypatch.setattr(enterprise, "policy", lambda profile=profile: {"profile": profile})
        assert bool(enterprise.blocked("POST", "/api/chat-import")) is blocked
