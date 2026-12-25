"""Meter per chat: context fill, speed and time of the answers (chat_meter.py, chat view, SSE)."""

from __future__ import annotations

import json
import sys
import threading
import types
from pathlib import Path

import pytest

from studio_server.chat_meter import chat_meter
from studio_server.llm import CONTEXT_LIMIT, LLMService, MlxBackend

from conftest import read_sse


def stream(client, path, body=None):
    with client.stream("POST", path, json=body if body is not None else {}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


# ---- pure function ---------------------------------------------------------------------------
def test_empty_chat_has_no_measurements():
    assert chat_meter({}) == {"last": None, "total_seconds": 0.0, "answers": 0}
    assert chat_meter({"messages": [{"role": "user", "content": "hi"}]})["answers"] == 0


def test_last_answer_and_totals():
    chat = {"messages": [
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b", "created_at": "2026-12-18T10:00:00+00:00",
         "stats": {"tokens": 100, "tokens_per_second": 50.04, "seconds": 2.5, "first_token_seconds": 0.4}},
        {"role": "user", "content": "c"},
        {"role": "assistant", "content": "d", "created_at": "2026-12-18T10:01:00+00:00",
         "stats": {"tokens": 30, "tokens_per_second": 20.0, "seconds": 1.5, "thinking_seconds": 0.75}},
        # stopped before the first token: counts as an answer, never as "last"
        {"role": "user", "content": "e"},
        {"role": "assistant", "content": "", "stats": {"tokens": 0, "finish_reason": "stopped", "seconds": 0.1}},
        # a partial answer (still being written) does not count
        {"role": "assistant", "content": "x", "partial": True, "stats": {"tokens": 9, "seconds": 9}},
        # garbage is ignored
        {"role": "assistant", "content": "y", "stats": "nope"},
    ]}
    meter = chat_meter(chat)
    assert meter["answers"] == 3
    assert meter["total_seconds"] == 4.1
    assert meter["last"] == {"tokens_per_second": 20.0, "seconds": 1.5, "first_token_seconds": None, "tokens": 30,
                             "thinking_seconds": 0.8, "at": "2026-12-18T10:01:00+00:00"}


def test_bad_numbers_do_not_break_the_meter():
    chat = {"messages": [{"role": "assistant", "content": "a",
                          "stats": {"tokens": 5, "tokens_per_second": float("nan"), "seconds": True,
                                    "first_token_seconds": "1"}}]}
    meter = chat_meter(chat)
    assert meter["last"]["tokens_per_second"] == 0.0 and meter["last"]["seconds"] == 0.0
    assert meter["last"]["first_token_seconds"] is None and meter["total_seconds"] == 0.0


# ---- chat view and SSE -----------------------------------------------------------------------
def test_chat_view_and_done_event_carry_context_and_meter(client, fake_llm):
    chat = client.post("/api/chats").json()
    view = client.get(f"/api/chats/{chat['id']}").json()
    assert view["context"] == {"tokens": None, "limit": CONTEXT_LIMIT, "warn_at": int(CONTEXT_LIMIT * 0.75),
                               "estimated": False}
    assert view["meter"] == {"last": None, "total_seconds": 0.0, "answers": 0}

    events = stream(client, f"/api/chats/{chat['id']}/messages", {"content": "Hallo"})
    done = events[-1]
    assert done[0] == "done"
    # FakeLLM: 10 prompt tokens + 3 generated, 50 tok/s
    assert done[1]["context"] == {"tokens": 13, "limit": CONTEXT_LIMIT, "warn_at": int(CONTEXT_LIMIT * 0.75),
                                  "estimated": False}
    last = done[1]["meter"]["last"]
    assert last["tokens"] == 3 and last["tokens_per_second"] == 50.0 and last["at"] == done[1]["message"]["created_at"]
    assert done[1]["meter"]["answers"] == 1
    view = client.get(f"/api/chats/{chat['id']}").json()
    assert view["meter"] == done[1]["meter"] and view["context"] == done[1]["context"]

    # regenerate and continue carry them too
    events = stream(client, f"/api/chats/{chat['id']}/regenerate")
    assert events[-1][0] == "done" and events[-1][1]["meter"]["answers"] == 1
    assert events[-1][1]["context"]["tokens"] == 13
    msg_id = client.get(f"/api/chats/{chat['id']}").json()["messages"][0]["id"]
    events = stream(client, f"/api/chats/{chat['id']}/messages/{msg_id}/edit", {"content": "Neu"})
    assert events[-1][1]["meter"]["answers"] == 1 and "context" in events[-1][1]
    fake_llm.finish_reason = "length"
    stream(client, f"/api/chats/{chat['id']}/messages", {"content": "Lang"})
    fake_llm.finish_reason = "stop"
    events = stream(client, f"/api/chats/{chat['id']}/continue")
    done = events[-1][1]
    assert done["meter"]["answers"] == 2 and done["meter"]["last"]["tokens"] == 6  # merged stats of the answer


def test_context_is_estimated_before_the_first_measurement(client, settings):
    chat = client.post("/api/chats").json()
    path = settings.chats_dir / f"{chat['id']}.json"
    data = json.loads(path.read_text())
    data["messages"] = [{"id": "m1", "role": "user", "content": "x" * 4000, "created_at": "2026-12-18T10:00:00+00:00"}]
    path.write_text(json.dumps(data))
    ctx = client.get(f"/api/chats/{chat['id']}").json()["context"]
    assert ctx["estimated"] is True and ctx["tokens"] > 500


