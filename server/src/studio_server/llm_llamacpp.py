"""Chat backend on llama.cpp: `llama-server` as a child process, GGUF models, any platform.

How it works (one process per loaded model, like the image engine):

- `load()` starts `llama-server` on 127.0.0.1 and a free port, with a random API key
  (environment variable `LLAMA_API_KEY`, never on the command line), the context size
  `llm.CONTEXT_LIMIT`, one slot (`-np 1`, so the prompt cache keeps the last chat), `--jinja`
  (the model's own chat template), `--no-webui` and `--offline` (it must never download anything).
  Without `-ngl`, llama.cpp puts as many layers on the graphics card as its free memory holds and
  the rest on the processor (`--fit`, on by default). It adjusts only what is not set, so the
  context stays as given and any `-ngl` would switch it off (see `gpu_layers_setting`).
  Loading ends when `GET /health` answers 200, the listening socket belongs to the child
  (`listener.py`) and `GET /props` names our model file, so a foreign server that grabbed the
  port is never used. Before that nothing goes there, not even the key. If the port was taken
  in the meantime, it retries on another port.
- `render_prompt()` asks the running server to apply the chat template:
  `POST /apply-template` with `chat_template_kwargs.enable_thinking`. Studio keeps the
  rendered text, exactly as with MLX, so `ThinkParser`, "Continue" (prefix) and tools
  behave the same.
- `stream()` posts the rendered prompt to `POST /completion` with `stream: true` and
  `cache_prompt: true` (llama.cpp reuses the longest matching prefix on its own, so
  `CacheUse` is not needed). Text arrives as server-sent events; the last event has
  `stop: true` with `stop_type` ("limit" = cut off), token counts and timings.
  Stop closes the connection, also before the first byte of the answer (`_Guard`); llama-server then
  cancels the generation.
- A server that does not react any more is ended, so the next question finds a new one: while an answer is
  awaited, when `GET /health` stays silent (`_Guard`), and after a Stop, when it does not take another task
  (`_check_after_stop`). A long prompt is no reason: `/health` answers while the model computes.
- Short thinking takes two such requests: llama-server's own reasoning budget starts only at a
  `<think>` that the model writes itself, and Studio's prompt already ends with it. The first
  request ends at the budget, the second one goes on behind the closing text.
- `unload()` stops the process (SIGTERM to its process group, SIGKILL after 10 s).
  The operating system frees all of its memory, so the workbench rule (never next to
  the image model) holds exactly as with MLX.
- A PID file (`llama-server.pid` in the work folder) lets `kill_orphan()` stop a server
  that survived a hard crash of Studio.

Images: only with a vision projector (`mmproj-*.gguf` next to the model, or
`STUDIO_LLM_MMPROJ`). Then images go to `/completion` as `multimodal_data` (base64)
with one media marker per image in the prompt. Without mmproj, `vision_available()`
is False and the UI hides images for chat.

Checked against llama.cpp b13368 (= stable release v1.2.0, 2026-12-16) in CI
(`.github/workflows/ci.yml`, job "llama.cpp integration"); locally the tests use a
fake server (`tests/fake_llama_server.py`).
"""

from __future__ import annotations

import array
import base64
import http.client
import json
import logging
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence

import httpx

from . import i18n, listener, platform_support
from .chat_template import Stopped
from .i18n import msg
from .llm import (
    CONTEXT_LIMIT,
    DEFAULT_PROFILE,
    PRESENCE_CONTEXT,
    THINKING_CLOSING,
    THINKING_CLOSING_TOKENS,
    TOOL_CALL,
    BackendGone,
    CacheUse,
    Chunk,
    ContextFull,
    ThinkParser,
    Unresponsive,
    sampling_for,
    unplanned_tools,
)
from .visible_text import Changed, Marks

log = logging.getLogger("studio.llamacpp")

i18n.register({
    "llm.llama.server_missing": {
        "en": "The program that runs the chat model (llama.cpp) is not installed. Install it on the Models page.",
        "de": "Das Programm, das das Chatmodell ausführt (llama.cpp), ist nicht installiert. Installier es auf der Seite „Modelle“.",
    },
    "llm.llama.model_missing": {
        "en": "Model file missing: {path}",
        "de": "Modelldatei fehlt: {path}",
    },
    "llm.llama.start_failed": {
        "en": "The chat model did not start (code {code}). {detail}",
        "de": "Das Chatmodell ist nicht gestartet (Code {code}). {detail}",
    },
    "llm.llama.no_graphics_memory": {
        "en": "There is not enough free graphics memory for this model. Close apps that use the graphics card, such as games or video editing, or choose a smaller chat model under Models.",
        "de": "Für dieses Modell ist nicht genug Grafikspeicher frei. Schließ Apps, die die Grafikkarte nutzen, etwa Spiele oder Videoschnitt, oder wähle unter Modelle ein kleineres Chatmodell.",
    },
    "llm.llama.start_timeout": {
        "en": "The chat model was not ready after {seconds} seconds. Try again. If it happens again, choose a smaller chat model under Models.",
        "de": "Das Chatmodell war nach {seconds} Sekunden noch nicht bereit. Versuch es noch einmal. Passiert es wieder, wähl unter „Modelle“ ein kleineres Chatmodell.",
    },
    "llm.llama.port": {
        "en": "The chat model could not start: this computer has no free port for it (a connection between programs). Close other programs or restart the computer.",
        "de": "Das Chatmodell ist nicht gestartet: Auf diesem Computer war kein Port dafür frei (eine Verbindung zwischen Programmen). Schließ andere Programme oder starte den Computer neu.",
    },
    "llm.llama.crashed": {
        "en": "The chat model stopped unexpectedly. With the next try it loads again.",
        "de": "Das Chatmodell ist unerwartet ausgestiegen. Beim nächsten Versuch lädt es neu.",
    },
    "llm.llama.error": {
        "en": "The chat model reports an error: {detail}",
        "de": "Das Chatmodell meldet einen Fehler: {detail}",
    },
})

