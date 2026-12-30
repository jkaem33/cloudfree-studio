"""A workflow the chat model drafts from a description."""
import json

import pytest

from studio_server import enterprise
from studio_server.flow_draft import PROMPT, nodes
from studio_server.schedules import Spec

PATH = "/api/workspace/step/draft"
GOOD = {"steps": [{"kind": "ask", "instruction": "Fasse zusammen.", "after": [], "only_if": ""},
                  {"kind": "ask", "instruction": "Liste die Termine.", "after": []},
                  {"kind": "join", "after": [1, 2, 2]}]}


@pytest.fixture
def answers(client, fake_llm):
    """The model writes these answers one after the other."""
    client.app.state.studio.local_api.check_model = lambda *args, **kw: 0
    original = fake_llm.stream

    def script(*texts):
        left = list(texts)
        fake_llm.messages.clear()

        def stream(prompt, max_tokens, **opts):
            fake_llm.script = [left.pop(0)]
            return original(prompt, max_tokens, **opts)

        fake_llm.stream = stream
    return script


def test_the_draft_is_a_graph_the_editor_and_a_schedule_accept(client, answers, fake_llm):
    answers("Here it is:\n```json\n" + json.dumps(GOOD) + "\n```")
    answer = client.post(PATH, json={"description": "Kurz und mit Terminen"})
    graph = answer.json()["nodes"]
    assert [(n["id"], n["parents"], n["kind"]) for n in graph] == [(1, [], "infer"), (2, [], "infer"), (3, [1, 2], "mergeText")]
    Spec(name="x", graph=graph, text="t", minutes=60, approved=True)
    assert [m["content"] for m in fake_llm.messages[0]] == [PROMPT, "Kurz und mit Terminen"]


def test_one_repair_round_with_the_reason(client, answers, fake_llm):
    answers('{"steps": [{"instruction": "A", "after": [2]}, {"instruction": "B"}]}', json.dumps(GOOD))
    assert client.post(PATH, json={"description": "x"}).status_code == 200
    assert "may only name earlier steps" in fake_llm.messages[1][1]["content"]
    answers("no", "still no", json.dumps(GOOD))
    answer = client.post(PATH, json={"description": "x"})
    assert answer.status_code == 422 and len(fake_llm.messages) == 2


@pytest.mark.parametrize("wrong", ["", "[]", '{"steps": []}', json.dumps({"steps": [{"instruction": "x"}] * 17}),
                                   '{"steps": [{"kind": "shell", "instruction": "rm"}]}', '{"steps": [{"kind": "ask", "instruction": " "}]}'])
def test_what_is_no_workflow_is_refused(wrong):
    with pytest.raises(ValueError):
        nodes(wrong)


def test_the_policy_for_workflows_covers_the_draft(monkeypatch):
    monkeypatch.setattr(enterprise, "tool_allowed", lambda name: name != "workflows")
    assert enterprise.blocked("POST", PATH)
