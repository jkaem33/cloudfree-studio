"""Local OpenAI-compatible API: settings, token, chat completions (stream and not), limits, queue (local_api.py)."""

from __future__ import annotations

import io
import json
import threading
import time
import zipfile
from urllib.parse import quote

import numpy as np
import pytest
from fastapi.testclient import TestClient

from studio_server import local_api
from studio_server.embedding_llamacpp import TextTooLong
from studio_server.llm import MAX_TOKENS, sampling_for
from studio_server.logs import redact

from conftest import mode_is, wait_for

BASE = "http://127.0.0.1:8790"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def ui(app) -> TestClient:
    """One client per app (one lifespan, one event loop). Like curl or an editor: no Origin and no
    Sec-Fetch headers; the interface's requests look the same from the server's side."""
    return TestClient(app, base_url=BASE, client=("127.0.0.1", 50000), headers={"X-Cloudfree-Lang": "en"})


@pytest.fixture
def app(make_app, settings):
    settings.model_dir.mkdir(parents=True, exist_ok=True)  # a chat model is "installed"
    return make_app()


@pytest.fixture
def on(app):
    """API enabled: (ui client, program client, auth headers)."""
    with ui(app) as u:
        p = u
        assert u.patch("/api/local-api", json={"enabled": True}).json()["enabled"] is True
        token = u.get("/api/local-api/token").json()["token"]
        yield u, p, {"Authorization": f"Bearer {token}"}


def chat_body(**extra):
    return {"model": "anything", "messages": [{"role": "system", "content": "Be brief."},
                                              {"role": "user", "content": "Hi"}], **extra}


def sse_data(response) -> list:
    out = []
    for line in response.iter_lines():
        if line.startswith("data: "):
            value = line[6:]
            out.append(value if value == "[DONE]" else json.loads(value))
    return out


# ---- settings and token ---------------------------------------------------------------------
def test_off_by_default_and_absent(app, settings):
    with ui(app) as u:
        p = u
        view = u.get("/api/local-api").json()
        assert view["enabled"] is False and view["has_token"] is False and view["token_hint"] is None
        assert view["base_url"] == "http://127.0.0.1:8790/v1" and view["embeddings"] is False
        assert view["anthropic_base_url"] == "http://127.0.0.1:8790" and view["context_length"] == 65536
        assert view["limits"] == {"requests_per_minute": 240, "max_body_bytes": 4 * 1048576, "max_tokens": 8192,
                                  "max_messages": 2000, "max_waiting": 4}
        assert view["stats"] == {"requests": 0, "last_at": None, "active": 0}
        assert u.get("/api/status").json()["local_api"] == {"enabled": False, "active": 0}
        assert u.get("/api/local-api/token").status_code == 404
        for method, path in (("GET", "/v1/models"), ("POST", "/v1/chat/completions"), ("GET", "/v1/x"),
                             ("POST", "/v1/embeddings")):
            r = p.request(method, path, headers={"Authorization": "Bearer cfs_x"})
            assert r.status_code == 404, path
            err = r.json()["error"]
            assert err["code"] == "not_enabled" and err["type"] == "invalid_request_error" and err["param"] is None
        assert not settings.data_path("local_api").exists()


def test_enable_creates_a_private_token_that_survives_toggling(app, settings, make_app):
    with ui(app) as u:
        view = u.patch("/api/local-api", json={"enabled": True}).json()
        token = u.get("/api/local-api/token").json()["token"]
        assert token.startswith("cfs_") and len(token) > 40
        assert view["has_token"] is True and view["token_hint"] == f"cfs_…{token[-4:]}"
        assert token not in json.dumps(view)
        path = settings.data_path("local_api")
        assert path.name == ("lokale-api.json" if settings.is_legacy else "local-api.json")
        assert mode_is(path, 0o600)
        assert json.loads(path.read_text())["token"] == token
        assert u.get("/api/local-api/token").headers["cache-control"] == "no-store"
        assert u.get("/api/status").json()["local_api"] == {"enabled": True, "active": 0}
        u.patch("/api/local-api", json={"enabled": False})
        assert u.get("/api/local-api/token").json()["token"] == token
        u.patch("/api/local-api", json={"enabled": True})
        assert u.get("/api/local-api/token").json()["token"] == token
        assert u.patch("/api/local-api", json={"enabled": "yes"}).status_code == 422
    # survives a restart
    with ui(make_app()) as u:
        assert u.get("/api/local-api").json()["enabled"] is True
        assert u.get("/api/local-api/token").json()["token"] == token


