"""The chat template of a model that is not from the catalog runs in a process that Stop and a deadline end."""
import asyncio
import importlib.util
import json
import sys
import threading
import time

import pytest

from conftest import helper_pipes, process_gone, wait_for
from studio_server import chat_template, llm
from studio_server.chat_template import Stopped, TemplateProcess
from studio_server.llm import Chunk, MlxBackend

pytestmark = pytest.mark.anyio

# The real loop of the process with a stand-in for the libraries: "loops" never ends
WORKER = """
import time
from studio_server import chat_template
def render(messages, thinking, tools):
    text = messages[-1]["content"]
    if text == "bad":
        raise ZeroDivisionError
    if text == "long":
        return "x" * (chat_template.PROMPT_CHARS + 1)
    while text != "Reply OK" and not text.startswith("fine"):
        pass
    print("noise of a library")
    return f"{text}|{thinking}|{tools}"
class Letters:
    vocabulary = {"a": 0}
    def encode(self, prompt, add_special_tokens):
        while "slow expression" in prompt:
            pass
        if "panic" in prompt:
            raise BaseException
        return [ord(c) for c in prompt]
    def decode(self, ids):
        text = "".join(map(chr, ids))
        while "slow decoder" in text:
            pass
        return text
    def get_vocab(self):
        return self.vocabulary
chat_template.renderer = lambda folder, mode: (render, Letters())
chat_template.main("folder", "text")
"""


def ask(text):
    return [{"role": "user", "content": text}]


@pytest.fixture
def process(tmp_path):
    made = TemplateProcess(tmp_path, "text", [sys.executable, "-c", WORKER])
    yield made
    made.unload()


@helper_pipes
def test_the_process_stays_for_the_next_message(process):
    assert process.render(ask("fine ü"), True, [{"name": "t"}]) == "fine ü|True|[{'name': 't'}]"
    pid = process.proc.pid
    assert process.render(ask("Reply OK"), False) == "Reply OK|False|None" and process.proc.pid == pid
    process.unload()
    assert process_gone(pid)


@helper_pipes
@pytest.mark.parametrize("text", ["bad", "long", "fine panic"])
def test_a_broken_template_is_reported_and_the_next_message_works(process, text):
    with pytest.raises(RuntimeError, match="stimmt etwas nicht"):
        process.render(ask(text), False)
    assert process.render(ask("fine"), False).startswith("fine")


@helper_pipes
def test_a_template_without_end_meets_the_deadline(process, monkeypatch):
    process.render(ask("Reply OK"), False)
    pid = process.proc.pid
    monkeypatch.setattr(chat_template, "RENDER_SECONDS", .5)
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="nicht rechtzeitig"):
        process.render(ask("loop"), False)
    assert time.monotonic() - began < 5 and process_gone(pid)


@helper_pipes
@pytest.mark.parametrize("text", ["loop", "fine slow expression", "fine slow decoder"])
def test_stop_ends_a_template_and_a_tokenizer_without_end(process, text):
    process.render(ask("Reply OK"), False)
    stop = threading.Event()
    threading.Timer(.3, stop.set).start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        process.render(ask(text), False, stop=stop)
    assert time.monotonic() - began < 2 and process.proc is None


@helper_pipes
def test_the_process_turns_every_text_into_tokens(process, monkeypatch):
    assert process.encode("ü a") == [252, 32, 97]
    assert len(process.encode("x" * (llm.CONTEXT_LIMIT + 5))) == llm.CONTEXT_LIMIT  # enough to be refused as too long
    pid = process.proc.pid
    monkeypatch.setattr(chat_template, "RENDER_SECONDS", .5)
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="nicht rechtzeitig"):
        process.encode("slow expression")
    assert time.monotonic() - began < 5 and process_gone(pid)


@helper_pipes
def test_a_token_as_long_as_a_book_is_refused(tmp_path):
    worker = WORKER.replace('{"a": 0}', '{"a": 0, "a" * 1_000_000: 1}')
    made = TemplateProcess(tmp_path, "text", [sys.executable, "-c", worker])
    with pytest.raises(RuntimeError, match="stimmt etwas nicht"):
        made.render(ask("fine"), False)
    made.unload()


