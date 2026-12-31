"""Text recognition, cut-outs, poses, depth and faces on Windows and Linux.

A Mac uses Apple's Vision (vision.swift), one with an Intel processor only the depth model of this file.
Everywhere else pinned models from the catalog (backend
`vision`) do it with ONNX Runtime in a process of its own, `onnx_vision_worker.py`. The process stays
for a few seconds, so that the next picture of a film or the next part of a cut-out does not load the
model again. One at a time: another kind of work ends the one before it.
"""
import atexit
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path

from fastapi import HTTPException

from . import enterprise, i18n, platform_support, workers

log = logging.getLogger("studio.vision")
MODELS = {"ocr": "pp-ocrv6-small", "cutout": "birefnet-lite", "pose": "dwpose-384",
          "depth": "depth-anything-v2-small", "faces": "yunet-face"}
SECONDS = {"ocr": 900}  # up to 25 scanned pages; one picture has LIMIT
LIMIT = 180
IDLE = 15  # seconds the process waits for the next picture

i18n.register({
    "vision.install.ocr": {
        "en": "Text recognition needs the model “{name}”. Install it under Models.",
        "de": "Die Texterkennung braucht das Modell „{name}“. Installiere es unter Modelle.",
    },
    "vision.install.cutout": {
        "en": "Cutting out needs the model “{name}”. Install it under Models.",
        "de": "Das Freistellen braucht das Modell „{name}“. Installiere es unter Modelle.",
    },
    "vision.install.pose": {
        "en": "Recognizing poses needs the model “{name}”. Install it under Models.",
        "de": "Die Posenerkennung braucht das Modell „{name}“. Installiere es unter Modelle.",
    },
    "vision.install.depth": {
        "en": "The depth map needs the model “{name}”. Install it under Models.",
        "de": "Die Tiefenkarte braucht das Modell „{name}“. Installiere es unter Modelle.",
    },
    "vision.install.faces": {
        "en": "Lip sync needs the model “{name}” to find faces. Install it under Models.",
        "de": "Die Lippensynchronisation braucht das Modell „{name}“, um Gesichter zu finden. Installiere es unter Modelle.",
    },
    "vision.unreadable": {
        "en": "Could not read this file. Use a picture or an unlocked PDF of up to 25 pages.",
        "de": "Datei nicht lesbar. Verwende ein Bild oder ein unverschlüsseltes PDF bis 25 Seiten.",
    },
    "vision.time": {
        "en": "This took longer than the time limit and was stopped. Try fewer pages or a smaller picture.",
        "de": "Das hat länger gedauert als erlaubt und wurde beendet. Versuch es mit weniger Seiten oder einem kleineren Bild.",
    },
    "vision.failed": {
        "en": "“{name}” could not process this file. Check the model under Models, or try a smaller file.",
        "de": "„{name}“ konnte diese Datei nicht verarbeiten. Prüf das Modell unter Modelle oder versuch es mit einer kleineren Datei.",
    },
})


def kind_of(action):
    return "cutout" if action.startswith(("foreground", "subject")) else action


def installed(manager, entry):
    """Complete, checked and allowed: it can work on this computer."""
    return (not entry.retired and entry.supports(manager.platform) and manager.entry_verified(entry)
            and (not entry.license.get("requires_acceptance") or manager.state.license_accepted(entry)))


def ready(manager, kind):
    """The installed, checked entry for this work, or a message that names the model to install."""
    entry = manager.cat.get(MODELS[kind])
    if entry is None:  # an Enterprise policy can leave it out
        raise HTTPException(409, i18n.msg("enterprise.unlisted", name=MODELS[kind]))
    if not installed(manager, entry):
        raise HTTPException(409, i18n.msg(f"vision.install.{kind}", name=entry.name))
    return entry


def command(manager, kind):
    """The worker with its model files. It compares the checksums again before it uses them."""
    entry = ready(manager, kind)
    files = []
    for part in entry.files:
        path = manager.dirs.target(entry, part)
        if path.is_symlink():
            raise HTTPException(409, i18n.msg(f"vision.install.{kind}", name=entry.name))
        try:
            enterprise.verify_component(path)
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from exc
        files += [str(path), part.sha256]
    here = Path(__file__)
    return [sys.executable, "-IB", str(here.with_name("worker_host.py")),
            str(here.with_name("onnx_vision_worker.py")), kind, *files]


