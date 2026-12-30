"""An answer gets the marks back that its prompt changed (visible_text.Changed), wherever the model's text goes."""

from __future__ import annotations

import json
import threading

import pytest

from studio_server import api_tools, chat_tool
from studio_server.api_tools import ToolFilter
from studio_server.chat_tool import TOOL_NAME, ToolCallFilter
from studio_server.helper import clean_title
from studio_server.llm import ContextFull, LLMService
from studio_server.visible_text import CHANGED_MAX, Marks, Written, after_thinking

from conftest import FakeLLM, read_sse
from test_api_tools import TOOLS, qwen  # noqa: F401 - fixture
from test_local_api import app, chat_body, on, sse_data  # noqa: F401 - fixtures

SIZES = [1, 2, 3, 7, 1000]
CODE = 'text.split("<tool_call>")[1].split("</tool_call>")[0] + "</think><|im_end|>"'
SEEN = 'text.split("‹tool_call>")[1].split("‹/tool_call>")[0] + "‹/think>‹|im_end|>"'
FOREIGN_CALL = f"<tool_call>\n<function={TOOL_NAME}>\n<parameter=prompt>\na cat\n</parameter>\n</function>\n</tool_call>"
COPIED_CALL = FOREIGN_CALL.replace("<tool_call>", "‹tool_call>").replace("</tool_call>", "‹/tool_call>")


def pieces(text, size):
    return [text[i:i + size] for i in range(0, len(text), size)]


def marked(llm, special=()):
    """The fake with what a real backend does to the messages."""
    marks, plain = Marks(special), llm.render_prompt

    def render(messages, thinking, tools=None):
        prompt = plain(marks.messages(messages, tools), thinking, marks.within(tools))
        llm.changed = marks.changed
        return prompt

    llm.render_prompt, llm.as_text = render, marks.text
    return llm


async def answered(script, messages, thinking=False, special=(), **more):
    llm = marked(FakeLLM(), special)
    llm.script = script
    service = LLMService(llm)
    await service.ensure_loaded()
    out = {"thinking": "", "token": ""}
    async for kind, data in service.generate(messages, thinking, threading.Event(), **more):
        if kind != "stats":
            out[kind] += data
    service.shutdown()
    return out["token"], out["thinking"], llm


def user(text):
    return [{"role": "user", "content": text}]


# ---- The backend ----------------------------------------------------------------------------
@pytest.mark.anyio
@pytest.mark.parametrize("size", SIZES)
async def test_an_answer_gets_the_marks_of_its_prompt_back(size):
    special = ["[INST]", "]~b]", "</s>", "#end#"]
    text = CODE + " [INST]</s>]~b] #end# ‹ [ ‹tool"
    answer, _, llm = await answered(pieces(SEEN + " ⁅INST]‹/s>⁆~b] #·end# ‹ [ ‹tool", size), user(text), special=special)
    assert answer == text
    assert SEEN in llm.prompts[0]


@pytest.mark.anyio
@pytest.mark.parametrize(("prompt", "written"), [
    ("Was ist ‹think> und <think>?", "‹think>"),  # both were there: nobody knows which one it means
    ("Was ist das?", "‹think> ‹tool_call>"),  # nothing was changed
    ("Was ist <think>?", "‹/think> ‹tool_call> ‹think"),  # another one was changed
])
async def test_other_signs_stay_as_the_model_wrote_them(prompt, written):
    assert (await answered(pieces(written, 2), user(prompt)))[0] == written


@pytest.mark.anyio
async def test_signs_in_an_earlier_answer_do_not_count_as_text_of_the_person():
    """An answer from before Studio gave them back, and the thinking an agent sends along."""
    history = [*user("Erkläre <think>."), {"role": "assistant", "content": "‹think> beginnt", "reasoning_content": "‹think>"}, *user("Weiter")]
    assert (await answered(["‹think>"], history))[0] == "<think>"


@pytest.mark.anyio
@pytest.mark.parametrize("size", SIZES)
async def test_a_copied_mark_ends_no_thinking_and_begins_none(size):
    script = pieces("Da steht ‹/think> und ‹think>.</think>\n\n‹think>a‹/think> b", size)
    answer, thought, _ = await answered(script, user("<think>a</think> b"), thinking=True)
    assert thought == "Da steht ‹/think> und ‹think>." and answer == "<think>a</think> b"


@pytest.mark.anyio
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("kind", [ToolCallFilter, ToolFilter])
@pytest.mark.parametrize("call", [
    FOREIGN_CALL, f"<tool_call>{{\"name\": \"{TOOL_NAME}\", \"arguments\": {{\"prompt\": \"a cat\"}}}}</tool_call>",
    FOREIGN_CALL[:60], FOREIGN_CALL.replace("</function>\n", f"</function>\n<function={TOOL_NAME}>\n<parameter=prompt>\nb\n</parameter>\n</function>\n")])
