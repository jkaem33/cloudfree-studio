"""The filter that keeps tool calls out of a chat answer (chat_tool.ToolCallFilter)."""
import pytest

from studio_server.chat_tool import OPEN_TAG, TOOL_NAME, ToolCallFilter, parse_calls

from conftest import read_sse

CALL = f"<tool_call>\n<function={TOOL_NAME}>\n<parameter=prompt>\na red fox\n</parameter>\n</function>\n</tool_call>"
JSON_CALL = f'<tool_call>\n{{"name": "{TOOL_NAME}", "arguments": {{"prompt": "a red fox"}}}}\n</tool_call>'
OTHER = "<tool_call>\n<function=get_weather>\n<parameter=city>\nUlm\n</parameter>\n</function>\n</tool_call>"
OTHER_JSON = '<tool_call>\n{"name": "get_weather", "arguments": {"city": "Ulm"}}\n</tool_call>'


def run(text, size, names=(TOOL_NAME,)):
    """What the person sees at each moment, and the filter afterwards."""
    f, seen = ToolCallFilter(names), [""]
    for i in range(0, len(text), size):
        seen.append(seen[-1] + f.feed(text[i:i + size]))
    seen.append(seen[-1] + f.flush())
    return seen, f


@pytest.mark.parametrize("text", [
    "Qwen starts a call with `<tool_call>` and ends it with `</tool_call>`.\n\nThen Studio reads it.",
    "The tag <tool_call> begins a call, and more text follows.", "The tag is <tool_call>", "The tag is <tool_call>\n",
    "Like <tool_call>{name}</tool_call>. More.", "It looks so:\n\n<tool_call>\n{\"name\": …, \"arguments\": …}\n</tool_call>\nMore.",
    f"An example:\n\n```xml\n{OTHER}\n```\n\nMore.", f"1. An example:\n   ~~~json\n   {OTHER_JSON}\n   ~~~\n\nMore.",
    f"Short: `{OTHER}`, and more.", "```\n<tool_call>\n{\"name\": …}\n</tool_call>\n```\nMore.", "```\n<tool_call>\n<function=get_",
    "<tool_call>" + " " * 3000 + "x", "a < b <tool", "x <function=y> z", ""])
def test_a_call_that_is_only_mentioned_stays_text(text):
    for size in (*range(1, 14), 100, 100_000):
        seen, f = run(text, size)
        assert seen[-1] == text and not f.started and f.raw == ""


@pytest.mark.parametrize("call", [CALL, JSON_CALL, OTHER, OTHER_JSON])
@pytest.mark.parametrize("before", ["", "Here it is.\n\n", "It begins with `<tool_call>`.\n", "a <b> c ",
                                    f"An example:\n```\n{OTHER}\n```\nNow yours:\n"])
def test_a_real_call_is_never_shown(call, before):
    text = before + call + "\nbehind"
    for size in (*range(1, 14), 100, 100_000):
        seen, f = run(text, size)
        assert all(before.startswith(part) for part in seen) and seen[-1] == before
        assert f.raw == call + "\nbehind" and parse_calls(f.raw)[0]["name"] in (TOOL_NAME, "get_weather")


def test_a_call_that_breaks_off_is_never_shown():
    """Stopped or cut at the length limit, at every possible place behind the tag."""
    for call in (CALL, JSON_CALL, OTHER):
        for end in range(len(OPEN_TAG), len(call)):
            for size in (1, 7, 100_000):
                seen, f = run("Here.\n\n" + call[:end], size)
                assert f.raw == call[:end]  # or the prompt cache would count as equal to what is saved
                assert seen[-1] == "Here.\n\n" and max(map(len, seen)) == len(seen[-1]), call[:end]
    assert run("Here: " + CALL[:20], 3)[0][-1] == "Here: "


def test_a_real_call_in_a_code_block_counts():
    for call in (CALL, JSON_CALL):
        seen, f = run("Here:\n```\n" + call + "\n```", 5)
        assert seen[-1] == "Here:\n```\n" and parse_calls(f.raw)[0]["arguments"] == {"prompt": "a red fox"}


def test_a_call_without_the_opening_tag():
    seen, f = run("Here.\n" + CALL.removeprefix("<tool_call>\n"), 4)
    assert seen[-1] == "Here.\n" and parse_calls(f.raw) == [{"name": TOOL_NAME, "arguments": {"prompt": "a red fox"}}]
    assert run(OTHER.removeprefix("<tool_call>\n"), 4)[0][-1] == OTHER.removeprefix("<tool_call>\n")  # no tool of this answer


def test_an_answer_about_tool_calls_arrives_whole(client, fake_llm):
    chat = client.post("/api/chats").json()
    said = f"A call begins with `<tool_call>`:\n\n```xml\n{OTHER}\n```\n\nThen Studio answers."
    fake_llm.script = [said[i:i + 6] for i in range(0, len(said), 6)]
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "How do you call a tool?"}) as r:
        events = read_sse(r)
    assert fake_llm.tools[-1], "without a tool there is no filter"
    assert "".join(d["text"] for e, d in events if e == "token") == said
    message = events[-1][1]["message"]
    assert message["content"] == said and not message.get("auftraege")
