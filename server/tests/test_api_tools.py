"""Tool calling in the local API: what agents send, the calls the model writes, limits and the shared prompt cache."""

from __future__ import annotations

import json
import time

import pytest

from studio_server import api_tools, local_api, prefix_cache
from studio_server.api_tools import ToolFilter, parse_calls, typed
from studio_server.llm import CacheUse, _template_message
from studio_server.llm_llamacpp import _template_message as llama_message
from test_local_api import app, chat_body, on, sse_data  # noqa: F401 - fixtures

PATH = "/v1/chat/completions"
READ = {"type": "function", "function": {"name": "read_file", "description": "Reads", "parameters": {
    "type": "object", "properties": {"path": {"type": "string"}, "line": {"type": "integer"},
                                     "all": {"type": ["boolean", "null"]}, "parts": {"type": "array"}},
    "required": ["path"]}}}
WRITE = {"type": "function", "function": {"name": "write", "parameters": {
    "type": "object", "properties": {"text": {"$ref": "#/$defs/t"}, "options": {"type": "object"}}, "$defs": {"t": {"type": "string"}}}}}
TOOLS = [READ, WRITE]


def call_text(name, **args):
    body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in args.items())
    return f"<tool_call>\n<function={name}>\n{body}</function>\n</tool_call>"


@pytest.fixture
def qwen(fake_llm):
    """The fake model with what the template of Qwen3.6 says about tools."""
    plain = fake_llm.render_prompt

    def render(messages, enable_thinking, tools=None):
        told = "" if not tools else ("# Tools\n" + json.dumps(tools) + "\n<tool_call>\n<function=example_function_name>\n"
                                     "<parameter=example_parameter_1>\nvalue_1\n</parameter>\n</function>\n</tool_call>")
        return told + plain(messages, enable_thinking, tools)

    fake_llm.render_prompt = render
    return fake_llm


# ---- reading what the model writes --------------------------------------------------------------
def test_values_get_the_type_of_the_schema():
    calls, whole = parse_calls(call_text("read_file", path="  a b\n", line="12", all="True", parts='["x", 1]'), TOOLS)
    assert whole and calls == [{"name": "read_file", "arguments": {"path": "  a b\n", "line": 12, "all": True, "parts": ["x", 1]}}]
    # a text stays a text, also one that looks like a number; what does not fit stays text too
    assert parse_calls(call_text("write", text="12", options="{'a': None}"), TOOLS)[0][0]["arguments"] == {"text": "12", "options": {"a": None}}
    assert parse_calls(call_text("read_file", path="null", line="many", all="null"), TOOLS)[0][0]["arguments"] == {
        "path": "null", "line": "many", "all": None}
    assert parse_calls(call_text("other", x="1"), TOOLS)[0] == [{"name": "other", "arguments": {"x": "1"}}]


@pytest.mark.parametrize(("rule", "text", "value"), [
    ({"type": "integer"}, "5.0", 5), ({"type": "integer"}, "5.5", "5.5"), ({"type": "number"}, "5.5", 5.5),
    ({"type": "number"}, "NaN", "NaN"), ({"enum": [1, 2]}, "2", 2), ({"enum": ["1", "2"]}, "2", "2"),
    ({"anyOf": [{"type": "string"}, {"type": "null"}]}, "null", None), ({"anyOf": [{"type": "string"}, {"type": "null"}]}, "x", "x"),
    ({}, "[1]", "[1]"), (True, "1", "1"), ({"$ref": "#/nowhere"}, "1", "1"), ({"$ref": "#"}, "1", "1"),
    ({"type": "object"}, "__import__('os')", "__import__('os')"), ({"type": "array"}, "[" * 5000, "[" * 5000),
])
def test_typed(rule, text, value):
    assert typed(text, rule, rule) == value and type(typed(text, rule, rule)) is type(value)


def test_a_schema_that_leads_back_to_itself_costs_no_time():
    """Followed branch by branch, it would take 300^8 steps, on the event loop."""
    again = {"$ref": "#/properties/x"}
    schema = {"type": "object", "properties": {"x": {"anyOf": [*(dict(again) for _ in range(300)), {"type": "integer"}]},
                                               "wide": {"enum": list(range(150_000))}}}
    tools = [{"type": "function", "function": {"name": "a", "parameters": schema}}]
    start = time.monotonic()
    calls, _ = parse_calls(call_text("a", x="5"), tools)
    assert calls[0]["arguments"] == {"x": 5}
    many = "<tool_call>\n<function=a>\n" + "".join(f"<parameter=wide>\n{i}\n</parameter>\n" for i in range(2000)) + "</function>\n</tool_call>"
    assert parse_calls(many, tools)[1] is True
    assert time.monotonic() - start < 5