def test_context_limit_follows_a_smaller_backend_context(make_app, fake_llm, settings):
    from fastapi.testclient import TestClient

    fake_llm.ctx_size = 16384
    with TestClient(make_app(), base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        chat = c.post("/api/chats").json()
        ctx = c.get(f"/api/chats/{chat['id']}").json()["context"]
        assert ctx["limit"] == 16384 and ctx["warn_at"] == int(16384 * 0.75)
    fake_llm.ctx_size = 10**7
    assert LLMService(fake_llm).context_limit == CONTEXT_LIMIT
    fake_llm.ctx_size = "nonsense"
    assert LLMService(fake_llm).context_limit == CONTEXT_LIMIT


# ---- both backends store the measurements the meter needs ------------------------------------
class _Resp:
    def __init__(self, text, token, n, finish=None, prompt=12):
        self.text, self.token, self.generation_tokens = text, token, n
        self.generation_tps, self.prompt_tokens, self.finish_reason = 33.3, prompt, finish


class _Tok:
    def encode(self, text, add_special_tokens=False):
        return [ord(c) for c in text]

    def decode(self, ids):
        return "".join(chr(i) for i in ids)


@pytest.fixture
def fake_mlx(monkeypatch):
    """mlx_lm / mlx_vlm stand-ins (also on Linux and Windows, where MLX does not exist)."""
    def lm_stream(model, tok, prompt, max_tokens, sampler, logits_processors=None, prompt_cache=None, **_kw):
        yield _Resp("Hal", ord("H"), 1)
        yield _Resp("lo", ord("l"), 2, "stop")

    def vlm_stream(model, processor, prompt, image=None, **kw):
        yield _Resp("Ein ", None, 1, prompt=40)
        yield _Resp("Bild", None, 2, "stop", prompt=40)

    mlx_lm = types.ModuleType("mlx_lm")
    mlx_lm.stream_generate = lm_stream
    sample_utils = types.ModuleType("mlx_lm.sample_utils")
    sample_utils.make_sampler = lambda **kw: object()
    sample_utils.make_logits_processors = lambda **kw: []
    mlx_vlm = types.ModuleType("mlx_vlm")
    mlx_vlm.stream_generate = vlm_stream
    monkeypatch.setitem(sys.modules, "mlx_lm", mlx_lm)
    monkeypatch.setitem(sys.modules, "mlx_lm.sample_utils", sample_utils)
    monkeypatch.setitem(sys.modules, "mlx_vlm", mlx_vlm)


async def _stats(backend) -> dict:
    service = LLMService(backend)
    service.state = "ready"
    out = None
    async for kind, data in service.generate([{"role": "user", "content": "x"}], False, threading.Event()):
        if kind == "stats":
            out = data
    service.shutdown()
    return out


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["text", "vision"])
async def test_mlx_backend_stores_speed_and_context(fake_mlx, mode):
    backend = MlxBackend(Path("/nowhere"))
    backend.model, backend.tokenizer, backend.mode = object(), _Tok(), mode
    backend.processor = object() if mode == "vision" else None
    backend.render_prompt = lambda messages, thinking, tools=None: "PROMPT"
    stats = await _stats(backend)
    assert stats["tokens_per_second"] > 0 and stats["tokens"] == 2 and stats["seconds"] >= 0
    assert stats["first_token_seconds"] is not None
    assert stats["context_tokens"] == (len("PROMPT") + 2 if mode == "text" else 42)
    meter = chat_meter({"messages": [{"role": "assistant", "content": "x", "stats": stats}]})
    assert meter["last"]["tokens_per_second"] == 33.3


@pytest.mark.skipif(sys.platform == "win32", reason="fake llama-server is installed with a #! line")
def test_llamacpp_backend_stores_speed_and_context(settings, fake_engine, tmp_path):
    from fastapi.testclient import TestClient

    from conftest import KeepAwake, quiet_betrieb
    from studio_server.app import create_app
    from studio_server.llm_llamacpp import LlamaCppBackend
    from test_llamacpp import install_fake, make_model

    exe = install_fake(tmp_path / "engine", log=str(tmp_path / "fake-log.jsonl"))
    backend = LlamaCppBackend(make_model(tmp_path), server_bin=exe, run_dir=tmp_path / "work",
                              display_name="Tiny GGUF", start_timeout=20, stop_grace=3, ctx_size=8192)
    app = create_app(settings, llm_backend=backend, engine=fake_engine.make(settings.arbeit_dir),
                     retry_seconds=0.05, tick_seconds=0.05, betrieb=quiet_betrieb(settings.home),
                     keep_awake=KeepAwake(enabled=False), helper_backend=None)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        chat = c.post("/api/chats", json={}).json()
        events = stream(c, f"/api/chats/{chat['id']}/messages", {"content": "Hi"})
        done = events[-1][1]
        stats = done["message"]["stats"]
        assert stats["tokens_per_second"] == 42.5 and stats["context_tokens"] > 0
        assert done["meter"]["last"]["tokens_per_second"] == 42.5
        # the llama-server context (-c) is the limit
        assert done["context"]["limit"] == 8192 and done["context"]["tokens"] == stats["context_tokens"]

