"""Local API: JSON answers that keep their promise, clean errors for odd requests."""

from __future__ import annotations

import json
import time

import pytest

from studio_server import enterprise, json_schema
from studio_server.json_schema import Mismatch, SchemaError, check, validate
from test_local_api import app, chat_body, on  # noqa: F401 - fixtures

PATH = "/v1/chat/completions"
PERSON = {
    "type": "object",
    "properties": {"name": {"type": "string", "minLength": 1}, "age": {"type": ["integer", "null"], "minimum": 0},
                   "tags": {"type": "array", "items": {"enum": ["a", "b"]}, "maxItems": 2},
                   "boss": {"$ref": "#"}},
    "required": ["name", "age"], "additionalProperties": False, "description": "A person",
}


def schema_body(schema=PERSON, **extra):
    return {**chat_body(), "response_format": {"type": "json_schema", "json_schema": {"name": "x", "strict": True, "schema": schema}}, **extra}


@pytest.mark.parametrize("value", [
    {"name": "Ä", "age": 3}, {"name": "A", "age": 3.0, "tags": ["a", "b"]}, {"name": "A", "age": None, "boss": {"name": "B", "age": 1}},
])
def test_schema_accepts(value):
    check(PERSON)
    validate(value, PERSON)


@pytest.mark.parametrize(("value", "why"), [
    ([], "type object"), ({"name": "A"}, "“age” is missing"), ({"name": "", "age": 1}, "minLength"),
    ({"name": "A", "age": 1.5}, "age: must be of type"), ({"name": "A", "age": True}, "age"), ({"name": "A", "age": -1}, "minimum"),
    ({"name": "A", "age": 1, "x": 1}, "x: not allowed"), ({"name": "A", "age": 1, "tags": ["c"]}, "tags[0]"),
    ({"name": "A", "age": 1, "boss": {"name": "B"}}, "boss: “age” is missing"),
])
def test_schema_names_the_place(value, why):
    with pytest.raises(Mismatch) as err:
        validate(value, PERSON)
    assert why in str(err.value)


def test_combined_rules_and_json_equality():
    rule = {"anyOf": [{"const": 1}, {"type": "string", "not": {"const": "no"}}]}
    check(rule)
    validate(1.0, rule)
    validate("yes", rule)
    for wrong in (True, "no", 2):
        with pytest.raises(Mismatch):
            validate(wrong, rule)
    with pytest.raises(Mismatch):
        validate(5, {"oneOf": [{"type": "number"}, {"type": "integer"}]})


@pytest.mark.parametrize("schema", [
    {"type": "object", "patternProperties": {}}, {"type": "text"}, {"pattern": "a"}, {"$ref": "https://example.org/x.json"},
    {"$ref": "#/$defs/none"}, {"properties": []}, {"anyOf": []}, {"minimum": "1"}, [], {"if": {}},
])
def test_rules_that_cannot_be_checked_are_refused(on, fake_llm, schema):  # noqa: F811
    with pytest.raises(SchemaError):
        check(schema)
    _, client, headers = on
    r = client.post(PATH, headers=headers, json=schema_body(schema))
    assert r.status_code == 400 and r.json()["error"]["param"] == "response_format"
    assert not fake_llm.calls


@pytest.mark.parametrize(("schema", "place"), [
    ({"title": "abc", "$ref": "#/title"}, "schema.$ref"),
    ({"$ref": "#/default", "default": {"pattern": "^x$"}}, "schema.$ref.pattern"),
    ({"properties": {"a": {"$ref": "#/default/x"}}, "default": {"x": {"$ref": "#/default/y"}, "y": {"if": {}}}}, ".if"),
])
def test_a_reference_leads_only_to_checked_rules(on, fake_llm, schema, place):  # noqa: F811
    _, client, headers = on
    r = client.post(PATH, headers=headers, json=schema_body(schema))
    assert r.status_code == 400 and place in r.json()["error"]["message"]
    assert not fake_llm.calls


def test_long_and_recursive_references_are_accepted():
    check({"$ref": "#"})
    for length in (100, 5_000):  # longer than MAX_DEPTH, longer than Python's stack
        chain = {f"a{i}": {"$ref": f"#/$defs/a{i + 1}"} for i in range(length)}
        schema = {"$defs": {**chain, f"a{length}": {"type": "string"}}, "$ref": "#/$defs/a0"}
        check(schema)
        hidden = {"default": schema["$defs"], "$ref": "#/default/a0"}  # places only the references reach
        check(json.loads(json.dumps(hidden).replace("$defs", "default")))


def test_endless_schemas_end():
    loop = {"$defs": {"a": {"anyOf": [{"$ref": "#/$defs/a"}, {"$ref": "#/$defs/a"}]}}, "$ref": "#/$defs/a"}
    check(loop)
    with pytest.raises(RecursionError):
        validate(1, loop)
    wide = {"anyOf": [{"type": "array", "items": {"$ref": "#"}}] * 4 + [{"type": "string"}]}
    value = 1
    for _ in range(30):
        value = [value]
    with pytest.raises((RecursionError, Mismatch)):
        validate(value, wide)
    assert json_schema.MAX_STEPS <= 200_000