def test_a_widely_readable_file_is_tightened(app, settings, make_app):
    import os

    if os.name != "posix":
        pytest.skip("POSIX permission bits")
    path = settings.data_path("local_api")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"enabled": True, "token": "cfs_" + "a" * 43, "created_at": None}))
    os.chmod(path, 0o644)
    make_app()
    assert mode_is(path, 0o600)


def test_bad_file_content_means_off(settings, make_app):
    path = settings.data_path("local_api")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"enabled": True, "token": "not-a-token"}))
    with ui(make_app()) as u:
        assert u.get("/api/local-api").json()["enabled"] is False


def test_authentication(on):
    u, p, auth = on
    assert p.get("/v1/models", headers=auth).status_code == 200
    for headers in ({}, {"Authorization": "Bearer cfs_wrong"}, {"Authorization": auth["Authorization"][7:]},
                    {"Authorization": "Basic " + auth["Authorization"][7:]}, {"Authorization": "Bearer "}):
        r = p.get("/v1/models", headers=headers)
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "invalid_api_key" and r.json()["error"]["type"] == "authentication_error"
        assert r.headers["www-authenticate"].startswith("Bearer")
    # lower-case scheme is fine
    assert p.get("/v1/models", headers={"Authorization": "bearer " + auth["Authorization"][7:]}).status_code == 200


def test_regenerate_invalidates_the_old_token_at_once(on):
    u, p, auth = on
    new = u.post("/api/local-api/token").json()["token"]
    assert new != auth["Authorization"][7:]
    assert p.get("/v1/models", headers=auth).status_code == 401
    assert p.get("/v1/models", headers={"Authorization": f"Bearer {new}"}).status_code == 200


def test_models_lists_the_active_chat_model(on):
    u, p, auth = on
    body = p.get("/v1/models", headers=auth).json()
    assert body["object"] == "list" and len(body["data"]) == 1
    entry = body["data"][0]
    assert entry["object"] == "model" and entry["owned_by"] == "cloudfree-studio"
    assert entry["id"] == u.get("/api/local-api").json()["model"]
    stats = u.get("/api/local-api").json()["stats"]
    assert stats["requests"] == 1 and stats["last_at"]


# ---- chat completions -----------------------------------------------------------------------
def test_non_streaming_completion(on, fake_llm):
    u, p, auth = on
    r = p.post("/v1/chat/completions", headers=auth, json=chat_body())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["object"] == "chat.completion" and body["id"].startswith("chatcmpl-")
    assert body["model"] == u.get("/api/local-api").json()["model"]
    choice = body["choices"][0]
    assert choice == {"index": 0, "message": {"role": "assistant", "content": "Hallo Welt!"}, "finish_reason": "stop"}
    assert body["usage"] == {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}
    # exactly the given messages, no base instruction, no tools, no prompt cache
    assert fake_llm.messages[-1] == [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hi"}]
    assert fake_llm.tools[-1] is None and "cache" not in fake_llm.calls[-1]
    assert fake_llm.calls[-1]["max_tokens"] == MAX_TOKENS
    assert fake_llm.calls[-1]["sampling"] == sampling_for("normal", False)
    # no chat saved
    assert u.get("/api/chats").json() == []
    assert u.get("/api/status").json()["local_api"]["active"] == 0


def test_streaming_completion(on, fake_llm):
    u, p, auth = on
    with p.stream("POST", "/v1/chat/completions", headers=auth,
                  json=chat_body(stream=True, stream_options={"include_usage": True})) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        assert "access-control-allow-origin" not in r.headers
        chunks = sse_data(r)
    assert chunks[-1] == "[DONE]"
    objs = chunks[:-1]
    assert all(c["object"] == "chat.completion.chunk" and c["id"] == objs[0]["id"] for c in objs)
    assert objs[0]["choices"][0]["delta"] == {"role": "assistant", "content": ""}
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in objs if c["choices"])
    assert text == "Hallo Welt!"
    finals = [c for c in objs if c["choices"] and c["choices"][0]["finish_reason"]]
    assert len(finals) == 1 and finals[0]["choices"][0]["finish_reason"] == "stop"
    assert objs[-1]["choices"] == [] and objs[-1]["usage"]["total_tokens"] == 13
    # without include_usage: no usage chunk
    with p.stream("POST", "/v1/chat/completions", headers=auth, json=chat_body(stream=True)) as r:
        chunks = sse_data(r)
    assert all("usage" not in c for c in chunks[:-1])


