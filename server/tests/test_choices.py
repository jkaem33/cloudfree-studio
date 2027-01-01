"""Questions with buttons as text: the cases both the server and the page (choice.test.ts) have to pass."""

import json
import re
import time
from pathlib import Path

import pytest

from studio_server import chat_tool, choices, i18n
from studio_server.chat_context import msg

CASES = json.loads((Path(__file__).parent / "choice_blocks.json").read_text("utf-8"))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_a_question_is_a_list_and_other_json_stays(case):
    assert choices.plain(case["text"], not case.get("own")) == case.get("plain", case["text"])


@pytest.mark.parametrize("text", [
    "```choice\n" + " " * 1_000_000 + "x",
    "```choice\n" * 200_000,
    "```choice\n{\n" * 200_000,
    "{\n" * 500_000,
    "`" * 1_000_000 + " x",
    "```choice\n" + "[" * 1_000_000 + "\n```",
], ids=["spaces", "openings", "openings and braces", "braces", "marks", "depth"])
def test_hostile_text_takes_no_time(text):
    start = time.perf_counter()
    for whole in (f'"options"\n{text}', f'{text}\n"options"'):
        assert choices.plain(whole) == whole
    assert time.perf_counter() - start < 10


@pytest.mark.parametrize("lang", ["en", "de"])
def test_the_instruction_shows_the_block_and_its_example_is_no_question(lang):
    text = msg("context.choice", lang)
    block = re.search(r"^```choice\n.+\n```$", text, re.M)
    assert block and choices.plain(block[0]) == block[0]
    assert len(text) < 750  # it is part of every message to the model
    with i18n.use_lang(lang):
        tool = chat_tool.tool_spec()["function"]["description"]
    assert ("buttons" if lang == "en" else "Auswahlknöpfe") in tool


CHOICE = '\n\n```choice\n{"question": "Was nun?", "options": ["Ein Bild machen", "Mehr dazu"]}\n```'
LONG = "Auf dem Foto stehen drei Berge hinter einem See." * 6


def talk(*texts):
    return [{"role": "assistant" if i % 2 else "user", "content": t} for i, t in enumerate(texts)]


@pytest.mark.parametrize("unwanted,texts", [
    (True, ["Wie viele Berge sind das?", LONG + CHOICE, "Wie hoch ist der linke davon?"]),
    (True, ["Wie viele Berge sind das?", LONG + CHOICE, "Wie hoch ist der linke?", LONG, "Und wie heißt der See?"]),
    (False, ["Wie viele Berge sind das?", LONG, "Wie hoch ist der linke davon?"]),  # the first one may come
    (False, ["Wie viele Berge sind das?", LONG + CHOICE, "mehr dazu"]),  # used
    (False, ["Wie viele Berge sind das?", LONG + CHOICE, "- Ein Bild machen\n- Mehr dazu"]),
    (False, ["Wie viele Berge sind das?", LONG + CHOICE, "das zweite bitte"]),  # answered in other words
    (False, ["Frag mich nacheinander fünf Dinge ab", LONG + CHOICE, "Ich glaube, das war im Jahr 1871"]),
    (False, ["Wie viele Berge sind das?", LONG + CHOICE, "Lass mich bitte zwischen drei Titeln auswählen"]),
    (False, ["How many mountains are there?", LONG + CHOICE, "Now make a quiz about this photo for me"]),
])
def test_buttons_somebody_passed_over_do_not_come_back(unwanted, texts):
    assert choices.unwanted(talk(*texts)) is unwanted
    assert choices.unwanted(talk(*texts), "Ende jede Antwort mit einer Auswahl.") is False


def test_a_question_without_buttons_is_a_sentence():
    assert choices.as_sentence(LONG + CHOICE) == LONG + "\n\nWas nun?"
    assert choices.as_sentence("Gern." + CHOICE) == "Gern.\n\n**Was nun?**\n\n- Ein Bild machen\n- Mehr dazu"  # it is the answer
    assert choices.as_sentence(LONG) == LONG


def test_a_chat_keeps_its_answers_without_unwanted_buttons(client, fake_llm):
    chat = client.post("/api/chats", json={}).json()["id"]
    for question, content in (("Wie viele Berge sind das?", LONG + CHOICE), ("Wie hoch ist der linke davon?", LONG + "\n\nWas nun?")):
        fake_llm.script = [LONG + CHOICE]
        assert client.post(f"/api/chats/{chat}/messages", json={"content": question}).status_code == 200
        assert client.get(f"/api/chats/{chat}").json()["messages"][-1]["content"] == content
