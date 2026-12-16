"""Integritätsprüfung: Engine-Prüfsumme und ein Manifest der Modelldateien.

- Die Bild-Engine (`draw-things-cli`) wird beim Start gegen die geprüfte
  sha256 verglichen (siehe `engine.ENGINE_SHA256`). Weicht sie ab, nimmt Studio
  keine Bildaufträge an (siehe `DrawThingsEngine.check`).
- Für die Modelldateien (Gewichte unter `modelle/`) führt Studio ein Manifest
  `daten/modell-manifest.json` mit Größe, Änderungszeit und sha256. Beim Start
  vergleicht es Größe und Änderungszeit (schnell). Neue oder veränderte Dateien
  werden im Hintergrund gehasht, aber nur, solange die Werkbank frei ist, und
  ohne den Seiten-Cache zu füllen (F_NOCACHE). „Jetzt prüfen“ rechnet alle
  Prüfsummen neu.
- Erstaufnahme gilt als vertrauenswürdig (die Downloads wurden im Labor gegen
  die Prüfsummen der Quelle geprüft). Danach ist jede Abweichung ein Befund,
  bis der Besitzer den aktuellen Stand ausdrücklich übernimmt.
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

log = logging.getLogger("studio.integrity")

CHUNK = 8 * 1024 * 1024
WEIGHT_SUFFIXES = {".ckpt", ".safetensors", ".npz", ".gguf", ".bin", ".mlpackage"}
MAX_DEPTH = 3
MANIFEST_VERSION = 1

try:  # macOS: Lesen ohne Seiten-Cache, damit das Hashen keine Modelle verdrängt
    import fcntl

    _F_NOCACHE = getattr(fcntl, "F_NOCACHE", 48)
except ImportError:  # pragma: no cover - nur macOS/Linux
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
    fd = os.open(path, os.O_RDONLY)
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
    reason: str  # "neu" | "geaendert" | "pruefen"


class ModelManifest:
    """Manifest der Modelldateien mit Hintergrund-Prüfung."""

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
        self._wake: asyncio.Event | None = None
        self._load()

    # ---- Datei ---------------------------------------------------------------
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
        self.entries = {
            k: v
            for k, v in data["files"].items()
            if isinstance(v, dict) and isinstance(v.get("size"), int) and isinstance(v.get("sha256"), str)
        }
        self.last_full_check = data.get("last_full_check")

    def _quarantine(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            self.manifest_file.replace(self.manifest_file.with_name(f"{self.manifest_file.name}.defekt-{stamp}"))
        except OSError:
            pass
        log.warning("Modell-Manifest war unlesbar und wurde beiseitegelegt")

    def _save(self) -> None:
        data = {"version": MANIFEST_VERSION, "last_full_check": self.last_full_check, "files": self.entries}
        tmp = self.manifest_file.with_suffix(".tmp")
        try:
            self.manifest_file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            os.replace(tmp, self.manifest_file)
        except OSError:
            log.exception("Modell-Manifest konnte nicht gespeichert werden")

    # ---- Dateien finden ----------------------------------------------------------
    def _key(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.base))
        except ValueError:
            return str(path)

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
        return found

    # ---- Prüfen --------------------------------------------------------------------
    def quick_check(self) -> None:
        """Größe und Änderungszeit vergleichen; Neues und Verändertes vormerken."""
        found = self.scan()
        problems: dict[str, str] = {}
        pending: list[_Pending] = []
        for key, entry in self.entries.items():
            if key not in found:
                problems[key] = "fehlt"
        for key, path in found.items():
            try:
                st = path.stat()
            except OSError:
                problems[key] = "nicht lesbar"
                continue
            entry = self.entries.get(key)
            mismatch = entry.get("mismatch") if entry is not None else None
            if entry is None:
                pending.append(_Pending(key, path, st.st_size, st.st_mtime_ns, "neu"))
            elif st.st_size != entry["size"]:
                problems[key] = "Größe weicht ab"
            elif isinstance(mismatch, dict):
                # Befund aus einer früheren Prüfung bleibt stehen, bis „Stand übernehmen“
                # oder eine passende Prüfsumme ihn aufhebt. Wurde die Datei seitdem
                # angefasst (z. B. zurückgelegt), wird sie neu gehasht.
                problems[key] = "Prüfsumme weicht ab"
                if st.st_mtime_ns != mismatch.get("mtime_ns"):
                    pending.append(_Pending(key, path, st.st_size, st.st_mtime_ns, "geaendert"))
            elif st.st_mtime_ns != entry.get("mtime_ns"):
                pending.append(_Pending(key, path, st.st_size, st.st_mtime_ns, "geaendert"))
        with self._lock:
            self.problems = problems
            self.pending = pending
        self._kick()

    def request_full_check(self) -> bool:
        """Alle Prüfsummen neu rechnen. False, falls schon eine Prüfung läuft."""
        if self.running:
            return False
        found = self.scan()
        pending: list[_Pending] = []
        problems: dict[str, str] = {k: "fehlt" for k in self.entries if k not in found}
        for key, path in found.items():
            try:
                st = path.stat()
            except OSError:
                problems[key] = "nicht lesbar"
                continue
            entry = self.entries.get(key)
            if entry is not None and st.st_size != entry["size"]:
                problems[key] = "Größe weicht ab"
                continue
            if entry is not None and isinstance(entry.get("mismatch"), dict):
                problems[key] = "Prüfsumme weicht ab"  # bleibt, bis der neue Hash passt
            pending.append(_Pending(key, path, st.st_size, st.st_mtime_ns, "pruefen" if entry else "neu"))
        with self._lock:
            self.problems = problems
            self.pending = pending
            self._full = True
        self._kick()
        return True

    def accept_current(self) -> None:
        """Aktuellen Stand übernehmen: Befunde verwerfen und alles neu erfassen."""
        with self._lock:
            self.entries = {}
            self.problems = {}
        self._save()
        self.request_full_check()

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
                    self.problems[item.key] = "nicht lesbar"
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
                    self.problems[item.key] = "Prüfsumme weicht ab"
                    # Befund dauerhaft festhalten: sonst sähe der nächste Start nur
                    # gleiche Größe und Zeit und meldete wieder „ok“.
                    entry["mismatch"] = {
                        "sha256": digest,
                        "size": item.size,
                        "mtime_ns": item.mtime_ns,
                        "at": _now_iso(),
                    }
                    log.warning("Modelldatei weicht vom Manifest ab: %s", item.key)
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
        """Hintergrund-Aufgabe: vorgemerkte Dateien hashen, sobald welche da sind."""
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

    # ---- Anzeige ------------------------------------------------------------------
    def view(self) -> dict[str, Any]:
        with self._lock:
            problems = [{"file": k, "problem": v} for k, v in sorted(self.problems.items())]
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