@pytest.mark.parametrize("stream_mode", [False, True])
def test_reasoning_goes_to_reasoning_content(on, fake_llm, stream_mode):
    u, p, auth = on
    fake_llm.script = ["Ich denke", "</think>", "Antwort", "."]
    if stream_mode:
        with p.stream("POST", "/v1/chat/completions", headers=auth, json=chat_body(stream=True, reasoning=True)) as r:
            chunks = sse_data(r)[:-1]
        reasoning = "".join(c["choices"][0]["delta"].get("reasoning_content", "") for c in chunks if c["choices"])
        content = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c["choices"])
    else:
        body = p.post("/v1/chat/completions", headers=auth,
                      json=chat_body(chat_template_kwargs={"enable_thinking": True})).json()
        reasoning = body["choices"][0]["message"]["reasoning_content"]
        content = body["choices"][0]["message"]["content"]
    assert reasoning.strip() == "Ich denke" and content.strip() == "Antwort."
    assert fake_llm.calls[-1]["sampling"] == sampling_for("normal", True)


def test_options_map_to_studio_settings(on, fake_llm):
    u, p, auth = on
    p.post("/v1/chat/completions", headers=auth, json=chat_body(max_tokens=100000, temperature=0.1, top_p=0.5,
                                                                 seed=3, stop=["x"], presence_penalty=1, n=1))
    assert fake_llm.calls[-1]["max_tokens"] == MAX_TOKENS
    assert fake_llm.calls[-1]["sampling"] == sampling_for("praezise", False)
    p.post("/v1/chat/completions", headers=auth, json=chat_body(max_completion_tokens=50, temperature=1.2))
    assert fake_llm.calls[-1]["max_tokens"] == 50 and fake_llm.calls[-1]["sampling"] == sampling_for("kreativ", False)
    # content parts with text, the "developer" role and an empty assistant turn
    p.post("/v1/chat/completions", headers=auth, json={"messages": [
        {"role": "developer", "content": [{"type": "text", "text": "Rules"}]},
        {"role": "user", "content": [{"type": "text", "text": "A"}, {"type": "text", "text": "B"}]},
        {"role": "assistant", "content": None},
        {"role": "user", "content": "C"}]})
    assert fake_llm.messages[-1] == [{"role": "system", "content": "Rules"}, {"role": "user", "content": "A\nB"},
                                     {"role": "assistant", "content": ""}, {"role": "user", "content": "C"}]
    fake_llm.finish_reason = "length"
    body = p.post("/v1/chat/completions", headers=auth, json=chat_body()).json()
    assert body["choices"][0]["finish_reason"] == "length"


@pytest.mark.parametrize("name,value", [
    ("logprobs", True), ("top_logprobs", 5), ("logit_bias", {"50256": -100}),
    ("modalities", ["text", "audio"]), ("modalities", "audio"), ("audio", {"voice": "alloy", "format": "wav"}),
])
def test_what_the_answer_could_not_contain_is_refused(on, name, value):
    client, _, auth = on
    for stream in (False, True):
        r = client.post("/v1/chat/completions", json=chat_body(**{name: value}, stream=stream), headers=auth)
        error = r.json()["error"]
        assert r.status_code == 400 and set(error) == {"message", "type", "param", "code"}
        assert (error["param"], error["type"], error["code"]) == (name, "invalid_request_error", "invalid_request")
        assert name in error["message"]


