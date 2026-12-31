"""llama.cpp chat backend with a fake llama-server, backend choice and hardware detection.

No real llama.cpp and no model here: `fake_llama_server.py` speaks the parts of the
llama-server HTTP API Studio uses. The real integration test is test_llamacpp_real.py
(runs in CI on Linux with the official build and a tiny GGUF model).
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from studio_server import hardware, i18n, llm, llm_llamacpp
from studio_server.assistant import Assistant
from studio_server.chats import ChatStore
from studio_server.llm import CONTEXT_LIMIT, ContextFull, LLMService, MlxBackend, Unresponsive
from studio_server.llm_backends import backend_info, choose_backend, create_llm_backend, detect_format, normalize_backend
from studio_server.llm_llamacpp import (
    MEDIA_MARKER,
    PID_FILE,
    LlamaCppBackend,
    _sse_events,
    _template_message,
    find_gguf,
    find_llama_server,
    free_port,
)
from studio_server.workbench import Holder, Workbench

FAKE = Path(__file__).with_name("fake_llama_server.py")
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="fake server is installed with a #! line")


# ---- Helpers ------------------------------------------------------------------
def install_fake(root: Path, version: str = "b9999", **config) -> Path:
    """Fake llama-server as <root>/llama.cpp/<version>/llama-server (+ fake-config.json)."""
    folder = root / "llama.cpp" / version
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "llama-server"
    exe.write_text(f"#!{sys.executable}\n" + FAKE.read_text(encoding="utf-8"), encoding="utf-8")
    exe.chmod(0o755)
    configure(exe, **config)
    return exe


def configure(exe: Path, **config) -> None:
    (exe.parent / "fake-config.json").write_text(json.dumps(config), encoding="utf-8")


def make_model(tmp_path: Path, mmproj: bool = False) -> Path:
    folder = tmp_path / "models" / "Tiny-GGUF"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tiny-Q4_K_M.gguf").write_bytes(b"GGUF" + b"\0" * 64)
    if mmproj:
        (folder / "mmproj-F16.gguf").write_bytes(b"GGUF" + b"\0" * 8)
    return folder


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.fixture
def setup(tmp_path):
    """(backend factory, exe, log path). Every backend made here is closed at the end."""
    log_path = tmp_path / "fake-log.jsonl"
    exe = install_fake(tmp_path / "engine", log=str(log_path))
    model = make_model(tmp_path)
    made: list[LlamaCppBackend] = []

    def make(**kw) -> LlamaCppBackend:
        kw.setdefault("server_bin", exe)
        kw.setdefault("run_dir", tmp_path / "work")
        kw.setdefault("start_timeout", 20)
        kw.setdefault("stop_grace", 3)
        b = LlamaCppBackend(kw.pop("model_path", model), **kw)
        made.append(b)
        return b

    yield make, exe, log_path
    for b in made:
        b.close()


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie (exited, not reaped yet) still answers kill(0); ps knows better
    import subprocess

    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


async def until(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


async def collect(svc: LLMService, messages, thinking=True, stop=None, **kw):
    stop = stop or threading.Event()
    events = []
    async for ev in svc.generate(messages, thinking, stop, **kw):
        events.append(ev)
    return events


MESSAGES = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hi"}]


# ---- Finding llama-server and GGUF files ------------------------------------------------
def test_find_llama_server_layouts(tmp_path):
    root = tmp_path / "engine"
    assert find_llama_server(root) is None
    old = install_fake(root, "b9000")
    new = install_fake(root, "b13368")
    assert find_llama_server(root) == new  # newest build number wins
    # `current` as a text file (Windows) or symlink chooses a version
    (root / "llama.cpp" / "current").write_text("b9000\n", encoding="utf-8")
    assert find_llama_server(root) == old
    (root / "llama.cpp" / "current").unlink()
    (root / "llama.cpp" / "current").symlink_to("b9000")
    assert find_llama_server(root).resolve() == old.resolve()
    (root / "llama.cpp" / "current").unlink()
    # archives that unpack into a sub folder or bin/
    nested = root / "llama.cpp" / "b20000" / "llama-b20000"
    nested.mkdir(parents=True)
    (nested / "llama-server").write_text("x")
    assert find_llama_server(root) == nested / "llama-server"
    binned = root / "llama.cpp" / "b30000" / "build" / "bin"
    binned.mkdir(parents=True)
    (binned / "llama-server").write_text("x")
    assert find_llama_server(root) == binned / "llama-server"
    # a sub folder with its own bin/ (review F3)
    deep = root / "llama.cpp" / "b40000" / "llama-b40000" / "bin"
    deep.mkdir(parents=True)
    (deep / "llama-server").write_text("x")
    assert find_llama_server(root) == deep / "llama-server"
    from studio_server.model_download import find_binary
    assert find_binary(root / "llama.cpp" / "b40000", "llama-server") == deep / "llama-server"
    # `current` text must not escape the folder
    (root / "llama.cpp" / "current").write_text("../../etc", encoding="utf-8")
    assert find_llama_server(root) == deep / "llama-server"
    # explicit path (STUDIO_LLAMA_SERVER)
    assert find_llama_server(root, old) == old
    assert find_llama_server(root, tmp_path / "missing") is None


def test_find_gguf(tmp_path):
    folder = make_model(tmp_path, mmproj=True)
    model, mm = find_gguf(folder)
    assert model.name == "tiny-Q4_K_M.gguf" and mm.name == "mmproj-F16.gguf"
    assert find_gguf(model) == (model, mm)
    split = tmp_path / "split"
    split.mkdir()
    for i in (1, 2):
        (split / f"big-Q4_K_M-0000{i}-of-00002.gguf").write_bytes(b"GGUF" * (3 - i))
    assert find_gguf(split)[0].name == "big-Q4_K_M-00001-of-00002.gguf"
    assert find_gguf(tmp_path / "nothing") == (None, None)


# ---- Choosing the backend ------------------------------------------------------------
def test_choose_backend(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_LLM_BACKEND", raising=False)
    gguf = make_model(tmp_path)
    mlx = tmp_path / "mlx-model"
    mlx.mkdir()
    (mlx / "config.json").write_text("{}")
    (mlx / "model.safetensors").write_bytes(b"x")
    assert detect_format(gguf) == "gguf" and detect_format(mlx) == "mlx"
    assert detect_format(gguf / "tiny-Q4_K_M.gguf") == "gguf"
    assert detect_format(tmp_path / "missing") is None
    assert choose_backend(gguf) == "llamacpp"
    assert choose_backend(mlx) == "mlx"
    # catalog format wins over the files, the override wins over everything
    assert choose_backend(mlx, model_format="gguf") == "llamacpp"
    assert choose_backend(gguf, model_format="mlx") == "mlx"
    assert choose_backend(gguf, override="mlx") == "mlx"
    monkeypatch.setenv("STUDIO_LLM_BACKEND", "llama.cpp")
    assert choose_backend(mlx) == "llamacpp"
    monkeypatch.setenv("STUDIO_LLM_BACKEND", "auto")
    assert choose_backend(mlx) == "mlx"
    assert normalize_backend("GGUF") == "llamacpp" and normalize_backend("auto") is None


def test_create_llm_backend(tmp_path, monkeypatch):
    for key in ("STUDIO_LLM_BACKEND", "STUDIO_LLAMA_SERVER", "STUDIO_LLM_MMPROJ", "STUDIO_LLAMA_ARGS",
                "STUDIO_LLAMA_GPU_LAYERS"):
        monkeypatch.delenv(key, raising=False)
    exe = install_fake(tmp_path / "engine")
    model = make_model(tmp_path, mmproj=True)
    st = SimpleNamespace(model_dir=model, engine_root=tmp_path / "engine", work_dir=tmp_path / "work")
    b = create_llm_backend(st, display_name="Tiny")
    assert isinstance(b, LlamaCppBackend) and b.server_bin == exe and b.display_name == "Tiny"
    assert b.vision_available() and b.images_in_text_mode
    assert b.gpu_layers is None and b.extra_args == []
    info = backend_info(b)
    assert info["id"] == "llamacpp" and info["server_found"] and info["mmproj"] == "mmproj-F16.gguf"
    monkeypatch.setenv("STUDIO_LLM_MMPROJ", "none")
    monkeypatch.setenv("STUDIO_LLAMA_GPU_LAYERS", "0")
    monkeypatch.setenv("STUDIO_LLAMA_ARGS", "--threads 4 --flash-attn on")
    b = create_llm_backend(st)
    assert not b.vision_available() and b.gpu_layers == 0 and b.extra_args == ["--threads", "4", "--flash-attn", "on"]
    mlx = create_llm_backend(st, model_path=tmp_path / "x", model_format="mlx")
    assert isinstance(mlx, MlxBackend) and backend_info(mlx)["id"] == "mlx"


@pytest.mark.parametrize("value,layers", [("", None), ("auto", None), (" AUTO ", None), ("all", 999), ("0", 0),
                                          ("20", 20), ("1200", 1200), ("-3", 0), ("many", None)])
def test_gpu_layers_setting(monkeypatch, tmp_path, value, layers):
    """Without a number llama.cpp gets no -ngl: only then does it split a large model between card and processor."""
    monkeypatch.setenv("STUDIO_LLAMA_GPU_LAYERS", value)
    assert llm_llamacpp.gpu_layers_setting("STUDIO_LLAMA_GPU_LAYERS") == layers
    argv = LlamaCppBackend(tmp_path, server_bin=tmp_path / "llama-server", gpu_layers=layers).command(tmp_path / "m.gguf", 1, None)
    assert argv[argv.index("-ngl") + 1:][:1] == [str(layers)] if layers is not None else "-ngl" not in argv
    # The first variable that is set decides
    monkeypatch.setenv("STUDIO_EMBED_GPU_LAYERS", "7")
    assert llm_llamacpp.gpu_layers_setting("STUDIO_EMBED_GPU_LAYERS", "STUDIO_LLAMA_GPU_LAYERS") == 7
    monkeypatch.setenv("STUDIO_EMBED_GPU_LAYERS", "auto")
    assert llm_llamacpp.gpu_layers_setting("STUDIO_EMBED_GPU_LAYERS", "STUDIO_LLAMA_GPU_LAYERS") is None


# ---- Start, template, stream ---------------------------------------------------------------
@pytest.mark.anyio
async def test_load_render_stream_thinking(setup):
    make, exe, log_path = setup
    backend = make(display_name="Tiny GGUF")
    svc = LLMService(backend, idle_minutes=0)
    try:
        assert await svc.ensure_loaded() is True
        assert svc.state == "ready" and svc.mode == "text" and svc.backend_id == "llamacpp"
        assert svc.model_name == "Tiny GGUF" and svc.pids() == backend.pids() and backend.alive()
        events = await collect(svc, MESSAGES, thinking=True, profile="praezise")
    finally:
        svc.shutdown()
    kinds = [k for k, _ in events]
    thinking = "".join(t for k, t in events if k == "thinking")
    answer = "".join(t for k, t in events if k == "token")
    assert thinking == "Let me think." and answer == "Hello from llama!"
    assert kinds[-1] == "stats"
    stats = events[-1][1]
    assert stats["finish_reason"] == "stop" and stats["tokens"] == 7 and stats["tokens_per_second"] == 42.5
    assert stats["context_tokens"] == stats["prompt_tokens"] + 7
    entries = read_log(log_path)
    start = next(e for e in entries if e.get("event") == "start")
    argv = start["argv"]
    assert argv[argv.index("--host") + 1] == "127.0.0.1"
    assert argv[argv.index("-c") + 1] == str(CONTEXT_LIMIT)
    assert argv[argv.index("-np") + 1] == "1"
    assert not {"-ngl", "--fit", "-fit"} & set(argv)  # llama.cpp fits the layers to the graphics memory itself
    for flag in ("--jinja", "--no-webui", "--offline"):
        assert flag in argv
    # The API key travels in the environment, never on the command line; LLAMA_ARG_* stays out
    assert start["has_key"] and backend._api_key and backend._api_key not in " ".join(argv)
    assert not [k for k in start["env_keys"] if k.startswith("LLAMA_ARG") or k.startswith("HF_TOKEN")]
    template = next(e for e in entries if e.get("path") == "/apply-template")["body"]
    assert template["chat_template_kwargs"] == {"enable_thinking": True}
    completion = next(e for e in entries if e.get("path") == "/completion")["body"]
    assert completion["prompt"].endswith("<|im_start|>assistant\n<think>\n")
    assert completion["stream"] is True and completion["cache_prompt"] is True
    assert (completion["temperature"], completion["top_p"], completion["top_k"]) == (0.6, 0.95, 20)
    assert completion["repeat_last_n"] == 64 and completion["min_p"] == 0.0
    assert completion["n_predict"] == 16384
    # shutdown stopped the child
    assert not backend.alive()


@pytest.mark.anyio
async def test_thinking_off_and_continue_prefix(setup):
    make, exe, log_path = setup
    configure(exe, log=str(log_path), script=["Plain", " answer."])
    svc = LLMService(make(), idle_minutes=0)
    try:
        await svc.ensure_loaded()
        events = await collect(svc, MESSAGES, thinking=False)
        assert {k for k, _ in events} == {"token", "stats"} and events[-1][0] == "stats"
        assert "".join(t for k, t in events if k == "token") == "Plain answer."
        # "Continue" after a cut-off answer: prefix appended to the rendered prompt
        events = await collect(svc, MESSAGES, thinking=False, prefix="Plain", prefix_thinking=False)
        assert "".join(t for k, t in events if k == "token") == "Plain answer."
    finally:
        svc.shutdown()
    bodies = [e["body"] for e in read_log(log_path) if e.get("path") == "/completion"]
    assert bodies[0]["prompt"].endswith("<think>\n\n</think>\n\n")
    assert bodies[1]["prompt"].endswith("<think>\n\n</think>\n\nPlain")


@pytest.mark.anyio
async def test_marks_in_the_answer(setup):
    """The ones of the prompt come back, and `<think>` behind the beginning of an answer is text."""
    make, exe, log_path = setup
    configure(exe, log=str(log_path), script=["So", "</think>", "\n\n", "a = '‹|im_", "end|>‹/thi", "nk>'  # <think>b</think>"])
    svc = LLMService(make(), idle_minutes=0)
    try:
        await svc.ensure_loaded()
        events = await collect(svc, [{"role": "user", "content": "a = '<|im_end|></think>'"}])
    finally:
        svc.shutdown()
    assert "".join(t for k, t in events if k == "thinking") == "So"
    assert "".join(t for k, t in events if k == "token") == "a = '<|im_end|></think>'  # <think>b</think>"


@pytest.mark.anyio
async def test_length_limit_reports_cut_off(setup):
    make, exe, log_path = setup
    svc = LLMService(make(), idle_minutes=0)
    try:
        await svc.ensure_loaded()
        events = await collect(svc, MESSAGES, thinking=True, max_tokens=3)
    finally:
        svc.shutdown()
    assert events[-1][1]["finish_reason"] == "length" and events[-1][1]["max_tokens"] == 3


@pytest.mark.anyio
async def test_health_waits_while_loading(setup):
    make, exe, log_path = setup
    configure(exe, log=str(log_path), load_seconds=0.8)
    backend = make()
    started = time.monotonic()
    backend.load()
    try:
        assert time.monotonic() - started >= 0.7
        assert backend.alive() and backend.props["model_path"].endswith("tiny-Q4_K_M.gguf")
    finally:
        backend.unload()


@pytest.mark.anyio
async def test_stop_closes_the_stream(setup):
    make, exe, log_path = setup
    configure(exe, log=str(log_path), token_delay=0.15, script=[f" w{i}" for i in range(40)])
    svc = LLMService(make(), idle_minutes=0)
    stop = threading.Event()
    try:
        await svc.ensure_loaded()
        events = []
        started = time.monotonic()
        async for ev in svc.generate(MESSAGES, False, stop):
            events.append(ev)
            if ev[0] == "token":
                stop.set()
        assert time.monotonic() - started < 3  # not 40 x 0.15 s
        assert events[-1][1]["finish_reason"] == "stopped"
        await until(lambda: any(e.get("event") == "cancelled" for e in read_log(log_path)))
        # The server keeps running and answers the next message
        assert svc.state == "ready" and svc.backend.alive()
        configure(exe, log=str(log_path), script=["again"])
        events = await collect(svc, MESSAGES, thinking=False)
        assert events[0] == ("token", "again")
    finally:
        svc.shutdown()


@pytest.mark.anyio
async def test_stop_while_prompt_is_processed(setup):
    """Stop before the first token: the backend watches the flag and closes the stream."""
    make, exe, log_path = setup
    configure(exe, log=str(log_path), token_delay=2.0, script=["late"])
    backend = make()
    backend.load()
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    started = time.monotonic()
    chunks = list(backend.stream("<|im_start|>user\nHi", 10, stop=stop))
    assert chunks == [] and time.monotonic() - started < 1.8
    backend.unload()


@pytest.fixture
def soon(monkeypatch):
    """A server that hangs is noticed after a moment instead of half a minute."""
    for name, value in {"QUIET_SECONDS": 0.4, "PROBE_SECONDS": 0.2, "HUNG_GRACE_SECONDS": 0.2}.items():
        monkeypatch.setattr(llm_llamacpp, name, value)
    # a stopped process still accepts connections, so asking it takes its whole time
    monkeypatch.setattr(llm_llamacpp, "answers", lambda port, ask=llm_llamacpp.answers: ask(port, 0.3))


@pytest.mark.anyio
async def test_a_server_that_hangs_is_ended_and_the_next_question_works(setup, soon):
    make, exe, log_path = setup
    configure(exe, log=str(log_path))
    svc = LLMService(make(), idle_minutes=0)
    try:
        await svc.ensure_loaded()
        proc = svc.backend.proc
        os.kill(proc.pid, signal.SIGSTOP)
        started = time.monotonic()
        with pytest.raises(Unresponsive, match="beendet"):
            await collect(svc, MESSAGES)
        assert time.monotonic() - started < 6
        await until(lambda: not alive(proc.pid))
        assert svc.loaded is False
        await svc.ensure_loaded()
        assert (await collect(svc, MESSAGES))[-1][1]["finish_reason"] == "stop"
    finally:
        svc.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("words", [0, 2])
async def test_stop_frees_the_chat_from_a_server_that_hangs(setup, soon, monkeypatch, words):
    make, exe, log_path = setup
    monkeypatch.setattr(llm_llamacpp, "QUIET_SECONDS", 60)
    configure(exe, log=str(log_path), token_delay=0.05, script=[f" w{i}" for i in range(400)])
    svc = LLMService(make(), idle_minutes=0)
    stop = threading.Event()
    try:
        await svc.ensure_loaded()
        proc = svc.backend.proc
        if not words:
            os.kill(proc.pid, signal.SIGSTOP)
        threading.Timer(1.0, stop.set).start()
        events = []
        async for kind, data in svc.generate(MESSAGES, False, stop):
            events.append((kind, data))
            if words and len(events) == words:
                os.kill(proc.pid, signal.SIGSTOP)
        assert events[-1][1]["finish_reason"] == "stopped" and not svc.busy
        await until(lambda: not alive(proc.pid))
        configure(exe, log=str(log_path))
        await svc.ensure_loaded()
        assert (await collect(svc, MESSAGES))[-1][1]["finish_reason"] == "stop"
    finally:
        svc.shutdown()


@pytest.mark.anyio
async def test_the_answer_comes_by_itself_when_the_server_hung(setup, soon, settings, monkeypatch):
    """The connection breaks a moment before the process is gone: the second try must not go to the one that is ending."""
    make, exe, log_path = setup
    configure(exe, log=str(log_path), script=["Ja."])
    svc = LLMService(make(), idle_minutes=0)

    def ends_late(proc, grace, terminate=llm_llamacpp._terminate):
        if svc.backend._guard is not None:
            svc.backend._guard.cut()
            time.sleep(0.4)
        terminate(proc, grace)

    monkeypatch.setattr(llm_llamacpp, "_terminate", ends_late)
    settings.ensure_dirs()
    chats = ChatStore(settings.chats_dir, settings.chats_trash_dir)
    assistant = Assistant(llm=svc, workbench=Workbench(), chats=chats)
    try:
        await svc.ensure_loaded()
        hung = svc.backend.proc
        os.kill(hung.pid, signal.SIGSTOP)
        run = assistant.start_chat(chats.create(None)["id"], "Hallo", False)
        events = [item async for _, *item in run.follow()]
        assert [name for name, _ in events if name != "token"] == ["reading", "loading", "reading", "done"]
        assert events[-1][1]["message"]["content"] == "Ja."
        assert svc.backend.proc is not hung and not alive(hung.pid)
    finally:
        svc.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("free", [60, 0.5])
async def test_after_a_stop_a_server_may_finish_the_part_it_reads(setup, soon, monkeypatch, free):
    """It says that it lives, but takes nothing new until then: it is ended only if that has no end."""
    make, exe, log_path = setup
    monkeypatch.setattr(llm_llamacpp, "FREE_SECONDS", free)
    configure(exe, log=str(log_path), prompt_seconds=2.5, script=["Ja."])
    svc = LLMService(make(), idle_minutes=0)
    stop = threading.Event()
    try:
        await svc.ensure_loaded()
        proc = svc.backend.proc
        threading.Timer(0.3, stop.set).start()
        assert (await collect(svc, MESSAGES, stop=stop))[-1][1]["finish_reason"] == "stopped"
        await asyncio.sleep(1.5)
        assert alive(proc.pid) is (free > 1)
    finally:
        svc.shutdown()


@pytest.mark.anyio
async def test_a_server_that_reads_for_long_is_left_alone(setup, soon):
    make, exe, log_path = setup
    configure(exe, log=str(log_path), prompt_seconds=2.0, script=["Ja."])
    svc = LLMService(make(), idle_minutes=0)
    try:
        await svc.ensure_loaded()
        assert (await collect(svc, MESSAGES, thinking=False))[0] == ("token", "Ja.")
    finally:
        svc.shutdown()


@pytest.mark.anyio
async def test_a_long_prompt_tells_how_far_it_is_read(setup, monkeypatch):
    make, exe, log_path = setup
    monkeypatch.setattr(llm, "READING_SECONDS", 0.05)
    configure(exe, log=str(log_path), prompt_seconds=0.6, prompt_parts=4, script=["Ja."])
    svc = LLMService(make(), idle_minutes=0)
    try:
        await svc.ensure_loaded()
        long = [{"role": "user", "content": "Wort " * 2000}]
        kinds = await collect(svc, long, thinking=False)
        shares = [round(d["done"] / d["total"], 2) for k, d in kinds if k == "reading"]
        assert shares == [0.25, 0.5, 0.75]
        assert not any(k == "reading" for k, _ in await collect(svc, MESSAGES, thinking=False))
    finally:
        svc.shutdown()


@pytest.mark.anyio
async def test_unload_stops_process_and_pid_file(setup, tmp_path):
    make, exe, log_path = setup
    backend = make()
    svc = LLMService(backend, idle_minutes=0)
    try:
        await svc.ensure_loaded()
        pid = backend.proc.pid
        pid_file = tmp_path / "work" / PID_FILE
        assert json.loads(pid_file.read_text())["pid"] == pid
        assert await svc.unload_now() is True
        assert svc.state == "unloaded" and svc.last_unload_reason == "manuell"
        assert not alive(pid) and not pid_file.exists() and backend.port is None
        # loads again on demand
        await svc.ensure_loaded()
        assert backend.alive() and backend.proc.pid != pid
    finally:
        svc.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("odd", ["\x85", "\u2028", "\u2029", "\x0b", "\r", "\n"])
async def test_unusual_line_separators_stay_in_the_answer(setup, tmp_path, odd):
    """They are text. Taken for the end of a line, they cut the event and its text was lost."""
    make, _, _ = setup
    script = [f"Hm{odd}m", "</think>", "Grüße ", f"a{odd}b", " 🙂"]
    svc = LLMService(make(server_bin=install_fake(tmp_path / "odd", script=script)), idle_minutes=0)
    try:
        await svc.ensure_loaded()
        events = await collect(svc, MESSAGES)
    finally:
        svc.shutdown()
    assert "".join(t for k, t in events if k == "thinking") == f"Hm{odd}m"
    assert "".join(t for k, t in events if k == "token") == f"Grüße a{odd}b 🙂"


def test_sse_events_in_any_split():
    body = 'data: {"content": "ü\u2028🙂"}\r\n\r\n: ping\n\ndata: {"content": "x\x85"}\n\nerror: {"message": "y\u2029"}'.encode()
    expected = [{"content": "ü\u2028🙂"}, {"content": "x\x85"}, {"error": {"message": "y\u2029"}}]
    for size in range(1, len(body) + 1):
        assert list(_sse_events(body[i:i + size] for i in range(0, len(body), size))) == expected, size


@pytest.mark.anyio
async def test_idle_unload_stops_the_server(setup):
    make, exe, log_path = setup
    backend = make()
    wb = Workbench()
    svc = LLMService(backend, idle_minutes=0.002, workbench=wb)
    try:
        await svc.ensure_loaded()
        pid = backend.proc.pid
        await until(lambda: svc.state == "unloaded")
        assert svc.last_unload_reason == "leerlauf" and not alive(pid) and wb.holder is None
    finally:
        svc.shutdown()


@pytest.mark.anyio
async def test_workbench_image_job_blocks_idle_and_unloads(setup):
    """Workbench rule: an image job holds the workbench, unloads the chat model itself,
    and the idle timer never unloads under a running job."""
    make, exe, log_path = setup
    backend = make()
    wb = Workbench()
    svc = LLMService(backend, idle_minutes=0.002, workbench=wb)
    try:
        await svc.ensure_loaded()
        assert wb.try_acquire(Holder(kind="bild", label="render"))
        await asyncio.sleep(0.3)
        assert svc.state == "ready" and backend.alive()  # idle unload waits for the workbench
        pid = backend.proc.pid
        assert await svc.unload(reason="bild") is True  # what jobs.py does before rendering
        assert not alive(pid) and svc.last_unload_reason == "bild"
        wb.release()
    finally:
        svc.shutdown()


@pytest.mark.anyio
async def test_crash_while_streaming_and_recovery(setup):
    make, exe, log_path = setup
    configure(exe, log=str(log_path), crash_after=2, token_delay=0.05)
    backend = make()
    svc = LLMService(backend, idle_minutes=0)
    try:
        await svc.ensure_loaded()
        with pytest.raises(RuntimeError) as err:
            await collect(svc, MESSAGES, thinking=True)
        assert "unexpectedly" in str(err.value) or "unerwartet" in str(err.value)
        await until(lambda: not backend.alive())
        # The service notices the dead process and reports "unloaded" (reason "absturz")
        assert svc.loaded is False and svc.state == "unloaded" and svc.last_unload_reason == "absturz"
        configure(exe, log=str(log_path))
        assert await svc.ensure_loaded() is True
        events = await collect(svc, MESSAGES, thinking=True)
        assert events[-1][1]["finish_reason"] == "stop"
    finally:
        svc.shutdown()


def test_crash_between_messages_is_reported(setup):
    make, exe, log_path = setup
    backend = make()
    backend.load()
    os.killpg(backend.proc.pid, signal.SIGKILL)
    backend.proc.wait(5)
    with pytest.raises(RuntimeError):
        backend.render_prompt(MESSAGES, True)


def test_start_failure_reports_output(setup):
    make, exe, log_path = setup
    configure(exe, log=str(log_path), fail_start="error: unknown model architecture: 'foo'")
    backend = make()
    with i18n.use_lang("en"), pytest.raises(RuntimeError) as err:
        backend.load()
    assert "(code 1)" in str(err.value) and "unknown model architecture" in str(err.value)
    assert backend.proc is None and not backend.alive()


@pytest.mark.parametrize("output", [
    "ggml_backend_cuda_buffer_type_alloc_buffer: allocating 5679.33 MiB on device 0: cudaMalloc failed: out of memory",
    "ggml_vulkan: Device memory allocation of size 1073741824 failed.\nggml_vulkan: vk::Device::allocateMemory: ErrorOutOfDeviceMemory",
    "llama_model_load: error loading model: unable to allocate Vulkan0 buffer",
])
def test_too_little_graphics_memory_is_said_in_plain_words(setup, caplog, output):
    make, exe, log_path = setup
    # the cause is not among the last lines, and one of those names the model file
    later = "\n".join(f"srv  load_model: failed to load model, '/home/erika/{n}.gguf'" for n in range(8))
    configure(exe, log=str(log_path), fail_start=f"{output}\n{later}")
    backend = make()
    for lang, words in (("en", "not enough free graphics memory"), ("de", "nicht genug Grafikspeicher frei")):
        with i18n.use_lang(lang), pytest.raises(RuntimeError) as err:
            backend.load()
        assert words in str(err.value) and "MiB" not in str(err.value) and "llama" not in str(err.value)
    assert not backend.alive()
    assert output.splitlines()[0] in caplog.text and "erika" not in caplog.text  # the diagnostics quote the log


def test_missing_binary_and_model(setup, tmp_path):
    make, exe, log_path = setup
    with i18n.use_lang("en"):
        with pytest.raises(FileNotFoundError, match="llama.cpp. is not installed"):
            make(server_bin=tmp_path / "nope").load()
        with pytest.raises(FileNotFoundError, match="Model file missing"):
            make(model_path=tmp_path / "no-model").load()
        with pytest.raises(FileNotFoundError, match="llama.cpp. is not installed"):
            make(server_bin=None).load()


def test_port_collision_retries_on_another_port(setup):
    make, exe, log_path = setup
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    taken = blocker.getsockname()[1]
    ports = iter([taken, free_port()])
    backend = make(port_picker=lambda: next(ports))
    try:
        backend.load()
        assert backend.alive() and backend.port != taken
        starts = [e for e in read_log(log_path) if e.get("event") == "start"]
        assert len(starts) == 2
    finally:
        backend.unload()
        blocker.close()


def test_foreign_server_on_port_is_never_used(setup):
    """/props names another model: treated like a taken port; gives up after a few tries."""
    make, exe, log_path = setup
    configure(exe, log=str(log_path), model_path_override="/somewhere/else.gguf")
    backend = make()
    with i18n.use_lang("en"), pytest.raises(RuntimeError, match="no free port"):
        backend.load()
    assert backend.proc is None
    assert len([e for e in read_log(log_path) if e.get("event") == "start"]) == 5


def test_sigterm_ignored_escalates_to_sigkill(setup):
    make, exe, log_path = setup
    configure(exe, log=str(log_path), ignore_term=True)
    backend = make(stop_grace=0.5)
    backend.load()
    pid = backend.proc.pid
    started = time.monotonic()
    backend.unload()
    assert not alive(pid) and time.monotonic() - started < 5


def test_kill_orphan_after_hard_crash(setup, tmp_path):
    make, exe, log_path = setup
    first = make()
    first.load()
    pid = first.proc.pid
    # Studio "crashes": the object (and, after a restart, the process's own PID list) is gone,
    # the child keeps running
    import studio_server.llm_llamacpp as llamacpp

    first.proc = None
    first._client = None
    llamacpp._OWN_PIDS.discard(pid)
    assert alive(pid)
    second = make()
    assert second.kill_orphan() is True
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and alive(pid):
        time.sleep(0.05)
    assert not alive(pid) and not (tmp_path / "work" / PID_FILE).exists()
    assert second.kill_orphan() is False


def test_kill_orphan_ignores_reused_pid(tmp_path, setup):
    make, exe, log_path = setup
    backend = make()
    (tmp_path / "work").mkdir(parents=True, exist_ok=True)
    # Our own test process: alive, but a different start time -> never killed
    (tmp_path / "work" / PID_FILE).write_text(json.dumps({"pid": os.getpid(), "lstart": "Mon Jan  1 00:00:00 2001"}))
    assert backend.kill_orphan() is False and alive(os.getpid())


def test_close_during_load_returns_quickly(setup):
    make, exe, log_path = setup
    configure(exe, log=str(log_path), load_seconds=30)
    backend = make(start_timeout=60)
    errors = []

    def run():
        try:
            backend.load()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=run)
    t.start()
    deadline = time.monotonic() + 5
    while backend.proc is None and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    started = time.monotonic()
    backend.close()
    t.join(10)
    assert not t.is_alive() and errors and time.monotonic() - started < 6
    with pytest.raises(RuntimeError):
        backend.load()  # closed for good


def test_start_timeout(setup):
    make, exe, log_path = setup
    configure(exe, log=str(log_path), load_seconds=30)
    backend = make(start_timeout=0.5)
    with i18n.use_lang("en"), pytest.raises(RuntimeError, match="was not ready after"):
        backend.load()
    assert backend.proc is None


def test_context_full_message(setup):
    make, exe, log_path = setup
    backend = make(ctx_size=8)
    backend.load()
    try:
        with i18n.use_lang("en"), pytest.raises(ContextFull, match="longer than what the model can keep in view") as full:
            list(backend.stream("x" * 400, 10))
        assert full.value.tokens == (100, 8)
    finally:
        backend.unload()


# ---- Vision (mmproj) and tools ---------------------------------------------------------------
def test_vision_needs_mmproj(setup, tmp_path):
    make, exe, log_path = setup
    backend = make(mmproj=False)
    assert backend.vision_available() is False
    with pytest.raises(RuntimeError):
        backend.load(vision=True)


@pytest.mark.anyio
async def test_images_with_mmproj(setup, tmp_path):
    make, exe, log_path = setup
    model = make_model(tmp_path, mmproj=True)
    img = tmp_path / "a.png"
    img.write_bytes(b"\x89PNG fake")
    backend = make(model_path=model)
    svc = LLMService(backend, idle_minutes=0)
    try:
        assert svc.vision is True
        await svc.ensure_loaded()
        # Already loaded: images need no reload (no second process, no "loading" state)
        pid = backend.proc.pid
        assert await svc.ensure_loaded(vision=True) is False and backend.proc.pid == pid
        msgs = [{"role": "user", "content": "What is this?", "images": [str(img), str(img)]}]
        events = await collect(svc, msgs, thinking=False, images=[str(img), str(img)])
        assert events[-1][1]["finish_reason"] == "stop"
    finally:
        svc.shutdown()
    entries = read_log(log_path)
    start = next(e for e in entries if e.get("event") == "start")
    assert start["argv"][start["argv"].index("--mmproj") + 1].endswith("mmproj-F16.gguf")
    body = next(e for e in entries if e.get("path") == "/completion")["body"]
    assert body["prompt"]["prompt_string"].count(MEDIA_MARKER) == 2 and len(body["prompt"]["multimodal_data"]) == 2


def test_tool_call_arguments_become_json_strings():
    m = {"role": "assistant", "content": "", "tool_calls": [
        {"type": "function", "function": {"name": "bild_erzeugen", "arguments": {"prompt": "Katze", "anzahl": 2}}}]}
    out = _template_message(m, None)
    args = out["tool_calls"][0]["function"]["arguments"]
    assert isinstance(args, str) and json.loads(args) == {"prompt": "Katze", "anzahl": 2}
    assert m["tool_calls"][0]["function"]["arguments"] == {"prompt": "Katze", "anzahl": 2}  # not mutated
    user = _template_message({"role": "user", "content": "Hi", "images": ["/a.png"]}, MEDIA_MARKER)
    assert user["content"] == MEDIA_MARKER + "\nHi"
    # A marker in the text would stand for a picture that is not there
    quoted = _template_message({"role": "user", "content": f"a {MEDIA_MARKER} b", "images": ["/a.png"]}, MEDIA_MARKER)
    assert quoted["content"] == MEDIA_MARKER + "\na <media> b"
    assert _template_message({"role": "user", "content": "Hi", "images": ["/a.png"]}, None)["content"] == "Hi"


@pytest.mark.anyio
async def test_tools_reach_the_template(setup):
    make, exe, log_path = setup
    svc = LLMService(make(), idle_minutes=0)
    tools = [{"type": "function", "function": {"name": "bild_erzeugen", "parameters": {"type": "object"}}}]
    history = [
        {"role": "user", "content": "Mal eine Katze"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"type": "function", "function": {"name": "bild_erzeugen", "arguments": {"prompt": "cat"}}}]},
        {"role": "tool", "content": "{\"ok\": true}"},
        {"role": "user", "content": "Danke"},
    ]
    try:
        await svc.ensure_loaded()
        events = await collect(svc, history, thinking=False, tools=tools)
        assert events[-1][1]["finish_reason"] == "stop"
    finally:
        svc.shutdown()
    body = next(e for e in read_log(log_path) if e.get("path") == "/apply-template")["body"]
    assert body["tools"] == tools


# ---- Service: switching backends ------------------------------------------------------------------
@pytest.mark.anyio
async def test_set_backend_unloads_and_closes_the_old_one(setup, tmp_path):
    make, exe, log_path = setup
    first = make()
    svc = LLMService(first, idle_minutes=0)
    seen = []
    svc._on_change = lambda: seen.append(svc.backend_id)
    try:
        await svc.ensure_loaded()
        pid = first.proc.pid
        second = make(display_name="Other")
        await svc.set_backend(second)
        assert svc.backend is second and svc.state == "unloaded" and svc.last_unload_reason == "wechsel"
        assert not alive(pid) and svc.model_name == "Other"
        await svc.ensure_loaded()
        assert second.alive()
    finally:
        svc.shutdown()


def test_kill_orphan_never_stops_a_live_server_of_this_process(setup):
    """Model switch: a second backend shares the PID file with the running one (review F1)."""
    make, exe, log_path = setup
    first = make()
    first.load()
    pid = first.proc.pid
    second = make(display_name="Other")
    assert second.kill_orphan() is False
    time.sleep(0.2)
    assert alive(pid) and first.alive()
    first.unload()
    assert not alive(pid)


@pytest.mark.anyio
async def test_set_active_while_answering_keeps_the_server_and_answers_409(setup, tmp_path, monkeypatch):
    """"Use for chat" during an answer: 409 and the running llama-server lives on (review F1)."""
    from types import SimpleNamespace

    import studio_server.llm_backends as backends
    from studio_server.llm import LLMBusy
    from studio_server.models import ModelManager

    make, exe, log_path = setup
    first = make()
    svc = LLMService(first, idle_minutes=0)
    calls: list[dict] = []
    real = backends.create_llm_backend

    def spy(*args, **kw):
        calls.append(kw)
        return real(*args, **kw)

    monkeypatch.setattr(backends, "create_llm_backend", spy)

    class Manager:
        set_active = ModelManager.set_active
        _check_imported = ModelManager._check_imported
        _check_chat = ModelManager._check_chat
        _chat_backend = ModelManager._chat_backend
        settings = SimpleNamespace(model_dir=tmp_path, engine_root=tmp_path / "engine", work_dir=tmp_path / "work")
        studio = SimpleNamespace(llm=svc)
        dirs = SimpleNamespace(install_dir=lambda e: first.model_path)

        @staticmethod
        def entry(eid):
            return SimpleNamespace(id=eid, name="Other", roles=("chat",), format="gguf")

        @staticmethod
        def detect():
            return {}

        @staticmethod
        def _check_supported(e, hw):
            return None

        @staticmethod
        def install(e):
            return ("complete", None)

    try:
        await svc.ensure_loaded()
        pid = first.proc.pid
        with monkeypatch.context() as mp:
            mp.setattr(LLMService, "busy", property(lambda self: True))
            with pytest.raises(LLMBusy):
                await Manager().set_active("chat", "other")
        assert calls == []  # refused before a backend was built
        assert alive(pid) and first.alive()
        # when it is free, the new backend is built without the orphan check
        with monkeypatch.context() as mp:
            mp.setattr(LLMService, "set_backend", lambda self, b: asyncio.sleep(0))
            try:
                await Manager().set_active("chat", "other")
            except AttributeError:
                pass  # the stand-in manager has no state to save; the call we check came first
        assert calls and calls[0].get("kill_orphan") is False
        assert alive(pid) and first.alive()
    finally:
        svc.shutdown()


# ---- Hardware ------------------------------------------------------------------------------
SYSTEM_PROFILER = json.dumps({"SPDisplaysDataType": [{
    "_name": "Apple M5", "sppci_model": "Apple M5", "sppci_cores": "10",
    "spdisplays_mtlgpufamilysupport": "spdisplays_metal4", "spdisplays_vendor": "sppci_vendor_Apple",
    "spdisplays_ndrvs": [{"_name": "Color LCD", "_spdisplays_display-serial-number": "secret"}],
}]})


def fake_runner(outputs: dict[str, str | None]):
    def run(argv):
        for key, value in outputs.items():
            if key in " ".join(argv):
                return value
        return None
    return run


def test_probe_mac(monkeypatch):
    monkeypatch.setattr(hardware, "_vulkan_present", lambda os_name: False)
    monkeypatch.setattr(hardware.shutil, "which", lambda name: None)
    run = fake_runner({
        "sw_vers": "27.4\n", "hw.optional.arm64": "1", "hw.memsize": str(32 * hardware.GiB),
        "machdep.cpu.brand_string": "Apple M5", "SPDisplaysDataType": SYSTEM_PROFILER, "iogpu.wired_limit_mb": "0",
    })
    hw = hardware.probe(run, system="Darwin", machine="x86_64")  # Rosetta python: kernel says arm64
    assert hw.os == "macos" and hw.arch == "arm64" and hw.apple_silicon and hw.unified_memory and hw.metal
    assert hw.ram_bytes == 32 * hardware.GiB and hw.gpus[0].metal == "metal4" and hw.gpus[0].cores == 10
    assert "secret" not in json.dumps(hw.as_dict())
    assert hardware.recommended_backend(hw) == "mlx"
    assert hardware.llama_build(hw)["asset_suffix"] == "macos-arm64.tar.gz"
    budget = hardware.memory_budget(hw)
    assert budget.kind == "unified" and budget.gpu_bytes == int(32 * hardware.GiB * 2 / 3)
    # The Qwen3.6 35B-A3B 4-bit MLX model (19 GiB) fits a 32 GB Mac; the 36.9 GB Q8 does not
    assert hardware.model_fit(19 * hardware.GiB, hw, "mlx")["fit"] == "good"
    assert hardware.model_fit(int(36.9e9), hw)["fit"] == "too_large"
    assert hardware.model_fit(int(2.7e9), hw)["fit"] == "good"


def test_probe_linux_nvidia(monkeypatch):
    monkeypatch.setattr(hardware, "_vulkan_present", lambda os_name: True)
    monkeypatch.setattr(hardware, "_linux_other_gpus", lambda: [])
    monkeypatch.setattr(hardware, "_ram_bytes", lambda os_name, run: 64 * hardware.GiB)
    monkeypatch.setattr(hardware, "_cpu_name", lambda os_name, run: "AMD Ryzen 9")
    monkeypatch.setattr(hardware.shutil, "which", lambda name: "/usr/bin/nvidia-smi" if name == "nvidia-smi" else None)
    run = fake_runner({"nvidia-smi": "NVIDIA GeForce RTX 4090, 24564, 575.57.08\n"})
    hw = hardware.probe(run, system="Linux", machine="x86_64")
    assert hw.os == "linux" and hw.arch == "x64" and not hw.apple_silicon and hw.nvidia_smi
    assert hw.gpus[0].vram_bytes == 24564 * 1024**2 and hw.gpus[0].driver == "575.57.08"
    build = hardware.llama_build(hw)
    assert build["variant"] == "cuda-12.8" and build["asset_suffix"] == "ubuntu-cuda-12.8-x64.tar.gz"
    assert hardware.recommended_backend(hw) == "llamacpp"
    assert hardware.model_fit(int(2.7e9), hw)["fit"] == "good"
    assert hardware.model_fit(int(22.1e9), hw)["fit"] == "partial"  # 24 GB VRAM is not enough for all of it
    assert hardware.model_fit(int(22.1e9), hw, "mlx")["fit"] == "unsupported"
    # newer driver -> CUDA 13 build; no driver info -> Vulkan
    hw.gpus[0].driver = "590.10"
    assert hardware.llama_build(hw)["variant"] == "cuda-13.5"
    hw.gpus[0].driver = None
    assert hardware.llama_build(hw)["variant"] == "vulkan"


def test_probe_intel_mac_computes_on_the_processor(monkeypatch):
    """Its graphics card is known, but no model is planned for it: llama.cpp builds this Mac version without Metal."""
    monkeypatch.setattr(hardware.shutil, "which", lambda name: None)
    card = {"SPDisplaysDataType": [{"sppci_model": "AMD Radeon Pro 5500M", "spdisplays_vram": "8 GB",
                                    "spdisplays_mtlgpufamilysupport": "spdisplays_metal3"}]}
    run = fake_runner({"sw_vers": "26.7.3\n", "hw.optional.arm64": None, "hw.memsize": str(16 * hardware.GiB),
                       "brand_string": "Intel(R) Core(TM) i9-9880H\n", "SPDisplaysDataType": json.dumps(card)})
    hw = hardware.probe(run, system="Darwin", machine="x86_64")
    assert (hw.os, hw.arch, hw.os_version, hw.apple_silicon) == ("macos", "x64", "26.7.3", False)
    assert hw.best_vram == 8 * hardware.GiB and hardware.memory_budget(hw).kind == "cpu"
    assert hardware.model_fit(int(2.7e9), hw)["fit"] == "cpu"
    assert hardware.model_fit(int(2.7e9), hw, "mlx")["reason"] == "mlx_needs_apple_silicon"
    assert hardware.llama_build(hw) == {"platform": "macos-x64", "variant": "cpu", "asset_suffix": "macos-x64.tar.gz"}
    assert hardware.recommended_backend(hw) == "llamacpp"


def test_probe_linux_cpu_only_and_windows(monkeypatch):
    monkeypatch.setattr(hardware, "_vulkan_present", lambda os_name: False)
    monkeypatch.setattr(hardware, "_linux_other_gpus", lambda: [])
    monkeypatch.setattr(hardware, "_ram_bytes", lambda os_name, run: 16 * hardware.GiB)
    monkeypatch.setattr(hardware.shutil, "which", lambda name: None)
    hw = hardware.probe(fake_runner({}), system="Linux", machine="aarch64")
    assert hw.arch == "arm64" and hw.gpus == []
    assert hardware.llama_build(hw) == {"platform": "linux-arm64", "variant": "cpu", "asset_suffix": "ubuntu-arm64.tar.gz"}
    assert hardware.memory_budget(hw).kind == "cpu"
    assert hardware.model_fit(int(2.7e9), hw)["fit"] == "cpu"
    assert hardware.model_fit(int(22.1e9), hw)["fit"] == "too_large"
    win = json.dumps([{"Name": "AMD Radeon RX 7800 XT", "AdapterRAM": 4293918720, "DriverVersion": "31.0"},
                      {"Name": "Intel UHD Graphics", "AdapterRAM": 1073741824, "DriverVersion": "30.0"}])
    monkeypatch.setattr(hardware, "_vulkan_present", lambda os_name: True)
    hw = hardware.probe(fake_runner({"Win32_VideoController": win}), system="Windows", machine="AMD64")
    assert hw.os == "windows" and hw.arch == "x64"
    assert hw.gpus[0].vendor == "amd" and hw.gpus[0].vram_bytes is None  # 32-bit AdapterRAM: unknown
    assert hw.gpus[1].vram_bytes == 1073741824
    assert hardware.llama_build(hw)["asset_suffix"] == "win-vulkan-x64.zip"


# ---- The graphics card is not used ------------------------------------------------
CUDA_LIBS = ("libcudart.so.12", "libcublas.so.12", "libcublasLt.so.12")
CARD = "  CUDA0: NVIDIA GeForce RTX 3060 (12288 MiB, 11900 MiB free)"


@pytest.fixture
def cuda_build(setup, tmp_path, monkeypatch):
    """(backend factory, exe, log, missing(*libraries)): a CUDA build on Linux with a fake `ldd`."""
    from studio_server import listener, platform_support

    make, exe, log_path = setup
    (exe.parent / "libggml-cuda.so").write_bytes(b"")
    tools = tmp_path / "tools"
    tools.mkdir()
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(llm_llamacpp, "_gpu_seen", set())
    monkeypatch.setattr(listener, "_readable", False)  # a Mac has no table of Linux

    def missing(*names: str) -> None:
        lines = ["\tlibc.so.6 => /lib/libc.so.6 (0x0)", *(f"\t{n} => not found" for n in names)]
        (tools / "ldd").write_text("#!/bin/sh\ncat <<'END'\n" + "\n".join(lines) + "\nEND\n", encoding="utf-8")
        (tools / "ldd").chmod(0o755)

    missing()
    with platform_support.simulate_os("linux"):
        yield make, exe, log_path, missing


def probes(log_path: Path) -> int:
    return sum("--list-devices" in e.get("argv", []) for e in read_log(log_path))


@pytest.mark.parametrize("libraries, reason", [
    ((*CUDA_LIBS, "libcuda.so.1"), "cuda_runtime_missing"),  # as installed before the runtime was in the catalog
    (("libcuda.so.1",), "driver_missing"),
    ((), "no_device"),
])
def test_cpu_reason_names_the_cause(cuda_build, libraries, reason):
    make, _, log_path, missing = cuda_build
    missing(*libraries)
    b = make()
    assert b.cpu_reason is None  # nothing is known before the first start
    b.load()  # the chat works all the same
    assert b.alive() and b.cpu_reason == reason
    b.unload()
    assert b.cpu_reason == reason  # still true, and shown, while nothing is loaded


def test_cpu_reason_is_gone_once_the_card_is_found(cuda_build):
    make, exe, log_path, missing = cuda_build
    missing("libcuda.so.1")
    b = make()
    b.load()
    assert b.cpu_reason == "driver_missing"
    b.unload()
    configure(exe, log=str(log_path), devices=[CARD])  # the driver is installed now
    b.load()
    assert b.cpu_reason is None and probes(log_path) == 2
    b.unload()
    b.load()
    assert probes(log_path) == 2  # a card that was found is not looked for again


def test_cpu_reason_only_for_gpu_builds_that_should_use_the_card(cuda_build):
    make, exe, log_path, _ = cuda_build
    b = make(gpu_layers=0)  # STUDIO_LLAMA_GPU_LAYERS=0 and the helper model: the processor is wanted
    b.load()
    assert b.cpu_reason is None and probes(log_path) == 0
    (exe.parent / "libggml-cuda.so").unlink()  # the CPU build
    assert llm_llamacpp.cpu_reason(exe) is None and probes(log_path) == 0


def test_cpu_reason_does_not_guess(cuda_build, monkeypatch):
    _, exe, _, _ = cuda_build
    exe.write_text("#!/bin/sh\necho 'error: unknown argument'\nexit 1\n", encoding="utf-8")
    assert llm_llamacpp.cpu_reason(exe) is None
    exe.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    monkeypatch.setattr(llm_llamacpp, "GPU_PROBE_SECONDS", 0.2)
    assert llm_llamacpp.cpu_reason(exe) is None


def test_parsers_tolerate_garbage():
    assert hardware.parse_system_profiler("not json") == []
    assert hardware.parse_nvidia_smi("\n,\n") == []
    assert hardware.parse_windows_gpus("[]") == []
    assert hardware.parse_size("8 GB") == 8 * hardware.GiB and hardware.parse_size("?") is None


def test_hardware_endpoint(client, settings):
    r = client.get("/api/hardware")
    assert r.status_code == 200
    data = r.json()
    for key in ("os", "arch", "ram_bytes", "gpus", "budget", "disk_free_bytes", "recommended_backend", "llama_build"):
        assert key in data
    assert data["llm_backend"] == "custom"
    assert data["disk_free_bytes"] is None or data["disk_free_bytes"] > 0


# ---- Through the whole app -------------------------------------------------------------------
def test_chat_through_the_api(settings, fake_engine, tmp_path):
    """A chat in Studio with the llama.cpp backend: load, thinking, answer, status, unload."""
    from fastapi.testclient import TestClient

    from conftest import KeepAwake, quiet_betrieb, read_sse
    from studio_server.app import create_app

    log_path = tmp_path / "fake-log.jsonl"
    exe = install_fake(tmp_path / "engine", log=str(log_path))
    backend = LlamaCppBackend(make_model(tmp_path), server_bin=exe, run_dir=tmp_path / "work", display_name="Tiny GGUF",
                              start_timeout=20, stop_grace=3)
    app = create_app(
        settings, llm_backend=backend, engine=fake_engine.make(settings.arbeit_dir), retry_seconds=0.05,
        tick_seconds=0.05, betrieb=quiet_betrieb(settings.home), keep_awake=KeepAwake(enabled=False),
        helper_backend=None,
    )
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        status = c.get("/api/status").json()["llm"]
        assert status["backend"] == "llamacpp" and status["model"] == "Tiny GGUF" and status["vision"] is False
        chat = c.post("/api/chats", json={}).json()
        with c.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hi", "thinking": True}) as r:
            events = read_sse(r)
        kinds = [k for k, _ in events]
        assert kinds[0] == "loading" and kinds[-1] == "done", kinds
        done = events[-1][1]
        assert done["message"]["content"] == "Hello from llama!" and done["message"]["thinking"] == "Let me think."
        assert c.get("/api/status").json()["llm"]["state"] == "ready" and backend.alive()
        pid = backend.proc.pid
        assert c.post("/api/llm/unload").json()["state"] == "unloaded"
        assert not alive(pid)
        # A second message loads the server again
        with c.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Again", "thinking": False}) as r:
            events = read_sse(r)
        assert events[-1][0] == "done" and backend.alive()
        pid = backend.proc.pid
    # Server shutdown stops llama-server too
    assert not alive(pid)


def test_alive_pid_counts_a_zombie_as_ended():
    """An ended child that was not reaped yet must not count as running (kill_orphan on Linux)."""
    import subprocess as sp

    from studio_server.llm_llamacpp import _alive_pid

    if sys.platform == "win32":
        pytest.skip("no zombies on Windows")
    proc = sp.Popen([sys.executable, "-c", "pass"])
    deadline = time.monotonic() + 10
    while _alive_pid(proc.pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive_pid(proc.pid)   # ended, still unreaped (no wait() yet)
    proc.wait()
