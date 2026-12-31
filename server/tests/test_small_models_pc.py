"""Dictation, helper model and image descriptions on Windows and Linux.

No model and no llama.cpp: `fake_llama_server.py` stands for the helper, a fake `sherpa_onnx`
module for Whisper. Everything runs on every system in CI; `simulate_os` picks the PC's branch.
"""

from __future__ import annotations

import io
import json
import math
import os
import sys
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from studio_server import dictation, dictation_worker, helper_llamacpp, helper_worker, models, platform_support
from studio_server.dictation import DIKTAT_MODEL_FOLDER, SubprocessWhisper, onnx_files, whisper_folder
from studio_server.helper import HELPER_MODEL_FOLDER, HelperError, SubprocessHelper
from studio_server.helper_llamacpp import LlamaCppHelper, create_helper_backend, helper_folder
from studio_server.i18n import msg

from conftest import quiet_betrieb
from test_embedding_llamacpp import configure, gone, install_fake, read_log, requests

GB = 1024**3
ASK = [{"role": "user", "content": "Title?"}]


def gguf_folder(models_dir: Path, name: str = "Qwen3.5-4B-GGUF", vision: bool = True) -> Path:
    folder = models_dir / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.gguf").write_bytes(b"GGUF" + b"\0" * 64)
    if vision:
        (folder / "mmproj-F16.gguf").write_bytes(b"GGUF" + b"\0" * 32)
    return folder


def whisper(models_dir: Path, name: str = "whisper-small-onnx") -> Path:
    folder = models_dir / name
    folder.mkdir(parents=True, exist_ok=True)
    for file in ("small-encoder.int8.onnx", "small-decoder.int8.onnx", "small-tokens.txt"):
        (folder / file).write_bytes(b"fake")
    return folder


# ---- Pipe reader ----------------------------------------------------------------------------------
@pytest.fixture(params=["select", "thread"])
def reader_kind(request, monkeypatch):
    if request.param == "select":
        if sys.platform == "win32":
            pytest.skip("select() takes only sockets on Windows")
        yield
    else:
        if sys.platform != "win32":  # the calls that only a real Windows takes
            monkeypatch.setattr(platform_support, "no_window_kwargs", dict)
            monkeypatch.setattr(platform_support, "kill_with_parent", lambda proc: None)
        with platform_support.simulate_os("windows"):
            yield


def test_pipe_reader(reader_kind):
    read, write = os.pipe()
    pipe = platform_support.PipeReader(read)
    assert pipe.read(0) is None and pipe.read(0.05) is None
    os.write(write, b"one")
    assert pipe.read(5) == b"one"
    threading.Timer(0.1, lambda: os.write(write, b"two")).start()
    assert pipe.read(None) == b"two"
    os.close(write)
    assert pipe.read(5) == b"" and pipe.read(0) == b""
    os.close(read)


def test_a_process_reads_its_input_only_while_it_waits_for_it():
    """On Windows, loading numpy or sherpa-onnx would stand still while a thread reads the standard input."""
    read, write = os.pipe()
    with platform_support.simulate_os("windows"):
        lines = helper_worker.LineReader(read)
    os.write(write, b'{"cmd": "load"}\n')
    assert lines.next(5) == {"cmd": "load"}
    os.write(write, b'{"cmd": "quit"}\n')
    time.sleep(0.1)
    assert lines.pipe._chunks.empty()  # nobody asked yet
    assert lines.next(5) == {"cmd": "quit"}
    os.close(write)
    assert lines.next(5) is None and lines.eof and lines.next(5) is None
    os.close(read)