def test_parameters_without_an_end_cost_no_time():
    start = time.monotonic()
    raw = "<tool_call>\n<function=write>\n" + "<parameter=text>" * 100_000 + "\n</function>\n</tool_call>"
    assert parse_calls(raw, TOOLS) == ([{"name": "write", "arguments": {}}], True)
    assert time.monotonic() - start < 5


@pytest.mark.parametrize("value", ["NaN", "1e999", '"\\ud83d"', "[" * 5000])
def test_a_value_nobody_can_save_or_send_is_no_value(value):
    assert parse_calls(f'<tool_call>{{"name": "write", "arguments": {{"options": {value}}}}}</tool_call>', TOOLS) == ([], False)
    calls, _ = parse_calls(call_text("write", options=f'{{"a": {value}}}') + call_text("read_file", line=value), TOOLS)
    assert [list(c["arguments"].values()) for c in calls] == [[f'{{"a": {value}}}'], [value]]  # as the text it was


def test_several_calls_quoted_tags_and_the_older_json_form():
    code = "a = '</parameter>'\nif x:\n    pass"
    calls, whole = parse_calls(call_text("write", text=code) + "\n" + call_text("read_file", path="b"), TOOLS)
    assert whole and [c["arguments"] for c in calls] == [{"text": code}, {"path": "b"}]
    raw = '<tool_call>\n{"name": "read_file", "arguments": {"path": "a </tool_call> b"}}\n</tool_call>\n<tool_call>{"name": "write", "arguments": "{}"}</tool_call>'
    assert parse_calls(raw, TOOLS) == ([{"name": "read_file", "arguments": {"path": "a </tool_call> b"}}, {"name": "write", "arguments": {}}], True)


@pytest.mark.parametrize("raw", [
    "<tool_call>\n<function=read_file>\n<parameter=path>\nab", "<tool_call>\n{\"name\": \"read_file\", \"argu", "<tool_call>\n</tool_call>",
    "<tool_call>[1]</tool_call>", "<tool_call>{\"name\": 5}</tool_call>", "<tool_call>{\"name\": \"a\", \"arguments\": [1]}</tool_call>"])
def test_an_incomplete_call_is_no_call(raw):
    assert parse_calls(raw, TOOLS) == ([], False)
    assert parse_calls(call_text("write", text="1") + raw, TOOLS) == ([{"name": "write", "arguments": {"text": "1"}}], False)


def test_the_filter_works_across_chunks_and_without_the_opening_tag():
    text = "I look.\n\n" + call_text("read_file", path="a")
    for size in (1, 3, 7, 1000):
        f = ToolFilter(["read_file"])
        said = "".join(f.feed(text[i:i + size]) for i in range(0, len(text), size)) + f.flush()
        assert said == "I look." and f.raw == text[9:]
    f = ToolFilter(["read_file"])
    assert f.feed("ok <function=read_file>\n<parameter=path>\na\n</parameter>\n</function>\n</tool_call>") == "ok"
    assert parse_calls(f.raw, TOOLS)[0] == [{"name": "read_file", "arguments": {"path": "a"}}]
    f = ToolFilter(["read_file"])  # what only looks like it is text, and white space at the end is not lost
    assert f.feed("a <b> <function=x> \n") + f.feed("<tool") + f.flush() == "a <b> <function=x> \n<tool"


@pytest.mark.parametrize("text", [
    "Qwen starts a call with `<tool_call>` and ends it with `</tool_call>`.\n\n  It is a tag.", "The tag is <tool_call>", "The tag is <tool_call>\n",
    "It looks like this:\n\n<tool_call>\n{\"name\": …, \"arguments\": …}\n</tool_call>\nNothing more.", "Like <tool_call>{name}</tool_call>.",
    "`<function=read_file>` names the tool.", "<tool_call>" + " " * 3000 + "x", "a < b <tool", "<function=read"])
