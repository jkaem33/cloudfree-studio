"""The local API in the form of Anthropic's Messages API (anthropic_api.py)."""

from __future__ import annotations

import json
import threading

import pytest

from studio_server import local_api
from test_api_tools import call_text, qwen  # noqa: F401 - fixture
from test_local_api import app, on, wait_for  # noqa: F401 - fixtures

PATH = "/v1/messages"
TOOLS = [{"name": "Read", "description": "Reads a file", "input_schema": {
    "type": "object", "properties": {"file": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["file"]},
    "cache_control": {"type": "ephemeral"}}]


def body(**extra):
    return {"model": "claude-anything", "max_tokens": 32000, "messages": [{"role": "user", "content": "Hi"}], **extra}


def events(response) -> list[tuple[str, dict]]:
    out = []
    for part in response.read().decode().split("\n\n"):
        if part.strip():
            name, data = part.split("\n")
            assert name.startswith("event: ") and data.startswith("data: ")
            out.append((name[7:], json.loads(data[6:])))
            assert out[-1][1]["type"] == out[-1][0]
    return out


def test_one_response(on, fake_llm):  # noqa: F811
    ui, client, auth = on
    key = {"x-api-key": auth["Authorization"][7:], "anthropic-version": "2023-06-01", "anthropic-beta": "x"}
    r = client.post(PATH + "?beta=true", headers=key, json=body(system="Be brief.", top_p=1, top_k=5, stop_sequences=["x"], metadata={"user_id": "u"}))
    assert r.status_code == 200, r.text
    answer = r.json()
    assert answer["id"].startswith("msg_") and answer["type"] == "message" and answer["role"] == "assistant"
    assert answer["model"] == ui.get("/api/local-api").json()["model"]
    assert answer["content"] == [{"type": "text", "text": "Hallo Welt!"}]
    assert (answer["stop_reason"], answer["stop_sequence"]) == ("end_turn", None)
    assert answer["usage"] == {"input_tokens": 10, "output_tokens": 3, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    assert fake_llm.messages[-1] == [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hi"}]
    assert fake_llm.calls[-1]["max_tokens"] == 8192
    fake_llm.finish_reason = "length"
    assert client.post(PATH, headers=auth, json=body()).json()["stop_reason"] == "max_tokens"


def test_streamed_events(on, qwen):  # noqa: F811
    _, client, auth = on
    qwen.script = ["Hm", "</think>", "I ", "look.", "\n\n" + call_text("Read", file="a", limit="5"), call_text("Read", file="b")]
    with client.stream("POST", PATH, headers=auth, json=body(tools=TOOLS, stream=True, thinking={"type": "enabled", "budget_tokens": 1024})) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        got = events(r)
    names = [name for name, _ in got]
    assert names[:2] == ["message_start", "ping"] and names[-2:] == ["message_delta", "message_stop"]
    start = got[0][1]["message"]
    assert start["content"] == [] and start["stop_reason"] is None and start["usage"]["input_tokens"] > 0
    blocks: list[dict] = []  # as the SDK puts them together
    for name, data in got:
        if name == "content_block_start":
            assert data["index"] == len(blocks)
            blocks.append({**data["content_block"], "json": "", "open": True})
        elif name == "content_block_delta":
            block, delta = blocks[data["index"]], data["delta"]
            assert block["open"]
            for kind, field in (("text_delta", "text"), ("thinking_delta", "thinking"), ("signature_delta", "signature")):
                if delta["type"] == kind:
                    block[field] += delta[field]
            block["json"] += delta.get("partial_json", "")
        elif name == "content_block_stop":
            blocks[data["index"]]["open"] = False
    assert not any(b["open"] for b in blocks)
    assert [b["type"] for b in blocks] == ["thinking", "text", "tool_use", "tool_use"]
    assert blocks[0]["thinking"] == "Hm" and blocks[0]["signature"] and blocks[1]["text"] == "I look."
    assert [json.loads(b["json"]) for b in blocks[2:]] == [{"file": "a", "limit": 5}, {"file": "b"}]
    assert blocks[2]["id"].startswith("toolu_") and blocks[2]["name"] == "Read" and blocks[2]["input"] == {}
    assert got[-2][1]["delta"] == {"stop_reason": "tool_use", "stop_sequence": None} and got[-2][1]["usage"]["output_tokens"] == 6
    assert "tool_call>" not in json.dumps(got)


def test_a_round_with_tool_results(on, qwen):  # noqa: F811
    _, client, auth = on
    qwen.script = [call_text("Read", file="x")]
    first = client.post(PATH, headers=auth, json=body(tools=TOOLS, tool_choice={"type": "auto", "disable_parallel_tool_use": True})).json()
    assert first["stop_reason"] == "tool_use" and [b["type"] for b in first["content"]] == ["tool_use"]
    call = first["content"][0]
    qwen.script = ["Ok"]
    r = client.post(PATH, headers=auth, json=body(tools=TOOLS, system=[
        {"type": "text", "text": "x-anthropic-billing-header: cc_version=2; cch=abc;"}, {"type": "text", "text": "You help.", "cache_control": {"type": "ephemeral"}}, {"type": "text", "text": "Rules"}],
        messages=[{"role": "user", "content": "Hi"},
                  {"role": "assistant", "content": [{"type": "thinking", "thinking": "so", "signature": "s"}, {"type": "text", "text": "I look"}, call]},
                  {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call["id"], "content": [{"type": "text", "text": "42"}]},
                                               {"type": "tool_result", "tool_use_id": "t2", "content": "no file", "is_error": True},
                                               {"type": "tool_result", "tool_use_id": "t3"}, {"type": "text", "text": "Go on"}]}]))
    assert r.status_code == 200, r.text
    assert qwen.messages[-1] == [
        {"role": "system", "content": "You help.\n\nRules"}, {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "I look", "reasoning_content": "so",
         "tool_calls": [{"type": "function", "id": call["id"], "function": {"name": "Read", "arguments": {"file": "x"}}}]},
        {"role": "tool", "content": "42", "tool_call_id": call["id"]}, {"role": "tool", "content": "Error: no file", "tool_call_id": "t2"},
        {"role": "tool", "content": "", "tool_call_id": "t3"}, {"role": "user", "content": "Go on"}]


def test_forced_tools_and_off(on, qwen):  # noqa: F811
    _, client, auth = on
    qwen.script = ["<parameter=file>\na\n</parameter>\n</function>\n</tool_call>"]
    r = client.post(PATH, headers=auth, json=body(tools=TOOLS, tool_choice={"type": "tool", "name": "Read"}))
    assert r.json()["content"][0]["input"] == {"file": "a"}
    qwen.script = ["Read>\n</function>\n</tool_call>"]
    assert client.post(PATH, headers=auth, json=body(tools=TOOLS, tool_choice={"type": "any"})).json()["content"][0]["name"] == "Read"
    qwen.script = ["x"]
    assert client.post(PATH, headers=auth, json=body(tools=TOOLS, tool_choice={"type": "none"})).status_code == 200
    assert qwen.tools[-1] is None


@pytest.mark.parametrize("extra", [
    {"messages": []}, {"messages": [{"role": "tool", "content": "x"}]}, {"messages": [{"role": "user", "content": 5}]},
    {"messages": [{"role": "user", "content": [{"type": "image", "source": {}}]}]}, {"messages": [{"role": "user", "content": [{"type": "document"}]}]},
    {"messages": [{"role": "user", "content": [{"type": "tool_result", "content": [{"type": "image"}]}]}]},
    {"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": [{"type": "server_tool_use"}]}]},
    {"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": [{"type": "tool_use", "input": {}}]}]},
    {"messages": [{"role": "assistant", "content": "x"}]}, {"system": 5}, {"system": [{"type": "image"}]}, {"max_tokens": 0}, {"stream": 1},
    {"tools": [{"type": "web_search_20250305", "name": "web_search"}]}, {"tools": [{"name": "a b"}]}, {"tools": "x"}, {"tools": TOOLS * 2},
    {"tools": TOOLS, "tool_choice": {"type": "tool", "name": "Write"}}, {"tool_choice": {"type": "any"}}, {"tool_choice": "auto"},
    {"output_config": {"format": {"type": "json_schema", "schema": {}}}, "stream": True},
])
def test_what_does_not_work_is_refused_in_the_anthropic_shape(on, fake_llm, extra):  # noqa: F811
    _, client, auth = on
    r = client.post(PATH, headers=auth, json=body(**extra))
    assert r.status_code == 400 and not fake_llm.calls
    assert set(r.json()) == {"type", "error"} and r.json()["type"] == "error"
    assert r.json()["error"]["type"] == "invalid_request_error" and len(r.json()["error"]["message"]) > 10