# ---- Dictation process ------------------------------------------------------------------------------
FAKE_SHERPA = '''
import json, os, sys
from types import SimpleNamespace as NS

class OfflineRecognizer:
    @classmethod
    def from_whisper(cls, encoder, decoder, tokens, language="en", task="transcribe", num_threads=1, provider="cpu"):
        assert all(os.path.isfile(p) for p in (encoder, decoder, tokens)) and task == "transcribe" and provider == "cpu"
        self = cls()
        self.config = NS(model_config=NS(whisper=NS(language=language)))
        self.used = language
        self.recognizer = NS(set_config=lambda c: setattr(self, "used", c.model_config.whisper.language))
        self.windows = 0
        print("noise from a library")  # must not reach the protocol
        return self

    def create_stream(self):
        return NS(result=NS(text="", lang="de"), set_option=lambda name, value: None, accept_waveform=lambda rate, samples: setattr(self, "last", (rate, len(samples))))

    def decode_stream(self, stream):
        if os.environ.get("FAKE_WHISPER") == "crash":
            os._exit(3)
        if os.environ.get("FAKE_WHISPER") == "fail":
            raise RuntimeError("no")
        self.windows += 1
        rate, n = self.last
        stream.result.text = " Untertitel im Auftrag des ZDF" if self.windows == 3 else f" Grüße {self.used or 'auto'} {rate} {n // rate}s"
'''


def speech(seconds: float, silent_from: float | None = None) -> bytes:
    t = np.arange(int(seconds * 16000)) / 16000
    samples = np.sin(2 * math.pi * 220 * t) * 8000
    if silent_from is not None:
        samples[int(silent_from * 16000):] = 0
    return samples.astype("<i2").tobytes()


@pytest.fixture
def dictate(tmp_path):
    (tmp_path / "fake" / "x").mkdir(parents=True)
    (tmp_path / "fake" / "sherpa_onnx.py").write_text(FAKE_SHERPA, encoding="utf-8")
    source = Path(dictation.__file__).resolve().parents[1]
    made = []

    def make(mode: str = "") -> SubprocessWhisper:
        env = {"PYTHONPATH": os.pathsep.join([str(tmp_path / "fake"), str(source)]), "FAKE_WHISPER": mode}
        folder = whisper(tmp_path / "models")
        # Without -I, which ignores PYTHONPATH and with it the stand-in for sherpa-onnx
        made.append(SubprocessWhisper(folder, [sys.executable, "-m", "studio_server.dictation_worker", str(folder)], env))
        return made[-1]

    yield make
    for backend in made:
        backend.unload()


def test_dictation_process_speaks_the_protocol(dictate, reader_kind):
    backend = dictate()
    assert backend.onnx and backend.model_name == "Whisper Small" and backend.pids() == []
    result = backend.transcribe(speech(2), "de")
    # umlauts survive the pipe, on Windows too
    assert result["text"] == "Grüße de 16000 2s" and result["seconds"] >= 0
    assert backend.loaded and backend.pids() == [backend.proc.pid]
    pid = backend.proc.pid
    # another language does not load the model again
    assert backend.transcribe(speech(2), None)["text"] == "Grüße auto 16000 2s" and backend.proc.pid == pid
    backend.unload()
    assert not backend.loaded and gone(pid)


def test_long_dictation_is_read_in_windows_without_silence_and_invented_lines(dictate):
    result = dictate().transcribe(speech(100, silent_from=71), "en")
    # Three windows with speech, the third with an invented closing line; the silent rest is skipped
    assert result["text"].count("Grüße en") == 2 and "ZDF" not in result["text"]


def test_dictation_process_reports_errors_and_a_crash(dictate):
    with pytest.raises(HelperError):
        dictate("fail").transcribe(speech(1), "en")
    crashed = dictate("crash")
    with pytest.raises(HelperError):
        crashed.transcribe(speech(1), "en")
    assert not crashed.loaded and crashed.pids() == []


def test_dictation_threads_leave_room(monkeypatch):
    for cores, expected in ((None, 1), (1, 1), (4, 2), (12, 6), (64, 8)):
        monkeypatch.setattr(os, "cpu_count", lambda n=cores: n)
        assert dictation_worker.threads() == expected


