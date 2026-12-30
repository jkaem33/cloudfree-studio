"""Search/replace blocks: the cases both the server and the interface (editBlocks.test.ts) have to pass."""

import json
from pathlib import Path

import pytest

from studio_server.text_edits import EditError, apply_blocks, leave_out, parse_blocks, parse_content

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


def test_contents_of_a_new_file():
    assert parse_content("<<<<<<< CONTENT\na\n\nb\n>>>>>>> END") == "a\n\nb\n"
    assert parse_content("Here:\n<<<<<<< CONTENT\n>>>>>>> END\n") == ""
    assert parse_content("```html\n<p>\n```") == "<p>\n"
    assert parse_content("Just words") is None
    with pytest.raises(EditError):
        parse_content("<<<<<<< CONTENT\ncut off")
