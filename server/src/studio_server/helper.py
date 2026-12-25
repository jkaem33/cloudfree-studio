"""Small helper model (Qwen3.5-4B, 4 bit, ~3.4 GB) for short tasks: chat titles and the prompt helper.

On Windows and Linux an own llama-server does the same work (`helper_llamacpp.py`); this module
holds what both share (`HelperService`, titles) and the Mac's process.

The model runs in a process of its own (`python -m studio_server.helper_worker`): its own
Metal context, no second MLX model in the server process, and unloading means "end the
process", so the memory is surely freed. They talk through JSON lines on stdin/stdout;
the prompt helper streams (`stream`).

Memory rule "small may run in parallel" (exception to the workbench, lab 2026-12-16,
test j): the helper does not take the workbench and may run next to a render or Qwen3.6.
Measured: no swap growth, but both share the GPU (draft 86 instead of 43 s, helper 12
instead of 45 tok/s). So only for short tasks: titles (≤ 24 tokens) and the prompt helper
(≤ `PROMPT_MAX_TOKENS`). Before loading, the caller measures free memory again
(`HELPER_MEMORY_BYTES`); long tasks only run while no image job waits. If a render needs
the memory, the job unloads an idle helper (`unload_if_idle`). After `idle_seconds`
without a task the process ends.

Errors (`HelperError`) carry texts from the catalog (`helper.*`). The worker processes
report plain English details, which are appended to a translated headline.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol

from . import OFFLINE_ENV, i18n, platform_support
from .i18n import msg

log = logging.getLogger("studio.helper")

i18n.register({
    "helper.not_running": {"en": "The helper model is not running.", "de": "Das Helfer-Modell läuft nicht."},
    "helper.ended": {"en": "The helper model has quit.", "de": "Das Helfer-Modell hat sich beendet."},
    "helper.timeout": {"en": "The helper model did not answer in time.", "de": "Das Helfer-Modell hat nicht rechtzeitig geantwortet."},
    "helper.missing": {"en": "Helper model missing: {name}", "de": "Helfer-Modell fehlt: {name}"},
    "helper.load_failed": {"en": "The helper model could not be loaded.", "de": "Helfer-Modell ließ sich nicht laden."},
    "helper.load_failed_detail": {
        "en": "The helper model could not be loaded: {detail}",
        "de": "Helfer-Modell ließ sich nicht laden: {detail}",
    },
    "helper.no_text": {"en": "The helper model returned no text.", "de": "Das Helfer-Modell hat keinen Text geliefert."},
    "helper.no_text_detail": {
        "en": "The helper model returned no text: {detail}",
        "de": "Das Helfer-Modell hat keinen Text geliefert: {detail}",
    },
    "helper.no_model": {"en": "No model available ({name}).", "de": "Kein Modell vorhanden ({name})."},
    "helper.no_helper": {"en": "No helper model available.", "de": "Kein Helfer-Modell vorhanden."},
})


def _with_detail(key: str, detail: Any) -> str:
    """Translated headline, plus the worker's (English) detail if there is one."""
    text = str(detail or "").strip()
    return msg(f"{key}_detail", detail=text) if text else msg(key)

HELPER_MODEL_FOLDER = "Qwen3.5-4B-4bit"
HELPER_NAME = "Qwen3.5 4B"
# Rough need when loading (lab: footprint 3.4 GB) plus reserve
HELPER_MEMORY_BYTES = 5 * 1024**3
# AI titles are optional: the helper model only loads for them with plenty of room (smoke
# test 2026-12-16: next to a loaded Qwen3.6 at ~6 GB free, memory pressure rose to "high"
# and swap grew by ~0.8 GB). Otherwise the title waits until Qwen is unloaded.
TITLE_MEMORY_BYTES = 9 * 1024**3
TITLE_MAX_TOKENS = 24
HELPER_IDLE_SECONDS = 120.0
# Prompt helper on the helper model: 60–120 English words are ~80–160 tokens. Studio allows no
# more, so a parallel render takes at most ~15 s longer.
PROMPT_MAX_TOKENS = 200
LOAD_TIMEOUT = 120.0
GENERATE_TIMEOUT = 60.0


class HelperError(Exception):
    pass