def test_other_errors(on, fake_llm, qwen, app):  # noqa: F811
    ui, client, auth = on
    kind = lambda r: (r.status_code, r.json()["error"]["type"])  # noqa: E731
    assert kind(client.post(PATH, json=body())) == (401, "authentication_error")
    assert kind(client.post(PATH, headers={**auth, "Origin": "http://localhost:8790"}, json=body())) == (403, "permission_error")
    assert kind(client.post(PATH, headers={**auth, "content-type": "application/json"}, content=b"{")) == (400, "invalid_request_error")
    assert kind(client.post(PATH, headers=auth, content=b"x" * (4 * 1024**2 + 1))) == (413, "request_too_large")
    fake_llm.ctx_size = 4000
    r = client.post(PATH, headers=auth, json=body(messages=[{"role": "user", "content": "x " * 9000}]))
    assert r.status_code == 400 and r.json()["error"]["message"].startswith("prompt is too long: 56") and "> 4000 maximum" in r.json()["error"]["message"]
    fake_llm.ctx_size = 0
    app.state.studio._load_gate = lambda: "Busy."
    assert kind(client.post(PATH, headers=auth, json=body())) == (503, "overloaded_error")
    app.state.studio._load_gate = lambda: None
    fake_llm.fail_load = RuntimeError("broken")
    with client.stream("POST", PATH, headers=auth, json=body(stream=True)) as r:
        got = events(r)
    assert got[-1][0] == "error" and got[-1][1]["error"]["type"] == "api_error"
    ui.patch("/api/local-api", json={"enabled": False})
    assert kind(client.post(PATH, headers=auth, json=body())) == (404, "not_found_error")
    assert ui.get("/api/status").json()["local_api"]["active"] == 0


