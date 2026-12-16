"""Kleines Helfer-Modell (Qwen3.5-4B, 4 bit, ~3,4 GB) für kurze Aufgaben wie Chat-Titel.

Das Modell läuft in einem eigenen Prozess (`python -m studio_server.helfer_worker`):
eigener Metal-Kontext, kein zweites MLX-Modell im Serverprozess, und Entladen heißt
„Prozess beenden“, damit der Speicher sicher frei wird. Gesprochen wird über
JSON-Zeilen auf stdin/stdout.

Speicherregel: Der Helfer darf als Ausnahme „klein darf parallel“ neben einem Render
oder Qwen laufen (Labor 16.12.2026, Versuch j: kein Swap-Zuwachs), aber nur für kurze
Aufgaben. Wer ihn aufruft, prüft vorher, ob er gerade darf (z. B. kein Bildauftrag wartet).
Nach `idle_seconds` ohne Aufgabe beendet sich der Prozess.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import select
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Protocol

from . import OFFLINE_ENV

log = logging.getLogger("studio.helfer")

HELPER_MODEL_FOLDER = "Qwen3.5-4B-4bit"
HELPER_NAME = "Qwen3.5 4B"
# Ungefährer Bedarf beim Laden (Labor: Footprint 3,4 GB) plus Reserve
HELPER_MEMORY_BYTES = 5 * 1024**3
HELPER_IDLE_SECONDS = 120.0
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


class SubprocessHelper:
    """Spricht mit `helfer_worker` über JSON-Zeilen. Nicht thread-sicher: ein Aufrufer-Thread."""

    def __init__(self, model_dir: Path, argv: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        self.model_dir = Path(model_dir)
        self.argv = argv or [sys.executable, "-m", "studio_server.helfer_worker", str(self.model_dir)]
        self.env = env
        self.proc: subprocess.Popen | None = None
        self._ready = False
        self._buf = b""

    @property
    def loaded(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and self._ready

    def _start(self) -> None:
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
        )
        self._ready = False
        self._buf = b""

    def _request(self, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        proc = self.proc
        if proc is None or proc.poll() is not None or proc.stdin is None or proc.stdout is None:
            raise HelperError("Das Helfer-Modell läuft nicht.")
        try:
            proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            self._kill()
            raise HelperError("Das Helfer-Modell hat sich beendet.") from exc
        fd = proc.stdout.fileno()
        deadline = time.monotonic() + timeout
        while True:
            # Ganze Zeilen aus dem eigenen Puffer (kein gepuffertes readline: select sähe es nicht)
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                try:
                    data = json.loads(line.decode("utf-8"))
                except ValueError:
                    continue  # fremde Ausgabe einer Bibliothek: überspringen
                if isinstance(data, dict):
                    return data
            left = deadline - time.monotonic()
            if left <= 0:
                self._kill()
                raise HelperError("Das Helfer-Modell hat nicht rechtzeitig geantwortet.")
            ready, _, _ = select.select([fd], [], [], min(left, 1.0))
            if not ready:
                if proc.poll() is not None:
                    self._kill()
                    raise HelperError("Das Helfer-Modell hat sich beendet.")
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                self._kill()
                raise HelperError("Das Helfer-Modell hat sich beendet.")
            self._buf += chunk

    def load(self) -> None:
        if self.loaded:
            return
        if not self.model_dir.is_dir():
            raise HelperError(f"Helfer-Modell fehlt: {self.model_dir.name}")
        self._start()
        answer = self._request({"cmd": "load"}, LOAD_TIMEOUT)
        if not answer.get("ok"):
            self._kill()
            raise HelperError(str(answer.get("error") or "Helfer-Modell ließ sich nicht laden."))
        self._ready = True

    def generate(self, messages: list[dict[str, str]], max_tokens: int) -> str:
        self.load()
        answer = self._request({"cmd": "generate", "messages": messages, "max_tokens": max_tokens}, GENERATE_TIMEOUT)
        if "text" not in answer:
            raise HelperError(str(answer.get("error") or "Das Helfer-Modell hat keinen Text geliefert."))
        return str(answer["text"])

    def _kill(self) -> None:
        proc = self.proc
        self.proc = None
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
    """Asynchrone Hülle: ein Arbeits-Thread, Entladen nach Leerlauf, Zustand für die Oberfläche."""

    def __init__(
        self,
        backend: HelperBackend | None,
        *,
        idle_seconds: float = HELPER_IDLE_SECONDS,
        on_change: Callable[[], None] | None = None,
    ) -> None:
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
                    log.exception("Statusmeldung des Helfers fehlgeschlagen")

    def view(self) -> dict[str, Any]:
        return {"model": HELPER_NAME, "state": self.state}

    async def generate(self, messages: list[dict[str, str]], max_tokens: int = 48) -> str:
        if self.backend is None or self._closed:
            raise HelperError("Kein Helfer-Modell vorhanden.")
        backend = self.backend
        async with self._lock:
            self._cancel_timer()
            loop = asyncio.get_running_loop()
            self._set("busy" if backend.loaded else "loading")
            try:
                text = await loop.run_in_executor(self._executor, backend.generate, messages, max_tokens)
            except BaseException:
                self._set("ready" if backend.loaded else "unloaded")
                self._arm_timer()
                raise
            self._set("ready")
            self._arm_timer()
            return text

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
                log.exception("Helfer-Modell ließ sich nicht beenden")
        self._executor.shutdown(wait=False, cancel_futures=True)


# ---- Titel ------------------------------------------------------------------
TITLE_SYSTEM = (
    "Du gibst Chats kurze deutsche Titel. Antworte nur mit dem Titel: genau 3 bis 5 Wörter, "
    "ohne Anführungszeichen, ohne Punkt am Ende, ohne Vorrede. Beispiel: Belege für die Steuer aufbewahren"
)
TITLE_INPUT_MAX = 1500
TITLE_MAX_CHARS = 60


def title_messages(question: str, answer: str) -> list[dict[str, str]]:
    q = " ".join(question.split())[:TITLE_INPUT_MAX]
    a = " ".join(answer.split())[:TITLE_INPUT_MAX]
    return [
        {"role": "system", "content": TITLE_SYSTEM},
        {"role": "user", "content": f"Nutzer: {q}\nAssistent: {a}\n\nTitel aus 3 bis 5 Wörtern:"},
    ]


def clean_title(raw: str) -> str | None:
    """Erste brauchbare Zeile, ohne Anführungszeichen und Satzzeichen am Ende.

    None, wenn das kein Titel aus 2–6 Wörtern ist (dann bleibt der Titel aus der ersten Nachricht).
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
    """Schreibt nach der ersten Antwort eines Chats einen kurzen KI-Titel (Helfer-Modell).

    Läuft nur, wenn `gate()` nichts einzuwenden hat (z. B. kein Bildauftrag wartet, genug
    Speicher frei, keine Engine-Prüfung). Sonst bleibt der Wunsch liegen und wird später
    erneut geprüft. Ohne Helfer-Modell bleibt der Titel aus der ersten Nachricht.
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
            except Exception as exc:  # noqa: BLE001 - Titel ist Kür
                log.warning("KI-Titel für einen Chat fehlgeschlagen: %s", exc)

    async def write(self, chat_id: str) -> str | None:
        chat = self.chats.get(chat_id)
        if chat is None or not chat.get("auto_title", True):
            return None
        msgs = chat.get("messages") or []
        question = next((m.get("content") or "" for m in msgs if m.get("role") == "user"), "")
        answer = next((m.get("content") or "" for m in msgs if m.get("role") == "assistant" and m.get("content")), "")
        if not question.strip() or not answer.strip():
            return None
        raw = await self.helper.generate(title_messages(question, answer), max_tokens=24)
        title = clean_title(raw)
        if title is None:
            log.info("KI-Titel verworfen (keine 2–6 Wörter)")
            return None
        saved = self.chats.set_ai_title(chat_id, title)
        if saved is None:
            return None
        if self.on_title is not None:
            self.on_title(chat_id, saved["title"])
        return saved["title"]
