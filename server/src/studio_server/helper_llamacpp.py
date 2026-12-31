"""The small helper model on Windows and Linux: an own `llama-server` with a small GGUF chat model.

The same work as `helper_worker` on the Mac (MLX): chat titles, the prompt helper and, with the
image encoder (`mmproj`), the image descriptions when idle. `HelperService` drives both the same way.

- **Model:** a small chat model of the catalog that is installed anyway (`HELPER_GGUF`). Studio
  never downloads one for this. Only a folder with an `mmproj*.gguf` can describe images.
- **Process:** `LlamaCppBackend`, as in the chat (loopback, random port and key, `--offline`, job
  object on Windows), but never the chat's server: own process and own PID file, so that an orphan
  of a hard crash is found at the next start.
- **On the processor only** (`--device none`). Graphics memory is what a PC runs short of, and
  Studio cannot measure how much of it is free: beside a render or a big chat model a second model
  there could make either fail. So the memory check before loading only has to ask about RAM.
- Thinking is off. Stop closes the stream, and llama-server ends the run. While it still reads the
  prompt or a picture (seconds to a minute on a processor) nothing arrives that could be closed:
  then the process goes, so that whoever needs the computer gets it at once.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from . import enterprise
from .helper import HelperError, _with_detail
from .i18n import msg
from .llm import flat_images
from .llm_llamacpp import LlamaCppBackend, _terminate, find_gguf, find_llama_server

log = logging.getLogger("studio.helper.llamacpp")

# Folder of the catalog model -> name; the better one first
HELPER_GGUF = {"Qwen3.5-4B-GGUF": "Qwen3.5 4B", "Qwen3.5-2B-GGUF": "Qwen3.5 2B"}
# Room for the longest idea with its project (about 5,000 characters), or a picture with its prompt
CONTEXT = 8192
MAX_TOKENS_LIMIT = 512
SAMPLING = {"temp": 0.7, "top_p": 0.8, "top_k": 20}
# Beside the weights: context, compute buffers and a reserve
EXTRA_BYTES = int(1.25 * 1024**3)
LOAD_TIMEOUT = 180.0
# A processor needs longer than the Mac's graphics chip, most of all to look at a picture
TEXT_TIMEOUT = 180.0
IMAGE_TIMEOUT = 600.0
STOP_GRACE_SECONDS = 5.0
# How long a run may take to notice the stop before its process is ended
STOP_PATIENCE_SECONDS = 1.5


class _Server(LlamaCppBackend):
    """The chat's llama-server class with a PID file of its own."""

    def __init__(self, *args: Any, pid_name: str, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.pid_name = pid_name

    @property
    def pid_file(self) -> Path | None:
        return self.run_dir / self.pid_name if self.run_dir else None

    def stop_process(self) -> None:
        """End the process without the lock: a load or a run in progress sees it and gives up."""
        proc = self.proc
        if proc is not None:
            _terminate(proc, self.stop_grace)

    def _check_after_stop(self) -> None:
        """Somebody needs the computer: a server that still computes its part goes, instead of getting minutes as in the chat."""
        try:
            self._require().get("/slots", timeout=STOP_PATIENCE_SECONDS)  # answers as soon as it is free
        except (httpx.TransportError, RuntimeError):
            self.stop_process()

    def ended(self) -> bool:
        """Is the process gone? A dying one resets the connection a moment before its exit shows."""
        proc = self.proc
        if proc is not None:
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                return False
        return True


class _Halt:
    """The person's stop or the time limit, whichever comes first (looks like an Event)."""

    def __init__(self, stop: threading.Event | None, seconds: float) -> None:
        self.stop = stop or threading.Event()
        self.deadline = time.monotonic() + seconds

    @property
    def timed_out(self) -> bool:
        return not self.stop.is_set() and time.monotonic() >= self.deadline

    def is_set(self) -> bool:
        return self.stop.is_set() or time.monotonic() >= self.deadline

    def wait(self, timeout: float) -> bool:
        self.stop.wait(max(0.0, min(timeout, self.deadline - time.monotonic())))
        return self.is_set()


class LlamaCppHelper:
    """Helper backend (`helper.HelperBackend`) on llama.cpp. One caller thread; `unload` from any."""

    backend_id = "llamacpp"

    def __init__(
        self,
        model_dir: Path,
        *,
        server_finder: Callable[[], Path | None],
        run_dir: Path | None,
        vision: bool = False,
        model_name: str = "",
        text_timeout: float = TEXT_TIMEOUT,
        image_timeout: float = IMAGE_TIMEOUT,
        **server_args: Any,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.vision = vision
        self.model_name = model_name or self.model_dir.name
        # looks for the binary again at loading (an engine installed or replaced after the start)
        self.server_finder = server_finder
        self.timeout = image_timeout if vision else text_timeout
        self._server = _Server(
            self.model_dir,
            server_bin=server_finder(),
            mmproj=vision,
            ctx_size=CONTEXT,
            gpu_layers=0,
            extra_args=["--device", "none", "--no-mmproj-offload"],
            run_dir=run_dir,
            pid_name="llama-describe.pid" if vision else "llama-helper.pid",
            **{"start_timeout": LOAD_TIMEOUT, "stop_grace": STOP_GRACE_SECONDS, **server_args},
        )
        try:
            self._server.kill_orphan()
        except Exception:  # noqa: BLE001 - never block the start over this
            log.exception("Checking for an orphaned helper llama-server failed")

    # ---- State ---------------------------------------------------------------------------------
    @property
    def loaded(self) -> bool:
        return self._server.alive() and self._server.mode is not None

    @property
    def proc(self) -> Any:
        return self._server.proc

    def pids(self) -> list[int]:
        return self._server.pids()

    @property
    def engine_installed(self) -> bool:
        """Is there a llama-server that could load the model? (for `features`)"""
        known = self._server.server_bin
        return known is not None and known.is_file() or self.server_finder() is not None

    @property
    def memory_bytes(self) -> int:
        """RAM needed for loading: the files, plus context, buffers and a reserve."""
        model, mmproj = find_gguf(self.model_dir)
        files = [p for p in (model, mmproj if self.vision else None) if p is not None]
        try:
            return sum(p.stat().st_size for p in files) + EXTRA_BYTES
        except OSError:
            return EXTRA_BYTES

    # ---- Loading -------------------------------------------------------------------------------
    def load(self) -> None:
        if self.loaded:
            return
        server = self._server
        if server.server_bin is None or not server.server_bin.is_file():
            server.server_bin = self.server_finder()
        try:
            server.load(self.vision)
        except FileNotFoundError as exc:  # model or engine missing: the text says which
            raise HelperError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - port, start, time limit, refused by the policy
            raise HelperError(_with_detail("helper.load_failed", exc)) from exc

    def unload(self) -> None:
        """Stop the process. Does not wait for a load in progress (shutdown calls this from another
        thread): the process ends, and that load fails and cleans up itself."""
        server = self._server
        if server._lock.acquire(blocking=False):
            try:
                server.unload()
            finally:
                server._lock.release()
        else:
            server.stop_process()

    def _enforce(self, halt: _Halt, done: threading.Event) -> None:
        while not done.wait(0.1):
            if halt.is_set():
                if not done.wait(STOP_PATIENCE_SECONDS):
                    self._server.stop_process()
                return

    # ---- Writing -------------------------------------------------------------------------------
    def generate(self, messages: list[dict[str, Any]], max_tokens: int) -> str:
        return str(self.stream(messages, max_tokens, lambda _text: None)["text"])

    def stream(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int,
        on_delta: Callable[[str], None],
        stop: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Every piece goes to `on_delta` at once. Result: text, tokens, stopped."""
        images = flat_images(messages)
        if images and not self.vision:
            raise HelperError(_with_detail("helper.no_text", "this helper cannot look at images"))
        self.load()
        halt = _Halt(stop, self.timeout)
        done = threading.Event()
        guard = threading.Thread(target=self._enforce, args=(halt, done), name="studio-helper-stop", daemon=True)
        guard.start()
        text, tokens, finished = "", 0, False
        try:
            prompt = self._server.render_prompt(messages, False)
            chunks = self._server.stream(prompt, max(1, min(int(max_tokens), MAX_TOKENS_LIMIT)),
                                         sampling=SAMPLING, images=images or None, stop=halt)  # type: ignore[arg-type]
            for chunk in chunks:
                if chunk.text:
                    text += chunk.text
                    on_delta(chunk.text)
                tokens = chunk.tokens or tokens
                finished = finished or chunk.finish_reason is not None
        except Exception as exc:  # noqa: BLE001 - the process ended, or it refused the request
            if not halt.is_set():
                if not self._server.ended():
                    raise HelperError(_with_detail("helper.no_text", exc)) from exc
                log.warning("The helper llama-server ended: %s; last output: %s", exc, " ".join(self._server.tail(4)))
                self.unload()
                raise HelperError(msg("helper.ended")) from exc
        finally:
            done.set()
            guard.join()
        if not self._server.alive():
            self.unload()  # ended by the stop: forget its port and PID file
        if not finished and halt.timed_out:
            raise HelperError(msg("helper.timeout"))
        return {"text": text, "tokens": tokens, "stopped": not finished}


def engine_finder(settings: Any) -> Callable[[], Path | None]:
    return lambda: find_llama_server(settings.engine_root, os.environ.get("STUDIO_LLAMA_SERVER") or None)


def helper_folder(models_dir: Path, vision: bool = False) -> Path | None:
    """The best installed model that can do this, or None."""
    for name in HELPER_GGUF:
        folder = Path(models_dir) / name
        model, mmproj = find_gguf(folder)
        if model is not None and (mmproj is not None or not vision) and enterprise.usable(folder):
            return folder
    return None


def create_helper_backend(settings: Any, vision: bool = False) -> LlamaCppHelper | None:
    """The helper (`vision`: for image descriptions) with an installed GGUF model, or None."""
    folder = helper_folder(settings.models_dir, vision)
    if folder is None:
        return None
    return LlamaCppHelper(folder, server_finder=engine_finder(settings), run_dir=Path(settings.work_dir), vision=vision,
                          model_name=HELPER_GGUF[folder.name])