class HelperBackend(Protocol):
    @property
    def loaded(self) -> bool: ...
    def load(self) -> None: ...
    def generate(self, messages: list[dict[str, str]], max_tokens: int) -> str: ...
    def unload(self) -> None: ...
    # optional: stream(messages, max_tokens, on_delta, stop) -> {"text", "tokens", "stopped"}


class SubprocessHelper:
    """Talks to `helper_worker` through JSON lines. Not thread-safe: one caller thread.

    Subclasses (dictation, embeddings) override `MSG_PREFIX` for their own texts.
    """

    MSG_PREFIX = "helper"

    @property
    def MSG_NOT_RUNNING(self) -> str:  # noqa: N802 - kept name for old callers
        return msg(f"{self.MSG_PREFIX}.not_running")

    @property
    def MSG_ENDED(self) -> str:  # noqa: N802
        return msg(f"{self.MSG_PREFIX}.ended")

    @property
    def MSG_TIMEOUT(self) -> str:  # noqa: N802
        return msg(f"{self.MSG_PREFIX}.timeout")

    def __init__(self, model_dir: Path, argv: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        self.model_dir = Path(model_dir)
        self.argv = argv or [sys.executable, "-IB", "-m", "studio_server.helper_worker", str(self.model_dir)]
        self.env = env
        self.proc: subprocess.Popen | None = None
        self._ready = False
        self._buf = b""
        self._pipe: platform_support.PipeReader | None = None

    @property
    def loaded(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and self._ready

    def _start(self) -> None:
        from . import enterprise
        try:
            enterprise.verify_folder(self.model_dir)
        except PermissionError as exc:
            raise HelperError(str(exc)) from exc
        env = {**os.environ, **OFFLINE_ENV, **(self.env or {})}
        env.pop("PYTHONSTARTUP", None)
        self.proc = subprocess.Popen(
            self.argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            bufsize=0,
            close_fds=True,
            **platform_support.no_window_kwargs(),
        )
        platform_support.kill_with_parent(self.proc)
        self._ready = False
        self._buf = b""
        self._pipe = None

    def _write(self, payload: dict[str, Any]) -> None:
        proc = self.proc
        if proc is None or proc.poll() is not None or proc.stdin is None or proc.stdout is None:
            raise HelperError(self.MSG_NOT_RUNNING)
        try:
            proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            self._kill()
            raise HelperError(self.MSG_ENDED) from exc

    def _read(self, deadline: float, poll: Callable[[], None] | None = None) -> dict[str, Any]:
        """Next JSON line of the process. `poll` runs about every 0.2 s (to send a stop, for example)."""
        proc = self.proc
        if proc is None or proc.stdout is None:
            raise HelperError(self.MSG_NOT_RUNNING)
        if self._pipe is None:
            self._pipe = platform_support.PipeReader(proc.stdout.fileno())
        while True:
            # whole lines from our own buffer (no buffered readline: a time limit would not see it)
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                try:
                    data = json.loads(line.decode("utf-8"))
                except ValueError:
                    continue  # foreign output of a library: skip
                if isinstance(data, dict):
                    return data
            left = deadline - time.monotonic()
            if left <= 0:
                self._kill()
                raise HelperError(self.MSG_TIMEOUT)
            if poll is not None:
                poll()
            chunk = self._pipe.read(min(left, 0.2 if poll is not None else 1.0))
            if chunk is None:
                if proc.poll() is not None:
                    self._kill()
                    raise HelperError(self.MSG_ENDED)
                continue
            if not chunk:
                self._kill()
                raise HelperError(self.MSG_ENDED)
            self._buf += chunk

    def _request(self, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        self._write(payload)
        return self._read(time.monotonic() + timeout)

    def load(self) -> None:
        if self.loaded:
            return
        if not self.model_dir.is_dir():
            raise HelperError(msg(f"{self.MSG_PREFIX}.missing", name=self.model_dir.name))
        self._start()
        answer = self._request({"cmd": "load"}, LOAD_TIMEOUT)
        if not answer.get("ok"):
            self._kill()
            if answer.get("code") == "missing":
                raise HelperError(msg(f"{self.MSG_PREFIX}.missing", name=str(answer.get("name") or self.model_dir.name)))
            raise HelperError(_with_detail(f"{self.MSG_PREFIX}.load_failed", answer.get("error")))
        self._ready = True

    def generate(self, messages: list[dict[str, str]], max_tokens: int) -> str:
        self.load()
        answer = self._request({"cmd": "generate", "messages": messages, "max_tokens": max_tokens}, GENERATE_TIMEOUT)
        if "text" not in answer:
            raise HelperError(_with_detail("helper.no_text", answer.get("error")))
        return str(answer["text"])

    def stream(
        self,
        messages: list[dict[str, str]],
        max_tokens: int,
        on_delta: Callable[[str], None],
        stop: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Like `generate`, but every piece goes to `on_delta` at once. Result: text, tokens, stopped."""
        self.load()
        self._write({"cmd": "generate", "messages": messages, "max_tokens": max_tokens, "stream": True})
        sent_stop = False

        def poll() -> None:
            nonlocal sent_stop
            if stop is not None and stop.is_set() and not sent_stop:
                sent_stop = True
                try:
                    self._write({"cmd": "stop"})
                except HelperError:
                    pass

        deadline = time.monotonic() + GENERATE_TIMEOUT
        while True:
            answer = self._read(deadline, poll)
            if "delta" in answer:
                if not (stop is not None and stop.is_set()):
                    on_delta(str(answer["delta"]))
                continue
            if "text" not in answer:
                raise HelperError(_with_detail("helper.no_text", answer.get("error")))
            return {
                "text": str(answer["text"]),
                "tokens": int(answer.get("tokens") or 0),
                # only what the process reports: if the stop came after the finished answer, it is complete
                "stopped": bool(answer.get("stopped")),
            }

    def _kill(self) -> None:
        proc = self.proc
        self.proc = None
        self._pipe = None
        self._ready = False
        if proc is None:
            return
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        for stream in (proc.stdin, proc.stdout):
            try:
                if stream:
                    stream.close()
            except Exception:  # noqa: BLE001
                pass

    def unload(self) -> None:
        proc = self.proc
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write(b'{"cmd": "quit"}\n')
                proc.stdin.flush()
                proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        self._kill()


class HelperService:
    """Async wrapper: one worker thread, unload after idling, state for the interface."""

    def __init__(
        self,
        backend: HelperBackend | None,
        *,
        idle_seconds: float = HELPER_IDLE_SECONDS,
        on_change: Callable[[], None] | None = None,
        name: str = HELPER_NAME,
    ) -> None:
        self.name = name
        self.backend = backend
        self.idle_seconds = idle_seconds
        self.on_change = on_change
        self.state = "unloaded" if backend is not None else "fehlt"
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-helfer")
        self._lock = asyncio.Lock()
        self._timer: asyncio.TimerHandle | None = None
        self._closed = False
        self._stop = threading.Event()

    @property
    def available(self) -> bool:
        return self.backend is not None and not self._closed

    @property
    def loaded(self) -> bool:
        return self.backend is not None and self.backend.loaded

    def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            if self.on_change:
                try:
                    self.on_change()
                except Exception:  # noqa: BLE001
                    log.exception("Status update of the helper failed")

    def view(self) -> dict[str, Any]:
        return {"model": self.name, "state": self.state}

    async def call(self, method: str, *args: Any) -> Any:
        """Call a backend method in the worker thread (loads if needed)."""
        if self.backend is None or self._closed:
            raise HelperError(msg("helper.no_model", name=self.name))
        backend = self.backend
        async with self._lock:
            self._cancel_timer()
            loop = asyncio.get_running_loop()
            self._set("busy" if backend.loaded else "loading")
            try:
                result = await loop.run_in_executor(self._executor, getattr(backend, method), *args)
            except BaseException:
                self._set("ready" if backend.loaded else "unloaded")
                self._arm_timer()
                raise
            self._set("ready" if backend.loaded else "unloaded")
            self._arm_timer()
            return result

    async def generate(self, messages: list[dict[str, str]], max_tokens: int = 48) -> str:
        if self.backend is None or self._closed:
            raise HelperError(msg("helper.no_helper"))
        return str(await self.call("generate", messages, max_tokens))

    @property
    def busy(self) -> bool:
        """Loading or writing right now (the lock is taken)."""
        return self._lock.locked()

    async def stream(
        self,
        messages: list[dict[str, str]],
        max_tokens: int,
        stop: threading.Event,
    ) -> AsyncIterator[tuple[str, Any]]:
        """Yields ("delta", text) and finally ("done", {"text", "tokens", "stopped"}).

        Without `stream` in the backend (tests, for example) the whole text comes as one piece.
        """
        if self.backend is None or self._closed:
            raise HelperError(msg("helper.no_helper"))
        backend = self.backend
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()

        def put(item: tuple[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, item)

        def work() -> None:
            try:
                fn = getattr(backend, "stream", None)
                if fn is not None:
                    result = fn(messages, max_tokens, lambda t: put(("delta", t)), stop)
                else:
                    text = backend.generate(messages, max_tokens)
                    if text and not stop.is_set():
                        put(("delta", text))
                    # without streaming the answer always runs to the end
                    result = {"text": text, "tokens": 0, "stopped": False}
                put(("done", result))
            except BaseException as exc:  # noqa: BLE001 - hand it on to the caller
                put(("error", exc))

        async with self._lock:
            self._cancel_timer()
            self._set("busy" if backend.loaded else "loading")
            fut = loop.run_in_executor(self._executor, work)
            ended = False  # the worker thread has already reported its end (result or error)
            try:
                while True:
                    kind, item = await queue.get()
                    if kind == "delta":
                        if self.state == "loading":
                            self._set("busy")
                        yield ("delta", item)
                    elif kind == "error":
                        ended = True
                        raise item
                    else:
                        ended = True
                        yield ("done", item)
                        break
            finally:
                # if the reader gives up: set stop and wait until the worker thread is done
                if not ended:
                    stop.set()
                try:
                    await asyncio.shield(fut)
                except BaseException:  # noqa: BLE001
                    pass
                self._set("ready" if backend.loaded else "unloaded")
                self._arm_timer()

    async def unload_if_idle(self) -> bool:
        """Free memory for a render: unload if loaded and unused right now."""
        if self.backend is None or not self.backend.loaded or self._lock.locked():
            return False
        await self.unload()
        return True

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _arm_timer(self) -> None:
        self._cancel_timer()
        if self._closed or self.backend is None or not self.backend.loaded:
            return
        loop = asyncio.get_running_loop()
        self._timer = loop.call_later(self.idle_seconds, lambda: asyncio.ensure_future(self.unload()))

    async def unload(self) -> None:
        if self.backend is None:
            return
        async with self._lock:
            self._cancel_timer()
            if not self.backend.loaded:
                self._set("unloaded")
                return
            await asyncio.get_running_loop().run_in_executor(self._executor, self.backend.unload)
            self._set("unloaded")

    def shutdown(self) -> None:
        self._closed = True
        self._cancel_timer()
        if self.backend is not None:
            try:
                self.backend.unload()
            except Exception:  # noqa: BLE001
                log.exception("Could not stop the helper model")
        self._executor.shutdown(wait=False, cancel_futures=True)


# ---- Titles -----------------------------------------------------------------
i18n.register({
    "prompt.title.system": {
        "en": (
            "You give chats short English titles. Reply with the title only: exactly 3 to 5 words, "
            "no quotes, no period at the end, no preface. Example: Keeping receipts for taxes"
        ),
        "de": (
            "Du gibst Chats kurze deutsche Titel. Antworte nur mit dem Titel: genau 3 bis 5 Wörter, "
            "ohne Anführungszeichen, ohne Punkt am Ende, ohne Vorrede. Beispiel: Belege für die Steuer aufbewahren"
        ),
    },
    "prompt.title.user": {
        "en": "User: {q}\nAssistant: {a}\n\nTitle of 3 to 5 words:",
        "de": "Nutzer: {q}\nAssistent: {a}\n\nTitel aus 3 bis 5 Wörtern:",
    },
})
# German title prompt (kept for callers that import it); see title_messages for the language
TITLE_SYSTEM = i18n.msg("prompt.title.system", "de")
TITLE_INPUT_MAX = 1500
TITLE_MAX_CHARS = 60


def title_messages(question: str, answer: str, lang: str | None = None) -> list[dict[str, str]]:
    """Messages for an AI chat title in the UI language (stored setting when run in the background)."""
    q = " ".join(question.split())[:TITLE_INPUT_MAX]
    a = " ".join(answer.split())[:TITLE_INPUT_MAX]
    return [
        {"role": "system", "content": i18n.msg("prompt.title.system", lang)},
        {"role": "user", "content": i18n.msg("prompt.title.user", lang, q=q, a=a)},
    ]


def clean_title(raw: str) -> str | None:
    """First usable line, without quotes and punctuation at the end.

    None if that is not a title of 2–6 words (then the title from the first message stays).
    """
    text = raw or ""
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    for prefix in ("Titel:", "titel:", "**Titel:**", "Title:"):
        if line.startswith(prefix):
            line = line[len(prefix):].strip()
    line = line.strip("*#_` ").strip().rstrip(" .!:;,–-")
    while len(line) >= 2 and line[0] in "\"'„“”«»‚‘" and line[-1] in "\"'“”«»‘’":
        line = line[1:-1].strip().rstrip(" .!:;,–-")
    line = line.strip("*_ ").rstrip(" .!:;,–-").strip()
    words = line.split()
    if not 2 <= len(words) <= 6:
        return None
    if len(line) > TITLE_MAX_CHARS:
        return None
    return line


class TitleWriter:
    """Writes a short AI title after the first answer of a chat (helper model).

    Runs only when `gate()` has no objection (no image job waiting, enough memory free, no
    engine check, for example). Otherwise the request waits and is checked again later.
    Without a helper model the title from the first message stays. The title is written
    in the stored UI language (this runs in the background).
    """

    POLL_SECONDS = 5.0
    MAX_PENDING = 20

    def __init__(
        self,
        helper: HelperService,
        chats: Any,
        *,
        gate: Callable[[], str | None] | None = None,
        on_title: Callable[[str, str], None] | None = None,
        poll_seconds: float = POLL_SECONDS,
    ) -> None:
        self.helper = helper
        self.chats = chats
        self.gate = gate
        self.on_title = on_title
        self.poll_seconds = poll_seconds
        self.pending: list[str] = []
        self._wake = asyncio.Event()
        # If Qwen3.6 is loaded and free anyway, it writes the title itself (`use_qwen`,
        # `qwen_writer(messages, max_tokens)`); otherwise the helper model.
        self.use_qwen: Callable[[], bool] | None = None
        self.qwen_writer: Callable[[list[dict[str, str]], int], Awaitable[str | None]] | None = None

    def request(self, chat_id: str) -> None:
        if not self.helper.available or chat_id in self.pending:
            return
        self.pending.append(chat_id)
        del self.pending[: -self.MAX_PENDING]
        self._wake.set()

    async def run(self) -> None:
        while True:
            if not self.pending:
                self._wake.clear()
                await self._wake.wait()
                continue
            blocked = self.gate() if self.gate is not None else None
            if blocked:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), self.poll_seconds)
                except asyncio.TimeoutError:
                    pass
                continue
            chat_id = self.pending.pop(0)
            try:
                await self.write(chat_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - a title is optional
                log.warning("AI title for a chat failed: %s", exc)

    async def write(self, chat_id: str) -> str | None:
        chat = self.chats.get(chat_id)
        if chat is None or not chat.get("auto_title", True):
            return None
        msgs = chat.get("messages") or []
        question = next((m.get("content") or "" for m in msgs if m.get("role") == "user"), "")
        answer = next((m.get("content") or "" for m in msgs if m.get("role") == "assistant" and m.get("content")), "")
        if not question.strip() or not answer.strip():
            return None
        messages = title_messages(question, answer)
        if self.qwen_writer is not None and self.use_qwen is not None and self.use_qwen():
            raw = await self.qwen_writer(messages, TITLE_MAX_TOKENS)
            if raw is None:
                # Qwen was unloaded meanwhile: again later (then maybe the helper)
                if chat_id not in self.pending:
                    self.pending.append(chat_id)
                return None
        else:
            raw = await self.helper.generate(messages, max_tokens=TITLE_MAX_TOKENS)
        title = clean_title(raw)
        if title is None:
            log.info("AI title discarded (not 2–6 words)")
            return None
        saved = self.chats.set_ai_title(chat_id, title)
        if saved is None:
            return None
        if self.on_title is not None:
            self.on_title(chat_id, saved["title"])
        return saved["title"]