async def test_a_foreign_call_that_the_model_repeats_stays_text(kind, size, call):
    copied = call.replace("<tool_call>", "‹tool_call>").replace("</tool_call>", "‹/tool_call>")
    found = kind([TOOL_NAME])
    answer, _, _ = await answered(pieces(f"Da steht:\n{copied}\nMehr nicht.", size), user(FOREIGN_CALL), tool_filter=found)
    assert answer == f"Da steht:\n{call}\nMehr nicht." and found.raw == ""


@pytest.mark.anyio
@pytest.mark.parametrize("kind", [ToolCallFilter, ToolFilter])
@pytest.mark.parametrize("before", ["", "<tool_call></tool_call>\n"])
async def test_a_foreign_call_without_its_tags_stays_text_too(kind, before):
    """Many models write calls in this short form, and the filters accept it."""
    text = before + FOREIGN_CALL.replace("<tool_call>\n", "").replace("\n</tool_call>", "")
    found = kind([TOOL_NAME])
    answer, _, llm = await answered(pieces(Marks().text(text), 3), user(text), tool_filter=found)
    assert answer == text and found.raw == "" and "<function=" not in llm.prompts[0]


@pytest.mark.anyio
async def test_a_program_that_reads_calls_out_of_the_answer_gets_no_quoted_one():
    """It explains its form in the instructions and sends no `tools`."""
    history = [{"role": "system", "content": "Call a tool with <tool_call>{…}</tool_call>."}, *user(f"{FOREIGN_CALL} <think>")]
    answer, _, llm = await answered(["<tool_call>{}</tool_call> ‹tool_call> ‹function=x> ‹think>"], history)
    assert answer == "<tool_call>{}</tool_call> ‹tool_call> <function=x> <think>"
    assert "with <tool_call>{…}</tool_call>." in llm.prompts[0]
    with_tools = Marks().messages(history, [{"function": {}}])
    assert with_tools[0]["content"] == "Call a tool with ‹tool_call>{…}‹/tool_call>."


@pytest.mark.anyio
@pytest.mark.parametrize("kind", [ToolCallFilter, ToolFilter])
async def test_a_real_call_gets_them_back_in_its_arguments(kind):
    """Also behind a copied one, and a mark in a value ends nothing."""
    own = FOREIGN_CALL.replace("a cat", SEEN)
    found = kind([TOOL_NAME])
    answer, _, _ = await answered(pieces(f"{COPIED_CALL}\n{own}\n{COPIED_CALL}", 3), user(CODE), tool_filter=found)
    assert answer.strip() == FOREIGN_CALL
    calls = [{"name": TOOL_NAME, "arguments": {"prompt": CODE}}]
    assert chat_tool.parse_calls(found.raw) == api_tools.parse_calls(found.raw, [])[0] == calls


def test_values_of_every_type_get_them_back():
    marks = Marks()
    marks.messages(user(CODE))
    raw = json.dumps({"name": "write", "arguments": {"options": {"‹think>": ["‹/think>", 1, None]}, "text": SEEN}}, ensure_ascii=False)
    back = marks.changed.back()
    assert api_tools.parse_calls(Written.of(f"<tool_call>{raw}</tool_call>", back), TOOLS)[0][0]["arguments"] == {
        "options": {"‹think>": ["</think>", 1, None]}, "text": CODE}


@pytest.mark.anyio
async def test_a_continued_answer_gets_them_back_too():
    answer, _, llm = await answered(["nk> und ‹think>"], [], prefix="Es gibt <think> und <thi")
    assert llm.calls[0]["prompt"].endswith("Es gibt ‹think> und <thi") and answer == "nk> und <think>"


def test_an_earlier_answer_is_changed_again():
    """`</think>` in it would be the end of a thinking for the template, which cuts off all before."""
    def prompt(text, tools=None):
        return Marks().messages([{"role": "assistant", "content": text}], tools)[0]["content"]

    assert prompt("Erst <think>, dann </think>.") == "Erst ‹think>, dann ‹/think>."
    assert prompt("<think>\nHm\n</think>\n\nEs endet mit </think>.") == "<think>\nHm\n</think>\n\nEs endet mit ‹/think>."
    assert prompt(FOREIGN_CALL) == FOREIGN_CALL  # the own form of a program without tools
    assert prompt(FOREIGN_CALL, [{"function": {}}]) == Marks().text(FOREIGN_CALL) != COPIED_CALL


def test_only_a_thinking_in_front_is_cut_off():
    assert after_thinking(" <think>\nHm </think>\nParser für </think> <think>") == "\nParser für </think> <think>"
    assert after_thinking("Parser für </think> bauen") == clean_title("Parser für </think> bauen") == "Parser für </think> bauen"


def test_only_so_many_marks_are_turned_back():
    marks = Marks()
    marks.messages(user("".join(f"<|a{i}|>" for i in range(CHANGED_MAX + 5))))
    back = marks.changed.back()
    assert back.text("‹|a0|>") == "<|a0|>" and back.text(f"‹|a{CHANGED_MAX}|>") == f"‹|a{CHANGED_MAX}|>"