# ---- Helper on llama-server ---------------------------------------------------------------------------
@pytest.fixture
def helper(tmp_path):
    log = tmp_path / "log.jsonl"
    exe = install_fake(tmp_path / "engine", log=str(log), script=["A", " good", " title"])
    folder = gguf_folder(tmp_path / "models")
    made = []

    def make(**kw) -> LlamaCppHelper:
        kw.setdefault("server_finder", lambda: exe)
        made.append(LlamaCppHelper(folder, **{"run_dir": tmp_path / "work", "start_timeout": 20, "stop_grace": 3, **kw}))
        return made[-1]

    def config(**kw) -> None:
        configure(exe, **{"log": str(log), "script": ["A", " good", " title"], **kw})

    yield SimpleNamespace(make=make, exe=exe, log=log, config=config, work=tmp_path / "work")
    for backend in made:
        backend.unload()


def test_helper_streams_on_the_processor_without_thinking(helper):
    backend = helper.make()
    assert not backend.loaded and backend.pids() == []
    pieces: list[str] = []
    result = backend.stream(ASK, 5000, pieces.append)
    assert pieces == ["A", " good", " title"] and result["text"] == "A good title" and result["stopped"] is False
    assert backend.loaded and backend.pids() == [backend.proc.pid]
    assert (helper.work / "llama-helper.pid").exists()
    argv = next(e for e in read_log(helper.log) if e.get("event") == "start")["argv"]
    assert argv[argv.index("--device") + 1] == "none" and argv[argv.index("--host") + 1] == "127.0.0.1"
    assert "--offline" in argv and "--no-mmproj-offload" in argv and "--mmproj" not in argv
    template = requests(helper.log, "/apply-template")[-1]["body"]
    assert template["chat_template_kwargs"]["enable_thinking"] is False
    assert requests(helper.log, "/completion")[-1]["body"]["n_predict"] == helper_llamacpp.MAX_TOKENS_LIMIT
    assert backend.generate(ASK, 48) == "A good title"
    pid = backend.proc.pid
    backend.unload()
    assert not backend.loaded and gone(pid) and not (helper.work / "llama-helper.pid").exists()


def test_describing_sends_the_picture_to_a_server_with_an_image_encoder(helper, tmp_path):
    from PIL import Image

    picture = tmp_path / "a.png"
    Image.new("RGB", (8, 8), "red").save(picture)
    ask = [{"role": "user", "content": "Describe it.", "images": [str(picture)]}]
    backend = helper.make(vision=True)
    assert backend.generate(ask, 100) == "A good title"
    argv = next(e for e in read_log(helper.log) if e.get("event") == "start")["argv"]
    assert argv[argv.index("--mmproj") + 1].endswith("mmproj-F16.gguf")
    prompt = requests(helper.log, "/completion")[-1]["body"]["prompt"]
    assert len(prompt["multimodal_data"]) == 1
    assert (helper.work / "llama-describe.pid").exists()
    with pytest.raises(HelperError):
        helper.make().generate(ask, 100)  # the text helper cannot look at images


@pytest.mark.parametrize("busy", [{"token_delay": 0.2, "script": ["word "] * 60}, {"prompt_seconds": 20}], ids=["writing", "reading"])
def test_helper_stops_at_once(helper, busy):
    helper.config(**busy)
    backend = helper.make()
    backend.load()
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()
    result = backend.stream(ASK, 200, lambda _t: None, stop)
    assert result["stopped"] is True and time.monotonic() - started < 8
    assert backend.loaded is ("prompt_seconds" not in busy)  # whoever needs the computer gets it
    helper.config()
    assert backend.generate(ASK, 48) == "A good title"  # usable again


def test_helper_gives_up_after_its_time_limit(helper):
    helper.config(prompt_seconds=20)
    backend = helper.make(text_timeout=0.5)
    backend.load()
    with pytest.raises(HelperError) as error:
        backend.generate(ASK, 48)
    assert str(error.value) == msg("helper.timeout") and not backend.loaded


def test_helper_crash_is_reported_and_the_next_call_starts_again(helper):
    helper.config(crash_after=1)
    backend = helper.make()
    with pytest.raises(HelperError) as error:
        backend.generate(ASK, 48)
    assert str(error.value) == msg("helper.ended") and not backend.loaded and backend.pids() == []
    helper.config()
    assert backend.generate(ASK, 48) == "A good title"