@pytest.fixture
def community(tmp_path, monkeypatch):
    """A model from the search whose template ends only for the message of the model check. No weights."""
    folder = tmp_path / "hf-looping"
    folder.mkdir()
    backend = MlxBackend(folder)

    def load(vision=False):
        with backend._templates_beside("text"):
            backend.model, backend.mode = object(), "text"

    def unload():
        backend.close()
        backend.model = backend.mode = None

    def stream(prompt, limit, **opts):
        yield Chunk(text=prompt, tokens=1, tps=1.0, prompt_tokens=1, finish_reason="stop")

    monkeypatch.setattr(llm, "TemplateProcess",
                        lambda folder, mode: TemplateProcess(folder, mode, [sys.executable, "-c", WORKER]))
    backend.load, backend.unload, backend.stream = load, unload, stream
    yield backend
    backend.close()


@helper_pipes
def test_stop_frees_the_chat_the_model_and_the_image_queue(client, community):
    studio = client.app.state.studio
    client.portal.call(studio.llm.set_backend, community)
    chat = client.post("/api/chats").json()["id"]
    events = []

    def send():
        with client.stream("POST", f"/api/chats/{chat}/messages", json={"content": "loop"}) as answer:
            events.extend(line for line in answer.iter_lines() if line.startswith("data:"))

    thread = threading.Thread(target=send)
    thread.start()
    wait_for(lambda: community._templates and community._templates._ready, timeout=20)
    time.sleep(.3)
    job = client.post("/api/jobs", json={"prompt": "Test"}).json()["id"]
    began = time.monotonic()
    assert client.post(f"/api/chats/{chat}/stop").json() == {"stopped": True}
    thread.join(5)
    assert not thread.is_alive() and time.monotonic() - began < 2
    assert '"stopped"' in events[-1]
    wait_for(lambda: client.get(f"/api/jobs/{job}").json()["state"] == "fertig")
    assert client.post("/api/llm/unload").status_code == 200
    assert community._templates.proc is None


@helper_pipes
async def test_a_request_that_is_given_up_ends_the_template(community):
    service = llm.LLMService(community)
    await service.ensure_loaded()
    stop = threading.Event()

    async def read():
        return [event async for event in service.generate(ask("loop"), False, stop)]

    task = asyncio.create_task(read())
    await asyncio.sleep(.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stop.is_set()
    await asyncio.wait_for(service._run(lambda: None), 5)  # the only thread of the model is free again


def test_only_foreign_models_need_the_process(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_MODEL_DIR", raising=False)
    assert not MlxBackend(tmp_path / "Qwen3.6-35B-A3B-4bit").render_stops
    assert MlxBackend(tmp_path / "hf-x").render_stops
    monkeypatch.setenv("STUDIO_MODEL_DIR", str(tmp_path / "own"))
    assert MlxBackend(tmp_path / "own").render_stops


async def test_a_panic_of_the_tokenizer_is_reported(fake_llm):
    class Panic(BaseException):
        """pyo3_runtime.PanicException is no Exception either."""

    def stream(*_, **__):
        raise Panic
        yield

    fake_llm.stream = stream
    service = llm.LLMService(fake_llm)
    await service.ensure_loaded()
    with pytest.raises(RuntimeError, match="Panic"):
        async for _ in service.generate(ask("x"), False, threading.Event()):
            pass


@pytest.mark.skipif(sys.platform != "darwin" or not importlib.util.find_spec("mlx_lm"), reason="MLX runs only on a Mac")
def test_the_prompt_is_the_same_as_in_the_server(tmp_path, monkeypatch):
    from tokenizers import Tokenizer, models

    folder = tmp_path / "plain"
    folder.mkdir()
    Tokenizer(models.WordLevel({"a": 0, "[UNK]": 1}, unk_token="[UNK]")).save(str(folder / "tokenizer.json"))
    (folder / "config.json").write_text('{"model_type": "llama"}')
    (folder / "tokenizer_config.json").write_text(json.dumps({
        "tokenizer_class": "PreTrainedTokenizerFast", "chat_template":
        "{% for m in messages %}<{{ m.role }}>{{ m.content }}{% endfor %}{{ enable_thinking }}{{ tools | length if tools }}"}))
    messages = [*ask("Grüße"), {"role": "assistant", "content": "a"}]
    tools = [{"type": "function", "function": {"name": "f", "parameters": {}}}]
    here = MlxBackend(folder).render_prompt(messages, True, tools)
    assert here == "<user>Grüße<assistant>aTrue1"
    process = TemplateProcess(folder, "text")
    try:
        assert process.render(messages, True, tools) == here
        own = MlxBackend(folder)
        own._ensure_tokenizer()
        assert process.encode(here) == own.tokenizer.encode(here, add_special_tokens=False) != []
    finally:
        process.unload()
