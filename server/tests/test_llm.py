"""Text model service with a generator fake and thinking-block parsing."""

import threading

import pytest

from studio_server.llm import LLMService, ThinkParser, starts_in_thinking

from conftest import FakeLLM


def collect(parser: ThinkParser, chunks):
    out = []
    for c in chunks:
        out.extend(parser.feed(c))
    out.extend(parser.flush())
    merged = []
    for kind, text in out:
        if merged and merged[-1][0] == kind:
            merged[-1] = (kind, merged[-1][1] + text)
        else:
            merged.append((kind, text))
    return merged


def test_think_parser_tags_split_across_chunks():
    p = ThinkParser()
    chunks = ["<th", "ink>\nIch über", "lege.</thi", "nk>\n\nDie Ant", "wort."]
    assert collect(p, chunks) == [("thinking", "Ich überlege."), ("token", "Die Antwort.")]


def test_think_parser_starts_inside_think_block():
    # The Qwen3.6 template ends with "<think>\n" when thinking is on: output starts inside the thinking block
    p = ThinkParser(thinking=True)
    assert collect(p, ["Hmm", ", also", "</think>", "\n\nJa."]) == [("thinking", "Hmm, also"), ("token", "Ja.")]


def test_think_parser_plain_text_and_lookalikes():
    p = ThinkParser()
    assert collect(p, ["a < b", " und <thin", "g>"]) == [("token", "a < b und <thing>")]


@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
@pytest.mark.parametrize(("text", "thinking", "thought", "answer"), [
    ("`<think>` opens the thinking and `</think>` ends it.", False, "", "`<think>` opens the thinking and `</think>` ends it."),
    ("Hm\n</think>\n\nIt ends with </think>, not <think>.</think>", True, "Hm\n", "It ends with </think>, not <think>.</think>"),
    (" \n<think>Hm</think>\n\nx = '<think>a</think>'", False, "Hm", "x = '<think>a</think>'"),
    ("a <thi", False, "", "a <thi"),
])
def test_marks_behind_the_beginning_of_an_answer_are_text(size, text, thinking, thought, answer):
    got = dict(collect(ThinkParser(thinking), [text[i:i + size] for i in range(0, len(text), size)]))
    assert got.get("thinking", "") == thought and got["token"].lstrip() == answer


@pytest.mark.parametrize("size", [1, 3, 1000])
@pytest.mark.parametrize(("text", "thought"), [
    ("It asks about `</think>` and '</think>'.\n</think>\n\nJa.", "It asks about `‹/think>` and '‹/think>'.\n"),
    ("Der Name ist `x`</think>\n\nJa.", "Der Name ist `x`"),  # the end right behind a quote
    ("So</think>Ja.", "So"),
])
def test_an_end_mark_in_quotes_belongs_to_the_thinking(size, text, thought):
    got = collect(ThinkParser(True), [text[i:i + size] for i in range(0, len(text), size)])
    assert got == [("thinking", thought), ("token", "Ja.")]


def test_an_end_mark_the_model_spells_out_ends_nothing():
    p = ThinkParser(True)
    got = [*p.feed("Hm </thi", True), *p.feed("nk> and x = '<think>a</think>'\n", True), *p.feed("Then ", True)]
    assert "".join(text for _, text in got) == "Hm ‹/think> and x = '<think>a‹/think>'\nThen " and {kind for kind, _ in got} == {"thinking"}
    assert collect(p, ["</think>", "\n\n`</think>` ends it."]) == [("token", "`</think>` ends it.")]
    # in a line of its own it is the end of a model that was taught to write it in letters
    p = ThinkParser(True)
    assert p.feed("Hm\n </think>\n\nJa", True) == [("thinking", "Hm\n "), ("token", "Ja")]


def test_a_thinking_whose_end_is_the_last_thing_written_has_ended():
    p = ThinkParser(True)
    assert collect(p, ["Name: `x`", "</think>"]) == [("thinking", "Name: `x`")]


def test_an_answer_that_goes_on_does_not_begin_to_think():
    assert collect(ThinkParser(lstrip=False), ["<think>", " is a mark"]) == [("token", "<think> is a mark")]
    assert collect(ThinkParser(thinking=True, lstrip=False), ["so</think>\n\nJa"]) == [("thinking", "so"), ("token", "Ja")]


def test_starts_in_thinking():
    assert starts_in_thinking("<|im_start|>assistant\n<think>\n")
    assert not starts_in_thinking("<|im_start|>assistant\n<think>\n\n</think>\n\n")


pytestmark = pytest.mark.anyio


async def test_service_states_and_stats():
    fake = FakeLLM()
    states = []
    svc = LLMService(fake, on_change=lambda: states.append(svc.state))
    assert svc.state == "unloaded"
    assert await svc.ensure_loaded() is True
    assert await svc.ensure_loaded() is False
    fake.script = ["Denke", "</think>", "\n\nAntwort"]
    events = [e async for e in svc.generate([{"role": "user", "content": "x"}], True, threading.Event())]
    assert events[0] == ("thinking", "Denke")
    assert events[1] == ("token", "Antwort")
    kind, stats = events[-1]
    assert kind == "stats"
    assert stats["tokens"] == 3 and stats["tokens_per_second"] == 50.0
    assert stats["finish_reason"] == "stop"
    # The thinking time is stored so that "Thought process · n s" is still right after reloading
    assert isinstance(stats["thinking_seconds"], float) and stats["thinking_seconds"] >= 0
    fake.script = ["Nur Antwort"]
    events = [e async for e in svc.generate([{"role": "user", "content": "x"}], False, threading.Event())]
    assert "thinking_seconds" not in events[-1][1]
    assert await svc.unload() is True
    assert states == ["loading", "ready", "generating", "ready", "generating", "ready", "unloaded"]
    svc.shutdown()


async def test_service_stop_after_next_token():
    fake = FakeLLM()
    fake.script = [f"t{i} " for i in range(50)]
    svc = LLMService(fake)
    await svc.ensure_loaded()
    stop = threading.Event()
    tokens = []
    async for kind, data in svc.generate([{"role": "user", "content": "x"}], False, stop):
        if kind == "token":
            tokens.append(data)
            stop.set()
        if kind == "stats":
            assert data["finish_reason"] == "stopped"
    assert len("".join(tokens).split()) <= 3
    assert svc.state == "ready"
    svc.shutdown()


async def test_failed_load_returns_to_unloaded():
    fake = FakeLLM()
    fake.fail_load = FileNotFoundError("fehlt")
    svc = LLMService(fake)
    with pytest.raises(FileNotFoundError):
        await svc.ensure_loaded()
    assert svc.state == "unloaded"
    svc.shutdown()