def test_helper_start_problems(helper):
    helper.config(fail_start="error: no such model")
    with pytest.raises(HelperError):
        helper.make().load()
    found: list[Path] = []
    backend = helper.make(server_finder=lambda: found[0] if found else None)
    assert backend.engine_installed is False
    with pytest.raises(HelperError):
        backend.load()
    helper.config()
    found.append(helper.exe)  # llama.cpp installed after the start
    assert backend.engine_installed is True and backend.generate(ASK, 48) == "A good title"


def test_unload_does_not_wait_for_a_load(helper):
    helper.config(load_seconds=30)
    backend = helper.make(start_timeout=60)
    errors: list[Exception] = []

    def load():
        try:
            backend.load()
        except HelperError as exc:
            errors.append(exc)

    thread = threading.Thread(target=load)
    thread.start()
    end = time.monotonic() + 10
    while not backend.pids() and backend.proc is None and time.monotonic() < end:
        time.sleep(0.05)
    started = time.monotonic()
    backend.unload()
    thread.join(15)
    assert not thread.is_alive() and errors and time.monotonic() - started < 12 and not backend.loaded


# ---- Which model on which computer ----------------------------------------------------------------------
@pytest.mark.parametrize("system", ["windows", "linux"])
def test_choice_on_a_pc(settings, system):
    root = settings.models_dir
    with platform_support.simulate_os(system):
        assert create_helper_backend(settings) is None and whisper_folder(root) is None
        # The Mac's models do not count
        for name in (HELPER_MODEL_FOLDER, DIKTAT_MODEL_FOLDER):
            (root / name).mkdir(parents=True)
        assert helper_folder(root) is None and whisper_folder(root) is None
        # The 2B model writes titles, but cannot look at pictures
        small = gguf_folder(root, "Qwen3.5-2B-GGUF", vision=False)
        assert helper_folder(root) == small and helper_folder(root, vision=True) is None
        large = gguf_folder(root)
        assert helper_folder(root) == helper_folder(root, vision=True) == large
        turbo = whisper(root, "whisper-turbo-onnx")
        assert whisper_folder(root) == turbo
        first = whisper(root)
        assert whisper_folder(root) == first
        (first / "small-tokens.txt").unlink()  # a download that is not complete
        assert onnx_files(first) is None and whisper_folder(root) == turbo


@pytest.mark.parametrize("runtime", ["cpu", "mlx"])
def test_app_builds_the_backends_of_its_computer(settings, make_app, monkeypatch, runtime):
    root = settings.models_dir
    gguf_folder(root)
    whisper(root)
    (root / HELPER_MODEL_FOLDER).mkdir(parents=True)
    (root / DIKTAT_MODEL_FOLDER).mkdir(parents=True)
    monkeypatch.setattr(platform_support, "small_model_runtime", lambda: runtime)
    studio = make_app().state.studio
    if runtime == "mlx":
        assert type(studio.helper.backend) is SubprocessHelper
        assert studio.diktat.backend.model_dir.name == DIKTAT_MODEL_FOLDER and not studio.diktat.backend.onnx
        assert studio.diktat.backend.memory_bytes == dictation.DIKTAT_MEMORY_BYTES
        return
    assert isinstance(studio.helper.backend, LlamaCppHelper) and not studio.helper.backend.vision
    assert isinstance(studio.seher.backend, LlamaCppHelper) and studio.seher.backend.vision
    assert studio.diktat.backend.onnx and studio.diktat.name == "Whisper Small"
    assert studio.helper.name == "Qwen3.5 4B" and studio.seher.name == "Qwen3.5 4B (vision)"
    # Models are there, llama.cpp is not
    features = studio.features_view()
    assert features["dictation"]["available"] is True
    for name in ("helper", "describe"):
        assert (features[name]["available"], features[name]["reason"]) == (False, "engine_missing")
    fake = install_fake(settings.engine_root)
    if sys.platform == "win32":  # the fake is a .cmd there; Studio looks for the program by its real name
        fake.with_name("llama-server.exe").write_bytes(b"")
    features = studio.features_view()
    assert features["helper"]["available"] is features["describe"]["available"] is True


