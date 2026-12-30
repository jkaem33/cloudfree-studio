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
