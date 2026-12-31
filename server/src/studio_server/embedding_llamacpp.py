"""Embeddings on llama.cpp: an own `llama-server --embedding` child for the knowledge index.

The only embedding backend, on every OS (macOS with Metal, Windows, Linux). The old
MLX worker (`embedding_worker`, package `mlx-embeddings`, GPL-3.0) was removed after 2.1.0.
`knowledge.create_embed_backend` creates it.

How it works:

- `load()` starts its own `llama-server` (never the chat server: own process, own port,
  own random API key in `LLAMA_API_KEY`, never on the command line) with
  `-m <gguf> --embedding --pooling last -c/-b/-ub 1024 -np 1 --host 127.0.0.1 --port <free>
  --offline --no-webui`, and `-ngl` only when set (`llm_llamacpp.gpu_layers_setting`). Ready
  means `GET /health` = 200, the listening socket belongs to the child (`listener.py`) and
  `GET /props` names our model file (a foreign server that grabbed the port is never used,
  and does not even get the key).
- Texts are cut to at most `MAX_CHARS` characters, queries get
  `QUERY_PREFIX`. Each text is tokenized by the server (`POST /tokenize`, special tokens in
  the text are NOT parsed, so a document cannot inject `<|endoftext|>`), cut to
  `MAX_LENGTH` tokens including the special tokens, and sent as token ids to `POST /v1/embeddings` in batches of `BATCH`.
- Special tokens: once per start Studio asks the server which tokens it adds around a text
  (BOS/EOS, [CLS]/[SEP] for BERT models). Qwen3-Embedding reads the last token (pooling
  `last`) and was trained with `<|endoftext|>` at the end (its Hugging Face tokenizer appends
  it). If the GGUF does not add it, Studio appends the server's EOS token itself.
- The vectors are normalised again in numpy and returned as float32 `(n, d)`.
- `unload()` stops the process tree (`platform_support.terminate_tree`). A PID file
  (`llama-embed.pid` in the work folder) lets `kill_orphan()` stop a server that survived a
  hard crash of Studio.

Checked against llama.cpp b13368 (`tools/server/server-context.cpp`: `/tokenize` with
`add_special`/`parse_special`, `/v1/embeddings` takes lists of token ids unchanged, inputs
longer than `-ub` are refused). Locally the tests use `tests/fake_llama_server.py`; CI runs
`tests/test_embedding_llamacpp_real.py` against the real server.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

import httpx

from . import i18n, listener, platform_support
from .helper import HelperError
from .i18n import msg
from .llm_llamacpp import HOST, SERVER_NAME, answers, child_env, find_gguf, free_port, graphics_memory_error

log = logging.getLogger("studio.embedding.llamacpp")

# Lab 2026-12-16 (Qwen3-Embedding-0.6B): queries get the prefix `QUERY_PREFIX`, documents
# none. Batches of `BATCH`, at most `MAX_LENGTH` tokens per text, `MAX_CHARS` characters.
QUERY_PREFIX = "Instruct: Given a German question, retrieve the passage that answers it\nQuery: "
BATCH = 16
MAX_LENGTH = 512
MAX_CHARS = 4000

i18n.register({
    "embedding.llama.server_missing": {
        "en": "The program for the knowledge search (llama.cpp) is not installed. Install it on the Models page.",
        "de": "Das Programm für die Wissenssuche (llama.cpp) ist nicht installiert. Installier es auf der Seite „Modelle“.",
    },
    "embedding.llama.start_failed": {
        "en": "The model for the knowledge search did not start (code {code}). {detail}",
        "de": "Das Modell für die Wissenssuche ist nicht gestartet (Code {code}). {detail}",
    },
    "embedding.llama.no_graphics_memory": {
        "en": "There is not enough free graphics memory for the knowledge search. Close apps that use the graphics card, such as games or video editing.",
        "de": "Für die Wissenssuche ist nicht genug Grafikspeicher frei. Schließ Apps, die die Grafikkarte nutzen, etwa Spiele oder Videoschnitt.",
    },
    "embedding.llama.start_timeout": {
        "en": "The model for the knowledge search was not ready after {seconds} seconds. Try again.",
        "de": "Das Modell für die Wissenssuche war nach {seconds} Sekunden noch nicht bereit. Versuch es noch einmal.",
    },
    "embedding.llama.port": {
        "en": "The knowledge search could not start: this computer has no free port for it (a connection between programs). Close other programs or restart the computer.",
        "de": "Die Wissenssuche ist nicht gestartet: Auf diesem Computer war kein Port dafür frei (eine Verbindung zwischen Programmen). Schließ andere Programme oder starte den Computer neu.",
    },
    "embedding.llama.crashed": {
        "en": "The model for the knowledge search stopped unexpectedly. With the next search it starts again.",
        "de": "Das Modell für die Wissenssuche hat unerwartet aufgehört. Bei der nächsten Suche startet es neu.",
    },
    "embedding.llama.error": {
        "en": "The model for the knowledge search reports an error: {detail}",
        "de": "Das Modell für die Wissenssuche meldet einen Fehler: {detail}",
    },
    "embedding.llama.wrong_answer": {
        "en": "The model for the knowledge search gave an answer Studio cannot use. Try again.",
        "de": "Das Modell für die Wissenssuche hat eine unbrauchbare Antwort gegeben. Versuch es noch einmal.",
    },
})

PID_FILE = "llama-embed.pid"
DEFAULT_NAME = "Qwen3 Embedding 0.6B (GGUF)"
# Q8_0 file 0.64 GB + KV cache for 1024 tokens + compute buffers, plus reserve
MEMORY_BYTES = int(1.5 * 1024**3)
# Inputs are cut to MAX_LENGTH (512) tokens, so a context and batch of 1024 always hold one
# whole input (llama-server refuses inputs longer than -ub) and keep the buffers small.
CONTEXT = 1024
# For a caller that wants no text cut (`embed(…, whole=True)`): leaves room in CONTEXT for the special tokens
WHOLE_TOKENS = 1000
START_TIMEOUT_SECONDS = 120.0
STOP_GRACE_SECONDS = 5.0
REQUEST_TIMEOUT_SECONDS = 120.0
PORT_ATTEMPTS = 5
TAIL_LINES = 200
PROBE_TEXT = "Studio"

_BIND_ERROR = re.compile(r"bind|address already in use|couldn't start|could not start server", re.I)

# llama-server processes for embeddings this Studio process started and has not stopped yet:
# kill_orphan() of a second embedder (model switch) never touches them.
_OWN_PIDS: set[int] = set()
_OWN_PIDS_LOCK = threading.Lock()


class TextTooLong(HelperError):
    """Text number `at` has more than WHOLE_TOKENS tokens."""

    def __init__(self, at: int) -> None:
        super().__init__(f"text {at} has more than {WHOLE_TOKENS} tokens")
        self.at = at


class _PortTaken(Exception):
    pass


def _detail(r: httpx.Response) -> str:
    try:
        data = r.json()
    except ValueError:
        return (r.text or "").strip()[:300] or f"HTTP {r.status_code}"
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err)[:300]
    return str(err or data)[:300]


class LlamaCppEmbedder:
    """Embedding backend on its own `llama-server`. All calls except `close` run in one worker thread."""

    backend_id = "llamacpp"

    def __init__(
        self,
        model_dir: Path,
        *,
        server_bin: Path | None,
        run_dir: Path | None,
        gpu_layers: int | None = None,
        start_timeout: float = START_TIMEOUT_SECONDS,
        port_picker: Callable[[], int] = free_port,
        model_name: str = DEFAULT_NAME,
        pooling: str | None = "last",
        server_finder: Callable[[], Path | None] | None = None,
        stop_grace: float = STOP_GRACE_SECONDS,
        max_tokens: int = MAX_LENGTH,
        memory_bytes: int = MEMORY_BYTES,
        extra_args: list[str] | None = None,
    ) -> None:
        self.model_dir = Path(model_dir).expanduser()
        self.server_bin = Path(server_bin).expanduser() if server_bin else None
        # finds the binary again at load (an engine installed after Studio started)
        self.server_finder = server_finder
        self.run_dir = Path(run_dir) if run_dir else None
        self.gpu_layers = gpu_layers  # None: as many as fit into the free graphics memory
        self.start_timeout = float(start_timeout)
        self.port_picker = port_picker
        self.model_name = model_name
        self.pooling = pooling or None
        self.stop_grace = float(stop_grace)
        self.max_tokens = max(8, int(max_tokens))
        self.memory_bytes = int(memory_bytes)
        self.extra_args = list(extra_args or [])
        self.proc: subprocess.Popen | None = None
        self.port: int | None = None
        self.props: dict[str, Any] = {}
        self._api_key = ""
        self._client: httpx.Client | None = None
        self._ready = False
        self._prefix: list[int] = []
        self._suffix: list[int] = []
        self._tail: deque[str] = deque(maxlen=TAIL_LINES)
        self._reader: threading.Thread | None = None
        self._lock = threading.RLock()
        self._closing = False
        self.kill_orphan()

    # ---- Files -----------------------------------------------------------------------------
    def model_file(self) -> Path | None:
        return find_gguf(self.model_dir)[0]

    def _binary(self) -> Path | None:
        if self.server_bin is not None and self.server_bin.is_file():
            return self.server_bin
        if self.server_finder is not None:
            try:
                found = self.server_finder()
            except Exception:  # noqa: BLE001 - a missing engine is reported below
                log.debug("Looking for llama-server failed", exc_info=True)
                found = None
            if found is not None and Path(found).is_file():
                self.server_bin = Path(found)
                return self.server_bin
        return None

    # ---- State -----------------------------------------------------------------------------
    def alive(self) -> bool:
        proc = self.proc
        return proc is not None and proc.poll() is None

    @property
    def loaded(self) -> bool:
        return self._ready and self._client is not None and self.alive()

    def pids(self) -> list[int]:
        proc = self.proc
        return [proc.pid] if proc is not None and proc.poll() is None else []

    def tail(self, n: int = 20) -> list[str]:
        return list(self._tail)[-n:]

    @property
    def base_url(self) -> str:
        return f"http://{HOST}:{self.port}"

    def command(self, binary: Path, model: Path, port: int) -> list[str]:
        argv = [str(binary), "-m", str(model), "--embedding"]
        if self.pooling:
            argv += ["--pooling", self.pooling]
        argv += [
            "-c", str(CONTEXT),
            "-b", str(CONTEXT),
            "-ub", str(CONTEXT),
            "-np", "1",
            "--host", HOST,
            "--port", str(port),
            "--offline",
            "--no-webui",
        ]
        if self.gpu_layers is not None:
            argv += ["-ngl", str(self.gpu_layers)]
        return argv + self.extra_args

    # ---- Loading -----------------------------------------------------------------------------
    def load(self) -> None:
        with self._lock:
            if self._closing:
                raise HelperError(msg("embedding.not_running"))
            if self.loaded:
                return
            self._cleanup()
            model = self.model_file()
            if model is None:
                raise HelperError(msg("embedding.missing", name=self.model_dir.name))
            binary = self._binary()
            if binary is None:
                raise HelperError(msg("embedding.llama.server_missing", path=self.server_bin or "llama.cpp"))
            for attempt in range(PORT_ATTEMPTS):
                port = self.port_picker()
                try:
                    self._start(binary, model, port)
                    self._probe_special_tokens()
                except _PortTaken:
                    log.info("Port %s was taken, trying another one (attempt %s)", port, attempt + 1)
                    self._cleanup()
                    continue
                except BaseException:
                    self._cleanup()
                    raise
                self._ready = True
                return
            raise HelperError(msg("embedding.llama.port"))

    def _start(self, binary: Path, model: Path, port: int) -> None:
        from . import engine_files, enterprise
        try:
            engine_files.verify(binary)
            enterprise.verify_component(model)
        except PermissionError as exc:
            raise HelperError(str(exc)) from exc
        self._api_key = secrets.token_urlsafe(32)
        self._tail.clear()
        argv = self.command(binary, model, port)
        log.info("Starting llama-server for embeddings on %s:%s with %s", HOST, port, model.name)
        try:
            self.proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=child_env(binary, self._api_key),
                cwd=str(binary.parent),
                **platform_support.popen_group_kwargs(),
            )
        except OSError as exc:
            raise HelperError(msg("embedding.llama.start_failed", code="-", detail=str(exc)).strip()) from exc
        platform_support.kill_with_parent(self.proc)
        self.port = port
        with _OWN_PIDS_LOCK:
            _OWN_PIDS.add(self.proc.pid)
        self._record_pid(self.proc.pid)
        self._reader = threading.Thread(target=self._read_output, args=(self.proc,), name="llama-embed-log", daemon=True)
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
                log.debug("llama-server (embedding): %s", line)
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
                    log.warning("llama-server (embedding) found too little free graphics memory: %s", full)
                    raise HelperError(msg("embedding.llama.no_graphics_memory"))
                raise HelperError(msg("embedding.llama.start_failed", code=code, detail=detail[-600:]).strip())
            if answers(port):
                if listener.of_child(self.proc.pid, HOST, port) == listener.OTHER:
                    raise _PortTaken("a program of another account listens on this port")
                self._client = httpx.Client(
                    base_url=self.base_url,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    timeout=httpx.Timeout(connect=5.0, read=REQUEST_TIMEOUT_SECONDS, write=60.0, pool=5.0),
                    trust_env=False,  # never through a proxy: our own child on loopback
                )
                if self._is_ours(model):
                    return
                raise _PortTaken("another server answers on this port")
            if time.monotonic() > deadline:
                detail = " ".join(self.tail(6))
                log.warning("Embedding llama-server not ready after %.0f s; last output: %s", self.start_timeout, detail or "(none)")
                raise HelperError(
                    (msg("embedding.llama.start_timeout", seconds=int(self.start_timeout)) + " " + detail[-600:]).strip()
                )
            time.sleep(delay)
            delay = min(delay * 1.5, 0.5)

    def _is_ours(self, model: Path) -> bool:
        """Our key works and /props names our model (not a foreign server on the port)."""
        assert self._client is not None and self.proc is not None
        try:
            r = self._client.get("/props", timeout=5.0)
        except httpx.TransportError:
            return False
        if r.status_code != 200:
            return False
        try:
            props = r.json()
        except ValueError:
            return False
        self.props = props if isinstance(props, dict) else {}
        reported = self.props.get("model_path")
        if not reported:
            return False
        try:
            same = Path(str(reported)).resolve() == model.resolve()
        except OSError:
            same = str(reported) == str(model)
        return same and self.proc.poll() is None

    # ---- Tokens ------------------------------------------------------------------------------
    def _tokenize(self, text: str, add_special: bool, parse_special: bool = False) -> list[int]:
        client = self._require()
        try:
            r = client.post("/tokenize", json={"content": text, "add_special": add_special, "parse_special": parse_special})
        except httpx.TransportError as exc:
            raise self._transport_error(exc) from exc
        if r.status_code != 200:
            raise HelperError(msg("embedding.llama.error", detail=_detail(r)))
        try:
            tokens = r.json().get("tokens")
        except (ValueError, AttributeError):
            tokens = None
        if not isinstance(tokens, list) or not all(isinstance(t, int) and not isinstance(t, bool) for t in tokens):
            raise HelperError(msg("embedding.llama.wrong_answer"))
        return tokens

    def _probe_special_tokens(self) -> None:
        """Which tokens the server puts around a text (BOS/EOS, [CLS]/[SEP]); EOS for `last` pooling."""
        plain = self._tokenize(PROBE_TEXT, False)
        full = self._tokenize(PROBE_TEXT, True)
        prefix: list[int] = []
        suffix: list[int] = []
        for i in range(len(full) - len(plain) + 1):
            if full[i : i + len(plain)] == plain:
                prefix, suffix = full[:i], full[i + len(plain):]
                break
        else:
            log.warning("Embedding server: could not tell the special tokens apart (%s vs %s)", plain, full)
        if self.pooling == "last" and not suffix:
            eos = str(self.props.get("eos_token") or "")
            ids = self._tokenize(eos, False, parse_special=True) if eos else []
            if len(ids) == 1:
                suffix = ids
                log.info("Embedding model adds no end token: Studio appends %s (id %s)", eos, ids[0])
            else:
                log.warning("Embedding model: no single end token found (%r); texts go without one", eos)
        self._prefix, self._suffix = prefix, suffix

    def _tokens_for(self, text: str, whole_at: int | None = None) -> list[int]:
        """`whole_at`: the place of a text that must not be cut."""
        body = self._tokenize(text, False)
        if whole_at is None:
            body = body[:max(1, self.max_tokens - len(self._prefix) - len(self._suffix))]
        elif len(body) > WHOLE_TOKENS:
            raise TextTooLong(whole_at)
        if not body and not (self._prefix or self._suffix):
            body = self._tokenize(".", False)[:1]
        return [*self._prefix, *body, *self._suffix]

    # ---- Embeddings ----------------------------------------------------------------------------
    def _require(self) -> httpx.Client:
        client = self._client
        if client is None or not self.alive():
            raise HelperError(msg("embedding.llama.crashed") if client is not None else msg("embedding.not_running"))
        return client

    def _transport_error(self, exc: Exception) -> HelperError:
        if not isinstance(exc, httpx.TimeoutException):
            # A dying server resets the connection a moment before its exit is visible (seen on
            # Windows: WinError 10054). Give the process a short moment before deciding.
            proc = self.proc
            if proc is not None:
                try:
                    proc.wait(timeout=2.0)
                except Exception:  # noqa: BLE001 - still running: a real error, reported below
                    pass
        if not self.alive():
            log.warning("Embedding llama-server ended: %s; last output: %s", exc, " ".join(self.tail(4)))
            self._ready = False
            return HelperError(msg("embedding.llama.crashed"))
        if isinstance(exc, httpx.TimeoutException):
            return HelperError(msg("embedding.timeout"))
        return HelperError(msg("embedding.llama.error", detail=str(exc)[:300]))

    def embed(self, texts: list[str], query: bool = False, whole: bool = False):
        """`whole`: a text too long for the model is an error (TextTooLong) instead of being cut."""
        import numpy as np

        items = [str(t) if whole else str(t)[:MAX_CHARS] for t in texts]
        if not items:
            return np.zeros((0, 0), dtype=np.float32)
        if query:
            items = [QUERY_PREFIX + t for t in items]
        self.load()
        parts = []
        for start in range(0, len(items), BATCH):
            batch = [self._tokens_for(t, i if whole else None) for i, t in enumerate(items[start : start + BATCH], start)]
            parts.append(self._embed_tokens(batch))
        vectors = np.concatenate(parts, axis=0)
        if vectors.shape[0] != len(texts) or not np.all(np.isfinite(vectors)):
            raise HelperError(msg("embedding.llama.wrong_answer"))
        return vectors

    def _embed_tokens(self, batch: list[list[int]]):
        import numpy as np

        client = self._require()
        try:
            r = client.post("/v1/embeddings", json={"input": batch, "encoding_format": "float"})
        except httpx.TransportError as exc:
            raise self._transport_error(exc) from exc
        if r.status_code != 200:
            raise HelperError(msg("embedding.llama.error", detail=_detail(r)))
        try:
            data = r.json().get("data")
        except (ValueError, AttributeError):
            data = None
        if not isinstance(data, list) or len(data) != len(batch):
            raise HelperError(msg("embedding.llama.wrong_answer"))
        rows: list[Any] = [None] * len(batch)
        for pos, item in enumerate(data):
            if not isinstance(item, dict):
                raise HelperError(msg("embedding.llama.wrong_answer"))
            idx = item.get("index", pos)
            vec = item.get("embedding")
            # the non-OAI route nests one vector per input; accept both shapes
            if isinstance(vec, list) and len(vec) == 1 and isinstance(vec[0], list):
                vec = vec[0]
            if not isinstance(idx, int) or not 0 <= idx < len(batch) or rows[idx] is not None or not isinstance(vec, list):
                raise HelperError(msg("embedding.llama.wrong_answer"))
            rows[idx] = vec
        try:
            arr = np.asarray(rows, dtype=np.float32)
        except (TypeError, ValueError):
            raise HelperError(msg("embedding.llama.wrong_answer")) from None
        if arr.ndim != 2 or arr.shape[0] != len(batch) or arr.shape[1] == 0:
            raise HelperError(msg("embedding.llama.wrong_answer"))
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        return (arr / np.maximum(norms, 1e-6)).astype(np.float32)

    # ---- Stopping ----------------------------------------------------------------------------
    def unload(self) -> None:
        """Stop the server. Never waits for a load in progress (server shutdown calls this from
        another thread): then the process is stopped and that load fails and cleans up itself."""
        if self._lock.acquire(blocking=False):
            try:
                self._cleanup()
            finally:
                self._lock.release()
            return
        proc = self.proc
        if proc is not None:
            platform_support.terminate_tree(proc, self.stop_grace)

    def close(self) -> None:
        """Server shutdown: stop the child. Called from any thread, also while loading."""
        self._closing = True
        proc = self.proc
        if proc is not None:
            platform_support.terminate_tree(proc, self.stop_grace)
        with self._lock:
            self._cleanup()

    def _cleanup(self) -> None:
        self._ready = False
        proc, self.proc = self.proc, None
        client, self._client = self._client, None
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
        if proc is not None:
            if proc.poll() is None:
                if not platform_support.terminate_tree(proc, self.stop_grace):
                    log.error("Embedding llama-server (PID %s) did not stop", proc.pid)
            if self._reader is not None:
                self._reader.join(2)
            self._clear_pid(proc.pid)
            with _OWN_PIDS_LOCK:
                _OWN_PIDS.discard(proc.pid)
        self._reader = None
        self.port = None
        self.props = {}
        self._prefix, self._suffix = [], []

    # ---- PID file (orphans after a hard crash) ----------------------------------------------------
    @property
    def pid_file(self) -> Path | None:
        return self.run_dir / PID_FILE if self.run_dir else None

    def _record_pid(self, pid: int) -> None:
        path = self.pid_file
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            ident = platform_support.process_identity(pid)
            data = {"pid": pid, "lstart": ident.get("lstart", ""), "comm": ident.get("comm", ""), "binary": SERVER_NAME}
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            log.exception("%s could not be written", PID_FILE)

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
        """Stop an embedding llama-server that survived a hard crash of Studio. True = stopped."""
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
            if pid in _OWN_PIDS:
                return False  # a live server of this Studio, not an orphan
        killed = False
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 1 and platform_support.pid_alive(pid):
            if platform_support.same_process(pid, data, SERVER_NAME):
                log.warning("Stopping an orphaned embedding llama-server (PID %s)", pid)
                killed = platform_support.terminate_tree(pid, self.stop_grace)
            else:
                log.info("PID %s from %s is another process now; left alone", pid, PID_FILE)
        path.unlink(missing_ok=True)
        return killed