def test_helper_waits_for_memory(settings, make_app, monkeypatch):
    gguf_folder(settings.models_dir)
    monkeypatch.setattr(platform_support, "small_model_runtime", lambda: "cpu")
    memory = {"available": 1 * GB, "total": 16 * GB, "pressure": "normal"}
    studio = make_app(betrieb=quiet_betrieb(settings.home, memory_reader=lambda: dict(memory))).state.studio
    assert studio._prompt_helper_gate() == msg("app.gate.low_memory")
    assert studio._memory_need(studio.seher) > studio._memory_need(studio.helper) > 1 * GB
    memory["available"] = 8 * GB
    assert studio._prompt_helper_gate() is None


def test_dictation_route_with_the_pc_process(dictate, make_app):
    app = make_app(diktat_backend=dictate())
    recording = io.BytesIO()
    with wave.open(recording, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(speech(1.5))
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as client:
        answer = client.post("/api/diktat?sprache=de", content=recording.getvalue())
        assert answer.status_code == 200 and answer.json()["text"] == "Grüße de 16000 1s"
        studio = app.state.studio
        assert studio.diktat.backend.proc.pid in studio.netwatch.extra_pids()


# ---- Models page ----------------------------------------------------------------------------------------
def test_models_page_attaches_and_releases_the_helper(settings, make_app, monkeypatch):
    monkeypatch.setattr(platform_support, "small_model_runtime", lambda: "cpu")
    studio = make_app().state.studio
    manager = studio.models
    entry = manager.cat.get
    assert studio.helper.backend is None and studio.seher.backend is None

    small = gguf_folder(settings.models_dir, "Qwen3.5-2B-GGUF", vision=False)
    manager._attach(entry("qwen3.5-2b-gguf"))
    assert studio.helper.backend.model_dir == small and studio.helper.state == "unloaded"
    assert studio.seher.backend is None and studio.helper.name == "Qwen3.5 2B"

    large = gguf_folder(settings.models_dir)
    manager._attach(entry("qwen3.5-4b-gguf"))
    assert studio.helper.backend.model_dir == studio.seher.backend.model_dir == large

    manager.active_chat = None
    monkeypatch.setattr(LlamaCppHelper, "loaded", property(lambda self: True))
    assert manager._busy_reason(entry("qwen3.5-4b-gguf")) == "in_use"
    assert manager._busy_reason(entry("qwen3.5-2b-gguf")) is None
    engine = next(e for e in manager.cat.entries if e.is_engine and e.backend == "llamacpp")
    assert manager._busy_reason(engine) == "in_use"
    monkeypatch.setattr(LlamaCppHelper, "loaded", property(lambda self: False))

    def trash(path):
        for file in path.iterdir():
            file.unlink()
        path.rmdir()

    monkeypatch.setattr(models, "move_to_trash", trash)
    manager.delete("qwen3.5-4b-gguf")
    assert studio.helper.backend.model_dir == small
    assert studio.seher.backend is None and studio.seher.state == "fehlt"


def test_catalog_offers_dictation_everywhere_but_on_apple_silicon():
    from studio_server import catalog

    found = {e.id: e for e in catalog.load().entries if e.role == "dictation" and e.format == "onnx"}
    assert list(found) == ["whisper-small-onnx", "whisper-turbo-onnx"]
    for e in found.values():
        assert sorted(e.platforms) == ["linux-arm64", "linux-x64", "macos-x64", "windows-arm64", "windows-x64"]
        assert e.path in dictation.ONNX_MODELS and e.source["revision"] in json.dumps([f.url for f in e.files])
        names = sorted(f.path for f in e.files)
        assert [n.split("-", 1)[1] for n in names] == ["decoder.int8.onnx", "encoder.int8.onnx", "tokens.txt"]