@pytest.mark.parametrize("leaf", [
    {"enum": [f"value {i}" for i in range(20_000)]}, {"const": list(range(20_000))}, {"type": ["string"] * 20_000},
    {"$ref": "#/default" + "/x" * 5_000},
])
def test_a_large_rule_is_not_paid_for_at_every_test(leaf):
    """2^14 tests of the same long rule: without a limit on its size this holds the server for minutes."""
    place = {"type": "string"}
    for _ in range(5_000):
        place = {"x": place}
    schema = {"$ref": "#/$defs/n0", "default": place if "$ref" in leaf else None, "$defs": {"n14": leaf}}
    for i in range(14):
        schema["$defs"][f"n{i}"] = {"anyOf": [{"$ref": f"#/$defs/n{i + 1}"}] * 2}
    started = time.process_time()
    with pytest.raises((Mismatch, RecursionError)):
        validate(1, schema)
    assert time.process_time() - started < 5


def test_equality_of_whole_values():
    pairs = [[1, 1.0, True], [{"a": [1, {"b": None}]}, {"a": [1.0, {"b": None}]}, {"a": [True, {"b": None}]}],
             [[1, 2], [1.0, 2.0], [2, 1]], [0, -0.0, False], [1e30, 10**30 // 10**30 * int(1e30), "1e30"], [None, None, "None"]]
    for value, equal, other in pairs:
        validate(value, {"enum": ["x", equal]})
        validate(value, {"const": equal})
        for rule in ({"enum": ["x", other]}, {"const": other}):
            with pytest.raises(Mismatch, match="must be"):
                validate(value, rule)
        validate([value, other], {"uniqueItems": True})
        with pytest.raises(Mismatch, match="twice"):
            validate([value, other, equal], {"uniqueItems": True})
    validate(list(range(5_000)), {"uniqueItems": True, "items": {"type": "integer"}})  # a long list stays possible


def test_schema_answer_in_a_code_fence(on, fake_llm):  # noqa: F811
    _, client, headers = on
    fake_llm.script = ["```json\n", '{"name": "A", "age": 3}', "\n```"]
    r = client.post(PATH, headers=headers, json=schema_body())
    assert r.status_code == 200 and json.loads(r.json()["choices"][0]["message"]["content"]) == {"name": "A", "age": 3}
    assert "JSON Schema" in fake_llm.messages[-1][0]["content"] and len(fake_llm.calls) == 1


def test_a_wrong_answer_is_repaired_once(on, app, fake_llm, monkeypatch):  # noqa: F811
    _, client, headers = on
    answers = [['{"name": "A"}'], ['{"name": "A", "age": 3}']]
    stream = fake_llm.stream

    def next_answer(*args, **kw):
        fake_llm.script = answers.pop(0)
        return stream(*args, **kw)

    monkeypatch.setattr(fake_llm, "stream", next_answer)
    r = client.post(PATH, headers=headers, json=schema_body())
    assert r.status_code == 200 and '"age": 3' in r.json()["choices"][0]["message"]["content"]
    assert "“age” is missing" in fake_llm.messages[-1][-1]["content"]
    assert r.json()["usage"]["prompt_tokens"] == 20  # both runs count
    answers[:] = [["no"], ["still no"]]
    r = client.post(PATH, headers=headers, json=schema_body())
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_model_output"
    assert app.state.studio.local_api.active == 0


@pytest.mark.parametrize("fmt", ["json_object", "json_schema"])
def test_a_cut_answer_names_max_tokens(on, fake_llm, fmt):  # noqa: F811
    _, client, headers = on
    fake_llm.script, fake_llm.finish_reason = ['{"name": "A'], "length"
    body = schema_body(max_tokens=20)
    if fmt == "json_object":
        body["response_format"] = {"type": fmt}
    r = client.post(PATH, headers=headers, json=body)
    error = r.json()["error"]
    assert r.status_code == 422 and error["code"] == "output_truncated" and error["param"] == "max_tokens"
    assert "20" in error["message"] and len(fake_llm.calls) == 1


@pytest.mark.parametrize(("extra", "param"), [
    ({"tools": [{"type": "function"}]}, "tools"), ({"tool_choice": "required"}, "tool_choice"),
    ({"functions": [{}]}, "functions"), ({"tools": [], "tool_choice": "none"}, None), ({"tool_choice": "auto"}, None),
])
def test_tools_are_refused_only_when_needed(on, extra, param):  # noqa: F811
    _, client, headers = on
    r = client.post(PATH, headers=headers, json=chat_body(**extra))
    assert r.status_code == (400 if param else 200)
    if param:
        assert r.json()["error"]["param"] == param


@pytest.mark.parametrize("raw", [
    '{"messages": [{"role": "user", "content": "x"}], "max_tokens": NaN}',
    '{"messages": [{"role": "user", "content": "x"}], "max_tokens": Infinity}',
    '{"messages": [{"role": "user", "content": "x"}], "max_tokens": ' + "9" * 400 + "}",
    '{"messages": [{"role": "user", "content": "x"}], "temperature": ' + "9" * 400 + "}",
    '{"messages": [{"role": "user", "content": "x"}], "temperature": NaN}',
    "[" * 100_000,
])
def test_odd_numbers_and_nesting_get_a_clean_400(on, raw):  # noqa: F811
    _, client, headers = on
    r = client.post(PATH, headers=headers, content=raw)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_request"


def test_embeddings_refuse_deep_nesting(on, app, monkeypatch):  # noqa: F811
    _, client, headers = on
    monkeypatch.setattr(app.state.studio.local_api, "embeddings_available", lambda: True)
    assert client.post("/v1/embeddings", headers=headers, content="[" * 100_000).status_code == 400


def test_status_says_off_where_the_mode_blocks_the_api(on, app, monkeypatch):  # noqa: F811
    api = app.state.studio.local_api
    assert api.status_view()["enabled"] is True
    monkeypatch.setattr(enterprise, "enabled", lambda: True)
    assert api.status_view()["enabled"] is False
    assert api.view()["enabled"] is True  # the switch itself keeps its place for later