def test_a_tag_that_is_only_mentioned_is_text(text):
    for size in (1, 7, 10_000):
        f = ToolFilter(["read_file"])
        assert "".join(f.feed(text[i:i + size]) for i in range(0, len(text), size)) + f.flush() == text
        assert not f.started and f.raw == ""


def test_a_call_after_a_mention_and_a_broken_one():
    call = call_text("read_file", path="a")
    f = ToolFilter(["read_file"])
    assert f.feed("I use `<tool_call>` now.\n" + call) + f.flush() == "I use `<tool_call>` now." and f.raw == call
    for broken in ('<tool_call>\n{"name": "read_file", "argu', "<tool_call>\n<function=read_file>\n<parameter=path>\na", "<function=read_file>\n<parameter"):
        f = ToolFilter(["read_file"])  # it tried to call one of the tools: never text
        assert f.feed(broken) + f.flush() == "" and f.raw == broken


# ---- requests -----------------------------------------------------------------------------------
def test_an_answer_about_the_tag(on, qwen):  # noqa: F811
    _, client, auth = on
    qwen.script = ["A call begins with `<tool", "_call>` and ", "the name."]
    choice = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS)).json()["choices"][0]
    assert choice["finish_reason"] == "stop" and choice["message"] == {"role": "assistant", "content": "A call begins with `<tool_call>` and the name."}
    qwen.script = ["Like this:\n", "<tool_call>\n{\"name\": …}\n</tool_call>"]
    with client.stream("POST", PATH, headers=auth, json=chat_body(tools=TOOLS, stream=True)) as r:
        chunks = sse_data(r)
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in chunks[:-1]) == "".join(qwen.script)
    assert chunks[-2]["choices"][0]["finish_reason"] == "stop"


def test_a_call_and_its_result(on, qwen):  # noqa: F811
    _, client, auth = on
    qwen.script = ["I look", ".\n", "\n<tool", "_call>\n<function=read_", "file>\n<parameter=path>\n/a b\n</parameter>\n<parameter=line>\n3\n",
                   "</parameter>\n</function>\n</tool_call>"]
    body = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS)).json()
    choice = body["choices"][0]
    assert choice["finish_reason"] == "tool_calls" and choice["message"]["content"] == "I look."
    call = choice["message"]["tool_calls"][0]
    assert call["type"] == "function" and call["id"].startswith("call_") and call["function"]["name"] == "read_file"
    assert json.loads(call["function"]["arguments"]) == {"path": "/a b", "line": 3}
    assert qwen.tools[-1] == [READ, {**WRITE, "function": {**WRITE["function"], "description": ""}}]

    qwen.script = ["Done."]
    messages = [*chat_body()["messages"], choice["message"], {"role": "tool", "tool_call_id": call["id"], "content": [{"type": "text", "text": "x"}]}]
    body = client.post(PATH, headers=auth, json=chat_body(messages=messages, tools=TOOLS)).json()
    assert body["choices"][0]["message"] == {"role": "assistant", "content": "Done."} and body["choices"][0]["finish_reason"] == "stop"
    seen = qwen.messages[-1]
    assert seen[2]["tool_calls"][0]["function"] == {"name": "read_file", "arguments": {"path": "/a b", "line": 3}}
    assert seen[3] == {"role": "tool", "content": "x", "tool_call_id": call["id"]}
    # both backends hand it to the template; llama.cpp wants the arguments as text
    assert _template_message(seen[2])["tool_calls"] == seen[2]["tool_calls"]
    assert json.loads(llama_message(seen[2], None)["tool_calls"][0]["function"]["arguments"]) == {"path": "/a b", "line": 3}


