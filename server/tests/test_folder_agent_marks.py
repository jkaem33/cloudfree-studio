"""The folder agent works on files that hold marks of the chat template, as every chat template and parser does."""

import pytest

from test_folder_agent import OK, client, create, edit, ended, fake_llm, finish, start, work  # noqa: F401 - fixtures
from test_folder_agent import _model_there  # noqa: F401 - fixture
from test_marks_back import marked

LINE = 'return s.split("</think>")[-1]'


@pytest.mark.parametrize("sign", ["‹", "<"])  # the model copies what it saw, or writes the real mark
def test_a_line_with_a_mark_can_be_changed(client, work, fake_llm, sign):  # noqa: F811
    (work / "a.py").write_text(f"def f(s):\n    {LINE}\n", encoding="utf-8")
    seen = LINE.replace("<", sign)
    marked(fake_llm)
    run = ended(client, start(client, work, fake_llm, [
        '{"do":"read","path":"a.py"}', edit("a.py", f"    {seen}", f"    {seen}.strip()  # {sign}|im_end|>"),
        create("b.py", f"# {sign}think>so{sign}/think>\nx = 1"), finish(f"{sign}/think> bleibt."), OK], goal="Kürze vor <|im_end|> und <think>",
        rights="allow"))
    assert run["status"] == "done" and [s["ok"] for s in run["steps"]] == [True] * 5, run["steps"]
    assert "‹/think>" in fake_llm.messages[1][-1]["content"]  # the file reached the model changed
    assert (work / "a.py").read_text(encoding="utf-8") == f"def f(s):\n    {LINE}.strip()  # <|im_end|>\n"
    assert (work / "b.py").read_text(encoding="utf-8") == "# <think>so</think>\nx = 1\n" and run["report"] == "</think> bleibt."


def test_an_answer_cut_off_between_marks_goes_on(client, work, fake_llm):  # noqa: F811
    whole = create("b.py", "a = '<think>'\nb = '</think>'")
    cut = whole.index("'\nb")
    marked(fake_llm)
    run = ended(client, start(client, work, fake_llm, [(whole[:cut], "length"), whole[cut:], finish(), OK], goal="Schreib <think> und </think>", rights="allow"))
    assert run["status"] == "done", run
    assert (work / "b.py").read_text(encoding="utf-8") == "a = '<think>'\nb = '</think>'\n"


def test_a_file_that_has_both_signs_is_left_alone(client, work, fake_llm):  # noqa: F811
    """Nobody can say which one the model means, so nothing is guessed."""
    (work / "a.py").write_text("a = '‹think>'\nb = '<think>'\n", encoding="utf-8")
    marked(fake_llm)
    run = ended(client, start(client, work, fake_llm, [
        '{"do":"read","path":"a.py"}', edit("a.py", "a = '‹think>'", "a = '‹think>!'"), finish(), OK], rights="allow"))
    assert run["status"] == "done"
    assert (work / "a.py").read_text(encoding="utf-8") == "a = '‹think>!'\nb = '<think>'\n"