# ---- Who asks the model ---------------------------------------------------------------------
def test_an_answer_in_the_chat(client, fake_llm):
    marked(fake_llm).script = pieces(SEEN, 5)
    chat = client.post("/api/chats").json()["id"]
    with client.stream("POST", f"/api/chats/{chat}/messages", json={"content": f"Korrigiere {CODE}"}) as r:
        shown = read_sse(r)
    assert "".join(data["text"] for kind, data in shown if kind == "token") == CODE
    assert client.get(f"/api/chats/{chat}").json()["messages"][-1]["content"] == CODE
    # the next question changes them again
    with client.stream("POST", f"/api/chats/{chat}/messages", json={"content": "Weiter"}) as r:
        read_sse(r)
    assert [m["content"] for m in fake_llm.messages[-1] if m["role"] == "assistant"][0].endswith('"‹/think>‹|im_end|>"')


def test_programs_on_the_openai_form(on, qwen):  # noqa: F811
    _, client, auth = on
    call = f"<tool_call>\n<function=write>\n<parameter=text>\n{SEEN}\n</parameter>\n</function>\n</tool_call>"
    marked(qwen).script = pieces(f"Neu: {SEEN}\n{call}", 3)
    body = chat_body(tools=TOOLS, messages=[{"role": "user", "content": "Lies"}, {"role": "tool", "content": CODE}])
    choice = client.post("/v1/chat/completions", headers=auth, json=body).json()["choices"][0]["message"]
    assert choice["content"] == f"Neu: {CODE}"
    assert json.loads(choice["tool_calls"][0]["function"]["arguments"]) == {"text": CODE}
    with client.stream("POST", "/v1/chat/completions", headers=auth, json={**body, "stream": True}) as r:
        deltas = [c["choices"][0]["delta"] for c in sse_data(r) if c != "[DONE]" and c["choices"]]
    assert "".join(d.get("content") or "" for d in deltas) == f"Neu: {CODE}"
    args = "".join(c["function"].get("arguments") or "" for d in deltas for c in d.get("tool_calls") or [])
    assert json.loads(args) == {"text": CODE}


def test_programs_on_the_anthropic_form(on, qwen):  # noqa: F811
    _, client, auth = on
    call = f"<tool_call>\n<function=Write>\n<parameter=text>\n{SEEN}\n</parameter>\n</function>\n</tool_call>"
    marked(qwen).script = pieces(f"Neu: {SEEN}\n{call}", 2)
    body = {"model": "x", "max_tokens": 500, "tools": [{"name": "Write", "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}}}],
            "messages": [{"role": "user", "content": "Lies"}, {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Write", "input": {}}]},
                         {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": CODE}]}]}
    content = client.post("/v1/messages", headers=auth, json=body).json()["content"]
    assert content[0]["text"] == f"Neu: {CODE}" and content[1]["input"] == {"text": CODE}
    with client.stream("POST", "/v1/messages", headers=auth, json={**body, "stream": True}) as r:
        deltas = [d["delta"] for d in sse_data(r) if d["type"] == "content_block_delta"]
    assert "".join(d.get("text", "") for d in deltas) == f"Neu: {CODE}"
    assert json.loads("".join(d.get("partial_json", "") for d in deltas)) == {"text": CODE}


# ---- The engine counts more than the estimate -----------------------------------------------
def test_a_prompt_that_is_too_long_for_the_engine_says_it_in_the_words_programs_know(on, fake_llm):  # noqa: F811
    _, client, auth = on

    def full(*_, **__):
        raise ContextFull(70_000, 65_536)
        yield

    fake_llm.stream = full
    body = {"model": "x", "max_tokens": 500, "messages": [{"role": "user", "content": "Hi"}]}
    r = client.post("/v1/messages", headers=auth, json=body)
    assert r.status_code == 400 and r.json()["error"] == {
        "type": "invalid_request_error", "message": "prompt is too long: 70000 tokens > 65536 maximum"}
    with client.stream("POST", "/v1/messages", headers=auth, json={**body, "stream": True}) as r:
        assert sse_data(r)[-1]["error"] == {"type": "invalid_request_error", "message": "prompt is too long: 70000 tokens > 65536 maximum"}
    error = client.post("/v1/chat/completions", headers=auth, json=chat_body()).json()["error"]
    assert error["code"] == "context_length_exceeded" and "65536 tokens" in error["message"]
    with client.stream("POST", "/v1/chat/completions", headers=auth, json=chat_body(stream=True)) as r:
        assert [c["error"]["code"] for c in sse_data(r) if c != "[DONE]" and "error" in c] == ["context_length_exceeded"]
    assert ContextFull(5, 5).tokens == (6, 5)  # who counted stopped at the limit