def test_streamed_calls(on, qwen):  # noqa: F811
    _, client, auth = on
    qwen.script = ["Two:", "\n\n" + call_text("read_file", path="ä") + "\n", call_text("write", text="1")]
    with client.stream("POST", PATH, headers=auth, json=chat_body(tools=TOOLS, stream=True)) as r:
        chunks = sse_data(r)
    assert chunks[-1] == "[DONE]" and "tool_call>" not in json.dumps(chunks) and "<function" not in json.dumps(chunks)
    deltas = [c["choices"][0]["delta"] for c in chunks[:-1]]
    assert "".join(d.get("content", "") for d in deltas) == "Two:"
    calls: dict[int, dict] = {}
    for delta in deltas:  # as the OpenAI clients put them together
        for part in delta.get("tool_calls", []):
            call = calls.setdefault(part["index"], {"arguments": ""})
            call.update({k: part[k] for k in ("id", "type") if k in part})
            call["name"] = part["function"].get("name", call.get("name"))
            call["arguments"] += part["function"].get("arguments", "")
    assert [(c["name"], json.loads(c["arguments"])) for c in calls.values()] == [("read_file", {"path": "ä"}), ("write", {"text": "1"})]
    assert calls[0]["id"] != calls[1]["id"] and calls[0]["type"] == "function"
    assert chunks[-2]["choices"][0]["finish_reason"] == "tool_calls"


def test_a_required_call_is_started_for_the_model(on, qwen):  # noqa: F811
    _, client, auth = on
    qwen.script = ["read_file>\n<parameter=path>\na\n</parameter>\n</function>\n</tool_call>"]
    r = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS, tool_choice="required", reasoning=True))
    assert r.json()["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "read_file"
    assert qwen.calls[-1]["prompt"].endswith("</think>\n\n<tool_call>\n<function=")
    qwen.script = ["<parameter=text>\nb\n</parameter>\n</function>\n</tool_call>"]
    r = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS, tool_choice={"type": "function", "function": {"name": "write"}}))
    assert json.loads(r.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]) == {"text": "b"}
    assert qwen.calls[-1]["prompt"].endswith("<tool_call>\n<function=write>\n")


def test_none_and_one_at_a_time(on, qwen):  # noqa: F811
    _, client, auth = on
    qwen.script = [call_text("read_file", path="a") + call_text("read_file", path="b")]
    r = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS, parallel_tool_calls=False))
    assert len(r.json()["choices"][0]["message"]["tool_calls"]) == 1
    qwen.script = ["Hi"]
    assert client.post(PATH, headers=auth, json=chat_body(tools=TOOLS, tool_choice="none")).status_code == 200
    assert qwen.tools[-1] is None
    assert client.post(PATH, headers=auth, json=chat_body(tools=[], functions=[], tool_choice="auto")).status_code == 200


def test_models_without_tools_and_broken_calls_are_errors(on, fake_llm, qwen):  # noqa: F811
    _, client, auth = on
    qwen.script = ["<tool_call>\n<function=read_file>\n<parameter=path>\na"]
    r = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS))
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_model_output"
    qwen.finish_reason = "length"
    r = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS))
    assert r.json()["choices"][0]["finish_reason"] == "length" and "tool_calls" not in r.json()["choices"][0]["message"]
    del fake_llm.render_prompt  # a template that leaves the tools out
    asked = len(fake_llm.calls)
    r = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS))
    assert r.status_code == 400 and r.json()["error"]["code"] == "tools_unsupported" and len(fake_llm.calls) == asked
    with client.stream("POST", PATH, headers=auth, json=chat_body(tools=TOOLS, stream=True)) as r:
        chunks = sse_data(r)
    assert chunks[-2]["error"]["code"] == "tools_unsupported" and chunks[-1] == "[DONE]"
    fake_llm.render_prompt = lambda messages, enable_thinking, tools=None: json.dumps(tools) + "[TOOL_CALLS]<think>\n\n</think>\n\n"
    r = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS))
    assert r.status_code == 400 and "form Studio cannot read" in r.json()["error"]["message"]


def test_a_model_in_image_mode_goes_back_to_text_or_says_why_not(on, qwen):  # noqa: F811
    _, client, auth = on
    qwen.mode, qwen.vision_only = "vision", True
    r = client.post(PATH, headers=auth, json=chat_body(tools=TOOLS))
    assert r.status_code == 400 and r.json()["error"]["code"] == "tools_unsupported"
    qwen.vision_only = False
    plain = qwen.load

    def load():
        plain()
        qwen.mode = "text"

    qwen.load = load
    assert client.post(PATH, headers=auth, json=chat_body(tools=TOOLS)).status_code == 200
    assert qwen.mode == "text"


