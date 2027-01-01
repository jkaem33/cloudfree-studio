"""Fakes: no real model, no real image engine."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studio_server.app import create_app
from studio_server.operations import Betrieb, KeepAwake
from studio_server.config import load_settings
from studio_server.engine import REQUIRED_MODELS, SQLITE_MAGIC, Engine
from studio_server.llm import Chunk

# A git hook sets GIT_DIR: git in a test would then change the repository of the person, not the one of the test
for _name in [name for name in os.environ if name.startswith("GIT_")]:
    del os.environ[_name]


@pytest.fixture(autouse=True)
def _no_stop_code(monkeypatch):
    """The reason why the server stopped itself is a module value: one test must not end the next one."""
    from studio_server import enterprise

    monkeypatch.setattr(enterprise, "stop_code", 0)


@pytest.fixture(autouse=True)
def _own_umask():
    """Offline and Enterprise make every new file private. That belongs to the process, and here it goes on."""
    before = os.umask(0o022)
    os.umask(before)
    yield
    os.umask(before)


@pytest.fixture(autouse=True)
def _supervisor_dir(monkeypatch, tmp_path_factory):
    """The list of engine files lies outside STUDIO_HOME: never write to the one of the person."""
    from studio_server import engine_files, platform_support

    folder = tmp_path_factory.mktemp("supervisor") / "own"
    monkeypatch.setattr(platform_support, "supervisor_dir", lambda: folder)
    monkeypatch.setattr(engine_files, "_unsaved", {})
    return folder


PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-data"

# ---- Portability (the suite runs on macOS, Linux and Windows in CI) -------------------------------
POSIX = os.name == "posix"
# Tests that need POSIX itself: signals, sessions, `#!` scripts started directly, chmod bits
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX only (signals, sessions, #! scripts or chmod bits)")
# The helper process of the Mac (MLX). Windows and Linux use llama-server for it; what they share,
# the pipe reader and the dictation process, is tested in test_small_models_pc.py everywhere
helper_pipes = pytest.mark.skipif(not POSIX, reason="the Mac's helper process (MLX), tested on POSIX only")


def process_gone(pid: int) -> bool:
    """The process `pid` has ended.

    POSIX: `os.kill(pid, 0)` as always. Windows: never `os.kill(pid, 0)`, there signal 0 is
    CTRL_C_EVENT and would hit the whole console (pytest included).
    """
    if POSIX:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False
    from studio_server import platform_support

    return not platform_support.pid_alive(pid)


def mode_is(path: Path | str, mode: int) -> bool:
    """POSIX permission bits of `path` are exactly `mode`.

    Windows has no POSIX permission bits (st_mode only knows read-only; the NTFS ACLs of the
    profile folder protect the files), so there the check is True.
    """
    if not POSIX:
        return True
    return stat.S_IMODE(os.stat(path).st_mode) == mode


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeLLM:
    """Generator fake for the text model. Records calls in `log`."""

    def __init__(self, log: list[str] | None = None) -> None:
        self.log = log if log is not None else []
        self.loaded = False
        self.script: list[str] = ["Hallo", " Welt", "!"]
        self.token_delay = 0.0
        self.load_gate: threading.Event | None = None
        self.prompts: list[str] = []
        self.messages: list[list[dict[str, str]]] = []
        self.fail_load: Exception | None = None
        self.yielded = 0
        # Options per stream() call (answer style, prompt cache, max_tokens)
        self.calls: list[dict[str, Any]] = []
        self.commits: list[tuple[str, str]] = []
        self.finish_reason = "stop"
        # Tools per render_prompt (images in the chat), None = without
        self.tools: list[Any] = []

    def load(self) -> None:
        self.log.append("llm.load")
        if self.load_gate is not None:
            self.load_gate.wait(5)
        if self.fail_load:
            raise self.fail_load
        self.loaded = True

    def unload(self) -> None:
        self.log.append("llm.unload")
        self.loaded = False

    def render_prompt(self, messages, enable_thinking: bool, tools=None) -> str:
        self.messages.append(messages)
        self.tools.append(tools)
        tail = "<think>\n" if enable_thinking else "<think>\n\n</think>\n\n"
        prompt = "".join(f"<{m['role']}>{m['content']}" for m in messages) + "<assistant>" + tail
        self.prompts.append(prompt)
        return prompt

    def stream(self, prompt: str, max_tokens: int, **opts):
        assert self.loaded, "Modell muss vor dem Generieren geladen sein"
        self.log.append("llm.generate")
        self.calls.append({"prompt": prompt, "max_tokens": max_tokens, **opts})
        n = 0
        for i, text in enumerate(self.script):
            if self.token_delay:
                time.sleep(self.token_delay)
            n += 1
            self.yielded += 1
            yield Chunk(text=text, tokens=n, tps=50.0, prompt_tokens=10,
                        finish_reason=self.finish_reason if i == len(self.script) - 1 else None)

    def commit_cache(self, chat_id: str, key: str) -> bool:
        self.commits.append((chat_id, key))
        return True


FAKE_ENGINE = r'''#!{python}
"""Fake image engine for tests: prints progress like draw-things-cli v26.1128.0."""
import json, os, sys, time
from pathlib import Path

me = Path(__file__)
ctl = json.loads(me.with_suffix(".json").read_text()) if me.with_suffix(".json").exists() else {{}}
argv = sys.argv[1:]

def arg(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default

record = {{
    "argv": argv,
    "pid": os.getpid(),
    "own_session": os.getsid(0) == os.getpid() if hasattr(os, "getsid") else None,
    "cwd": os.getcwd(),
    "env": sorted(os.environ),
}}
pf = arg("--prompt-file")
record["prompt"] = Path(pf).read_text() if pf else None
record["prompt_mode"] = oct(os.stat(pf).st_mode & 0o777) if pf else None
nf = arg("--negative-prompt-file")
record["negative_prompt"] = Path(nf).read_text() if nf else arg("--negative-prompt")
record["images"] = [argv[i + 1] for i, a in enumerate(argv) if a == "--image"]
record["image_sizes"] = []
record["image_modes"] = []
for p in record["images"]:
    from PIL import Image as _I
    with _I.open(p) as _im:
        record["image_sizes"].append(list(_im.size))
        record["image_modes"].append(_im.mode)
record["strength"] = float(arg("--strength")) if arg("--strength") is not None else None
with open(me.with_suffix(".calls"), "a") as f:
    f.write(json.dumps(record) + "\n")

out = sys.stdout.buffer
def emit(text):
    out.write(text.encode())
    out.flush()

def bar(label, pct):
    emit("\x1b[1A\x1b[K" + label + " [\u2588] " + str(pct).ljust(3) + "%\n")

mode = ctl.get("mode", "ok")
if mode == "unresolved":
    emit("Model table ...\n")
    sys.stderr.write("Error: Could not resolve --model '" + arg("--model") + "'.\n")
    sys.exit(64)
if mode == "missing":
    sys.stderr.write("Error: Missing model files:\n  - qwen_image_2.1_turbo_i8x.ckpt\n")
    sys.exit(1)

emit("Backend: local\nModels directory: " + str(arg("--models-dir")) + "\n\n")
bar("Starting...", 0)
bar("Processing...", 3)
time.sleep(ctl.get("load_delay", 0.0))
bar("Processing...", 8)
cfg = json.loads(arg("--config-json"))
steps = cfg["steps"]
strength = record["strength"]
if record["images"] and strength is not None and strength < 1:
    # like draw-things-cli: with strength < 1 only part of the steps, with 0 none at all
    steps = 0 if strength == 0 else max(1, int(steps * strength) - 3)
factor = int(cfg.get("upscalerScaleFactor") or 1) if cfg.get("upscaler") else 1
delay = ctl.get("step_delay", 0.0)
for k in range(1, steps + 1):
    bar("Sampling... " + str(k) + " / " + str(steps), int(100 * k / (steps + 2)))
    if ctl.get("hold_at") == k:
        me.with_suffix(".holding").write_text(str(os.getpid()))
        deadline = time.time() + 30
        while not me.with_suffix(".gate").exists() and time.time() < deadline:
            time.sleep(0.01)
    if mode == "fail" and k == 2:
        sys.stderr.write("Error: Something went wrong in the sampler\n")
        sys.exit(1)
    if mode == "crash" and k == 2:
        # Exit like a SIGTRAP crash (128 + 5) without a real signal, so macOS
        # shows no crash dialog and sends no report on every test run.
        os._exit(133)
    time.sleep(delay)
bar("Finishing...", 90)
bar("Finishing...", 100)
bar("Generated", 100)

if mode != "no_output":
    from PIL import Image
    w, h = int(arg("--width")) * factor, int(arg("--height")) * factor
    if mode == "gray":
        im = Image.effect_noise((w, h), 10).convert("RGBA")
    elif mode == "invert":
        im = Image.linear_gradient("L").rotate(90).resize((w, h)).convert("RGBA")
    elif mode in ("black", "white"):
        im = Image.new("RGBA", (w, h), (0, 0, 0, 255) if mode == "black" else (255, 255, 255, 255))
    else:
        im = Image.linear_gradient("L").resize((w, h)).convert("RGBA")
        r, g, b, a = im.split()
        im = Image.merge("RGBA", (r, g.point(lambda v: 255 - v), b.point(lambda v: v // 2), a.point(lambda v: 253)))
    if ctl.get("wrong_size"):
        im = im.resize((64, 64))
    o = Path(arg("-o"))
    im.save(o)
    emit("Wrote: " + str(o.resolve()) + "\n")
emit("Generation timing:\n")
emit("  Total generation time (including model loading): " + str(ctl.get("total", 44.0)) + " s\n")
if steps:
    emit("  Sampling step time (" + str(steps) + " step(s)): avg 4.24 s, median 4.01 s\n")
'''


class FakeEngine:
    """Fake draw-things-cli as a script, controlled through a JSON file."""

    def __init__(self, root: Path, log: list[str]) -> None:
        self.root = root
        self.log = log
        bin_dir = root / "engine"
        bin_dir.mkdir(parents=True, exist_ok=True)
        self.binary = bin_dir / "draw-things-cli"
        self.binary.write_text(FAKE_ENGINE.format(python=sys.executable))
        self.binary.chmod(0o755)
        self.models_dir = root / "modelle"
        self.models_dir.mkdir(parents=True, exist_ok=True)
        for name in REQUIRED_MODELS:
            (self.models_dir / name).write_bytes(SQLITE_MAGIC + b"\0" * 100)
        self.cli_temp = root / "cli-tmp"
        self.cli_temp.mkdir()
        self.side_effect = root / "Documents-Models"
        self.control: dict[str, Any] = {}

    def configure(self, **kw: Any) -> None:
        self.control.update(kw)
        self.binary.with_suffix(".json").write_text(json.dumps(self.control))

    @property
    def calls(self) -> list[dict[str, Any]]:
        f = self.binary.with_suffix(".calls")
        if not f.exists():
            return []
        return [json.loads(line) for line in f.read_text().splitlines() if line.strip()]

    @property
    def holding(self) -> bool:
        return self.binary.with_suffix(".holding").exists()

    def release(self) -> None:
        self.binary.with_suffix(".gate").write_text("los")

    def reset_gate(self) -> None:
        for suffix in (".gate", ".holding"):
            self.binary.with_suffix(suffix).unlink(missing_ok=True)

    def make(self, work_dir: Path, clock=None) -> "LoggingEngine":
        kw = {"clock": clock} if clock else {}
        return LoggingEngine(
            self.log,
            binary=self.binary,
            models_dir=self.models_dir,
            work_dir=work_dir,
            model_sizes={},
            cli_temp_dir=self.cli_temp,
            side_effect_dir=self.side_effect,
            **kw,
        )


# Windows cannot start the `#!` script itself: Python runs it, with the Windows basics in the
# environment that the Draw Things engine (macOS only) does not keep
_WINDOWS_ENV = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA",
                "PYTHONUTF8")


class LoggingEngine(Engine):
    def __init__(self, log: list[str], **kw: Any) -> None:
        super().__init__(**kw)
        self.log = log

    if sys.platform == "win32":
        # The venv's python.exe on Windows is only a launcher that starts the real
        # interpreter as a child process: the engine PID the server records would then be
        # the launcher's, not the script's. Run the base interpreter directly and hand it
        # the venv's import path instead (the script needs Pillow).
        def build_command(self, **kw):
            python = getattr(sys, "_base_executable", None) or sys.executable
            return [python, *super().build_command(**kw)]

        def environment(self) -> dict[str, str]:
            env = super().environment()
            env.update({k: v for k, v in os.environ.items() if k.upper() in _WINDOWS_ENV})
            env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p and os.path.isdir(p))
            return env

    async def _run(self, *args, **kwargs):
        self.log.append("engine.run")
        return await super()._run(*args, **kwargs)


@pytest.fixture
def log() -> list[str]:
    return []


@pytest.fixture
def fake_llm(log) -> FakeLLM:
    return FakeLLM(log)


@pytest.fixture
def fake_engine(tmp_path, log) -> FakeEngine:
    fe = FakeEngine(tmp_path / "fake", log)
    fe.configure(step_delay=0.0)
    yield fe
    fe.release()  # release hanging fake processes


# Most tests were written against the legacy (German) data layout and German texts.
# STUDIO_TEST_LAYOUT=en runs them with the English layout; test_i18n.py covers English.
TEST_LAYOUT = os.environ.get("STUDIO_TEST_LAYOUT", "legacy")
TEST_LANG = os.environ.get("STUDIO_TEST_LANG", "de")


@pytest.fixture
def settings(tmp_path: Path):
    static = tmp_path / "static"
    return load_settings(
        home=tmp_path / "studio",
        layout=TEST_LAYOUT,
        model_dir=tmp_path / "modell",
        engine_bin=tmp_path / "fake" / "engine" / "draw-things-cli",
        engine_models_dir=tmp_path / "fake" / "modelle",
        host="127.0.0.1",
        port=8790,
        static_dir=static,
        llm_idle_minutes=15.0,
    )


AC_POWER = {"source": "netzteil", "percent": 100, "charging": False, "has_battery": True}


def quiet_betrieb(home: Path, **kw: Any) -> Betrieb:
    """Betrieb without real system queries: power supply, memory and disk unknown (= no stop)."""
    kw.setdefault("power_reader", lambda: dict(AC_POWER))
    kw.setdefault("memory_reader", None)
    kw.setdefault("disk_reader", None)
    kw.setdefault("poll_seconds", 3600)
    return Betrieb(home=home, **kw)


@pytest.fixture
def on_mac(monkeypatch):
    """A Mac with Apple silicon, on every system: for tests of what only a Mac uses (MLX, Draw Things).

    The programs are fakes anyway. The hardware encoder of macOS is the one thing they really use,
    so elsewhere the film is written with x264.
    """
    import av

    from studio_server import enterprise, hardware, models, platform_support

    monkeypatch.setattr(platform_support, "apple_silicon", lambda: True)
    monkeypatch.setattr(models, "local_platform", lambda: "macos-arm64")
    monkeypatch.setattr(enterprise, "_platform", lambda: "macos-arm64")
    if not hardware.detect().apple_silicon:
        monkeypatch.setattr(hardware, "_cache", hardware.Hardware(
            os="macos", os_version="15.0", arch="arm64", cpu="Apple M", cpu_cores=10, ram_bytes=32 * 1024**3,
            apple_silicon=True, unified_memory=True, gpus=[hardware.Gpu(name="Apple M", vendor="apple", metal="metal4")]))
    if "h264_videotoolbox" not in av.codecs_available:
        monkeypatch.setattr(platform_support, "h264_encoder", lambda: ("libx264", {"preset": "veryfast"}))


@pytest.fixture
def pc_command(monkeypatch):
    """The command line of a PC on every computer: an Intel Mac would add `--backend cpu`."""
    from studio_server.image_sdcpp import SdCppEngine

    monkeypatch.setattr(SdCppEngine, "_device_flags", staticmethod(lambda: []))


@pytest.fixture
def make_app(settings, fake_llm, fake_engine):
    def factory(**kwargs):
        kwargs.setdefault("retry_seconds", 0.05)
        kwargs.setdefault("tick_seconds", 0.05)
        kwargs.setdefault("betrieb", quiet_betrieb(settings.home))
        kwargs.setdefault("keep_awake", KeepAwake(enabled=False))
        kwargs.setdefault("engine", fake_engine.make(settings.arbeit_dir))
        return create_app(settings, llm_backend=fake_llm, **kwargs)

    return factory


@pytest.fixture
def client(make_app):
    """Client like the browser on the Mac (127.0.0.1 + host localhost:8790)."""
    app = make_app()
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000),
                    headers={"X-Cloudfree-Lang": TEST_LANG}) as c:
        yield c


@pytest.fixture(autouse=True)
def _stored_language(monkeypatch):
    """Texts outside a request follow the stored setting: TEST_LANG (German) for the legacy tests."""
    from studio_server import preferences, i18n

    # Without the next questions: they are one more run of the model after every answer (test_chat_hints.py)
    monkeypatch.setattr(preferences, "DEFAULTS", {**preferences.DEFAULTS, "language": TEST_LANG, "chat_follow_ups": False})
    # A new home takes the language of the computer: the tests must not depend on the one they run on (test_i18n.py)
    monkeypatch.setattr(preferences, "first_language", lambda settings: None)
    i18n.set_fallback(lambda: TEST_LANG)
    yield
    i18n.set_fallback(None)


@pytest.fixture
def ignores_case(tmp_path, monkeypatch):
    """A disk that finds "readme.md" under "README.md", as on macOS and Windows. On Linux only as far as os.* goes."""
    probe = tmp_path / "case-probe"
    probe.touch()
    found = probe.with_name("CASE-PROBE").exists()
    probe.unlink()
    if found:
        return

    def on_disk(path, dir_fd=None):
        if not isinstance(path, (str, os.PathLike)):
            return path
        above, name = os.path.split(os.fspath(path))
        try:
            names = os.listdir(above or "." if dir_fd is None else dir_fd)
        except OSError:
            return path
        same = [n for n in names if n.casefold() == name.casefold()]
        return os.path.join(above, same[0]) if same and name not in names else path

    def one(real):
        return lambda path, *args, **kwargs: real(on_disk(path, kwargs.get("dir_fd")), *args, **kwargs)

    def two(real):
        def moved(source, target, *, src_dir_fd=None, dst_dir_fd=None):
            source, there = on_disk(source, src_dir_fd), on_disk(target, dst_dir_fd)
            new_name = os.path.basename(there) == os.path.basename(source)
            return real(source, target if new_name else there, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        return moved

    # `in os.supports_dir_fd` is asked when agent_files is loaded, so before this
    for name in ("open", "stat", "lstat", "unlink"):
        monkeypatch.setattr(os, name, one(getattr(os, name)))
    for name in ("rename", "replace"):
        monkeypatch.setattr(os, name, two(getattr(os, name)))


def read_sse(response) -> list[tuple[str, Any]]:
    events: list[tuple[str, Any]] = []
    event, data = None, []
    # Lines end as in the browser (web/src/api/sse.ts). iter_lines() also splits at U+0085 or U+2028 in an answer.
    for line in re.split(r"\r\n|\r|\n", "".join(response.iter_text())):
        if line == "":
            if event is not None or data:
                events.append((event or "message", json.loads("\n".join(data)) if data else None))
            event, data = None, []
            continue
        if line.startswith(":"):
            continue
        key, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if key == "event":
            event = value
        elif key == "data":
            data.append(value)
    if event is not None or data:
        events.append((event or "message", json.loads("\n".join(data)) if data else None))
    return events


def fake_mlx_vlm(monkeypatch, stream_generate: Any, **more: Any) -> None:
    """What the image mode asks of mlx-vlm, also where MLX does not exist."""
    state = type("PromptCacheState", (), {"cache": None})
    for name, content in {
        "mlx_vlm": {"stream_generate": stream_generate, "PromptCacheState": state, **more},
        "mlx_vlm.models": {}, "mlx_vlm.models.cache": {"make_prompt_cache": lambda _model: ["layer"]},
    }.items():
        module = types.ModuleType(name)
        vars(module).update(content)
        monkeypatch.setitem(sys.modules, name, module)


def wait_for(predicate, timeout: float = 5.0, interval: float = 0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("Zeitüberschreitung beim Warten")


def on_disk(folder) -> dict:
    """What is in every file below `folder`. Studio may just be replacing one (Windows locks it meanwhile): then once more."""
    def read():
        try:
            return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
        except (FileNotFoundError, PermissionError):
            return None
    return wait_for(read)
