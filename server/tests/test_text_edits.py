"""Search/replace blocks: the cases both the server and the interface (editBlocks.test.ts) have to pass."""

import json
import random
import time
from pathlib import Path

import pytest

from studio_server.text_edits import EditError, LineDiff, apply_blocks, leave_out, lines_of, parse_blocks, parse_content

CASES = json.loads((Path(__file__).parent / "edit_blocks.json").read_text("utf-8"))


@pytest.mark.parametrize("case", CASES["blocks"], ids=lambda c: c["name"])
def test_blocks(case):
    if "error" in case:
        with pytest.raises(EditError) as error:
            apply_blocks(case["text"], parse_blocks(case["answer"]))
        assert case["error"] in str(error.value)
    elif case["result"] is None:
        assert parse_blocks(case["answer"]) == []
    else:
        assert apply_blocks(case["text"], parse_blocks(case["answer"])) == case["result"]


@pytest.mark.parametrize("case", CASES["leave_out"], ids=lambda c: str(c["places"]))
def test_leave_out(case):
    if case["result"] is None:
        with pytest.raises(ValueError):
            leave_out(case["before"], case["after"], case["places"])
    else:
        assert leave_out(case["before"], case["after"], case["places"]) == case["result"]


@pytest.mark.parametrize("case", CASES["lines"], ids=lambda c: ascii(c["text"]))
def test_only_a_line_feed_ends_a_line(case):
    """The page counts the changed places, and these numbers are used here."""
    assert len(lines_of(case["text"])) == case["count"]


def test_contents_of_a_new_file():
    assert parse_content("<<<<<<< CONTENT\na\n\nb\n>>>>>>> END") == "a\n\nb\n"
    assert parse_content("Here:\n<<<<<<< CONTENT\n>>>>>>> END\n") == ""
    assert parse_content("```html\n<p>\n```") == "<p>\n"
    assert parse_content("Just words") is None
    with pytest.raises(EditError):
        parse_content("<<<<<<< CONTENT\ncut off")
    assert parse_content("\n~~~~ text\na\n\n  ~~~~ \n") == "a\n\n" and parse_content("```\n```") == "\n"
    assert parse_content("```\na\n``") is None and parse_content("```\na\n~~~") is None and parse_content("``````") is None


def test_a_long_run_of_spaces_takes_no_time():
    began = time.monotonic()
    assert parse_content("```\na" + " " * 1_000_000 + "\nb") is None
    assert parse_content("```\na" + " " * 1_000_000 + "b\n```") is not None
    assert time.monotonic() - began < 5


def test_differences_of_lines():
    dice = random.Random(3)
    for _ in range(500):
        old, new = ([dice.choice("abcd") for _ in range(dice.randrange(15))] for _ in range(2))
        diff, at, built = LineDiff(old, new), 0, []
        for kind, a, a2, b, b2 in diff.get_opcodes():
            assert a == at and b == len(built) and (kind == "equal") == (old[a:a2] == new[b:b2])
            at, built = a2, built + new[b:b2]
        assert at == len(old) and built == new and not diff.rough


@pytest.mark.parametrize("old,rough", [
    (["x"] * 600_000, False), ([str(n % 101) for n in range(600_000)], False), ([str(n) for n in range(600_000)], True)])
def test_a_comparison_has_a_limit(old, rough):
    """Many equal lines and texts without anything in common: difflib alone would need hours."""
    began = time.monotonic()
    new = [f"new {n}" for n in range(len(old))] if rough else ["first", *old[1:-1], "last"]
    diff = LineDiff(old, new)
    assert diff.rough is rough and time.monotonic() - began < 15
    if not rough:
        assert sum(block.size for block in diff.get_matching_blocks()) >= len(old) - 2
