"""Integrity check: engine checksum and a manifest of the model files.

- The image engine (`draw-things-cli`) is compared with the checked sha256 at
  start (see `engine.ENGINE_SHA256`). If it differs, Studio accepts no image
  jobs (see `DrawThingsEngine.check`).
- For the model files (weights in the models folder) Studio keeps a manifest
  (`modell-manifest.json` / `model-manifest.json` in the data folder) with size,
  modification time and sha256. At start it compares size and modification time
  (fast). New or changed files are hashed in the background, but only while the
  workbench is free and without filling the page cache (F_NOCACHE). "Check now"
  recomputes all checksums.
- The first capture is trusted (the downloads were checked against the source's
  checksums in the lab). After that every difference is a finding until the
  owner explicitly accepts the current state.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import i18n
from .i18n import msg
from .platform_support import path_key, stored_key
from .storage import write_json

log = logging.getLogger("studio.integrity")

i18n.register({
    # Findings per model file (security view)
    "integrity.problem.missing": {"en": "missing", "de": "fehlt"},
    "integrity.problem.unreadable": {"en": "not readable", "de": "nicht lesbar"},
    "integrity.problem.size": {"en": "size differs", "de": "Größe weicht ab"},
    "integrity.problem.checksum": {"en": "checksum differs", "de": "Prüfsumme weicht ab"},
})

# Stable codes of a finding; `view()` translates them
PROBLEM_MISSING = "missing"
PROBLEM_UNREADABLE = "unreadable"
PROBLEM_SIZE = "size"
PROBLEM_CHECKSUM = "checksum"

CHUNK = 8 * 1024 * 1024
WEIGHT_SUFFIXES = {".ckpt", ".safetensors", ".npz", ".gguf", ".bin", ".mlpackage", ".onnx", ".data", ".bz2"}
MAX_DEPTH = 3
MANIFEST_VERSION = 1

try:  # macOS: read without the page cache, so hashing does not push models out
    import fcntl

    _F_NOCACHE = getattr(fcntl, "F_NOCACHE", 48)
except ImportError:  # pragma: no cover - macOS/Linux only
    fcntl = None  # type: ignore[assignment]
    _F_NOCACHE = None


class Stopped(Exception):
    pass


def sha256_file(
    path: Path,
    *,
    should_pause: Callable[[], bool] | None = None,
    stop: threading.Event | None = None,
    on_bytes: Callable[[int], None] | None = None,
) -> str:
    h = hashlib.sha256()
    # O_BINARY (Windows): without it the C runtime reads in text mode (CRLF, ^Z = end) and the hash is wrong
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        if fcntl is not None and _F_NOCACHE is not None:
            try:
                fcntl.fcntl(fd, _F_NOCACHE, 1)
            except OSError:
                pass
        while True:
            if stop is not None and stop.is_set():
                raise Stopped()
            while should_pause is not None and should_pause():
                if stop is not None and stop.wait(0.5):
                    raise Stopped()
                if stop is None:
                    time.sleep(0.5)
            chunk = os.read(fd, CHUNK)
            if not chunk:
                break
            h.update(chunk)
            if on_bytes:
                on_bytes(len(chunk))
    finally:
        os.close(fd)
    return h.hexdigest()


def short_hash(value: str | None) -> str | None:
    return f"{value[:8]}…{value[-5:]}" if value else None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class _Pending:
    key: str
    path: Path
    size: int
    mtime_ns: int
    reason: str  # "neu" (new) | "geaendert" (changed) | "pruefen" (check)


class ModelManifest:
    """Manifest of the model files with a background check."""

    def __init__(
        self,
        manifest_file: Path,
        roots: list[Path],
        *,
        base: Path,
        should_pause: Callable[[], bool] | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.manifest_file = manifest_file
        self.roots = roots
        self.base = base
        self.should_pause = should_pause
        self.on_change = on_change
        self.entries: dict[str, dict[str, Any]] = {}
        self.problems: dict[str, str] = {}
        self.pending: list[_Pending] = []
        self.last_full_check: str | None = None
        self.running = False
        self._full = False
        self.done_bytes = 0
        self.total_bytes = 0
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._wake: asyncio.Event | None = None
        self._load()

    # ---- File ----------------------------------------------------------------
    def _load(self) -> None:
        try:
            data = json.loads(self.manifest_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            self._quarantine()
            return
        if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
            self._quarantine()
            return
        # keys are "/"-separated on every OS (stored_key repairs older Windows records)
        self.entries = {
            stored_key(k): v
            for k, v in data["files"].items()
            if isinstance(v, dict) and isinstance(v.get("size"), int) and isinstance(v.get("sha256"), str)
            # 2.2.0 also recorded engine files: outside the model folders, never found by `scan`
            and self._below_roots(self._path(stored_key(k)))
        }
        self.last_full_check = data.get("last_full_check")

    def _quarantine(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            self.manifest_file.replace(self.manifest_file.with_name(f"{self.manifest_file.name}.defekt-{stamp}"))
        except OSError:
            pass
        log.warning("Model manifest was unreadable and was set aside")

    def _save(self) -> None:
        # The background check and a download save at the same time, from two threads
        with self._save_lock:
            with self._lock:
                files = {key: dict(entry) for key, entry in sorted(self.entries.items())}
            try:
                write_json(self.manifest_file, {"version": MANIFEST_VERSION, "last_full_check": self.last_full_check,
                                                "files": files})
            except OSError:
                log.exception("Could not save the model manifest")

    # ---- Find files --------------------------------------------------------------
    def _key(self, path: Path) -> str:
        """Manifest key: relative to the Studio folder with "/" on every OS."""
        return path_key(path, self.base)

    def _path(self, key: str) -> Path:
        return self.base / key  # an absolute key (another drive) stays as it is

    def _below_roots(self, path: Path) -> bool:
        return any(path.is_relative_to(root) for root in self.roots)

    def scan(self) -> dict[str, Path]:
        found: dict[str, Path] = {}
        seen: set[Path] = set()
        for root in self.roots:
            if not root.is_dir():
                continue
            base_depth = len(root.parts)
            for dirpath, dirnames, filenames in os.walk(root):
                current = Path(dirpath)
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                if len(current.parts) - base_depth >= MAX_DEPTH:
                    dirnames[:] = []
                for name in filenames:
                    p = current / name
                    if p.suffix.lower() not in WEIGHT_SUFFIXES or name.startswith("."):
                        continue
                    real = p.resolve()
                    if real in seen or not real.is_file():
                        continue
                    seen.add(real)
                    found[self._key(p)] = p
        # Recorded files without a weight suffix (configs, tokenizers), too deep or found under another name
        for key in list(self.entries):
            if key not in found and (path := self._path(key)).is_file():
                found[key] = path
        return found

    # ---- Check ----------------------------------------------------------------------
    def quick_check(self) -> None:
        """Compare size and modification time; mark new and changed files for hashing."""
        found = self.scan()
        problems: dict[str, str] = {}
        pending: list[_Pending] = []
        for key, entry in self.entries.items():
            if key not in found:
                problems[key] = PROBLEM_MISSING
        for key, path in found.items():
            try:
                st = path.stat()
            except OSError:
                problems[key] = PROBLEM_UNREADABLE
                continue
            entry = self.entries.get(key)
            mismatch = entry.get("mismatch") if entry is not None else None
            if entry is None:
                pending.append(_Pending(key, path, st.st_size, st.st_mtime_ns, "neu"))
            elif st.st_size != entry["size"]:
                problems[key] = PROBLEM_SIZE
            elif isinstance(mismatch, dict):
                # A finding from an earlier check stays until "Accept current state" or a
                # matching checksum clears it. If the file was touched since (e.g. put
                # back), it is hashed again.
                problems[key] = PROBLEM_CHECKSUM
                if st.st_mtime_ns != mismatch.get("mtime_ns"):
                    pending.append(_Pending(key, path, st.st_size, st.st_mtime_ns, "geaendert"))
            elif st.st_mtime_ns != entry.get("mtime_ns"):
                pending.append(_Pending(key, path, st.st_size, st.st_mtime_ns, "geaendert"))
        with self._lock:
            self.problems = problems
            self.pending = pending
        self._kick()

    def request_full_check(self) -> bool:
        """Recompute all checksums. False if a check is already running."""
        if self.running:
            return False
        found = self.scan()
        pending: list[_Pending] = []
        problems: dict[str, str] = {k: PROBLEM_MISSING for k in self.entries if k not in found}
        for key, path in found.items():
            try:
                st = path.stat()
            except OSError:
                problems[key] = PROBLEM_UNREADABLE
                continue
            entry = self.entries.get(key)
            if entry is not None and st.st_size != entry["size"]:
                problems[key] = PROBLEM_SIZE
                continue
            if entry is not None and isinstance(entry.get("mismatch"), dict):
                problems[key] = PROBLEM_CHECKSUM  # stays until the new hash matches
            pending.append(_Pending(key, path, st.st_size, st.st_mtime_ns, "pruefen" if entry else "neu"))
        with self._lock:
            self.problems = problems
            self.pending = pending
            self._full = True
        self._kick()
        return True

    def accept_current(self) -> None:
        """Accept the current state: drop the findings and capture everything anew."""
        with self._lock:
            self.entries = {}
            self.problems = {}
        self._save()
        self.request_full_check()

    def record(self, path: Path, sha256: str) -> None:
        """A file the model manager just downloaded and verified against the catalog.

        The catalog checksum is at least as trustworthy as a first capture, so the entry
        is replaced (also after a mismatch: the bad file went to the Trash first). Engines
        lie outside the model folders and have their own check.
        """
        if not self._below_roots(path):
            return
        key = self._key(path)
        st = path.stat()
        with self._lock:
            self.entries[key] = {
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
                "sha256": sha256,
                "recorded": _now_iso(),
                "verified": _now_iso(),
            }
            self.problems.pop(key, None)
            self.pending = [p for p in self.pending if p.key != key]
        self._save()

    def changed(self, path: Path, sha256: str) -> None:
        """The model manager found other content than the `sha256` recorded here: a finding, as if
        the own check had seen it (size and time alone can still look the same)."""
        key = self._key(path)
        try:
            st = path.stat()
        except OSError:
            return
        with self._lock:
            entry = self.entries.get(key)
            if entry is None or entry.get("sha256") != sha256 or entry.get("mismatch"):
                return
            entry["mismatch"] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "at": _now_iso()}
            self.problems[key] = PROBLEM_CHECKSUM
        self._save()
        if self.on_change:
            self.on_change()

    def forget(self, paths: list[Path]) -> None:
        """Files (or folders) the model manager moved to the Trash: no longer expected."""
        keys = [self._key(Path(p)) for p in paths]
        with self._lock:
            for name in list(self.entries):
                if any(name == k or name.startswith(k + "/") for k in keys):
                    self.entries.pop(name, None)
                    self.problems.pop(name, None)
            self.pending = [p for p in self.pending if not any(p.key == k or p.key.startswith(k + "/") for k in keys)]
        self._save()
        if self.on_change:
            self.on_change()

    def _kick(self) -> None:
        if self.on_change:
            self.on_change()
        if self._wake is not None:
            self._wake.set()

    def _hash_pending(self) -> None:
        full = self._full
        with self._lock:
            todo = list(self.pending)
        self.total_bytes = sum(p.size for p in todo)
        self.done_bytes = 0

        def add(n: int) -> None:
            self.done_bytes += n

        for item in todo:
            try:
                digest = sha256_file(item.path, should_pause=self.should_pause, stop=self._stop, on_bytes=add)
            except Stopped:
                return
            except OSError:
                with self._lock:
                    self.problems[item.key] = PROBLEM_UNREADABLE
                continue
            with self._lock:
                entry = self.entries.get(item.key)
                if entry is None:
                    self.entries[item.key] = {
                        "size": item.size,
                        "mtime_ns": item.mtime_ns,
                        "sha256": digest,
                        "recorded": _now_iso(),
                        "verified": _now_iso(),
                    }
                elif entry["sha256"] != digest:
                    self.problems[item.key] = PROBLEM_CHECKSUM
                    # Keep the finding for good: otherwise the next start would only see the
                    # same size and time and report "ok" again.
                    entry["mismatch"] = {
                        "sha256": digest,
                        "size": item.size,
                        "mtime_ns": item.mtime_ns,
                        "at": _now_iso(),
                    }
                    log.warning("Model file differs from the manifest: %s", item.key)
                else:
                    entry["mtime_ns"] = item.mtime_ns
                    entry["verified"] = _now_iso()
                    entry.pop("mismatch", None)
                    self.problems.pop(item.key, None)
                if item in self.pending:
                    self.pending.remove(item)
            self._save()
        with self._lock:
            if full:
                self.last_full_check = _now_iso()
                self._full = False
        self._save()

    async def run(self) -> None:
        """Background task: hash the marked files as soon as there are any."""
        self._wake = asyncio.Event()
        self._stop.clear()
        if self.pending:
            self._wake.set()
        try:
            while True:
                await self._wake.wait()
                self._wake.clear()
                if not self.pending:
                    continue
                self.running = True
                if self.on_change:
                    self.on_change()
                try:
                    await asyncio.to_thread(self._hash_pending)
                finally:
                    self.running = False
                    if self.on_change:
                        self.on_change()
        finally:
            self._stop.set()

    def stop(self) -> None:
        self._stop.set()

    # ---- View ---------------------------------------------------------------------
    def view(self) -> dict[str, Any]:
        with self._lock:
            problems = [{"file": k, "problem": msg("integrity.problem." + v)} for k, v in sorted(self.problems.items())]
            pending = len(self.pending)
            files = len(self.entries)
        if problems:
            state = "abweichend"
        elif self.running or pending:
            state = "prueft"
        elif files:
            state = "ok"
        else:
            state = "leer"
        progress = None
        if self.running and self.total_bytes:
            progress = round(min(1.0, self.done_bytes / self.total_bytes), 3)
        return {
            "state": state,
            "files": files,
            "pending": pending,
            "problems": problems,
            "progress": progress,
            "last_full_check": self.last_full_check,
        }
