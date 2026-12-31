"""Skills from and to files, a skill from a chat, and how often each one is used."""

from __future__ import annotations

import io
import time
import zipfile

import pytest

from conftest import read_sse
from studio_server import skill_files
from studio_server.skill_files import SkillFileError, draft, front_matter, read, slug, write
from studio_server.skills_api import parse_draft
from studio_server.storage import read_json, write_json
from test_chats_33 import SKILL, Rounds, call, new_chat, send

MINUTES = """---
name: meeting-minutes
description: Use this when the user pastes notes from a meeting.
---

# Minutes

1. Decisions first.
2. Then tasks as a table.
"""


def skill(client, **fields):
    return client.post("/api/skills", json={**SKILL, **fields}).json()


def packed(files: dict[str, str | bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


# ---- Front matter ------------------------------------------------------------------------------
@pytest.mark.parametrize(("head", "expected"), [
    ("name: a\ndescription: plain text: with a colon # and a comment", {"name": "a", "description": "plain text: with a colon"}),
    ("description: \"say \\\"hi\\\" \\u00e4 \\ud83d\\ude00\"", {"description": 'say "hi" ä 😀'}),
    ("description: 'it''s # no comment' # comment", {"description": "it's # no comment"}),
    ("description: >-\n  one\n  two\n\n  three\nname: x", {"description": "one two\nthree", "name": "x"}),
    ("description: |\n  - one\n    - two\nname: x", {"description": "- one\n  - two", "name": "x"}),
    ("description: goes on\n  in the next line\nname: x", {"description": "goes on in the next line", "name": "x"}),
    ('description: "goes on\n  in the next line"', {"description": "goes on in the next line"}),
    ("metadata:\n  title: Protokoll\n  author: me\nallowed-tools:\n  - Read\n  - Bash(git:*)\nname: x",
     {"metadata.title": "Protokoll", "metadata.author": "me", "name": "x"}),
    ("# comment\n\nname:x\nname: first\nname: second\n- item\n{broken", {"name": "first"}),
    ("name:\ndescription:", {"name": "", "description": ""}),
])
def test_values_of_the_front_matter(head, expected):
    values, body = front_matter(f"---\n{head}\n---\nText")
    assert {k: v for k, v in values.items() if k != "allowed-tools"} == expected and body == "Text"


def test_without_front_matter_everything_is_text():
    for text in ("Just text", "---\nnever closed", "Text\n---\nname: x\n---"):
        assert front_matter(text) == ({}, text)
    assert front_matter("\ufeff---\r\nname: x\r\n---\r\nText\r\n") == ({"name": "x"}, "Text\n")


# ---- Files -------------------------------------------------------------------------------------
def test_one_skill_file():
    found = read("SKILL.md", MINUTES.encode())
    assert found["left_out_count"] == 0 and found["skills"] == [{
        "name": "Meeting minutes", "when": "Use this when the user pastes notes from a meeting.",
        "text": "# Minutes\n\n1. Decisions first.\n2. Then tasks as a table.", "problems": [], "source": "SKILL.md"}]


def test_a_plain_file_needs_a_sentence_from_the_person():
    [found] = read("reise-planen.md", "Frag nach dem Budget.".encode("utf-16"))["skills"]
    assert (found["name"], found["when"], found["problems"]) == ("Reise planen", "", ["when"])
    [found] = read("x.txt", b"## **Angebot** vergleichen\n\nTabelle zuerst.")["skills"]
    assert found["name"] == "Angebot vergleichen"


def test_what_is_too_long_is_said_and_not_cut():
    found = draft(f"---\nname: {'n' * 80}\ndescription: {'w' * 400}\n---\n{'t' * 9000}")
    assert found["problems"] == ["name_long", "when_long", "text_long"]
    assert len(found["when"]) == 400 and len(found["text"]) == 9000


def test_only_skill_files_of_a_zip_are_read():
    data = packed({"skills/minutes/SKILL.md": MINUTES, "skills/minutes/scripts/run.py": "import os", "skills/b/skill.md": "Text",
                   "__MACOSX/skills/._SKILL.md": b"\x00\x01", "skills/README.md": "Read me", "../../etc/SKILL.md": MINUTES})
    found = read("all.zip", data)
    assert [s["name"] for s in found["skills"]] == ["Meeting minutes", "B", "Meeting minutes"]
    assert found["skills"][0]["source"] == "all.zip: skills/minutes/SKILL.md"
    assert found["left_out"] == ["skills/minutes/scripts/run.py", "skills/README.md"] and found["left_out_count"] == 2
    assert read("minutes.skill", packed({"SKILL.md": "Text"}))["skills"][0]["name"] == "Minutes"


@pytest.mark.parametrize(("name", "data", "key"), [
    ("a.pdf", b"%PDF", "skillfiles.type"), ("a.md", b" \n", "skillfiles.empty"), ("a.md", b"a\x00b", "skillfiles.not_text"),
    ("a.md", b"a" * (skill_files.FILE_BYTES + 1), "skillfiles.too_big"), ("a.zip", b"PK\x03\x04 no zip", "skillfiles.broken_zip"),
    ("a.zip", packed({"README.md": "x"}), "skillfiles.no_skill"),
    ("a.zip", packed({"a/SKILL.md": b"a" * (skill_files.FILE_BYTES + 1)}), "skillfiles.too_big"),
])
def test_files_that_are_refused(name, data, key):
    with pytest.raises(SkillFileError) as err:
        read(name, data)
    assert err.value.key == key


@pytest.mark.parametrize("bad", ["", b"a" * (skill_files.FILE_BYTES + 1), b"a\x00b"])
def test_one_bad_skill_does_not_keep_the_others_out(bad):
    found = read("all.zip", packed({"a/SKILL.md": MINUTES, "b/SKILL.md": bad, "c/SKILL.md": MINUTES}))
    assert len(found["skills"]) == 2 and found["left_out"] == ["b/SKILL.md"] and found["left_out_count"] == 1


@pytest.mark.parametrize("text", ["---\nname: x\nab{}b\n---\nText", "# a{}b\nText"])
def test_a_long_line_does_not_hold_up_studio(text):
    start = time.perf_counter()
    read("a.md", text.format(" " * 400_000).encode())
    assert time.perf_counter() - start < 2


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_only_the_usual_compression_is_unpacked(method):
    """Some versions of Python unpack the others without a limit."""
    out = io.BytesIO(packed({"a/SKILL.md": MINUTES}))
    with zipfile.ZipFile(out, "a", method) as z:
        z.writestr("b/SKILL.md", MINUTES)
    found = read("all.zip", out.getvalue())
    assert len(found["skills"]) == 1 and found["left_out"] == ["b/SKILL.md"]


def test_a_small_zip_does_not_unpack_to_much():
    data = packed({f"{i}/SKILL.md": b"a" * skill_files.FILE_BYTES for i in range(20)})
    assert len(data) < 100_000
    with pytest.raises(SkillFileError) as err:
        read("a.zip", data)
    assert err.value.key == "skillfiles.too_big"


@pytest.mark.parametrize("hidden", ["\U000e0041\U000e0042", "\u202e", "\u200b", "\ufe01", "\u3164", "\x1b"])
def test_a_draft_holds_only_what_can_be_seen(hidden):
    escaped = "".join(f"\\U{ord(c):08x}" for c in hidden)
    found = read("a.md", f'---\nname: "An{hidden}gebot"\ndescription: "Bei Ange{escaped}boten"\n---\nSchreib{hidden} es. 👩‍💻\n'.encode())["skills"][0]
    assert (found["name"], found["when"], found["text"], found["problems"]) == ("Angebot", "Bei Angeboten", "Schreib es. 👩‍💻", [])


def test_a_zip_with_too_many_entries(monkeypatch):
    monkeypatch.setattr(skill_files, "ZIP_ENTRIES", 2)
    with pytest.raises(SkillFileError):
        read("a.zip", packed({f"{i}.txt": "" for i in range(3)}))


@pytest.mark.parametrize(("name", "expected"), [("Größe & Maß: prüfen!", "groesse-mass-pruefen"), ("日本", "skill"), ("a" * 80, "a" * 64), ("Résumé", "resume")])
def test_names_for_other_apps(name, expected):
    assert slug(name) == expected


@pytest.mark.parametrize("item", [
    {"name": "Protokoll schreiben", "when": 'Wenn "Notizen": kommen\\n # so', "text": "---\nname: kein Kopf\n---\n\n- a\n  - b"},
    {"name": "Meeting minutes", "when": "x", "text": "y"},
    {"name": "GmbH-Brief", "when": "Wenn’s eilt – 😀", "text": "```\ncode\n```"},
])
def test_an_exported_skill_comes_back_the_same(item):
    back = draft(write(item))
    assert {k: back[k] for k in item} == item and back["problems"] == []


# ---- A skill from a chat -----------------------------------------------------------------------
@pytest.mark.parametrize("answer", [
    "---\nname: Protokoll\ndescription: Wenn Notizen kommen.\n---\nErst Beschlüsse.",
    "Hier ist der Skill:\n\n---\nname: Protokoll\ndescription: Wenn Notizen kommen.\n---\nErst Beschlüsse.",
    "```markdown\n---\nname: \"Protokoll\"\ndescription: Wenn Notizen kommen.\n---\nErst Beschlüsse.\n```",
])
def test_what_the_model_wrote_becomes_a_draft(answer):
    assert parse_draft(answer, "Titel") == {"name": "Protokoll", "when": "Wenn Notizen kommen.", "text": "Erst Beschlüsse.", "problems": []}


def test_without_the_form_the_text_is_kept():
    assert parse_draft("Mach es kurz.", "Mein Chat") == {"name": "Mein Chat", "when": "", "text": "Mach es kurz.", "problems": ["when"]}


def test_a_skill_from_a_chat(client, fake_llm):
    cid = client.post("/api/chats", json={}).json()["id"]
    empty = client.post(f"/api/chats/{cid}/skill-draft")
    assert empty.status_code == 409
    send(client, cid, "Schreib ein Protokoll")
    before = client.get(f"/api/chats/{cid}").json()
    fake_llm.script = ["---\nname: Protokoll\ndescription: Wenn Notizen kommen.\n---\n", "Erst Beschlüsse."]
    with client.stream("POST", f"/api/chats/{cid}/skill-draft") as r:
        events = read_sse(r)
    done = next(data for event, data in events if event == "done")
    assert done["skill"]["name"] == "Protokoll" and done["foreign"] is False
    after = client.get(f"/api/chats/{cid}").json()
    assert after["messages"] == before["messages"] and after["updated_at"] == before["updated_at"]
    assert client.get("/api/skills").json()["skills"] == []  # nothing is saved without a click
    # the same system message and history as the answers, so the prompt cache of the chat applies
    assert fake_llm.messages[-1][:-1] == [*fake_llm.messages[-2], {"role": "assistant", "content": before["messages"][-1]["content"]}]
    assert fake_llm.calls[-1]["cache"].key and fake_llm.calls[-1]["cache"].chat_id == cid
    # an ordinary question works afterwards
    assert send(client, cid, "Weiter")[-1][0] == "done"


# ---- Routes and use ----------------------------------------------------------------------------
def test_import_preview_and_export(client):
    r = client.post("/api/skills/import", params={"name": "SKILL.md"}, content=MINUTES.encode())
    assert r.status_code == 200 and r.json()["skills"][0]["name"] == "Meeting minutes" and client.get("/api/skills").json()["skills"] == []
    r = client.post("/api/skills/import", params={"name": "a.pdf"}, content=b"%PDF")
    assert r.status_code == 422 and "SKILL.md" in r.json()["detail"]
    assert client.get("/api/skills/export").status_code == 404
    one, two = skill(client), skill(client, name="Brief & Co")
    r = client.get(f"/api/skills/{one['id']}/export")
    assert r.headers["content-disposition"].endswith(f'"{skill_files.slug(one["name"])}.md"')
    assert draft(r.text)["text"] == one["text"]
    r = client.get("/api/skills/export")
    assert sorted(s["name"] for s in read("skills.zip", r.content)["skills"]) == sorted([one["name"], two["name"]])
    assert client.get("/api/skills/nope/export").status_code == 404


def test_the_use_of_a_skill_is_counted(client, settings, fake_llm):
    item = skill(client)
    path = settings.data_path("skill_usage")
    first = client.get("/api/skills/usage").json()
    assert first["skills"][item["id"]]["last"] is None and first["skills"][item["id"]]["since"] and first["tokens"] > 20
    for temporary in (False, True):
        cid = new_chat(client, temporary=temporary)
        send(client, cid, "Los", skill=item["id"])
        Rounds(fake_llm, [call(item["name"]), "Fertig."])
        send(client, cid, "Noch einmal")
        fake_llm.stream = fake_llm.stream.stream
        used = read_json(path)["skills"][item["id"]]
        assert (used["hand"], used["model"]) == (1, 1) and used["last"]  # the temporary chat does not count
    assert client.post("/api/skills/usage/reset", json={"id": item["id"]}).json()["skills"][item["id"]]["last"] is None
    client.delete(f"/api/skills/{item['id']}")
    assert client.get("/api/skills/usage").json() == {"skills": {}, "tokens": 0} and read_json(path)["skills"] == {}


def test_a_damaged_count_does_not_stop_anything(client, settings):
    item = skill(client)
    write_json(settings.data_path("skill_usage"), {"skills": {item["id"]: {"model": "viele", "last": 7}, "x": []}})
    assert client.get("/api/skills/usage").json()["skills"][item["id"]] == {"model": 0, "hand": 0, "last": None, "since": None}