def test_counting_does_not_load_the_model(on, fake_llm):  # noqa: F811
    _, client, auth = on
    r = client.post(PATH + "/count_tokens", headers=auth, json={"model": "x", "messages": [{"role": "user", "content": "x" * 320}], "tools": TOOLS})
    assert r.status_code == 200 and 100 < r.json()["input_tokens"] < 250 and "llm.load" not in fake_llm.log
    assert client.post(PATH + "/count_tokens", headers=auth, json=[]).status_code == 400


def test_json_output_is_checked(on, fake_llm):  # noqa: F811
    _, client, auth = on
    schema = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}
    asked = body(output_config={"format": {"type": "json_schema", "schema": schema}})
    assert client.post(PATH, headers=auth, json=asked).status_code == 422
    fake_llm.script = ['{"title": "A"}']
    assert client.post(PATH, headers=auth, json=asked).json()["content"][0]["text"] == '{"title": "A"}'
    assert "JSON Schema" in fake_llm.messages[-1][0]["content"]


def test_pings_and_a_program_that_leaves(on, app, fake_llm, monkeypatch):  # noqa: F811
    ui, client, auth = on
    monkeypatch.setattr(local_api, "PING_SECONDS", 0.05)
    fake_llm.load_gate = threading.Event()
    threading.Timer(0.4, fake_llm.load_gate.set).start()
    with client.stream("POST", PATH, headers=auth, json=body(stream=True)) as r:
        got = [name for name, _ in events(r)]
    assert got.count("ping") > 2 and got[-1] == "message_stop"
    wait_for(lambda: ui.get("/api/status").json()["local_api"]["active"] == 0)
