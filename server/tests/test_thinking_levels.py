"""Thinking levels: off, short (`thinking_budget`) and full.

First what a chat stores and asks the model for, then the two requests to llama-server (fake), then
`MlxBackend` with the tiny random model of test_prompt_marks.py (only on a Mac with Apple silicon)."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import fake_mlx_vlm, read_sse
from fake_llama_server import SPECIAL as FAKE_SPECIAL
from studio_server import skills
from studio_server.assistant import AssistantError, _join_stats
from studio_server.documents import estimate_tokens
from studio_server.llm import (
    CONTEXT_LIMIT,
    MAX_TOKENS,
    MAX_TOKENS_THINKING,
    PRESENCE_CONTEXT,
    THINKING_BUDGET_SHORT,
    THINKING_CLOSING,
    THINKING_CLOSING_TOKENS,
    CacheUse,
    Chunk,
    LLMService,
    MlxBackend,
    ThinkingBudget,
    ThinkingFirst,
    max_tokens_for,
    names_of,
    sampling_for,
    unplanned_tools,
)
from test_llamacpp import configure, make_model, read_log
from test_llamacpp import setup as fake_llama  # noqa: F401
from test_prompt_marks import SPECIAL, SYSTEM, Letters, backend, held, tiny, user  # noqa: F401

SHORT_LIMIT = MAX_TOKENS + THINKING_BUDGET_SHORT + THINKING_CLOSING_TOKENS
END = SPECIAL["</think>"]


def stream(client, path, body=None):
    with client.stream("POST", path, json=body or {}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def new_chat(client):
    return client.post("/api/chats").json()["id"]


def ask(client, chat, **body):
    return stream(client, f"/api/chats/{chat}/messages", {"content": "Hallo", **body})[-1][1]


def messages(client, chat):
    return client.get(f"/api/chats/{chat}").json()["messages"]


@pytest.fixture
def limited(fake_llm):
    fake_llm.limits_thinking = lambda: True
    fake_llm.script = ["Plan", "</think>", "Antwort"]
    return fake_llm


def level_of(fake):
    """What the model was last asked for."""
    call = fake.calls[-1]
    if call["prompt"].endswith("</think>\n\n"):
        return "off"
    budget = call.get("thinking_budget")
    assert (budget, call["max_tokens"]) in ((None, MAX_TOKENS_THINKING), (THINKING_BUDGET_SHORT, SHORT_LIMIT))
    return "short" if budget else "full"


# ---- Chats ----------------------------------------------------------------------------------
def test_the_level_sets_budget_and_room():
    assert [max_tokens_for(level) for level in ("off", "short", "full")] == [MAX_TOKENS, SHORT_LIMIT, MAX_TOKENS_THINKING]


@pytest.mark.parametrize(("body", "level"), [
    ({}, "off"), ({"thinking": False}, "off"), ({"thinking": True}, "full"),
    ({"thinking_level": "short"}, "short"), ({"thinking": True, "thinking_level": "short"}, "short"),
    ({"thinking": True, "thinking_level": "off"}, "off"), ({"thinking": False, "thinking_level": "full"}, "full"),
])
def test_the_level_wins_over_the_switch(client, limited, body, level):
    chat = new_chat(client)
    done = ask(client, chat, **body)
    assert level_of(limited) == level
    question = messages(client, chat)[0]
    assert (question["thinking_requested"], question["thinking_level"]) == (level != "off", level)
    assert "thinking_unlimited" not in done["stats"] and "thinking_cut" not in done["stats"]


def test_an_unknown_level_is_refused(client, limited):
    chat = new_chat(client)
    ask(client, chat)
    last = messages(client, chat)[0]["id"]
    for path in ("messages", "regenerate", f"messages/{last}/edit"):
        r = client.post(f"/api/chats/{chat}/{path}", json={"content": "x", "thinking_level": "medium"})
        assert r.status_code == 422, path


def test_regenerate_and_edit_keep_the_level(client, limited):
    chat = new_chat(client)
    ask(client, chat, thinking=True, thinking_level="short")
    question = messages(client, chat)[0]["id"]
    edit = f"/api/chats/{chat}/messages/{question}/edit"
    for body, level in (({}, "short"), ({"thinking": True}, "full"), ({"thinking": False}, "off"),
                        ({"thinking": False, "thinking_level": "short"}, "short")):
        stream(client, f"/api/chats/{chat}/regenerate", body)
        assert level_of(limited) == level
    stream(client, edit, {"content": "Neu"})
    assert level_of(limited) == "short"
    # the plain switch of an older page replaces the stored level
    stream(client, edit, {"content": "Neu", "thinking": True})
    assert level_of(limited) == "full" and messages(client, chat)[0]["thinking_level"] == "full"


@pytest.mark.parametrize(("requested", "level"), [(True, "full"), (False, "off")])
def test_chats_from_before_the_levels(client, limited, requested, level):
    chat = new_chat(client)
    store = client.app.state.studio.chats
    store.append(chat, {"role": "user", "content": "Alt", "thinking_requested": requested})
    store.append(chat, {"role": "assistant", "content": "Ja"})
    stream(client, f"/api/chats/{chat}/regenerate")
    assert level_of(limited) == level
    question = messages(client, chat)[0]
    stream(client, f"/api/chats/{chat}/messages/{question['id']}/edit", {"content": "Neu"})
    assert level_of(limited) == level


@pytest.mark.parametrize(("thought", "answer", "budget"), [("Erst", "", THINKING_BUDGET_SHORT), ("Erst", "Dann", None)])
def test_continue_limits_only_thinking_that_is_still_open(client, limited, thought, answer, budget):
    chat = new_chat(client)
    store = client.app.state.studio.chats
    store.append(chat, {"role": "user", "content": "Alt", "thinking_requested": True, "thinking_level": "short"})
    store.append(chat, {"role": "assistant", "content": answer, "thinking": thought,
                        "stats": {"finish_reason": "length", "thinking_cut": True}})
    if answer:
        limited.script = [" weiter"]
    done = stream(client, f"/api/chats/{chat}/continue")[-1][1]
    assert limited.calls[-1].get("thinking_budget") == budget and limited.calls[-1]["max_tokens"] == SHORT_LIMIT
    # the thinking above the answer is still the one that was cut
    assert done["message"]["stats"]["thinking_cut"] is True and "thinking_unlimited" not in done["message"]["stats"]


def test_a_model_that_cannot_be_limited_thinks_in_full_and_says_so(client, limited):
    for limits in (lambda: False, None):
        limited.limits_thinking = limits
        chat = new_chat(client)
        done = ask(client, chat, thinking_level="short")
        assert "thinking_budget" not in limited.calls[-1] and limited.calls[-1]["max_tokens"] == MAX_TOKENS_THINKING
        assert done["stats"]["thinking_unlimited"] is True
        assert messages(client, chat)[1]["stats"]["thinking_unlimited"] is True


def test_short_leaves_more_room_for_documents_than_full(client, limited):
    text = "x" * 1000
    while estimate_tokens(len(text)) < CONTEXT_LIMIT - MAX_TOKENS_THINKING:
        text += "x" * 1000
    assistant = client.app.state.studio.assistant

    def fits(level):
        question = {"content": "Was steht da?", "documents": [{"id": "d", "name": "a.txt", "pages": [{"n": 1, "text": text}]}]}
        try:
            assistant._check_room({"messages": []}, [], question, level)
        except AssistantError:
            return False
        return True

    assert fits("off") and fits("short") and not fits("full")


@pytest.mark.anyio
async def test_the_budget_is_at_most_half_the_limit_and_the_cut_is_reported(fake_llm):
    calls = []

    def written(prompt, limit, **opts):
        calls.append(opts)
        yield Chunk("Plan", tokens=1)
        yield Chunk("\n</think>\n\nJa", tokens=2, finish_reason="stop", thinking_cut=True)

    fake_llm.stream, fake_llm.limits_thinking = written, lambda: True
    svc = LLMService(fake_llm)
    events = [e async for e in svc.generate([user("x")], True, threading.Event(), max_tokens=100, level="short")]
    assert calls[-1]["thinking_budget"] == 50
    assert events[-1][1]["thinking_cut"] is True and [e[0] for e in events] == ["thinking", "thinking", "token", "stats"]
    _ = [e async for e in svc.generate([user("x")], True, threading.Event(), max_tokens=100)]
    assert "thinking_budget" not in calls[-1]
    svc.shutdown()


requires_posix_fake = pytest.mark.skipif(sys.platform == "win32", reason="fake server is installed with a #! line")


def test_a_cut_in_any_round_of_an_answer_counts():
    cut, free = {"tokens": 3, "thinking_cut": True}, {"tokens": 4}
    assert _join_stats(cut, free) == _join_stats(free, cut) == {"tokens": 7, "thinking_cut": True}


# ---- llama.cpp: two requests ----------------------------------------------------------------
def completions(log_path):
    return [e["body"] for e in read_log(log_path) if e.get("path") == "/completion"]


PROMPT = "<|im_start|>user\nx<|im_end|>\n<|im_start|>assistant\n<think>\n"


@requires_posix_fake
def test_without_a_budget_the_request_is_the_same_as_before(fake_llama):  # noqa: F811
    make, _exe, log_path = fake_llama
    b = make()
    b.load()
    list(b.stream(PROMPT, 40, sampling=sampling_for("normal", True)))
    [body] = completions(log_path)
    assert json.dumps(body) == json.dumps({
        "prompt": PROMPT, "n_predict": 40, "stream": True, "cache_prompt": True, "temperature": 1.0, "top_p": 0.95,
        "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5, "repeat_last_n": PRESENCE_CONTEXT, "repeat_penalty": 1.0,
        "timings_per_token": True,
    })


@requires_posix_fake
def test_the_second_request_goes_on_behind_the_closing_text(fake_llama):  # noqa: F811
    make, exe, log_path = fake_llama
    configure(exe, log=str(log_path), scripts=[["Ich ", "denke ", "noch ", "lange"], ["Die ", "Antwort"]])
    b = make()
    b.load()
    chunks = list(b.stream(PROMPT, 100, thinking_budget=3))
    assert "".join(c.text for c in chunks) == "Ich denke noch " + THINKING_CLOSING + "Die Antwort"
    first, second = completions(log_path)
    assert (first["prompt"], first["n_predict"], first["return_tokens"]) == (PROMPT, 3, True)
    assert second["prompt"] == [PROMPT, 101, 102, 103, THINKING_CLOSING]
    assert second["n_predict"] == 100 - 3 - THINKING_CLOSING_TOKENS and "return_tokens" not in second
    end = chunks[-1]
    assert (end.tokens, end.finish_reason, end.thinking_cut) == (5, "stop", True)
    assert [c.finish_reason for c in chunks[:-1]] == [None] * (len(chunks) - 1)
    assert end.prompt_tokens == len(PROMPT) // 4 < end.context_tokens


@requires_posix_fake
@pytest.mark.parametrize("script", [["Kurz", "</think>", "\n\nJa"], ["Kurz", "</think>"]])
def test_an_answer_that_ends_within_the_budget_takes_one_request(fake_llama, script):  # noqa: F811
    make, exe, log_path = fake_llama
    configure(exe, log=str(log_path), script=script)
    b = make()
    b.load()
    chunks = list(b.stream(PROMPT, 100, thinking_budget=3))
    assert "".join(c.text for c in chunks) == "".join(script) and chunks[-1].finish_reason == "stop"
    assert len(completions(log_path)) == 1 and not chunks[-1].thinking_cut


@requires_posix_fake
def test_thinking_that_ended_in_time_gets_no_closing_text(fake_llama):  # noqa: F811
    make, exe, log_path = fake_llama
    # the end of the thinking is the last token of the budget
    configure(exe, log=str(log_path), scripts=[["Kurz ", "nach", "</think>", "x"], ["Die ", "Antwort"]])
    b = make()
    b.load()
    chunks = list(b.stream(PROMPT, 100, thinking_budget=3))
    assert "".join(c.text for c in chunks) == "Kurz nach</think>Die Antwort"
    second = completions(log_path)[1]
    assert second["prompt"] == [PROMPT, 101, 102, FAKE_SPECIAL["</think>"]] and second["n_predict"] == 97
    assert not any(c.thinking_cut for c in chunks)


@requires_posix_fake
@pytest.mark.parametrize(("thought", "names", "blocked"), [
    (["Ich ", "rechne "], ["bild_erzeugen"], True),
    (["Also ", "bild_erzeugen "], ["bild_erzeugen"], False),  # the picture was planned
    (["Ich ", "rechne "], [], False),
])
def test_after_a_cut_no_tool_call_that_was_not_planned(fake_llama, thought, names, blocked):  # noqa: F811
    make, exe, log_path = fake_llama
    configure(exe, log=str(log_path), scripts=[[*thought, "x"], ["Ja"]])
    b = make()
    b.load()
    list(b.stream(PROMPT, 100, thinking_budget=2, tool_names=names))
    first, second = completions(log_path)
    assert "logit_bias" not in first
    assert second.get("logit_bias") == ([[FAKE_SPECIAL["<tool_call>"], False]] if blocked else None)


@requires_posix_fake
def test_an_error_while_asking_for_the_token_does_not_end_the_answer(fake_llama, monkeypatch):  # noqa: F811
    make, exe, log_path = fake_llama
    configure(exe, log=str(log_path), scripts=[["Ich ", "rechne ", "x"], ["Ja"]])
    b = make()
    b.load()

    def gone(*_, **__):
        raise httpx.ReadError("gone")

    monkeypatch.setattr(b._require(), "post", gone)
    out = list(b.stream(PROMPT, 100, thinking_budget=2, tool_names=["bild_erzeugen"]))
    assert "".join(c.text for c in out).endswith("Ja")
    assert "logit_bias" not in completions(log_path)[1]


def test_a_skill_named_in_the_thinking_is_planned():
    names = names_of([skills.tool_spec([{"name": "Rechnungen", "when": "x"}])])
    assert names == [skills.TOOL_NAME, "Rechnungen"]
    assert not unplanned_tools("Ich lade zuerst Rechnungen.", names) and unplanned_tools("Ich rechne.", names)


@requires_posix_fake
def test_missing_ids_send_the_text_back(fake_llama):  # noqa: F811
    make, exe, log_path = fake_llama
    configure(exe, log=str(log_path), lost_ids=1, scripts=[["漢", "字", "x", "y"], ["Ja"]])
    b = make()
    b.load()
    chunks = list(b.stream(PROMPT, 100, thinking_budget=3))
    assert completions(log_path)[1]["prompt"] == PROMPT + "漢字x" + THINKING_CLOSING
    assert "".join(c.text for c in chunks) == "漢字x" + THINKING_CLOSING + "Ja"


@requires_posix_fake
def test_with_pictures_the_second_request_carries_them_again(fake_llama, tmp_path):  # noqa: F811
    make, exe, log_path = fake_llama
    configure(exe, log=str(log_path), scripts=[["Ich ", "sehe ", "<__media__>", "x"], ["Ja"]])
    b = make(model_path=make_model(tmp_path / "v", mmproj=True))
    b.load(vision=True)
    (tmp_path / "a.png").write_bytes(b"picture")
    chunks = list(b.stream("<__media__>\n" + PROMPT, 100, thinking_budget=3, images=[str(tmp_path / "a.png")]))
    first, second = completions(log_path)
    assert second["prompt"]["multimodal_data"] == first["prompt"]["multimodal_data"] and len(first["prompt"]["multimodal_data"]) == 1
    assert second["prompt"]["prompt_string"] == "<__media__>\n" + PROMPT + "Ich sehe <media>" + THINKING_CLOSING
    assert chunks[-1].text == "" and chunks[-1].thinking_cut


@requires_posix_fake
def test_stop_or_a_full_context_at_the_budget_sends_no_second_request(fake_llama):  # noqa: F811
    make, exe, log_path = fake_llama
    configure(exe, log=str(log_path), script=["a", "b", "c", "d"])
    b = make()
    b.load()
    stop = threading.Event()
    got = []
    for chunk in b.stream(PROMPT, 100, thinking_budget=3, stop=stop):
        got.append(chunk.text)
        if len(got) == 3:
            stop.set()
    assert got == ["a", "b", "c"] and len(completions(log_path)) == 1
    b.ctx_size = len(PROMPT) // 4 + 3 + THINKING_CLOSING_TOKENS
    chunks = list(b.stream(PROMPT, 100, thinking_budget=3))
    assert chunks[-1].finish_reason == "length" and not chunks[-1].thinking_cut and len(completions(log_path)) == 2


@requires_posix_fake
def test_a_thinking_that_only_quotes_its_end_is_still_cut(fake_llama):  # noqa: F811
    make, exe, log_path = fake_llama
    configure(exe, log=str(log_path), script=["Das `", "</think>", "` hier", "Ja"])
    b = make()
    b.load()
    chunks = list(b.stream(PROMPT, 100, thinking_budget=3))
    assert THINKING_CLOSING in [c.text for c in chunks] and chunks[-1].thinking_cut and len(completions(log_path)) == 2


# ---- llama-server: the model ends its turn before it answered ----------------------------------------------
@requires_posix_fake
@pytest.mark.parametrize("turn_id", [False, True])
@pytest.mark.parametrize("budget", [None, 10])
def test_a_turn_that_ends_inside_the_thinking_goes_on_with_the_answer(fake_llama, budget, turn_id):  # noqa: F811
    make, exe, log_path = fake_llama
    configure(exe, log=str(log_path), turn_id=turn_id, scripts=[["Ich ", "weiß ", "es"], ["Die ", "Antwort"]])
    b = make()
    b.load()
    chunks = list(b.stream(PROMPT, 100, in_thinking=True, thinking_budget=budget, tool_names=["bild_erzeugen"]))
    assert "".join(c.text for c in chunks) == "Ich weiß es\n</think>\n\nDie Antwort"
    assert [c.finish_reason for c in chunks] == [None] * (len(chunks) - 1) + ["stop"]
    assert not any(c.thinking_cut for c in chunks) and chunks[-1].tokens == (7 if turn_id else 5)
    first, second = completions(log_path)
    assert first["n_predict"] == (budget or 100)
    assert second["prompt"] == [PROMPT, 101, 102, 103, "\n</think>\n\n"] and "logit_bias" not in second
    assert second["n_predict"] == 100 - (4 if turn_id else 3) - THINKING_CLOSING_TOKENS


@requires_posix_fake
def test_only_one_more_try_and_none_after_a_stop_or_an_answer(fake_llama):  # noqa: F811
    make, exe, log_path = fake_llama
    b = make()
    b.load()
    stop = threading.Event()

    def asked(**more):
        before = len(completions(log_path))
        chunks = []
        for chunk in b.stream(PROMPT, 100, in_thinking=True, stop=stop, **more):
            chunks.append(chunk)
            if more:
                stop.set()
        return "".join(c.text for c in chunks), chunks[-1].finish_reason, len(completions(log_path)) - before

    configure(exe, log=str(log_path), scripts=[["Ich ", "weiß "]])
    assert asked() == ("Ich weiß \n</think>\n\nIch weiß ", "stop", 2)
    configure(exe, log=str(log_path), scripts=[["Ich ", "</think>", "\n\nJa"]])
    assert asked() == ("Ich </think>\n\nJa", "stop", 1)
    configure(exe, log=str(log_path), scripts=[["Ich ", "</think>"]])
    assert asked() == ("Ich </think>", "stop", 1)
    configure(exe, log=str(log_path), scripts=[["Ich "] * 100])  # no room left
    assert asked()[1:] == ("stop", 1)
    configure(exe, log=str(log_path), scripts=[["Ich "] * 101])
    assert asked()[1:] == ("length", 1)
    configure(exe, log=str(log_path), scripts=[["Ich ", "weiß "]])
    assert asked(tool_names=["stops"])[1:] == (None, 1)


@requires_posix_fake
@pytest.mark.anyio
async def test_a_gguf_model_ends_its_thinking_with_the_token_not_with_letters(fake_llama):  # noqa: F811
    make, exe, log_path = fake_llama
    written = ["Der Code sucht ", "</", "think", ">", " und liest weiter.", "</think>", "\n\n", "So: ", "</", "think", ">"]
    b = make()
    svc = LLMService(b)
    await svc.ensure_loaded()

    async def answer(**more):
        got = {"thinking": "", "token": ""}
        async for kind, value in svc.generate([user("x")], True, threading.Event(), **more):
            if kind != "stats":
                got[kind] += value
        return got

    right = {"thinking": "Der Code sucht ‹/think> und liest weiter.", "token": "So: </think>"}
    configure(exe, log=str(log_path), scripts=[written])
    assert await answer() == right and await answer(level="short") == right
    configure(exe, log=str(log_path), lost_ids=20, scripts=[["Kurz ", "</think>", "Ja"]])  # a server that does not tell
    assert await answer() == {"thinking": "Kurz ", "token": "Ja"}
    configure(exe, log=str(log_path), scripts=[["Ich ", "weiß "]])
    assert await answer() == {"thinking": "Ich weiß \n", "token": "Ich weiß "}
    assert len([e for e in read_log(log_path) if e.get("path") == "/tokenize"]) == 1
    svc.shutdown()


# ---- MLX: which end is real -----------------------------------------------------------------
@pytest.mark.anyio
@pytest.mark.parametrize("images", [None, ["a.png"]])
async def test_only_the_token_ends_the_thinking(monkeypatch, images):
    written = [("Der Code: x = '", 5), ("</", 6), ("think", 7), (">", 8), ("'.\n", 9), ("</think>", END), ("\n\n", 10), ("So: </think>", 11)]

    def generate(*_, **__):
        for n, (text, token) in enumerate(written, 1):
            yield SimpleNamespace(text=text, token=token, generation_tokens=n, generation_tps=1.0, prompt_tokens=3,
                                  finish_reason="stop" if n == len(written) else None)

    for name, module in {
        "mlx_lm": SimpleNamespace(stream_generate=generate),
        "mlx_lm.sample_utils": SimpleNamespace(make_sampler=lambda **_: None, make_logits_processors=lambda **_: []),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    fake_mlx_vlm(monkeypatch, generate)
    b = MlxBackend(Path("model"))
    b.tokenizer, b.model, b.mode = Letters(), SimpleNamespace(language_model=None), "vision" if images else "text"
    b.processor = object()
    open_ = [c.thinking_open for c in b.stream("x", 50, images=images)]
    assert open_ == [True] * 5 + [False] * 3
    monkeypatch.setattr(b, "render_prompt", lambda *_, **__: PROMPT)
    monkeypatch.setattr(b, "load", lambda *_, **__: None)
    svc = LLMService(b)
    got = {"thinking": "", "token": ""}
    async for kind, value in svc.generate([user("x")], True, threading.Event(), images=images):
        if kind != "stats":
            got[kind] += value
    svc.shutdown()
    assert got == {"thinking": "Der Code: x = '‹/think>'.\n", "token": "So: </think>"}


# ---- MLX: a model that ends its turn inside the thinking -----------------------------------------------------
def test_who_wants_to_end_the_turn_ends_the_thinking():
    mx = pytest.importorskip("mlx.core", reason="MLX exists only on macOS arm64")

    first = ThinkingFirst(END, [990, 991])
    prompt = [END, 7, 7]  # an end in the prompt belongs to an earlier answer
    wish = mx.zeros((1, 1000)).at[0, 990].add(20.0)

    def after(*written):
        return first(mx.array([*prompt, *written]), wish)

    for written in ((), (5,), (5, 6)):
        now = after(*written)
        assert now.dtype == wish.dtype and mx.argmax(now).item() == END
        assert mx.isinf(now).sum().item() == 2 and mx.isinf(now[0, 990:992]).all().item()
        assert abs(now[0, END].item() - 20.0) < 1e-3 and now[0, 5].item() == 0
    assert mx.array_equal(after(5, END), wish).item() and mx.array_equal(after(5, END, 6), wish).item()


def test_only_an_open_thinking_is_ended(backend, monkeypatch):  # noqa: F811
    assert backend._thinking_first(False) is None
    first = backend._thinking_first(True)
    assert first.end == END and SPECIAL["<|im_end|>"] in first.turn and END not in first.turn
    monkeypatch.delitem(SPECIAL, "</think>")
    assert backend._thinking_first(True) is None


@pytest.mark.parametrize("ends", [SPECIAL["<|im_end|>"], 77, {77}, [77, 78], None])
def test_image_mode_names_the_end_of_a_turn_as_one_number(ends):
    """A tokenizer of transformers makes `eos_token_ids` out of `eos_token`: a single number."""
    b = MlxBackend(Path("model"))
    b.tokenizer, b.mode = Letters(), "vision"
    b.tokenizer.eos_token_ids = ends
    named = {ends} if isinstance(ends, int) else set(ends or ())
    assert set(b._thinking_first(True).turn) == {SPECIAL["<|im_end|>"], *named}


@pytest.mark.anyio
@pytest.mark.parametrize("level", ["full", "short"])
async def test_an_mlx_model_that_stops_in_its_thinking_still_answers(backend, monkeypatch, level):  # noqa: F811
    """The 4th token would end the turn. After that the model writes on, and ends its turn after 5 more."""
    import mlx.core as mx
    from mlx_lm import sample_utils

    turn = SPECIAL["<|im_end|>"]

    def make(**_):
        start = None

        def process(tokens, logits):
            nonlocal start
            start = tokens.size if start is None else start
            ids, n = mx.arange(logits.shape[-1]), tokens.size - start
            if n in (3, 9):
                return mx.where(ids == turn, 0.0, -50.0).astype(logits.dtype)[None]
            return mx.where(ids >= 990, -mx.inf, logits)

        return [process]

    monkeypatch.setattr(sample_utils, "make_logits_processors", make)
    mx.random.seed(3)
    svc = LLMService(backend)
    await svc.ensure_loaded()
    got = {"thinking": "", "token": ""}
    async for kind, value in svc.generate([user("x")], True, threading.Event(), level=level, cache=CacheUse("c1", "k0", "x", True)):
        if kind == "stats":
            assert value["finish_reason"] == "stop" and "thinking_cut" not in value
        else:
            got[kind] += value
    svc.shutdown()
    assert len(got["thinking"]) == 3 and got["token"]


# ---- MLX: the logits processor --------------------------------------------------------------
CLOSING = Letters().encode(THINKING_CLOSING)


def write(b, budget, limit=160, *, cache=None, question="Eins", seed=3, thinking=True):
    """One answer: (token ids, last chunk). TinyBackend would end it after 12 tokens."""
    import mlx.core as mx

    mx.random.seed(seed)
    prompt = b.render_prompt([{"role": "system", "content": SYSTEM}, *([user(question)] if isinstance(question, str) else question)], thinking)
    chunks = list(MlxBackend.stream(b, prompt, limit, sampling=sampling_for("normal", True), cache=cache, thinking_budget=budget))
    return Letters().encode("".join(c.text for c in chunks)), chunks[-1]


@pytest.fixture
def ends_at(monkeypatch):
    """The model ends its thinking as its n-th token (counted from 0), and never by itself."""
    def arrange(at):
        import mlx.core as mx
        from mlx_lm import sample_utils

        def make(**_):
            start = None

            def process(tokens, logits):
                nonlocal start
                start = tokens.size if start is None else start
                ids = mx.arange(logits.shape[-1])
                if tokens.size - start == at:
                    return mx.where(ids == END, 0.0, -mx.inf).astype(logits.dtype)[None]
                return mx.where(ids >= 990, -mx.inf, logits)

            return [process]

        monkeypatch.setattr(sample_utils, "make_logits_processors", make)

    return arrange


@pytest.mark.parametrize("budget", [0, 1, 20])
def test_the_closing_text_comes_exactly_at_the_budget(backend, ends_at, budget):  # noqa: F811
    ends_at(None)
    free, last = write(backend, None)
    out, end = write(backend, budget)
    assert len(free) == len(out) == end.tokens == 160 and not last.thinking_cut
    assert out[:budget] == free[:budget]
    assert out[budget : budget + len(CLOSING)] == CLOSING and end.thinking_cut
    assert END not in out[budget + len(CLOSING):]


@pytest.mark.parametrize(("at", "same"), [(4, True), (19, True), (20, False)])
def test_thinking_that_ends_in_time_changes_nothing(backend, ends_at, at, same):  # noqa: F811
    ends_at(at)  # 19: the last token of the budget
    free, _ = write(backend, None)
    out, end = write(backend, 20)
    assert (out == free) is same and end.thinking_cut is not same
    assert free[at] == END


@pytest.mark.parametrize(("names", "at", "called"), [
    (["erzeugen"], None, False),  # cut, and the thinking names no tool
    (["a"], None, True),  # it names one
    ([], None, True),
    (["erzeugen"], 4, True),  # not cut
])
def test_after_a_cut_a_tool_call_must_have_been_planned(names, at, called):
    mx = pytest.importorskip("mlx.core", reason="MLX exists only on macOS arm64")

    call, end = SPECIAL["<tool_call>"], SPECIAL["</think>"]
    b = MlxBackend.__new__(MlxBackend)
    b.model_dir, b.tokenizer = Path("model"), Letters()
    limit = b._thinking_budget(10, names)
    text = [Letters().encode("a")[0]] * 10
    if at is not None:
        text[at] = end
    written = [7, 7, 7]  # the prompt
    limit(mx.array(written), mx.zeros((1, 1000)))
    for token in [*text, *CLOSING]:
        written.append(token)
        logits = limit(mx.array(written), mx.zeros((1, 1000)))
    assert (logits[0, call].item() == 0) is called
    assert mx.isinf(logits).sum().item() == (0 if called else 1)


def test_the_penalty_does_not_touch_the_closing_text(backend):  # noqa: F811
    out, end = write(backend, 8)
    assert out[8 : 8 + len(CLOSING)] == CLOSING and end.thinking_cut


def test_cold_and_warm_cache_hold_prompt_and_output(backend, ends_at):  # noqa: F811
    from mlx_lm.models.cache import KVCache

    ends_at(None)
    first, _ = write(backend, 20, cache=CacheUse("c1", "k0", "Eins", True))
    assert first[20 : 20 + len(CLOSING)] == CLOSING
    before = list(backend.session.tokens)
    assert before[-160:] == first
    assert [c.offset for c in backend.session.cache if type(c) is KVCache] == [len(before)]
    assert backend.commit_cache("c1", "k1")

    # the next question reads only itself, and the budget counts from there
    history = [user("Eins"), {"role": "assistant", "content": "x"}, user("Zwei")]
    second, end = write(backend, 20, cache=CacheUse("c1", "k1", "Zwei", True), question=history)
    assert end.prompt_tokens < 100 and second[20 : 20 + len(CLOSING)] == CLOSING and end.thinking_cut
    after = list(backend.session.tokens)
    assert after[: len(before)] == before and after[-160:] == second
    assert [c.offset for c in backend.session.cache if type(c) is KVCache] == [len(after)]

    # and so does an answer from the mark
    again, _ = write(backend, 20, cache=CacheUse("c1", "k1", "Zwei", True), question=history)
    assert again == second and held(backend)[0] == after


def test_a_model_whose_end_tag_is_several_tokens_is_not_limited(backend, monkeypatch):  # noqa: F811
    assert backend.limits_thinking() is True
    monkeypatch.delitem(SPECIAL, "</think>")
    assert backend.limits_thinking() is False


def test_each_answer_has_its_own_processor(backend):  # noqa: F811
    assert backend._thinking_budget(None, []) is None
    one, two = backend._thinking_budget(5, []), backend._thinking_budget(5, [])
    assert isinstance(one, ThinkingBudget) and one is not two


def test_picture_mode_runs_it_after_its_own_penalty(backend, monkeypatch):  # noqa: F811
    """The real generation loop of mlx-vlm around the tiny model."""
    import mlx.core as mx

    pytest.importorskip("mlx_vlm", reason="mlx-vlm exists only on macOS arm64")
    from mlx_vlm.generate import ar
    from mlx_vlm.models.base import InputEmbeddingsFeatures, LanguageModelOutput

    model = backend.model

    class Language:
        layers = model.layers

        def make_cache(self):
            return model.make_cache()

        def __call__(self, inputs, inputs_embeds=None, cache=None, **_):
            return LanguageModelOutput(logits=model(inputs, cache=cache))

    class Vision:
        language_model = Language()

        def get_input_embeddings(self, input_ids, pixel_values=None, mask=None, **_):
            return InputEmbeddingsFeatures(inputs_embeds=mx.zeros((*input_ids.shape, 4)))

    class Result:
        def __init__(self, token, n, prompt):
            self.token, self.text, self.generation_tokens, self.prompt_tokens = token, Letters().decode([token]), n, prompt
            self.generation_tps, self.finish_reason = 1.0, None

    def stream_generate(_model, _processor, prompt, image=None, **kwargs):
        ids = Letters().encode(prompt)
        for n, (token, _) in enumerate(ar.generate_step(mx.array([ids]), Vision(), None, None, **kwargs), 1):
            yield Result(token, n, len(ids))

    monkeypatch.setattr("mlx_vlm.stream_generate", stream_generate)
    backend.mode = "vision"
    prompt = Letters().apply_chat_template([user("Was ist das?")], enable_thinking=True)
    mx.random.seed(3)
    chunks = list(MlxBackend.stream(backend, prompt, 160, sampling=sampling_for("normal", True), thinking_budget=8))
    out = Letters().encode("".join(c.text for c in chunks))
    assert out[8 : 8 + len(CLOSING)] == CLOSING and chunks[-1].thinking_cut and len(chunks) == 160
    assert not chunks[7].thinking_cut
