"""Integration test with the real llama.cpp `llama-server` and a tiny GGUF model.

Skipped unless both are given (CI jobs "llama.cpp integration" in .github/workflows/ci.yml
download the pinned official Linux and Windows builds and Qwen3-0.6B Q2_K, all sha256-checked):

    STUDIO_TEST_LLAMA_SERVER=/path/to/llama-server
    STUDIO_TEST_GGUF=/path/to/model.gguf

Nothing is downloaded here. Runs on the CPU (`-ngl 0`), small context, short answers.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from studio_server import i18n
from studio_server.llm import THINKING_CLOSING, THINKING_CLOSING_TOKENS, LLMService, sampling_for
from studio_server.llm_llamacpp import LlamaCppBackend, _sse_events

from conftest import process_gone

SERVER = os.environ.get("STUDIO_TEST_LLAMA_SERVER")
GGUF = os.environ.get("STUDIO_TEST_GGUF")

pytestmark = pytest.mark.skipif(
    not (SERVER and GGUF and Path(SERVER).is_file() and Path(GGUF).is_file()),
    reason="real llama.cpp test: set STUDIO_TEST_LLAMA_SERVER and STUDIO_TEST_GGUF",
)

MESSAGES = [
    {"role": "system", "content": "You are a helpful assistant. Answer in one short sentence."},
    {"role": "user", "content": "What is the capital of France?"},
]


@pytest.fixture
def backend(tmp_path):
    b = LlamaCppBackend(
        Path(GGUF), server_bin=Path(SERVER), mmproj=False, ctx_size=4096, gpu_layers=0,
        run_dir=tmp_path / "work", start_timeout=180,
    )
    yield b
    b.close()


async def run(svc: LLMService, messages, thinking: bool, max_tokens: int, stop: threading.Event | None = None):
    stop = stop or threading.Event()
    events = []
    async for ev in svc.generate(messages, thinking, stop, max_tokens=max_tokens, profile="praezise"):
        events.append(ev)
    return events


async def run_raw(svc: LLMService, backend: LlamaCppBackend, messages, thinking: bool, max_tokens: int):
    """Like `run`, and the text of the model as it came from the server."""
    stream, parts = backend.stream, []

    def recorded(*args, **kwargs):
        for chunk in stream(*args, **kwargs):
            parts.append(chunk.text)
            yield chunk

    backend.stream = recorded
    try:
        events = await run(svc, messages, thinking, max_tokens)
    finally:
        del backend.stream
    return events, "".join(parts)


@pytest.mark.anyio
async def test_real_server_end_to_end(backend):
    svc = LLMService(backend, idle_minutes=0)
    try:
        await svc.ensure_loaded()
        assert backend.alive() and svc.state == "ready"
        assert backend.props.get("model_path")  # our server, identified by /props

        # Template rendering by the server (Qwen3 jinja template)
        off = await svc._run(backend.render_prompt, MESSAGES, False)
        on = await svc._run(backend.render_prompt, MESSAGES, True)
        assert "<|im_start|>assistant" in off and off.rstrip().endswith("</think>")
        assert "<|im_start|>assistant" in on and not on.rstrip().endswith("</think>")

        # Thinking off: an answer, no thinking events, no raw tags in the text
        events = await run(svc, MESSAGES, False, 64)
        answer = "".join(t for k, t in events if k == "token")
        stats = events[-1][1]
        print("answer (thinking off):", repr(answer), stats)
        assert events[-1][0] == "stats" and stats["finish_reason"] in ("stop", "length")
        assert answer.strip() and "<think>" not in answer and "</think>" not in answer
        assert not [k for k, _ in events if k == "thinking"]
        assert stats["tokens"] > 0 and stats["prompt_tokens"] > 0 and stats["tokens_per_second"] > 0

        # Thinking on: ThinkParser separates the thinking block. The tiny model sometimes writes its
        # tags several times, so the result is compared with what it really wrote.
        events, raw = await run_raw(svc, backend, MESSAGES, True, 384)
        thinking = "".join(t for k, t in events if k == "thinking")
        answer = "".join(t for k, t in events if k == "token")
        print("thinking:", repr(thinking[:200]), "answer:", repr(answer[:200]), events[-1][1])
        assert thinking.strip(), "no thinking events: <think> is not visible in /completion output"
        before, opened, rest = raw.partition("<think>")
        inside, _, after = rest.partition("</think>")
        assert opened and not before.strip()
        if "<think>" in after:  # it started to think once more
            assert thinking.startswith(inside.lstrip("\n"))
        else:
            assert thinking == inside.lstrip("\n") and answer == after.lstrip("\n")

        # Cut off at the limit
        events = await run(svc, MESSAGES, True, 4)
        assert events[-1][1]["finish_reason"] == "length"

        # Short thinking: the second request goes on behind the closing text and answers. Unlike with
        # Qwen3.6, this model's template leaves `<think>` to the model, so the prompt gets it here.
        question = [{"role": "user", "content": "Explain step by step why the sky is blue and sunsets are red."}]
        prompt = await svc._run(backend.render_prompt, question, True) + "<think>\n"
        chunks = await svc._run(lambda: list(backend.stream(
            prompt, 200, sampling=sampling_for("praezise", True), thinking_budget=100)))
        thinking, closing, answer = "".join(c.text for c in chunks).partition(THINKING_CLOSING)
        end = chunks[-1]
        print("short thinking:", repr(thinking), "answer:", repr(answer), end)
        assert thinking.strip() and closing and answer.strip() and "</think>" not in answer
        assert end.thinking_cut and end.finish_reason in ("stop", "length")
        assert 100 < end.tokens <= 200 - THINKING_CLOSING_TOKENS
        assert end.context_tokens > end.prompt_tokens + end.tokens  # with the closing text
        # The service sees that this prompt does not start in the thinking, and says so
        events = [ev async for ev in svc.generate(question, True, threading.Event(), max_tokens=8, level="short")]
        assert events[-1][1]["thinking_unlimited"] is True and "thinking_cut" not in events[-1][1]

        # Tools in the template (history with a tool call whose arguments are a dict)
        tools = [{"type": "function", "function": {
            "name": "make_image", "description": "Create an image.",
            "parameters": {"type": "object", "properties": {"prompt": {"type": "string"}}, "required": ["prompt"]},
        }}]
        history = [
            {"role": "user", "content": "Draw a cat."},
            {"role": "assistant", "content": "", "tool_calls": [
                {"type": "function", "function": {"name": "make_image", "arguments": {"prompt": "a cat"}}}]},
            {"role": "tool", "content": "{\"ok\": true}"},
            {"role": "user", "content": "Thanks!"},
        ]
        prompt = await svc._run(lambda: backend.render_prompt(history, False, tools=tools))
        assert "make_image" in prompt and "a cat" in prompt

        # Unusual line separators arrive as they are. A grammar, because no model writes them on request.
        odd = "a\x85b\u2028c\u2029d"
        body = {"prompt": prompt, "n_predict": 32, "stream": True, "grammar": f'root ::= "{odd}"'}

        def raw_stream():
            with backend._require().stream("POST", "/completion", json=body) as resp:
                return b"".join(resp.iter_bytes())
        raw = await svc._run(raw_stream)
        assert all(c.encode() in raw for c in "\x85\u2028\u2029"), raw  # not escaped
        assert "".join(e.get("content") or "" for e in _sse_events([raw])) == odd

        # Stop: closes the stream quickly, the server stays usable
        stop = threading.Event()
        events = []
        started = time.monotonic()
        async for ev in svc.generate(MESSAGES, True, stop, max_tokens=2048):
            events.append(ev)
            if ev[0] in ("thinking", "token"):
                stop.set()
        assert events[-1][1]["finish_reason"] == "stopped" and time.monotonic() - started < 60
        events = await run(svc, MESSAGES, False, 16)
        assert events[-1][0] == "stats"

        # Unload stops the process
        pid = backend.proc.pid
        assert await svc.unload_now() is True
        assert not backend.alive()
        assert process_gone(pid)
    finally:
        svc.shutdown()


def test_real_server_context_overflow(backend):
    backend.ctx_size = 256
    backend.load()
    with i18n.use_lang("en"):
        try:
            chunks = list(backend.stream("word " * 2000, 8))
        except RuntimeError as exc:
            print("overflow error:", exc)
            assert "longer than what the model can keep in view" in str(exc)
            return
    # Some builds shorten the prompt instead of rejecting it; Studio then still gets an answer
    print("overflow: no error, chunks:", chunks[-1:] if chunks else None)
    pytest.xfail("this llama.cpp build does not reject prompts longer than the context")