@pytest.mark.parametrize(("extra", "param"), [
    ({"tools": "x"}, "tools"), ({"tools": [{"type": "custom", "custom": {}}]}, "tools"), ({"tools": [{"type": "function"}]}, "tools"),
    ({"tools": [READ, READ]}, "tools"), ({"tools": [{"type": "function", "function": {"name": "a b"}}]}, "tools"),
    ({"tools": [READ] * 129}, "tools"), ({"tools": TOOLS, "tool_choice": "sometimes"}, "tool_choice"),
    ({"tools": TOOLS, "tool_choice": {"type": "function", "function": {"name": "nope"}}}, "tool_choice"),
    ({"tool_choice": "required"}, "tool_choice"), ({"functions": [{}]}, "functions"),
    ({"tools": TOOLS, "response_format": {"type": "json_object"}}, "response_format"),
    ({"tools": [{"type": "function", "function": {"name": "a", "description": "x" * 200_001}}]}, "tools"),
    ({"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "tool_calls": [{"function": {"name": "a", "arguments": "[1]"}}]}]}, "messages"),
    ({"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "tool_calls": "x"}]}, "messages"),
])
def test_odd_requests(on, fake_llm, extra, param):  # noqa: F811
    _, client, auth = on
    r = client.post(PATH, headers=auth, json=chat_body(**extra))
    assert r.status_code == 400 and r.json()["error"]["param"] == param and not fake_llm.calls


def test_system_messages_and_reasoning_reach_the_template(on, qwen):  # noqa: F811
    _, client, auth = on
    client.post(PATH, headers=auth, json={"messages": [
        {"role": "system", "content": "A"}, {"role": "developer", "content": "B"}, {"role": "user", "content": "C"},
        {"role": "assistant", "content": "D", "reasoning_content": " because "}, {"role": "system", "content": "E"}, {"role": "user", "content": "F"}]})
    seen = qwen.messages[-1]
    assert [(m["role"], m["content"]) for m in seen] == [("system", "A\n\nB"), ("user", "C"), ("assistant", "D"), ("user", "E"), ("user", "F")]
    assert _template_message(seen[2])["reasoning_content"] == llama_message(seen[2], None)["reasoning_content"] == "because"


def test_long_conversations_get_the_room_that_is_left(on, qwen):  # noqa: F811
    _, client, auth = on
    long = chat_body(messages=[{"role": "user", "content": "word " * 5000}])
    qwen.ctx_size = 12000
    assert client.post(PATH, headers=auth, json={**long, "max_tokens": 32000}).status_code == 200
    assert 1024 <= qwen.calls[-1]["max_tokens"] < 5000
    assert client.post(PATH, headers=auth, json={**long, "max_tokens": 8000}).json()["error"]["code"] == "context_length_exceeded"
    qwen.ctx_size = 8000
    assert client.post(PATH, headers=auth, json=long).json()["error"]["code"] == "context_length_exceeded"


def test_the_key_header_of_other_clients_and_the_model_entry(on):  # noqa: F811
    _, client, auth = on
    key = {"x-api-key": auth["Authorization"][7:]}
    entry = client.get("/v1/models", headers=key).json()["data"][0]
    assert entry["context_length"] == entry["max_model_len"] == 65536 and entry["max_output_tokens"] == 8192
    assert client.get(f"/v1/models/{entry['id']}", headers=key).json() == entry
    assert client.get("/v1/models/other", headers=key).status_code == 404
    assert client.get("/v1/models", headers={"x-api-key": "cfs_wrong"}).status_code == 401
    # some programs send both, with a placeholder in one of them
    assert client.get("/v1/models", headers={**key, "Authorization": "Bearer none"}).status_code == 200


# ---- prompt cache ------------------------------------------------------------------------------
def test_only_long_requests_use_the_shared_cache(on, qwen, app):  # noqa: F811
    _, client, auth = on
    client.post(PATH, headers=auth, json=chat_body())
    assert "cache" not in qwen.calls[-1]
    client.post(PATH, headers=auth, json=chat_body(messages=[{"role": "user", "content": "word " * 1000}]))
    assert qwen.calls[-1]["cache"] == CacheUse("", prefix=True)
    llm = app.state.studio.llm
    assert llm._prefix_timer is not None
    freed = []
    qwen.drop_prefix = lambda: freed.append(True)
    llm.drop_prefix()
    assert llm._prefix_timer is None and llm._executor.submit(lambda: freed).result() == [True]


def test_usage_counts_the_whole_conversation():
    stats = {"prompt_tokens": 40, "tokens": 5, "context_tokens": 1045}
    assert local_api._usage(stats) == {"prompt_tokens": 1040, "completion_tokens": 5, "total_tokens": 1045,
                                       "prompt_tokens_details": {"cached_tokens": 1000}}
    assert local_api._usage({"prompt_tokens": 10, "tokens": 3}) == {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}


class FakeCache:
    """`MlxBackend` as `SharedPrefix` sees it; the state is just how many tokens were read."""

    def __init__(self, plain=False):
        self.plain, self.read = plain, []

    def _encode(self, text):
        return [ord(c) for c in text.replace("<|im_start|>", "#")]

    def room(self, tokens):
        return 1

    def new_session(self):
        from types import SimpleNamespace

        return SimpleNamespace(tokens=[], rest=[], marks=[])

    def marks_allowed(self, session):
        return True

    def cuts_anywhere(self, session):
        return self.plain

    def mark_at(self, session, position):
        from types import SimpleNamespace

        return SimpleNamespace(position=position)

    def mark_here(self, session, key):
        return self.mark_at(session, len(session.tokens))

    def _rewind(self, session, mark):
        del session.tokens[mark.position:]

    def _read_rest(self, session, progress):
        self.read.append(len(session.rest))
        session.tokens.extend(session.rest)
        session.rest = []

    def answer(self, shared, prompt, text):
        session, ids, read = shared.open(prompt, None)
        assert session.tokens + ids == self._encode(prompt) and ids
        session.tokens.extend([*ids, *self._encode(text)])
        return read + len(ids)


def turn(role, text):
    return f"<|im_start|>{role}\n{text}\n"


def test_an_agent_only_reads_what_is_new():
    backend = FakeCache()
    shared = prefix_cache.SharedPrefix(backend)
    system, head = turn("system", "s" * 5000), "<|im_start|>assistant\n"
    first = system + turn("user", "Fix it")
    assert backend.answer(shared, first + head, "I look <call a>") == len(backend._encode(first + head))
    # the answer comes back exactly as written: only the result is read
    second = first + head + "I look <call a>" + "\n" + turn("user", "result 1")
    assert backend.answer(shared, second + head, "Now <call b>") < 60
    # it comes back a little different: only that answer is read again
    third = second + head + "Now  <call b>" + "\n" + turn("user", "result 2")
    assert backend.answer(shared, third + head, "Done") < 80
    # another task of the same agent: the system message with the tools stays
    other = system + turn("user", "Something else entirely")
    assert backend.answer(shared, other + head, "Ok") < 80
    # the same request again, and a different agent
    assert backend.answer(shared, other + head, "Ok") < 80
    assert backend.answer(shared, turn("system", "x" * 3000) + turn("user", "Hi") + head, "Ok") > 3000
    assert len(shared.session.marks) <= prefix_cache.KEEP_LAST + 1


def test_models_with_plain_caches_go_back_to_any_place():
    backend = FakeCache(plain=True)
    shared = prefix_cache.SharedPrefix(backend)
    backend.answer(shared, turn("system", "s" * 3000) + "abcdef", "x")
    assert backend.answer(shared, turn("system", "s" * 3000) + "abcxyz", "x") == 3
    assert backend.answer(shared, turn("system", "s" * 3000)[:-900], "x") > 0


def test_same_start():
    for held, new, n in (([], [1], 0), ([1, 2, 3], [1, 2, 3, 4], 3), ([1, 2, 3], [1, 2, 9], 2), ([5], [6], 0), ([1, 2], [1], 1)):
        assert prefix_cache.same_start(held, new) == n


def test_an_offered_name_must_be_in_the_prompt():
    plan = api_tools.ToolPlan(TOOLS)
    with pytest.raises(api_tools.ToolsUnsupported):
        plan.on_prompt("<tool_call> only read_file")
    assert plan.on_prompt("read_file write <tool_call>\n{}") == "read_file write <tool_call>\n{}"
    named = api_tools.ToolPlan(TOOLS, "=write")
    assert named.on_prompt('read_file write <tool_call>\n{"name"').endswith('<tool_call>\n{"name": "write", "arguments": ')
    assert named.filter.feed('{"text": "a"}}\n</tool_call>') == "" and named.calls()[0][0]["arguments"] == {"text": "a"}