HOST = "127.0.0.1"
SERVER_NAME = "llama-server.exe" if sys.platform == "win32" else "llama-server"
ENGINE_SUBDIR = "llama.cpp"
PID_FILE = "llama-server.pid"
# llama.cpp's media marker (mtmd_default_marker): one per image in the prompt text
MEDIA_MARKER = "<__media__>"
START_TIMEOUT_SECONDS = 300.0
STOP_GRACE_SECONDS = 10.0
PORT_ATTEMPTS = 5
TAIL_LINES = 200
GPU_LAYERS_ALL = 999
# Environment for the child: only what it needs. LLAMA_* from the person's shell would
# change its behavior (LLAMA_ARG_HOST=0.0.0.0 would open it to the network), HF_* could
# make it download; both stay out.
ENV_KEEP = {
    "PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "TMP", "TEMP", "LANG", "TZ",
    "SYSTEMROOT", "SystemRoot", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
    "PROGRAMDATA", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH",
    "CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES", "GGML_VK_VISIBLE_DEVICES",
    "VK_ICD_FILENAMES", "XDG_RUNTIME_DIR",
    # Shader caches: on Linux, Enterprise puts them on the encrypted folder (modes_linux.environment)
    "XDG_CACHE_HOME", "__GL_SHADER_DISK_CACHE_PATH",
}
_BIND_ERROR = re.compile(r"bind|address already in use|couldn't start|could not start server", re.I)
# How the CUDA and the Vulkan part of llama.cpp say that the graphics memory is full
_GRAPHICS_MEMORY_ERROR = re.compile(
    r"cudaMalloc failed|CUDA error: out of memory|OutOfDeviceMemory|Device memory allocation of size"
    r"|(?:failed|unable) to allocate (?:CUDA|Vulkan)\d* buffer", re.I)
_BUILD_DIR = re.compile(r"^b?(\d+)$")


def graphics_memory_error(lines: Iterable[str]) -> str | None:
    """The line with which llama-server says that the graphics memory is full, or None.

    For the log: other lines of a failed start can hold the path of the model."""
    return next((line for line in lines if _GRAPHICS_MEMORY_ERROR.search(line)), None)


def gpu_layers_setting(*names: str) -> int | None:
    """Layers on the graphics card from the first of these environment variables that is set.

    None (nothing set, or "auto"): no `-ngl`, llama.cpp fits the layers to the free graphics memory.
    "all": every layer, whether it fits or not. 0: processor only.
    """
    for name in names:
        raw = (os.environ.get(name) or "").strip().lower()
        if raw == "auto":
            return None
        if raw in ("all", "max"):
            return GPU_LAYERS_ALL
        try:
            if raw:
                return max(0, int(raw))
        except ValueError:
            log.warning("%s=%r is not a number; ignored", name, raw)
    return None


# ---- Finding files ----------------------------------------------------------------
def _server_in(folder: Path) -> Path | None:
    rels = (SERVER_NAME, f"bin/{SERVER_NAME}", f"build/bin/{SERVER_NAME}")
    for rel in rels:
        p = folder / rel
        if p.is_file():
            return p
    try:
        children = [c for c in sorted(folder.iterdir()) if c.is_dir()]
    except OSError:
        return None
    for child in children:  # one level down, with the same layouts (release archives differ)
        for rel in rels:
            p = child / rel
            if p.is_file():
                return p
    return None