def test_switched_off_and_ignored_fields_are_accepted(on):
    client, _, auth = on
    off = {"logprobs": False, "top_logprobs": None, "logit_bias": {}, "modalities": ["text"], "audio": None}
    ignored = {"top_p": 0.5, "stop": ["x"], "seed": 1, "presence_penalty": 0.1, "frequency_penalty": 0.1, "user": "u",
               "metadata": {"a": "b"}, "store": False, "service_tier": "auto", "parallel_tool_calls": True,
               "reasoning_effort": "low", "verbosity": "low", "prediction": None}
    r = client.post("/v1/chat/completions", json=chat_body(**off, **ignored), headers=auth)
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("body,code", [
    (chat_body(n=2), "n_unsupported"),
    ({"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:x"}}]}]},
     "unsupported_content"),
    ({"messages": []}, "invalid_request"),
    ({"messages": "hi"}, "invalid_request"),
    ({"messages": [{"role": "tool", "content": "x"}]}, "invalid_request"),
    ({"messages": [{"role": "user", "content": 5}]}, "invalid_request"),
    ({"messages": [{"role": "system", "content": "only system"}]}, "invalid_request"),
    ({"messages": [{"role": "user", "content": "x"}] * 2001}, "invalid_request"),
    (chat_body(stream="yes"), "invalid_request"),
    (chat_body(temperature="hot"), "invalid_request"),
    (chat_body(max_tokens=0), "invalid_request"),
    ([1, 2], "invalid_request"),
])
def test_invalid_requests(on, body, code):
    u, p, auth = on
    r = p.post("/v1/chat/completions", headers=auth, json=body)
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["code"] == code and err["type"] == "invalid_request_error" and err["message"]


def test_invalid_json_and_error_language(on):
    u, p, auth = on
    r = p.post("/v1/chat/completions", headers={**auth, "Content-Type": "application/json"}, content=b"{nope")
    assert r.status_code == 400 and r.json()["error"]["message"].startswith("Invalid request")
    r = p.post("/v1/chat/completions", headers={**auth, "X-Cloudfree-Lang": "de"}, json={"messages": []})
    assert r.json()["error"]["message"].startswith("Ungültige Anfrage")


def test_context_too_long(on, fake_llm):
    u, p, auth = on
    fake_llm.ctx_size = 1000
    r = p.post("/v1/chat/completions", headers=auth, json=chat_body())
    assert r.status_code == 400 and r.json()["error"]["code"] == "context_length_exceeded"
    assert p.post("/v1/chat/completions", headers=auth, json=chat_body(max_tokens=200)).status_code == 200


def test_no_model_and_blocked_model(make_app, settings):
    with ui(make_app()) as u:  # no model folder: needs setup
        p = u
        u.patch("/api/local-api", json={"enabled": True})
        auth = {"Authorization": "Bearer " + u.get("/api/local-api/token").json()["token"]}
        r = p.post("/v1/chat/completions", headers=auth, json=chat_body())
        assert r.status_code == 503 and r.json()["error"] == {
            "message": r.json()["error"]["message"], "type": "server_error", "code": "no_model", "param": None}


def test_model_blocked_by_the_load_gate(on, app):
    u, p, auth = on
    app.state.studio._load_gate = lambda: "The image engine is being checked."
    r = p.post("/v1/chat/completions", headers=auth, json=chat_body())
    assert r.status_code == 503 and r.json()["error"]["code"] == "model_blocked"
    assert "being checked" in r.json()["error"]["message"]


# ---- limits ---------------------------------------------------------------------------------
def test_requests_per_minute(on, app):
    u, p, auth = on
    clock = Clock()
    app.state.studio.local_api.guard.clock = clock
    for _ in range(local_api.REQUESTS_PER_MINUTE):
        assert p.get("/v1/models", headers=auth).status_code == 200
    r = p.get("/v1/models", headers=auth)
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
    assert r.json()["error"]["type"] == "rate_limit_error" and int(r.headers["retry-after"]) >= 1
    clock.now += 61
    assert p.get("/v1/models", headers=auth).status_code == 200


def test_failed_authentications_lock_the_api(on, app):
    u, p, auth = on
    clock = Clock()
    app.state.studio.local_api.guard.clock = clock
    for _ in range(local_api.FAILED_AUTH_LIMIT):
        assert p.get("/v1/models", headers={"Authorization": "Bearer cfs_guess"}).status_code == 401
    assert p.get("/v1/models", headers=auth).status_code == 200  # not yet
    assert p.get("/v1/models", headers={"Authorization": "Bearer cfs_guess"}).status_code == 401
    r = p.get("/v1/models", headers=auth)  # locked, even with the right token
    assert r.status_code == 429 and r.headers["retry-after"] == "60"
    clock.now += 61
    assert p.get("/v1/models", headers=auth).status_code == 200


def test_body_size_limit(on):
    u, p, auth = on
    big = chat_body(messages=[{"role": "user", "content": "x" * (4 * 1024 * 1024)}])
    r = p.post("/v1/chat/completions", headers=auth, json=big)
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"