class Worker:
    """One worker process and what has to be tidied up after it."""

    def __init__(self, manager, kind):
        entry = ready(manager, kind)
        argv = command(manager, kind)
        studio = manager.studio
        block = studio.betrieb.memory_gate("entwurf", entry.memory_bytes, False)
        if block:
            raise HTTPException(409, block[1])
        self.argv, self.kind, self.name = argv, kind, entry.name
        manager.settings.work_dir.mkdir(exist_ok=True, parents=True)
        with ExitStack() as stack:
            folder = Path(stack.enter_context(tempfile.TemporaryDirectory(
                prefix="eingabe-", dir=manager.settings.work_dir, ignore_cleanup_errors=True)))
            self.folder, self.errors = folder, folder/"worker-errors.txt"
            with self.errors.open("wb") as stderr:
                self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                             cwd=folder, **platform_support.popen_group_kwargs())
            platform_support.kill_with_parent(self.proc)
            stack.callback(self._end)
            stack.callback(studio.keep_awake.release, studio.keep_awake.for_pid(self.proc.pid, "bild"))
            self._stack = stack.pop_all()

    def _end(self):
        platform_support.kill_group(self.proc)
        self.proc.wait()
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass  # what was still to be written has nobody left to read it

    def close(self):
        self._stack.close()
        # Windows: `python.exe` of an environment starts the real Python, which can end a moment later
        # and holds its folder until then
        for _ in range(20):
            if not self.folder.exists():
                break
            time.sleep(.1)
            shutil.rmtree(self.folder, ignore_errors=True)

    def ask(self, action, data, cancel, progress=None):
        """(header, result). Ends the process when it takes too long or nobody waits any more.

        `progress(page)` hears which page of a PDF is being read."""
        done = threading.Event()
        stopped = []
        until = time.monotonic()+SECONDS.get(self.kind, LIMIT)

        def watch():
            while not done.wait(.2):
                late = time.monotonic() > until
                if late or cancel is not None and cancel.is_set():
                    stopped.append(504 if late else 499)
                    platform_support.kill_group(self.proc)  # a program it started would keep the pipe open
                    return

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            self.proc.stdin.write(json.dumps({"action": action, "size": len(data)}).encode()+b"\n"+data)
            self.proc.stdin.flush()
            while True:
                header = json.loads(self.proc.stdout.readline() or b"null")
                if not isinstance(header, dict):
                    raise EOFError
                if "page" not in header:
                    break
                if progress is not None:
                    progress(header["page"])
            result = self.proc.stdout.read(header.get("size", 0))
            if len(result) != header.get("size", 0):
                raise EOFError
            return header, result
        except (OSError, EOFError, ValueError):
            done.set()
            watcher.join()
            if stopped:
                raise HTTPException(stopped[0], i18n.msg("vision.time") if stopped[0] == 504 else None) from None
            raise
        finally:
            done.set()
            watcher.join()


_lock = threading.Lock()
_worker = None
_timer = None


def _drop():
    global _worker
    worker, _worker = _worker, None
    if worker is not None:
        worker.close()


def close(expected=None):
    """End the waiting process: `expected` only if it is still this one."""
    with _lock:
        if expected is None or _worker is expected:
            _drop()


def waiting(kind):
    """The process for this work still runs and has its model in memory."""
    worker = _worker
    return worker is not None and worker.kind == kind and worker.proc.poll() is None


# The waiting process has a folder of its own that has to go before the server does
atexit.register(close)


def run(manager, action, data, cancel=None, progress=None):
    """The result of one picture or PDF: PNG, or UTF-8 text for `ocr`. Called from a thread.

    `cancel`: an Event; the process ends as soon as it is set. `progress(page)`: see `Worker.ask`.
    """
    global _worker, _timer
    kind = kind_of(action)
    entry = ready(manager, kind)
    with _lock, manager.using(entry):
        if _timer is not None:
            _timer.cancel()
        try:
            if _worker is not None and (_worker.proc.poll() is not None or _worker.argv != command(manager, kind)):
                _drop()
            if _worker is None:
                _worker = Worker(manager, kind)
            header, result = _worker.ask(action, data, cancel, progress)
        except (OSError, EOFError, ValueError) as exc:
            code = _worker and _worker.proc.poll()
            reason = workers.error_name(_worker.errors) if _worker else type(exc).__name__
            log.warning("Vision worker %s ended with code %s (%s)", kind, code, reason)
            _drop()
            raise HTTPException(422, i18n.msg("vision.failed", name=entry.name)) from exc
        except BaseException:
            _drop()
            raise
        _timer = threading.Timer(IDLE, close, (_worker,))
        _timer.daemon = True
        _timer.start()
        error = header.get("error")
        if error == "failed":
            log.warning("Vision worker %s could not process a file (%s)", kind, _reason(_worker.errors))
            raise HTTPException(422, i18n.msg("vision.failed", name=entry.name))
        if error:
            raise HTTPException(422, i18n.msg("workspace.subject" if error == "subject" else "vision.unreadable"))
    return result


def _reason(path):
    """The last name the worker wrote: it writes class names of exceptions, never their text."""
    try:
        return path.read_text("utf-8", "replace").split()[-1][:80]
    except (OSError, IndexError):
        return "no exception text"