def find_llama_server(engine_root: Path, explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """Path of `llama-server`, or None.

    Order: `explicit` (STUDIO_LLAMA_SERVER), then `<engine>/llama.cpp/current` (a symlink,
    or a text file holding the version folder name, for Windows), then the newest
    `<engine>/llama.cpp/<version>/` (b13368 > b9000). In a version folder the binary may
    sit at the top, in `bin/` or `build/bin/`, or the same one sub folder down (as the
    release archives unpack). A `llama-server` on PATH is not used on its own: set STUDIO_LLAMA_SERVER.
    """
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_file() else None
    root = Path(engine_root) / ENGINE_SUBDIR
    if not root.is_dir():
        return None
    current = root / "current"
    if current.is_symlink() or current.is_dir():
        found = _server_in(current)
        if found:
            return found
    elif current.is_file():
        try:
            name = current.read_text(encoding="utf-8").strip()
        except OSError:
            name = ""
        if name and "/" not in name and "\\" not in name and name not in (".", ".."):
            found = _server_in(root / name)
            if found:
                return found
    versions: list[tuple[int, str, Path]] = []
    try:
        for child in root.iterdir():
            if child.is_dir() and not child.is_symlink():
                m = _BUILD_DIR.match(child.name)
                versions.append((int(m.group(1)) if m else -1, child.name, child))
    except OSError:
        return None
    for _, _, folder in sorted(versions, reverse=True):
        found = _server_in(folder)
        if found:
            return found
    return None


def find_gguf(model_path: Path) -> tuple[Path | None, Path | None]:
    """(model file, mmproj file) for a .gguf file or a folder with one.

    In a folder: the largest `*.gguf` that is not an `mmproj*` file is the model (split
    models: the first part `*-00001-of-000NN.gguf`); `mmproj*.gguf` is the vision projector.
    """
    p = Path(model_path).expanduser()
    if p.is_file():
        mm = None
        try:
            mm = next((c for c in sorted(p.parent.glob("mmproj*.gguf")) if c.is_file()), None)
        except OSError:
            pass
        return p, mm
    if not p.is_dir():
        return None, None
    try:
        files = [c for c in p.iterdir() if c.is_file() and c.suffix.lower() == ".gguf"]
    except OSError:
        return None, None
    mmproj = sorted(c for c in files if c.name.lower().startswith("mmproj"))
    models = [c for c in files if not c.name.lower().startswith("mmproj")]
    split = sorted(c for c in models if re.search(r"-00001-of-\d{5}\.gguf$", c.name))
    if split:
        return split[0], (mmproj[0] if mmproj else None)
    models.sort(key=lambda c: c.stat().st_size, reverse=True)
    return (models[0] if models else None), (mmproj[0] if mmproj else None)


HEADER_BYTES = 64 * 1024**2  # up to the kinds of the tokens; usual files have them within the first 10 MB


def control_tokens(model: Path) -> list[str]:
    """The tokens llama-server reads as control tokens in a prompt, from the header of the GGUF file."""
    sizes = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
    tokens: list[bytes] = []
    kinds: array.array = array.array("i")
    with open(model, "rb") as f:

        def number(n: int) -> int:
            data = f.read(n)
            if len(data) != n:
                raise ValueError("the header ends too early")
            if f.tell() > HEADER_BYTES:
                raise ValueError("the header is too large")
            return int.from_bytes(data, "little")

        def size(largest: int = 1 << 24) -> int:
            n = number(8)
            if n > largest:
                raise ValueError("a size in the header is too large")
            return n

        if f.read(4) != b"GGUF" or number(4) not in (2, 3):
            raise ValueError("not a GGUF file")
        number(8)
        for _ in range(size()):
            key, kind = f.read(size(1 << 16)), number(4)
            of, count = (number(4), size()) if kind == 9 else (kind, 1)
            if key == b"tokenizer.ggml.tokens" and of == 8:
                tokens = [f.read(size(1 << 16)) for _ in range(count)]
            elif key == b"tokenizer.ggml.token_type" and of in (4, 5):
                kinds.frombytes(f.read(4 * count))
                if sys.byteorder == "big":
                    kinds.byteswap()
            elif of == 8:
                for _ in range(count):
                    f.seek(size(), 1)
            elif of in sizes:
                f.seek(sizes[of] * count, 1)
            else:
                raise ValueError("unknown type")
            if tokens and kinds:
                break
    # 2 = unknown, 3 = control
    return [t.decode("utf-8", errors="ignore") for t, k in zip(tokens, kinds, strict=False) if k in (2, 3)]


def free_port(host: str = HOST) -> int:
    """A port that is free right now (the OS picks it). Another process may still grab it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def answers(port: int, timeout: float = 2.0) -> bool:
    """`GET /health` says 200. Without the key and on a connection of its own: whose port this is, is still open."""
    connection = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        connection.request("GET", "/health")
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


# So long nothing may arrive before `/health` is asked, and so often in a row it may stay silent then
QUIET_SECONDS = 15.0
PROBE_SECONDS = 3.0
PROBES = 3
# After a Stop: until then the server must take another task. The part it computes at that moment runs to its end, and
# without a graphics card that can take minutes (2048 tokens, or a picture)
FREE_SECONDS = 300.0
# It does not react, so it hardly ends by itself
HUNG_GRACE_SECONDS = 1.0


class _Guard:
    """Watches one request from a second thread: Stop ends it at once, and so does a server that hangs."""

    def __init__(self, backend: "LlamaCppBackend", stop: threading.Event | None) -> None:
        self._backend, self._proc, self._port, self._stop = backend, backend.proc, backend.port, stop
        self._stream: Any = None  # the connection (httpcore); known before the first byte of the answer
        self._last = time.monotonic()
        self._done = threading.Event()

    def __enter__(self) -> "_Guard":
        threading.Thread(target=self._watch, daemon=True, name="llama-guard").start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._done.set()

    def trace(self, name: str, info: dict[str, Any]) -> None:
        if name == "connection.connect_tcp.complete":
            self._stream = info["return_value"]

    def blocks(self, resp: httpx.Response) -> Iterator[bytes]:
        for block in resp.iter_bytes():
            self._last = self._backend.heard = time.monotonic()
            yield block

    def cut(self) -> bool:
        """Shut the socket down, so a read blocked in another thread returns at once (close() would not wake it)."""
        try:
            self._stream.get_extra_info("socket").shutdown(socket.SHUT_RDWR)
        except Exception:  # noqa: BLE001 - not connected yet, or closed already
            return False
        return True

    def _watch(self) -> None:
        silent = 0
        while not self._done.wait(0.1):
            if self._stop is not None and self._stop.is_set():
                if self.cut():
                    return
                continue
            asked = time.monotonic()
            if asked - self._last < QUIET_SECONDS + silent * PROBE_SECONDS:
                continue
            if answers(self._port) or self._last > asked:
                silent = 0
                self._last = max(self._last, asked)
                continue
            silent += 1
            if silent >= PROBES and not self._done.is_set():
                self._backend.end_hung(self._proc)
                return


# CUDA runtime libraries of the cudart-* archives (the Linux ones unpack into a folder next to the build)
_CUDA_RUNTIME = {"linux": "libcudart.so*", "windows": "cudart64_*.dll"}


def _cuda_runtime_dirs(binary: Path) -> list[Path]:
    """Folders with the CUDA runtime next to the llama.cpp build of `binary`.

    The version folder (`<engine>/llama.cpp/<build>/`) holds the unpacked release
    archive and, for CUDA builds, the cudart archive; their folders are siblings
    (`llama-b13368/` and `cudart-llama-b13368-bin-ubuntu-cuda-12.8-x64/`). Searched at
    most two levels below the version folder; stat only.
    """
    pattern = _CUDA_RUNTIME.get(platform_support.os_name())
    if pattern is None:
        return []
    folder = binary.parent
    root = folder
    for _ in range(3):  # up to the version folder (child of .../llama.cpp)
        if root.parent.name == ENGINE_SUBDIR or root.parent == root:
            break
        root = root.parent
    if root.parent.name != ENGINE_SUBDIR:
        root = folder.parent  # explicit binary outside the engine folder: its neighbors only
    found: list[Path] = []
    try:
        candidates = [root, *(c for c in sorted(root.iterdir()) if c.is_dir())]
        for c in list(candidates[1:]):
            candidates.extend(g for g in sorted(c.iterdir()) if g.is_dir())
    except OSError:
        return []
    for c in candidates:
        if c == folder:
            continue
        try:
            if any(True for _ in c.glob(pattern)):
                found.append(c)
        except OSError:
            continue
    return found


def child_env(binary: Path, api_key: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in ENV_KEEP or k.startswith("LC_")}
    if platform_support.IS_LINUX:
        # Release archives ship libllama.so / libggml*.so next to the binary
        libdir = str(binary.parent)
        extra = [str(d) for d in _cuda_runtime_dirs(binary)]
        libdir = os.pathsep.join([libdir, *extra])
        env["LD_LIBRARY_PATH"] = libdir + (os.pathsep + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    elif platform_support.IS_WINDOWS:
        # ggml backend DLLs and the CUDA runtime (cudart-*.zip) sit next to llama-server.exe;
        # the application folder is searched anyway, PATH also covers DLLs loaded later
        first = [str(binary.parent), *(str(d) for d in _cuda_runtime_dirs(binary))]
        path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
        rest = env.get(path_key, "")
        env[path_key] = os.pathsep.join([*first, *([rest] if rest else [])])
    env["LLAMA_API_KEY"] = api_key
    # Belt and braces next to --offline: no Hugging Face downloads, no telemetry
    env["HF_HUB_OFFLINE"] = "1"
    return env


# ---- Does the graphics card compute? -----------------------------------------------------
# The Linux release builds load their GPU module (libggml-cuda.so) at start and say nothing
# when that fails: the model then runs on the processor. `--list-devices` shows it; the usual
# warning "no usable GPU found" never comes, because the RPC module in the same archive counts
# as a possible graphics card (checked with b13368).
GPU_MODULES = ("libggml-cuda.so", "libggml-vulkan.so")
GPU_PROBE_SECONDS = 15.0
_DEVICES_HEAD = "Available devices:"
_gpu_seen: set[tuple[str, int]] = set()  # builds that found a card in this server run: not asked again


def cpu_reason(binary: Path) -> str | None:
    """Why the GPU build of `binary` computes on the processor. None: it finds a card, or nothing to say.

    "cuda_runtime_missing" (libcudart, libcublas), "driver_missing" (libcuda.so.1 comes with the
    NVIDIA driver) or "no_device" (everything loads, but there is no usable card). Linux only.
    """
    if not platform_support.IS_LINUX:
        return None
    module = next((p for p in (binary.parent / name for name in GPU_MODULES) if p.is_file()), None)
    if module is None:
        return None  # the CPU build
    env = child_env(binary, "")
    try:
        key = (str(module), module.stat().st_mtime_ns)
        if key in _gpu_seen:
            return None
        out = _output([str(binary), "--list-devices"], env)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("The graphics cards of llama-server could not be listed: %s", exc)
        return None
    _, head, devices = out.partition(_DEVICES_HEAD)
    if not head:
        return None  # another version with another output: do not guess
    if any(line.strip() and line.strip() != "(none)" for line in devices.splitlines()):
        _gpu_seen.add(key)
        return None
    try:
        missing = re.findall(r"(\S+) => not found", _output(["ldd", str(module)], env))
    except (OSError, subprocess.SubprocessError):
        missing = []
    if any(name.startswith(("libcudart.", "libcublas")) for name in missing):
        reason = "cuda_runtime_missing"
    elif any(name.startswith("libcuda.") for name in missing):
        reason = "driver_missing"
    else:
        reason = "no_device"
    log.warning("llama-server uses no graphics card (%s; missing libraries: %s)", reason, ", ".join(missing) or "none")
    return reason


def _output(argv: list[str], env: dict[str, str]) -> str:
    return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                          text=True, errors="replace", timeout=GPU_PROBE_SECONDS, check=False).stdout


# ---- Process helpers ------------------------------------------------------------------
def _alive_pid(pid: int) -> bool:
    if pid <= 1:
        return False
    if platform_support.IS_WINDOWS:
        return platform_support.pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return not _zombie(pid)


def _zombie(pid: int) -> bool:
    """A process that has ended but was not reaped yet answers kill(pid, 0): it is not running."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
        return stat[stat.rindex(")") + 2:].startswith("Z")   # field 3, after "(comm)"
    except (OSError, ValueError):
        pass
    if sys.platform == "darwin":
        return _ps(pid, "stat").startswith("Z")
    return False


def _ps(pid: int, field_name: str) -> str:
    if platform_support.IS_WINDOWS:
        # lstart = creation time, comm = full image path (no ps on Windows)
        return platform_support.process_identity(pid).get(field_name, "")
    try:
        out = subprocess.run(["ps", "-o", f"{field_name}=", "-p", str(pid)], capture_output=True, text=True,
                             timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip()


# llama-server processes this Studio process started and has not stopped yet. kill_orphan()
# never touches them: a second backend (model switch) shares the PID file with the live one.
_OWN_PIDS: set[int] = set()
_OWN_PIDS_LOCK = threading.Lock()


def _terminate(proc: subprocess.Popen, grace: float = STOP_GRACE_SECONDS) -> None:
    """SIGTERM to the process group, SIGKILL after `grace` seconds; waits for the end."""
    if proc.poll() is not None:
        return
    if platform_support.IS_WINDOWS:
        # taskkill /T /F (the whole tree), then kill(); never SIGINT/CTRL_C on Windows
        if not platform_support.terminate_tree(proc, grace, kill_wait=5.0):
            log.error("llama-server (PID %s) survived taskkill", proc.pid)
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        proc.terminate()
    try:
        proc.wait(grace)
        return
    except subprocess.TimeoutExpired:
        pass
    log.warning("llama-server (PID %s) did not stop within %.0f s, killing it", proc.pid, grace)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        proc.kill()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        log.error("llama-server (PID %s) survived SIGKILL", proc.pid)


class _PortTaken(Exception):
    pass


class _Ids(list[int]):
    """The ids of the tokens an answer was written with."""

    of_turn = 0  # so many at the end came without a text: they ended the turn


class LlamaCppBackend:
    """`llama-server` as a child process. All calls except `close` run in one worker thread."""

    backend_id = "llamacpp"
    accepts_stop = True
    render_stops = True
    tells_reading = True
    vision_tools = True  # the chat template gets both, and the images only go along with the finished prompt
    thinking_first = True

    def __init__(
        self,
        model_path: Path,
        *,
        server_bin: Path | None,
        mmproj: Path | None | bool = True,
        display_name: str | None = None,
        ctx_size: int = CONTEXT_LIMIT,
        gpu_layers: int | None = None,
        extra_args: list[str] | None = None,
        run_dir: Path | None = None,
        start_timeout: float = START_TIMEOUT_SECONDS,
        port_picker: Callable[[], int] = free_port,
        stop_grace: float = STOP_GRACE_SECONDS,
    ) -> None:
        self.model_path = Path(model_path).expanduser()
        self.server_bin = Path(server_bin).expanduser() if server_bin else None
        # True: look for mmproj*.gguf next to the model; None/False: no vision; Path: this file
        self._mmproj_setting = mmproj
        self.display_name = display_name
        self.ctx_size = int(ctx_size)
        self.gpu_layers = gpu_layers  # None: llama.cpp decides (gpu_layers_setting)
        self.extra_args = list(extra_args or [])
        self.run_dir = Path(run_dir) if run_dir else None
        self.start_timeout = float(start_timeout)
        self.port_picker = port_picker
        self.stop_grace = float(stop_grace)
        self.proc: subprocess.Popen | None = None
        self.port: int | None = None
        self.mode: str | None = None
        self._api_key = ""
        self._client: httpx.Client | None = None
        self._tail: deque[str] = deque(maxlen=TAIL_LINES)
        self._reader: threading.Thread | None = None
        self._lock = threading.RLock()
        self._guard: _Guard | None = None
        self._hung: subprocess.Popen | None = None  # ended because it did not react any more
        self.heard = 0.0  # when the last part of an answer arrived (monotonic)
        self._loaded_mmproj: Path | None = None
        self._closing = False
        # Filled from /props after loading (for the UI and diagnostics)
        self.props: dict[str, Any] = {}
        self._marks: Marks | None = None
        self._tokens: dict[str, int | None] = {}
        # Why the last start uses no graphics card although the build is made for one (cpu_reason())
        self.cpu_reason: str | None = None

    # ---- Files ---------------------------------------------------------------
    def model_file(self) -> Path | None:
        return find_gguf(self.model_path)[0]

    def mmproj_file(self) -> Path | None:
        setting = self._mmproj_setting
        if setting is True:
            return find_gguf(self.model_path)[1]
        if setting:
            p = Path(setting).expanduser()  # type: ignore[arg-type]
            return p if p.is_file() else None
        return None

    def vision_available(self) -> bool:
        """Images only with a vision projector (mmproj); never needs a reload."""
        return self.mmproj_file() is not None

    @property
    def images_in_text_mode(self) -> bool:
        return self.vision_available()

    # ---- Process -------------------------------------------------------------
    def alive(self) -> bool:
        proc = self.proc
        # one that hung is on its way out, also while its process is still there
        return proc is not None and proc is not self._hung and proc.poll() is None

    def pids(self) -> list[int]:
        proc = self.proc
        return [proc.pid] if proc is not None and proc.poll() is None else []

    def tail(self, n: int = 20) -> list[str]:
        return list(self._tail)[-n:]

    @property
    def base_url(self) -> str:
        return f"http://{HOST}:{self.port}"

    def command(self, model: Path, port: int, mmproj: Path | None) -> list[str]:
        assert self.server_bin is not None
        argv = [
            str(self.server_bin),
            "-m", str(model),
            "--host", HOST,
            "--port", str(port),
            "-c", str(self.ctx_size),
            "-np", "1",
            "--jinja",
            "--no-webui",
            "--offline",
        ]
        if self.gpu_layers is not None:
            argv += ["-ngl", str(self.gpu_layers)]
        if mmproj is not None:
            argv += ["--mmproj", str(mmproj)]
        return argv + self.extra_args

    def load(self, vision: bool = False) -> None:
        with self._lock:
            if self._closing:
                raise RuntimeError(msg("llm.not_loaded"))
            if self.alive() and self._client is not None:
                if vision and self._loaded_mmproj is None:
                    raise RuntimeError(msg("llm.no_vision"))
                return
            self._cleanup()
            model = self.model_file()
            if model is None:
                raise FileNotFoundError(msg("llm.llama.model_missing", path=self.model_path))
            if self.server_bin is None or not self.server_bin.is_file():
                raise FileNotFoundError(msg("llm.llama.server_missing", path=self.server_bin or ENGINE_SUBDIR))
            mmproj = self.mmproj_file()
            if vision and mmproj is None:
                raise RuntimeError(msg("llm.no_vision"))
            for attempt in range(PORT_ATTEMPTS):
                port = self.port_picker()
                try:
                    self._start(model, port, mmproj)
                except _PortTaken:
                    log.info("Port %s was taken, trying another one (attempt %s)", port, attempt + 1)
                    self._cleanup()
                    continue
                except BaseException:
                    self._cleanup()
                    raise
                self.mode = "text"
                self._loaded_mmproj = mmproj
                return
            raise RuntimeError(msg("llm.llama.port"))

    def _start(self, model: Path, port: int, mmproj: Path | None) -> None:
        assert self.server_bin is not None
        from . import engine_files, enterprise
        engine_files.verify(self.server_bin)
        enterprise.verify_component(model)
        if mmproj:
            enterprise.verify_component(mmproj)
        self.cpu_reason = cpu_reason(self.server_bin) if self.gpu_layers != 0 else None
        self._api_key = secrets.token_urlsafe(32)
        self._tail.clear()
        argv = self.command(model, port, mmproj)
        # POSIX: own session; Windows: own process group, no console window
        kwargs: dict[str, Any] = platform_support.popen_group_kwargs()
        log.info("Starting llama-server on %s:%s with %s", HOST, port, model.name)
        self.proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=child_env(self.server_bin, self._api_key),
            cwd=str(self.server_bin.parent),
            **kwargs,
        )
        self.port = port
        # Windows: dies with the server even after a hard crash (job object); POSIX: no-op
        platform_support.kill_with_parent(self.proc)
        with _OWN_PIDS_LOCK:
            _OWN_PIDS.add(self.proc.pid)
        self._record_pid(self.proc.pid)
        self._reader = threading.Thread(target=self._read_output, args=(self.proc,), name="llama-server-log", daemon=True)
        self._reader.start()
        self._wait_ready(model, port)

    def _read_output(self, proc: subprocess.Popen) -> None:
        stream = proc.stdout
        if stream is None:
            return
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                self._tail.append(line)
                log.debug("llama-server: %s", line)
        try:
            stream.close()
        except OSError:
            pass

    def _wait_ready(self, model: Path, port: int) -> None:
        assert self.proc is not None
        deadline = time.monotonic() + self.start_timeout
        delay = 0.05
        while True:
            code = self.proc.poll()
            if code is not None:
                if self._reader is not None:
                    self._reader.join(2)
                detail = " ".join(self.tail(6))
                if _BIND_ERROR.search(detail):
                    raise _PortTaken(detail)
                if full := graphics_memory_error(self._tail):
                    log.warning("llama-server found too little free graphics memory: %s", full)
                    raise BackendGone(msg("llm.llama.no_graphics_memory"))
                raise BackendGone(msg("llm.llama.start_failed", code=code, detail=detail[-600:]).strip())
            if answers(port):
                whose = listener.of_child(self.proc.pid, HOST, port)
                if whose == listener.OTHER:
                    raise _PortTaken("a program of another account listens on this port")
                self._client = httpx.Client(
                    base_url=self.base_url,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    timeout=httpx.Timeout(connect=5.0, read=None, write=60.0, pool=5.0),
                    limits=httpx.Limits(max_keepalive_connections=0),  # a new connection each time: `_Guard` sees it begin
                    trust_env=False,  # never through a proxy: it is our own child on loopback
                )
                if self._is_ours(model, whose == listener.OWN):
                    return
                raise _PortTaken("another server answers on this port")
            if time.monotonic() > deadline:
                detail = " ".join(self.tail(6))
                log.warning("llama-server not ready after %.0f s; last output: %s", self.start_timeout, detail or "(none)")
                raise RuntimeError(
                    (msg("llm.llama.start_timeout", seconds=int(self.start_timeout)) + " " + detail[-600:]).strip()
                )
            time.sleep(delay)
            delay = min(delay * 1.5, 0.5)

    def _is_ours(self, model: Path, child: bool) -> bool:
        """Our key works and /props names our model (not a foreign server on the port).

        `child`: the port is known to be our child's. Only then a server too old to say this is taken as well.
        """
        assert self._client is not None and self.proc is not None
        try:
            r = self._client.get("/props", timeout=5.0)
        except httpx.TransportError:
            return False
        if r.status_code in (401, 403):
            return False
        if r.status_code != 200:
            return child and self.proc.poll() is None
        try:
            props = r.json()
        except ValueError:
            props = {}
        self.props = props if isinstance(props, dict) else {}
        reported = self.props.get("model_path")
        if reported:
            try:
                same = Path(str(reported)).resolve() == model.resolve()
            except OSError:
                same = str(reported) == str(model)
            if not same:
                return False
        return (child or bool(reported)) and self.proc.poll() is None

    def unload(self) -> None:
        with self._lock:
            self._cleanup()
            self.mode = None

    def close(self) -> None:
        """Server shutdown: stop the child. Called from any thread, also while loading."""
        self._closing = True
        guard = self._guard
        if guard is not None:
            guard.cut()
        proc = self.proc
        if proc is not None:
            # Without the lock: a load in progress sees the exit and gives up
            _terminate(proc, self.stop_grace)
        with self._lock:
            self._cleanup()
            self.mode = None

    def _cleanup(self) -> None:
        proc, self.proc = self.proc, None
        client, self._client = self._client, None
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
        if proc is not None:
            _terminate(proc, self.stop_grace)
            if self._reader is not None:
                self._reader.join(2)
            self._clear_pid(proc.pid)
            with _OWN_PIDS_LOCK:
                _OWN_PIDS.discard(proc.pid)
        self._reader = None
        self.port = None
        self._loaded_mmproj = None
        self.props = {}

    # ---- PID file (orphans after a hard crash) ------------------------------
    @property
    def pid_file(self) -> Path | None:
        return self.run_dir / PID_FILE if self.run_dir else None

    def _record_pid(self, pid: int) -> None:
        path = self.pid_file
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {"pid": pid, "lstart": _ps(pid, "lstart"), "binary": SERVER_NAME}
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            log.exception("llama-server.pid could not be written")

    def _clear_pid(self, pid: int) -> None:
        path = self.pid_file
        if path is None:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and data.get("pid") == pid:
            path.unlink(missing_ok=True)

    def kill_orphan(self) -> bool:
        """Stop a llama-server that survived a hard crash of Studio. True = stopped."""
        path = self.pid_file
        if path is None:
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            path.unlink(missing_ok=True)
            return False
        pid = data.get("pid") if isinstance(data, dict) else None
        with _OWN_PIDS_LOCK:
            own = pid in _OWN_PIDS
        if own:
            return False  # a live server of this Studio (another backend), not an orphan
        killed = False
        if platform_support.IS_WINDOWS:
            if isinstance(pid, int) and _alive_pid(pid) and platform_support.same_process(pid, data, SERVER_NAME):
                log.warning("Stopping an orphaned llama-server (PID %s)", pid)
                killed = platform_support.terminate_tree(pid, self.stop_grace)
            path.unlink(missing_ok=True)
            return killed
        if isinstance(pid, int) and _alive_pid(pid):
            lstart = _ps(pid, "lstart")
            comm = _ps(pid, "comm")
            same = bool(data.get("lstart")) and lstart == data.get("lstart")
            if not data.get("lstart") and sys.platform != "win32":
                same = Path(comm).name == data.get("binary") if comm else False
            if same:
                log.warning("Stopping an orphaned llama-server (PID %s)", pid)
                for sig, wait in ((signal.SIGTERM, self.stop_grace), (getattr(signal, "SIGKILL", signal.SIGTERM), 2.0)):
                    try:
                        if sys.platform == "win32":
                            os.kill(pid, sig)
                        else:
                            os.killpg(pid, sig)
                    except (ProcessLookupError, PermissionError, OSError):
                        try:
                            os.kill(pid, sig)
                        except (ProcessLookupError, PermissionError, OSError):
                            break
                    end = time.monotonic() + wait
                    while time.monotonic() < end and _alive_pid(pid):
                        time.sleep(0.05)
                    if not _alive_pid(pid):
                        break
                killed = not _alive_pid(pid)
        path.unlink(missing_ok=True)
        return killed

    # ---- Prompt ----------------------------------------------------------------
    def _require(self) -> httpx.Client:
        client = self._client
        if client is None or not self.alive():
            raise self._gone() if client is not None else RuntimeError(msg("llm.not_loaded"))
        return client

    def _gone(self) -> RuntimeError:
        """Why the server is not there any more."""
        if self._hung is not None and self._hung is self.proc:
            return Unresponsive(msg("llm.unresponsive"))
        return BackendGone(msg("llm.llama.crashed"))

    def end_hung(self, proc: subprocess.Popen | None) -> None:
        """From any thread. A request that waits for this server ends with `_gone()`."""
        if proc is None or proc is not self.proc or proc.poll() is not None:
            return
        log.warning("llama-server (PID %s) does not react any more, ending it", proc.pid)
        self._hung = proc
        _terminate(proc, HUNG_GRACE_SECONDS)

    @contextmanager
    def _guarded(self, stop: threading.Event | None) -> Iterator[_Guard]:
        with _Guard(self, stop) as guard:
            self._guard = guard
            try:
                yield guard
            finally:
                self._guard = None

    def _check_after_stop(self) -> None:
        """Stop closed the connection. The server must be free for the next question: if it hangs, it goes."""
        proc, port, client = self.proc, self.port, self._client

        def work() -> None:
            began = time.monotonic()
            silent = 0
            while self.proc is proc and proc.poll() is None and self.heard < began:
                try:
                    client.get("/slots", timeout=PROBE_SECONDS)  # waits for the model; whatever it says, it lives
                    return
                except httpx.TransportError:
                    pass
                except RuntimeError:
                    return  # the client was closed: the model is being unloaded
                silent = 0 if answers(port) else silent + 1
                if silent >= PROBES - 1 or time.monotonic() > began + FREE_SECONDS and self.heard < began:
                    self.end_hung(proc)
                    return

        if proc is not None and port is not None and client is not None:
            threading.Thread(target=work, daemon=True, name="llama-after-stop").start()

    def _own_marks(self) -> Marks:
        if self._marks is None:
            special: list[str] = []
            try:
                model = self.model_file()
                special = control_tokens(model) if model else []
            except (OSError, ValueError) as exc:
                log.warning("The control tokens of the model are not readable, only the usual ones are known: %s", exc)
            self._marks = Marks(special)
        return self._marks

    def as_text(self, text: str) -> str:
        return self._own_marks().text(text)

    @property
    def changed(self) -> Changed:
        return self._own_marks().changed

    def render_prompt(
        self, messages: list[dict[str, Any]], enable_thinking: bool, tools: list[dict[str, Any]] | None = None,
        stop: threading.Event | None = None,
    ) -> str:
        client = self._require()
        marks = self._own_marks()
        marker = MEDIA_MARKER if self._loaded_mmproj else None
        body: dict[str, Any] = {
            "messages": [_template_message(m, marker) for m in marks.messages(messages, tools)],
            "add_generation_prompt": True,
            "chat_template_kwargs": {"enable_thinking": bool(enable_thinking)},
        }
        if tools:
            body["tools"] = marks.within(tools)
        with self._guarded(stop) as guard:
            try:
                r = client.post("/apply-template", json=body, timeout=60.0, extensions={"trace": guard.trace})
            except httpx.TransportError as exc:
                if stop is not None and stop.is_set():
                    self._check_after_stop()
                    raise Stopped from exc
                raise self._gone() from exc
        _raise_for(r)
        prompt = r.json().get("prompt")
        if not isinstance(prompt, str):
            raise RuntimeError(msg("llm.llama.error", detail="apply-template returned no prompt"))
        return prompt

    # ---- Generation ------------------------------------------------------------------
    def stream(
        self,
        prompt: str,
        max_tokens: int,
        *,
        sampling: dict[str, float] | None = None,
        cache: CacheUse | None = None,  # noqa: ARG002 - llama.cpp keeps its own prefix cache
        images: list[str] | None = None,
        stop: threading.Event | None = None,
        thinking_budget: int | None = None,
        tool_names: Sequence[str] = (),
        in_thinking: bool = False,
        on_read: Callable[[int, int], None] | None = None,
    ) -> Iterator[Chunk]:
        """`in_thinking`: the prompt ends inside the thinking, as it does with a `thinking_budget` too. Then a second
        request can follow: when the budget is used up, or when the model ended its turn before it answered."""
        cfg = sampling or sampling_for(DEFAULT_PROFILE, False)
        self._require()
        payload: Any = prompt
        if images:
            if self._loaded_mmproj is None:
                raise RuntimeError(msg("llm.no_vision"))
            payload = {"prompt_string": prompt, "multimodal_data": [_b64(p) for p in images]}
        if thinking_budget is None and not in_thinking:
            yield from self._complete(payload, max_tokens, cfg, stop, on_read=on_read)
            return
        text = ""
        ids = _Ids()
        end: Chunk | None = None
        thought = ThinkParser(thinking=True)
        first = max_tokens if thinking_budget is None else min(thinking_budget, max_tokens)
        for chunk in self._complete(payload, first, cfg, stop, ids, end=self._token("</think>"), on_read=on_read):
            text += chunk.text
            thought.feed(chunk.text, chunk.thinking_open)
            if chunk.finish_reason is None:
                yield chunk
            else:
                end = chunk
        if end is None or (stop is not None and stop.is_set()):
            return
        over = end.finish_reason == "length"  # else the model ended its turn
        closing = "" if not thought.thinking else THINKING_CLOSING if over else "\n</think>\n\n"
        left = max_tokens - end.tokens - (THINKING_CLOSING_TOKENS if closing else 0)
        if left <= 0 or (thinking_budget is None if over else not closing) or (end.context_tokens or 0) + THINKING_CLOSING_TOKENS >= self.ctx_size:
            yield end
            return
        if closing:
            yield replace(end, text=end.text + closing, finish_reason=None, thinking_cut=over, thinking_open=False)
        if ids.of_turn:
            del ids[-ids.of_turn:]
        if images:
            payload["prompt_string"] = prompt + text.replace(MEDIA_MARKER, "<media>") + closing
        elif ids and len(ids) + ids.of_turn == end.tokens:
            payload = [prompt, *ids, *([closing] if closing else [])]
        else:
            # The ids of a character made of several tokens do not all arrive: then the text goes back.
            # One string: llama-server answers a list without ids as separate prompts.
            payload = prompt + text + closing
        block = self._token(TOOL_CALL) if closing and over and unplanned_tools(text, tool_names) else None
        for chunk in self._complete(payload, left, cfg, stop, block=block):
            yield replace(
                chunk, tokens=end.tokens + chunk.tokens, prompt_tokens=end.prompt_tokens, thinking_cut=over and bool(closing)
            )

    def limits_thinking(self) -> bool:
        return True

    def _token(self, mark: str) -> int | None:
        """The id of `mark`, if the model has one token for it. (`logit_bias` with a text would block "<" as well.)

        An answer is already running: an error here only leaves out what needs the id, the next request reports a crash."""
        if mark not in self._tokens:
            try:
                r = self._require().post(
                    "/tokenize", json={"content": mark, "add_special": False, "parse_special": True}, timeout=5.0)
                ids = r.json().get("tokens") or [] if r.status_code == 200 else None
            except (httpx.HTTPError, ValueError):
                ids = None
            if ids is None:
                return None
            self._tokens[mark] = ids[0] if len(ids) == 1 else None
        return self._tokens[mark]

    def _complete(
        self, payload: Any, max_tokens: int, cfg: dict[str, float], stop: threading.Event | None,
        ids: _Ids | None = None, block: int | None = None, end: int | None = None,
        on_read: Callable[[int, int], None] | None = None,
    ) -> Iterator[Chunk]:
        """One `/completion` request. `ids` collects the ids of the written tokens, `block` is a token that must not come,
        `end` is the one that ends the thinking the prompt is in, `on_read` hears how much of the prompt is read."""
        client = self._require()
        body = {
            "prompt": payload,
            "n_predict": int(max_tokens),
            "stream": True,
            "cache_prompt": True,
            "temperature": cfg["temp"],
            "top_p": cfg["top_p"],
            "top_k": int(cfg["top_k"]),
            "min_p": 0.0,
            "presence_penalty": float(cfg.get("presence_penalty") or 0.0),
            "repeat_last_n": PRESENCE_CONTEXT,
            "repeat_penalty": 1.0,
            "timings_per_token": True,
        }
        if ids is not None:
            body["return_tokens"] = True
        if block is not None:
            body["logit_bias"] = [[block, False]]
        if on_read is not None:
            body["return_progress"] = True
        started = time.monotonic()
        with self._guarded(stop) as guard:
            try:
                with client.stream("POST", "/completion", json=body, extensions={"trace": guard.trace}) as resp:
                    if resp.status_code != 200:
                        resp.read()
                        _raise_for(resp)
                    n = 0
                    finished = False
                    for data in _sse_events(guard.blocks(resp)):
                        if "error" in data and not data.get("content"):
                            raise _error(data["error"])
                        reading = data.get("prompt_progress")
                        if on_read is not None and isinstance(reading, dict) and reading.get("total"):
                            on_read(int(reading.get("processed") or 0), int(reading["total"]))
                        text = str(data.get("content") or "")
                        final = bool(data.get("stop"))
                        new = data.get("tokens") or []
                        if ids is not None:
                            ids.extend(new)
                            ids.of_turn = 0 if text else ids.of_turn + len(new)
                        if end in new or text and not new:
                            end = None  # over, or a server that does not tell
                        if text:
                            n += 1
                        timings = data.get("timings") if isinstance(data.get("timings"), dict) else {}
                        tokens = int(data.get("tokens_predicted") or timings.get("predicted_n") or n)
                        prompt_tokens = int(data.get("tokens_evaluated") or (timings.get("prompt_n", 0) + timings.get("cache_n", 0)) or 0)
                        tps = float(timings.get("predicted_per_second") or 0.0)
                        if not tps and tokens:
                            tps = tokens / max(time.monotonic() - started, 1e-6)
                        finish = None
                        if final:
                            finished = True
                            finish = "length" if data.get("stop_type") == "limit" else "stop"
                        if stop is not None and stop.is_set():
                            break  # stopped while this event was on its way: drop it
                        if text or final:
                            yield Chunk(
                                text=text, tokens=tokens, tps=tps, prompt_tokens=prompt_tokens, finish_reason=finish,
                                context_tokens=(prompt_tokens + tokens) or None, thinking_open=end is not None,
                            )
                        if final:
                            break
                    if not finished and not (stop is not None and stop.is_set()):
                        raise httpx.RemoteProtocolError("the stream ended before the answer")
            except Exception as exc:
                if stop is not None and stop.is_set():
                    return  # Stop closed the stream: a normal end
                if isinstance(exc, (httpx.TransportError, httpx.StreamError)):
                    raise self._gone() from exc
                raise
            finally:
                if stop is not None and stop.is_set():
                    self._check_after_stop()


# ---- Helpers -----------------------------------------------------------------------------
def _template_message(m: dict[str, Any], marker: str | None) -> dict[str, Any]:
    """Message for llama.cpp's OpenAI-style template input.

    Tool-call arguments must be a JSON string there (Studio keeps a dict). Images become
    media markers in front of the text; the files go to /completion in the same order.
    """
    content = m.get("content")
    if content is None:
        content = ""
    if marker and isinstance(content, str):
        content = content.replace(marker, "<media>")  # in a text it would stand for an image that does not exist
    n = len(m.get("images") or []) if m.get("role") == "user" else 0
    if n and marker:
        content = (marker + "\n") * n + str(content)
    out: dict[str, Any] = {"role": m["role"], "content": content}
    if m.get("tool_calls") and m["role"] == "assistant":
        calls = []
        for call in m["tool_calls"]:
            call = dict(call)
            fn = dict(call.get("function") or {})
            if not isinstance(fn.get("arguments"), str):
                fn["arguments"] = json.dumps(fn.get("arguments") or {}, ensure_ascii=False)
            call["function"] = fn
            call.setdefault("type", "function")
            calls.append(call)
        out["tool_calls"] = calls
    if m.get("role") == "tool" and m.get("tool_call_id"):
        out["tool_call_id"] = m["tool_call_id"]
    if m.get("role") == "assistant" and m.get("reasoning_content"):
        out["reasoning_content"] = m["reasoning_content"]
    return out


def _b64(path: str) -> str:
    return base64.b64encode(Path(path).read_bytes()).decode("ascii")


def _lines(blocks: Iterable[bytes]) -> Iterator[str]:
    """The lines of a byte stream. Only "\\n" ends one: llama-server writes U+0085, U+2028 and U+2029 in an answer
    as they are, and httpx's `iter_lines()` would cut the event there, so its text would be lost."""
    rest = b""
    for block in blocks:
        *lines, rest = (rest + block).split(b"\n")
        for line in lines:
            yield line.decode("utf-8", errors="replace")
    if rest:
        yield rest.decode("utf-8", errors="replace")


def _sse_events(blocks: Iterable[bytes]) -> Iterator[dict[str, Any]]:
    """Server-sent events from llama-server: `data: {...}` lines (and `error: {...}`)."""
    for line in _lines(blocks):
        line = line.strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("data:"):
            raw = line[5:].strip()
        elif line.startswith("error:"):
            raw = line[6:].strip()
            try:
                yield {"error": json.loads(raw)}
            except ValueError:
                yield {"error": raw}
            continue
        else:
            continue
        if raw == "[DONE]":
            return
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if isinstance(data, dict):
            yield data


def _error(err: Any) -> RuntimeError:
    inner = err.get("error", err) if isinstance(err, dict) else err
    if isinstance(inner, dict):
        if inner.get("type") == "exceed_context_size_error":
            return ContextFull(int(inner.get("n_prompt_tokens") or 0), int(inner.get("n_ctx") or CONTEXT_LIMIT))
        inner = inner.get("message") or inner
    return RuntimeError(msg("llm.llama.error", detail=str(inner)[:400]))


def _raise_for(r: httpx.Response) -> None:
    if r.status_code == 200:
        return
    try:
        data = r.json()
    except ValueError:
        data = {"message": r.text[:400] or f"HTTP {r.status_code}"}
    raise _error(data if isinstance(data, dict) and "error" in data else {"error": data})