# ---- queue interplay ------------------------------------------------------------------------
def test_waits_for_an_image_job_and_limits_waiting_requests(on, app, fake_llm, fake_engine, log):
    u, p, auth = on
    fake_engine.configure(hold_at=1)
    u.post("/api/jobs", json={"prompt": "a fox", "preset": "entwurf", "width": 1216, "height": 896})
    wait_for(lambda: fake_engine.holding)
    results: list = [None] * 5

    def call(i):
        results[i] = p.post("/v1/chat/completions", headers=auth, json=chat_body(stream=i == 0))
        if i == 0:
            results[i] = (results[i].status_code, results[i].text)

    threads = [threading.Thread(target=call, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    wait_for(lambda: u.get("/api/status").json()["local_api"]["active"] == 5)
    # 1 running + 4 waiting: the sixth is refused
    r = p.post("/v1/chat/completions", headers=auth, json=chat_body())
    assert r.status_code == 429 and "4 are waiting" in r.json()["error"]["message"]
    # the idle work sees the waiting answers as "Qwen is answering"
    assert app.state.studio.assistant.api_runs
    fake_engine.release()
    for t in threads:
        t.join(20)
    assert results[0][0] == 200 and "data: [DONE]" in results[0][1]
    assert all(r.status_code == 200 for r in results[1:])
    assert log.index("engine.run") < log.index("llm.load")
    assert u.get("/api/status").json()["local_api"]["active"] == 0
    # the model unloads after the idle time like after a chat
    assert u.get("/api/status").json()["llm"]["unload_at"] is not None


def test_ping_while_waiting(on, app, fake_engine, monkeypatch):
    u, p, auth = on
    monkeypatch.setattr(local_api, "PING_SECONDS", 0.05)
    fake_engine.configure(hold_at=1)
    u.post("/api/jobs", json={"prompt": "a fox", "preset": "entwurf", "width": 1216, "height": 896})
    wait_for(lambda: fake_engine.holding)
    threading.Timer(0.5, fake_engine.release).start()
    lines = []
    with p.stream("POST", "/v1/chat/completions", headers=auth, json=chat_body(stream=True)) as r:
        for line in r.iter_lines():
            lines.append(line)
    assert ": ping" in lines and "data: [DONE]" in lines
    assert lines.index(": ping") < next(i for i, x in enumerate(lines) if '"content": "Hallo"' in x)


def test_switching_off_stops_running_answers(on, app, fake_llm):
    u, p, auth = on
    fake_llm.script = ["x"] * 200
    fake_llm.token_delay = 0.02
    out = {}

    def call():
        with p.stream("POST", "/v1/chat/completions", headers=auth, json=chat_body(stream=True)) as r:
            out["chunks"] = sse_data(r)

    t = threading.Thread(target=call)
    t.start()
    wait_for(lambda: fake_llm.yielded > 3)
    u.patch("/api/local-api", json={"enabled": False})
    t.join(10)
    assert fake_llm.yielded < 200 and out["chunks"][-1] == "[DONE]"
    # a program must see that something is missing
    assert out["chunks"][-2]["error"]["code"] == "stopped"
    assert not any(c["choices"][0]["finish_reason"] for c in out["chunks"][:-2])
    assert p.get("/v1/models", headers=auth).status_code == 404


@pytest.mark.parametrize(("path", "stream", "extra"), [
    ("/v1/chat/completions", False, {}), ("/v1/chat/completions", False, {"response_format": {"type": "json_object"}}),
    ("/v1/messages", False, {}), ("/v1/messages", True, {})])
def test_an_answer_studio_stopped_is_an_error_everywhere(on, fake_llm, path, stream, extra):
    _, p, auth = on
    fake_llm.script, fake_llm.finish_reason = ['{"a": 1}'], "stopped"
    r = p.post(path, headers=auth, json=chat_body(stream=stream, max_tokens=100, **extra))
    if stream:
        assert "event: error" in r.text and "message_stop" not in r.text and "Studio stopped" in r.text
    else:
        assert r.status_code == 503 and "Studio stopped" in r.json()["error"]["message"]
    assert len(fake_llm.calls) == 1


@pytest.mark.anyio
async def test_a_disconnect_stops_the_answer():
    """The SSE generator's cleanup (client gone) stops the run and frees the slot."""
    import asyncio

    class FakeRun:
        finished = False
        stopped = False

        def request_stop(self):
            self.stopped = True

    run = FakeRun()
    queue: asyncio.Queue = asyncio.Queue()
    await queue.put(("token", {"text": "a"}))
    pump = asyncio.create_task(asyncio.sleep(10))
    released = []
    gen = local_api._stream(run, queue, pump, lambda: released.append(1), "chatcmpl-x", 1, "m", False)
    first = await gen.__anext__()
    assert b'"role": "assistant"' in first
    await gen.__anext__()
    await gen.aclose()
    await asyncio.sleep(0)
    assert run.stopped and released == [1] and pump.cancelled()


def test_ui_chat_and_api_take_turns(on, app, fake_llm):
    u, p, auth = on
    fake_llm.script = ["a"] * 30
    fake_llm.token_delay = 0.01
    chat = u.post("/api/chats").json()
    out = {}

    def api_call():
        out["api"] = p.post("/v1/chat/completions", headers=auth, json=chat_body()).json()

    t = threading.Thread(target=api_call)
    t.start()
    wait_for(lambda: fake_llm.yielded > 0)
    with u.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hallo"}) as r:
        text = r.read().decode()
    t.join(10)
    assert "event: done" in text and out["api"]["choices"][0]["message"]["content"] == "a" * 30
    # the UI answer waited for the API answer (one model, one workbench)
    assert "event: waiting" in text


# ---- embeddings -----------------------------------------------------------------------------
class FakeEmbedder:
    def __init__(self):
        self._loaded = False
        self.calls = []

    @property
    def loaded(self):
        return self._loaded

    def load(self):
        self._loaded = True

    def embed(self, texts, query=False, whole=False):
        self.load()
        self.calls.append((list(texts), query))
        if whole and any("too long" in t for t in texts):
            raise TextTooLong(next(i for i, t in enumerate(texts) if "too long" in t))
        return np.stack([np.full(4, float(len(t)), np.float32) for t in texts])

    def unload(self):
        self._loaded = False


def test_embeddings_when_a_model_exists(make_app, settings):
    settings.model_dir.mkdir(parents=True, exist_ok=True)
    emb = FakeEmbedder()
    app = make_app(embed_backend=emb)
    with ui(app) as u:
        p = u
        u.patch("/api/local-api", json={"enabled": True})
        auth = {"Authorization": "Bearer " + u.get("/api/local-api/token").json()["token"]}
        assert u.get("/api/local-api").json()["embeddings"] is True
        models = p.get("/v1/models", headers=auth).json()["data"]
        assert len(models) == 2
        for entry in models:  # each one can also be asked for by its name
            assert p.get("/v1/models/" + quote(entry["id"]), headers=auth).json() == entry
        assert p.get("/v1/models/none", headers=auth).status_code == 404
        body = p.post("/v1/embeddings", headers=auth, json={"model": "x", "input": ["ab", "abcd"]}).json()
        assert [d["embedding"] for d in body["data"]] == [[2.0] * 4, [4.0] * 4]
        assert body["object"] == "list" and body["data"][1]["index"] == 1 and body["usage"]["total_tokens"] >= 1
        assert emb.calls[-1] == (["ab", "abcd"], False)
        assert p.post("/v1/embeddings", headers=auth, json={"input": "one"}).status_code == 200
        for bad in ({"input": []}, {"input": [""]}, {"input": [1]}, {"input": ["x"] * 65}, {}):
            r = p.post("/v1/embeddings", headers=auth, json=bad)
            assert r.status_code == 400 and r.json()["error"]["param"] == "input"
        for long in ("too long", "x" * 8001):  # never the vector of a part as if it were the whole
            r = p.post("/v1/embeddings", headers=auth, json={"input": ["ok", long]})
            error = r.json()["error"]
            assert r.status_code == 400 and error["code"] == "context_length_exceeded" and "Text 2" in error["message"] and "1000 tokens" in error["message"]


def test_embeddings_without_a_model(on):
    u, p, auth = on
    r = p.post("/v1/embeddings", headers=auth, json={"input": "x"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "model_not_found"


# ---- the token never leaks --------------------------------------------------------------------
def test_token_stays_out_of_export_diagnostics_and_logs(on, caplog):
    import logging

    u, p, auth = on
    token = auth["Authorization"][7:]
    caplog.set_level(logging.INFO)
    p.post("/v1/chat/completions", headers=auth, json=chat_body())
    p.get("/v1/models", headers={"Authorization": "Bearer cfs_wrongwrong"})
    assert token not in u.get("/api/diagnose").text
    assert token not in u.get("/api/status").text and token not in u.get("/api/local-api").text
    data = u.get("/api/export").content
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert all("api" not in n for n in zf.namelist())
        assert all(token.encode() not in zf.read(n) for n in zf.namelist())
    assert token not in caplog.text and "Local API POST /v1/chat/completions -> 200" in caplog.text
    assert redact(f"Authorization: Bearer {token}") == "Authorization: Bearer ***"
    assert token not in redact(f"see {token} here") and "cfs_***" in redact(f"x {token}")


def test_unknown_v1_paths_and_the_interface_fallback(on, settings):
    u, p, auth = on
    settings.static_dir.mkdir(parents=True, exist_ok=True)
    (settings.static_dir / "index.html").write_text("<html>UI</html>")
    r = p.get("/v1/nothing", headers=auth)
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert p.get("/v1/nothing").status_code == 401
    r = p.get("/v1", headers=auth)
    assert r.status_code == 404 and "UI" not in r.text and r.json()["error"]["code"] == "not_found"
    # the UI itself still works
    assert "UI" in u.get("/").text
    # below /v1/messages every error has the other shape
    for method, path in (("GET", "/v1/messages"), ("POST", "/v1/messages/batches"), ("GET", "/v1/messages/count_tokens")):
        r = p.request(method, path, headers=auth)
        assert r.status_code == 404 and r.json()["type"] == "error" and r.json()["error"]["type"] == "not_found_error"
        assert p.request(method, path).json()["error"]["type"] == "authentication_error"
    # wrong method on a known route: OpenAI-shaped
    r = p.get("/v1/chat/completions", headers=auth)
    assert r.status_code in (404, 405) and "error" in r.json()


def test_stats_count_requests(on):
    u, p, auth = on
    p.post("/v1/chat/completions", headers=auth, json=chat_body())
    stats = u.get("/api/local-api").json()["stats"]
    assert stats["requests"] == 1 and stats["active"] == 0 and stats["last_at"]


def test_loaded_model_cannot_be_unloaded_while_an_api_answer_runs(on, fake_llm):
    u, p, auth = on
    p.post("/v1/chat/completions", headers=auth, json=chat_body())  # loads the model
    fake_llm.script = ["x"] * 100
    fake_llm.token_delay = 0.02
    t = threading.Thread(target=lambda: p.post("/v1/chat/completions", headers=auth, json=chat_body()))
    t.start()
    wait_for(lambda: fake_llm.yielded > 5)
    assert u.post("/api/llm/unload").status_code == 409
    t.join(10)


@pytest.mark.parametrize("answer", ["```json\n{\"a\": 1}\n```", "```\n{\"a\": 1}```", " ```json \t\n\n {\"a\": 1} \n  ```\n", '{"a": 1}'])
def test_a_fence_around_json(answer):
    assert local_api.parse_json_answer(answer, "json_object", None) == '{"a": 1}'


@pytest.mark.parametrize("answer", ["```", "``````", "```json {}```", "```a b\n{}\n```", "```\n{}"])
def test_what_is_no_fence(answer):
    with pytest.raises(ValueError):
        local_api.parse_json_answer(answer, "json_object", None)


def test_a_long_run_of_spaces_in_a_fence_costs_no_time():
    start = time.monotonic()
    with pytest.raises(ValueError):
        local_api.parse_json_answer("```\n" + " " * 1_000_000 + "x", "json_object", None)
    assert time.monotonic() - start < 5


def test_json_object_output(on, fake_llm):
    """A wrong answer goes back to the model once, then it is an error."""
    _, client, headers = on
    body = {**chat_body(), "response_format": {"type": "json_object"}}
    path = "/v1/chat/completions"
    assert client.post(path, headers=headers, json=body).status_code == 422
    assert len(fake_llm.calls) == 2
    fake_llm.script = ['{"ok":true}']
    result = client.post(path, headers=headers, json=body)
    assert result.json()["choices"][0]["message"]["content"] == fake_llm.script[0]
    assert client.post(path, headers=headers, json={**body, "stream": True}).status_code == 400
