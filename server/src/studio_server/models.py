"""Model manager: install, check and remove the catalog's models and engines in the app.

Network: Studio is offline. The exceptions here are started by the person: a download (also
in `setup.sh`), which fetches exactly the files of one entry from the catalog hosts (Hugging
Face, GitHub releases, static.libnnc.org), and the search for community models, which asks
huggingface.co for file lists (hub.py). A community model the person adds becomes an entry
`hf-…` with a pinned revision, size and sha256 for every file. A download never starts on its own, not even after a restart: an interrupted
download waits as "paused" until the person resumes it.

API (all JSON, see SPEC.md "Model manager"):

- `GET  /api/models[?all=1]`              catalog + install state + fit + license + jobs
- `GET  /api/models/recommendations`      first-run onboarding: presets for this hardware
- `POST /api/models/active`               {"role": "chat"|"image"|"dictation"|"embedding", "id": ...}
- `POST /api/models/hub/search|register`  look for community models, add one to the list
- `POST /api/models/import/{id}/{index}`  bring one file of an entry from the own drive
- `POST /api/models/onboarding`           {"done": true}: onboarding finished
- `GET  /api/models/{id}`                 one entry
- `POST /api/models/{id}/license`         {"accepted": true|false}
- `POST /api/models/{id}/download`        {"accept_license"?: true}: queue (engines it needs first)
- `POST /api/models/{id}/pause|resume|cancel|verify`
- `DELETE /api/models/{id}`               move its files to the Trash
- `DELETE /api/models/{id}/registration`  take a community model without files off the list

Progress: SSE event `models` ({id, state, install, verified, job}), at most 4 per
second per download; `/api/status` has a compact `models` block.

State file: `data/models.json` (legacy `daten/modelle.json`): accepted licenses, the
active models, verified files (size, mtime, sha256), results of the check of a new model and
paused/failed downloads. Community models: `data/hub-models.json`.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import tempfile
import logging

from fastapi import Request

from .security import PATH_BODY_LIMITS
import os
import platform as _platform
import re
import shutil
import threading
import time
from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from . import catalog as catalog_mod
from . import compatibility, engine_files, hardware, hub, i18n, onnx_vision, platform_support
from .catalog import Catalog, CatalogFile, Entry
from .config import Settings
from .i18n import msg
from .model_download import (
    DISK_MARGIN_BYTES,
    REMOTES,
    Control,
    Dirs,
    DownloadError,
    Installer,
    Interrupted,
    Progress,
    disk_free,
    drive_problem,
    install_state,
    make_client,
    missing_bytes,
    move_to_trash,
    now_iso,
    remaining_bytes,
    remove_parts,
    verify_entry,
)
from .operations import folder_size
from .storage import read_json, write_json
from pydantic import BaseModel, Field, StrictBool

log = logging.getLogger("studio.models")
IMPORT = "/api/models/import/"
HUB_ID = re.compile(r"hf-[a-z0-9-]{1,80}")
# Services that hold a model of this role (attributes of StudioApp)
ROLE_SERVICES = {"helper": ("helper", "seher"), "dictation": ("diktat",), "embedding": ("einbettung",)}
if not any(prefix == IMPORT for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((IMPORT, 2**42))

i18n.register({
    "models.import_error": {
        "en": "Choose the missing original file for this version. Its size and checksum (SHA-256) must match.",
        "de": "Wähle die fehlende Originaldatei dieser Version. Größe und Prüfsumme (SHA-256) müssen stimmen.",
    },
    "models.import_canceled": {
        "en": "The import of {name} was canceled. Nothing was kept.",
        "de": "Der Import von {name} wurde abgebrochen. Es blieb nichts zurück.",
    },
    "models.import_disk_full": {
        "en": "The drive is full, so the file was not imported. Free up space and choose it again.",
        "de": "Die Platte ist voll, deshalb wurde die Datei nicht importiert. Schaff Platz und wähle sie noch einmal.",
    },
    "models.import_write": {
        "en": "Studio could not save the file in the models folder: {error}",
        "de": "Studio konnte die Datei nicht im Modellordner speichern: {error}",
    },
})

STATE_VERSION = 1
# Small files (configs, tokenizers) are hashed in the background without asking
QUICK_VERIFY_MAX_BYTES = 64 * 1024 * 1024
EMIT_SECONDS = 0.25
SPEED_WINDOW_SECONDS = 5.0

i18n.register({
    "models.not_found": {"en": "This model is not in the catalog.", "de": "Dieses Modell steht nicht im Katalog."},
    "models.retired": {
        "en": "{name} is no longer used by Studio and cannot be downloaded. You can move it to the Trash.",
        "de": "{name} wird von Studio nicht mehr genutzt und lässt sich nicht laden. Du kannst es in den Papierkorb legen.",
    },
    "models.unsupported": {
        "en": "{name} does not run on this computer ({platform}).",
        "de": "{name} läuft nicht auf diesem Computer ({platform}).",
    },
    "models.license_required": {
        "en": "Please read and accept the license of {name} first: {license}.",
        "de": "Bitte zuerst die Lizenz von {name} lesen und annehmen: {license}.",
    },
    "models.drive_missing": {
        "en": "The drive with the models is not connected ({path}). Connect it and try again.",
        "de": "Die Platte mit den Modellen ist nicht verbunden ({path}). Verbinde sie und versuch es noch einmal.",
    },
    "models.disk_full": {
        "en": "Not enough free space: {need} needed, {free} free.",
        "de": "Nicht genug freier Speicher: {need} nötig, {free} frei.",
    },
    "models.job_running": {
        "en": "{name} is being downloaded or checked right now.",
        "de": "{name} wird gerade geladen oder geprüft.",
    },
    "models.not_installed": {"en": "{name} is not installed yet.", "de": "{name} ist noch nicht installiert."},
    "models.files_changed": {
        "en": "The files of {name} changed or were never checked. Check them on the Models page first.",
        "de": "Die Dateien von {name} haben sich geändert oder wurden nie geprüft. Prüfe sie zuerst auf der Seite Modelle.",
    },
    "models.not_chat": {"en": "{name} cannot be the chat model.", "de": "{name} kann nicht das Chatmodell sein."},
    "models.invalid_files": {
        "en": "Studio cannot read the files of {name}, so it cannot be used.",
        "de": "Studio kann die Dateien von {name} nicht lesen, deshalb lässt es sich nicht nutzen.",
    },
    "models.role_unknown": {
        "en": "This model cannot be chosen for this task.",
        "de": "Dieses Modell lässt sich für diese Aufgabe nicht wählen.",
    },
    "models.engine_not_approved": {
        "en": "{name} is approved, but the engine it needs is not. Ask the person who manages Studio to approve {engine} as well.",
        "de": "{name} ist freigegeben, aber die Engine dafür nicht. Bitte die Person, die Studio verwaltet, auch {engine} freizugeben.",
    },
    "models.remove_files_first": {
        "en": "Files of {name} are still on the drive. Move them to the Trash first.",
        "de": "Von {name} liegen noch Dateien auf der Platte. Leg sie zuerst in den Papierkorb.",
    },
    "models.not_community": {
        "en": "Only models you added from Hugging Face can be removed from the list.",
        "de": "Nur Modelle, die du von Hugging Face hinzugefügt hast, lassen sich aus der Liste nehmen.",
    },
    "models.not_image": {
        "en": "{name} cannot be chosen as the image model.",
        "de": "{name} lässt sich nicht als Bildmodell wählen.",
    },
    "models.in_studio_trash": {
        "en": "{name} was moved to {path}. Studio never deletes files: delete that folder yourself to free the space.",
        "de": "{name} wurde nach {path} verschoben. Studio löscht nie Dateien: lösche diesen Ordner selbst, um den Platz freizugeben.",
    },
    "models.in_recycle_bin": {
        "en": "{name} was moved to the Recycle Bin.",
        "de": "{name} wurde in den Papierkorb verschoben.",
    },
    "models.engine_missing": {
        "en": "{name} needs the llama.cpp engine. Install it first.",
        "de": "{name} braucht die llama.cpp-Engine. Bitte zuerst installieren.",
    },
    "models.active_model": {
        "en": "The chat uses {name}. Choose another chat model first.",
        "de": "Der Chat benutzt {name}. Wähle zuerst ein anderes Chatmodell.",
    },
    "models.in_use": {
        "en": "{name} is in use right now. Try again when it is done.",
        "de": "{name} wird gerade benutzt. Bitte danach noch einmal versuchen.",
    },
    "models.nothing_installed": {"en": "{name} is not installed.", "de": "{name} ist nicht installiert."},
    "models.no_job": {"en": "There is no download of {name} to {action}.", "de": "Es gibt keinen Download von {name} zum {action}."},
    "models.action.pause": {"en": "pause", "de": "Pausieren"},
    "models.action.cancel": {"en": "cancel", "de": "Abbrechen"},
    "models.trash_failed": {
        "en": "{name} could not be moved to the Trash: {error}",
        "de": "{name} ließ sich nicht in den Papierkorb legen: {error}",
    },
    "models.error.checksum": {
        "en": "The downloaded file {file} is not the one the catalog expects (its checksum differs), so Studio threw it away. Try again later.",
        "de": "Die geladene Datei {file} ist nicht die, die im Katalog steht (ihre Prüfsumme weicht ab). Studio hat sie verworfen. Versuch es später noch einmal.",
    },
    "models.error.network": {
        "en": "The connection was lost. Resume the download to continue where it stopped.",
        "de": "Die Verbindung ist abgebrochen. Mit „Fortsetzen“ geht es an derselben Stelle weiter.",
    },
    "models.error.http": {
        "en": "The download server answered with error {status}.",
        "de": "Der Download-Server hat mit Fehler {status} geantwortet.",
    },
    "models.error.host_not_allowed": {
        "en": "The download tried to use an address outside the catalog and was stopped.",
        "de": "Der Download wollte eine Adresse außerhalb des Katalogs nutzen und wurde gestoppt.",
    },
    "models.error.disk_full": {
        "en": "The drive is full. Free up some space and continue the download.",
        "de": "Das Laufwerk ist voll. Schaff etwas Platz und setz den Download dann fort.",
    },
    "models.error.not_writable": {
        "en": "Studio cannot write to the models folder. Check that the drive is not write-protected and that you may change the folder, then try again.",
        "de": "Studio kann nicht in den Modellordner schreiben. Prüfe, ob das Laufwerk schreibgeschützt ist und ob du den Ordner ändern darfst, und versuche es dann noch einmal.",
    },
    "models.error.drive_error": {
        "en": "The drive with the models reports an error. Check its connection and test the drive, then try again.",
        "de": "Das Laufwerk mit den Modellen meldet einen Fehler. Prüfe die Verbindung und teste das Laufwerk, dann versuche es noch einmal.",
    },
    "models.error.unsafe_archive": {
        "en": "The engine archive contains unsafe paths and was not unpacked.",
        "de": "Das Engine-Archiv enthält unsichere Pfade und wurde nicht entpackt.",
    },
    "models.error.verify_failed": {
        "en": "{count} file(s) do not match the catalog: {files}. Download the model again.",
        "de": "{count} Datei(en) passen nicht zum Katalog: {files}. Das Modell bitte neu laden.",
    },
    "models.error.internal": {
        "en": "The download failed: {error}",
        "de": "Der Download ist fehlgeschlagen: {error}",
    },
})
for _code in ("redirect_not_allowed", "too_many_redirects", "bad_redirect"):
    i18n.register({f"models.error.{_code}": {
        "en": i18n.msg("models.error.host_not_allowed", "en"),
        "de": i18n.msg("models.error.host_not_allowed", "de"),
    }})
i18n.register({"models.error.too_large": {
    "en": "The server sent more data than the catalog lists for {file}; the download was stopped.",
    "de": "Der Server hat für {file} mehr Daten geschickt als im Katalog steht; der Download wurde gestoppt.",
}})


class ModelError(Exception):
    """API error with a stable `code` (for the UI) and a translated `detail`."""

    def __init__(self, status: int, code: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra


def fmt_bytes(n: int | None, lang: str | None = None) -> str:
    if n is None:
        return "?"
    if n >= 1e9:
        return f"{i18n.fmt_decimal(n / 1e9, 1, lang)} GB"
    return f"{i18n.fmt_decimal(n / 1e6, 0, lang)} MB"


def error_view(exc: DownloadError) -> dict[str, Any]:
    key = f"models.error.{exc.code}"
    values = {k: v for k, v in exc.info.items() if isinstance(v, (str, int))}
    if i18n.has(key):
        text = msg(key, **values)
    else:
        text = msg("models.error.internal", error=str(exc) or exc.code)
    return {"code": exc.code, "message": text, **values}


def local_platform() -> str:
    """Cheap platform key without probing the GPU (for startup)."""
    os_name = {"darwin": "macos", "linux": "linux", "windows": "windows"}.get(_platform.system().lower(), _platform.system().lower())
    machine = _platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64" if machine in ("x86_64", "amd64") else machine
    return f"{os_name}-{arch}"


def dirs_for(settings: Settings) -> Dirs:
    return Dirs(models_dir=settings.models_dir, engine_root=settings.engine_root,
                engine_models_dir=settings.engine_models_dir)


# ---- state file ---------------------------------------------------------------------
class ModelState:
    """`data/models.json`: licenses, active model, verified files, paused downloads."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        raw = read_json(path, None)
        data = raw if isinstance(raw, dict) else {}
        self.probes = _dict(data.get("probes"))
        self.licenses: dict[str, dict[str, Any]] = _dict(data.get("licenses"))
        self.active: dict[str, Any] = _dict(data.get("active"))
        self.verified: dict[str, dict[str, Any]] = {
            platform_support.stored_key(k): v for k, v in _dict(data.get("verified")).items()
        }
        self.jobs: dict[str, dict[str, Any]] = _dict(data.get("jobs"))
        self.onboarding_done = bool(data.get("onboarding_done"))

    def save(self) -> None:
        with self._lock:
            data = {
                "version": STATE_VERSION,
                "licenses": self.licenses,
                "probes": self.probes,
                "active": self.active,
                "onboarding_done": self.onboarding_done,
                "jobs": dict(self.jobs),
                "verified": dict(self.verified),  # copies: a check in another thread adds records meanwhile
            }
            try:
                write_json(self.path, data)
            except OSError:
                log.exception("Model state could not be saved")

    def hub_ready(self, e: Entry, dirs: Dirs, settings: Settings) -> bool:
        if not e.id.startswith("hf-"):
            return True
        if not self.license_accepted(e) or dirs.install_dir(e).is_symlink():
            return False
        for part in e.files:
            path = dirs.target(e, part)
            rec = self.verified.get(platform_support.path_key(path, settings.home))
            try:
                st = path.stat()
            except OSError:
                return False
            if (path.is_symlink() or not isinstance(rec, dict) or rec.get("size") != st.st_size
                    or rec.get("mtime_ns") != st.st_mtime_ns or rec.get("sha256") != part.sha256):
                return False
        return True

    def license_accepted(self, e: Entry) -> bool:
        rec = self.licenses.get(e.id)
        return isinstance(rec, dict) and rec.get("license") == e.license.get("id")


def _dict(value: Any) -> dict:
    return dict(value) if isinstance(value, dict) else {}


# ---- the chat model at startup ----------------------------------------------------------
def chat_choice(settings: Settings, cat: Catalog | None = None, state: ModelState | None = None,
                platform: str | None = None) -> dict[str, Any]:
    """Which chat model Studio starts with: {"entry", "path", "source"}.

    source: "env" (STUDIO_MODEL_DIR), "setting" (chosen in the model manager),
    "default" (the default folder is there), "auto" (the best installed chat model),
    "none" (nothing installed; the default path, which reports "missing" on load).
    """
    try:
        cat = cat or hub.combined(settings)
    except catalog_mod.CatalogError:
        log.exception("Model catalog is broken")
        return {"entry": None, "path": settings.model_dir, "source": "env" if os.environ.get("STUDIO_MODEL_DIR") else "default"}
    dirs = dirs_for(settings)
    platform = platform or local_platform()

    def by_path(path: Path) -> Entry | None:
        for e in cat.entries:
            if "chat" in e.roles and dirs.install_dir(e) == path:
                return e
        return None

    if os.environ.get("STUDIO_MODEL_DIR"):
        return {"entry": by_path(settings.model_dir), "path": settings.model_dir, "source": "env"}
    state = state or ModelState(settings.data_path("model_state"))
    def eligible(e):
        if install_state(e, dirs)[0] != "complete":
            return False
        return state.hub_ready(e, dirs, settings)

    chosen = cat.get(str(state.active.get("chat") or ""))
    if (chosen is not None and "chat" in chosen.roles and chosen.supports(platform)
            and not compatibility.unsupported_architecture(chosen)):
        if eligible(chosen):
            return {"entry": chosen, "path": dirs.install_dir(chosen), "source": "setting"}
    default = {"entry": by_path(settings.model_dir), "path": settings.model_dir, "source": "default"}
    exists = settings.model_dir.exists()
    if exists and (default["entry"] is None or eligible(default["entry"])):
        return default
    installed = [e for e in cat.entries if "chat" in e.roles and e.supports(platform)
                 and not e.id.startswith("hf-") and eligible(e)]
    if installed:
        preferred = "mlx" if platform == "macos-arm64" else "llamacpp"
        installed.sort(key=lambda e: (e.backend == preferred, e.role == "chat", e.runtime_bytes), reverse=True)
        best = installed[0]
        return {"entry": best, "path": dirs.install_dir(best), "source": "auto"}
    if exists:  # incomplete (a canceled download), but there is no other model
        return default
    return {"entry": None, "path": settings.model_dir, "source": "none"}


def initial_chat_backend(settings: Settings):
    """The chat backend Studio starts with (see `chat_choice`)."""
    from .llm_backends import create_llm_backend

    choice = chat_choice(settings)
    entry = choice["entry"]
    if entry is None:
        name = choice["path"].name if choice["source"] == "env" else None
        return create_llm_backend(settings, model_path=choice["path"], display_name=name)
    return create_llm_backend(settings, model_path=choice["path"], model_format=entry.format, display_name=entry.name)


# ---- jobs ------------------------------------------------------------------------------
@dataclass
class Job:
    entry: Entry
    kind: str  # "download" | "verify"
    state: str = "queued"  # queued | running | paused | failed | done | canceled
    control: Control = field(default_factory=Control)
    progress: Progress | None = None
    error: dict[str, Any] | None = None
    started_at: str | None = None
    finished_at: str | None = None
    result: Any = None
    importing: bool = False  # a file arrives from the browser: it can be canceled, not paused
    _samples: deque = field(default_factory=lambda: deque(maxlen=64))
    _last_emit: float = 0.0

    def speed(self) -> float | None:
        if len(self._samples) < 2:
            return None
        (t0, b0), (t1, b1) = self._samples[0], self._samples[-1]
        if t1 - t0 < 0.5:
            return None
        return max(0.0, (b1 - b0) / (t1 - t0))

    def sample(self, now: float) -> None:
        if self.progress is None:
            return
        if self.kind == "download" and self.progress.phase != "download":
            self._samples.clear()  # reading what is already here says nothing about the network
            return
        if self._samples and now - self._samples[-1][0] < 0.2:
            return
        self._samples.append((now, self.progress.done))
        while self._samples and now - self._samples[0][0] > SPEED_WINDOW_SECONDS and len(self._samples) > 2:
            self._samples.popleft()

    def view(self) -> dict[str, Any]:
        p = self.progress
        total = p.total if p else self.entry.size
        done = p.done if p else 0
        speed = self.speed() if self.state == "running" else None
        eta = None
        if speed and p and p.phase == "download" and total > done:
            eta = round((total - done) / speed)
        return {
            "kind": self.kind,
            "state": self.state,
            "phase": p.phase if p else None,
            "file": p.file if p else None,
            "bytes_done": done,
            "bytes_total": total,
            "progress": round(done / total, 4) if total else None,
            "speed_bps": round(speed) if speed else None,
            "eta_seconds": eta,
            "error": self.error,
            "importing": self.importing,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


# ---- manager -----------------------------------------------------------------------------
class ModelManager:
    """Owns the download queue (one transfer at a time) and the model state."""

    def __init__(
        self,
        settings: Settings,
        *,
        studio: Any = None,
        cat: Catalog | None = None,
        detect: Callable[[], hardware.Hardware] = hardware.detect,
        client_factory: Callable[[], Any] = make_client,
        publish: Callable[[str, Any], None] | None = None,
        on_status: Callable[[], None] | None = None,
        retry_delays: tuple[float, ...] | None = None,
    ) -> None:
        self.settings = settings
        self.studio = studio
        self.cat = cat or hub.combined(settings)
        # Ids in hub-models.json that do not fit this version of Studio
        self.unusable: list[str] = hub.unfit(settings) if cat is None else []
        self.detect = detect
        self.client_factory = client_factory
        self.publish = publish or (lambda *_: None)
        self.on_status = on_status or (lambda: None)
        self.retry_delays = retry_delays
        self.dirs = dirs_for(settings)
        self.state = ModelState(settings.data_path("model_state"))
        self.jobs: dict[str, Job] = {}
        self.queue: deque[str] = deque()
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._current: Job | None = None
        self._lock = threading.Lock()
        self._needs_setup: bool | None = None
        self._chat_installed = False  # found out together with `_needs_setup`
        self._quick_verified = False
        self._uses: Counter[str] = Counter()  # entries a running task reads (see `using`)
        self._probes: deque[Entry] = deque()
        self._probing: Entry | None = None
        self._probe_task: asyncio.Task | None = None
        choice = chat_choice(settings, self.cat, self.state)
        self.active_chat: str | None = choice["entry"].id if choice["entry"] else None
        self.active_source: str = choice["source"]
        # Downloads interrupted by a restart wait for the person: never resume by themselves
        changed = False
        for eid, rec in list(self.state.jobs.items()):
            entry = self.cat.get(eid)
            if entry is None or entry.retired or not isinstance(rec, dict):
                # retired: never downloaded again (its files on disk stay removable)
                self.state.jobs.pop(eid, None)
                changed = True
                continue
            if rec.get("state") in ("queued", "running"):
                rec["state"] = "paused"
                changed = True
            job = Job(entry=self.cat.get(eid), kind="download", state=rec.get("state", "paused"),
                      error=rec.get("error") if isinstance(rec.get("error"), dict) else None)
            self.jobs[eid] = job
        if changed:
            self.state.save()

    # ---- helpers ----------------------------------------------------------------------------
    @property
    def hw(self) -> hardware.Hardware:
        return self.detect()

    @property
    def platform(self) -> str:
        try:
            return catalog_mod.platform_key(self.hw)
        except Exception:  # noqa: BLE001
            return local_platform()

    def entry(self, eid: str) -> Entry:
        e = self.cat.get(eid)
        if e is None:
            raise ModelError(404, "not_found", msg("models.not_found"))
        return e

    def key(self, path: Path) -> str:
        """Key in `verified`: relative to the Studio folder with "/" on every OS."""
        return platform_support.path_key(path, self.settings.home)

    def is_verified(self, e: Entry, f: CatalogFile, path: Path) -> bool:
        """Known to match the catalog: own record or the integrity manifest (same size and time)."""
        try:
            st = path.stat()
        except OSError:
            return False
        key = self.key(path)
        manifest = getattr(self.studio, "manifest", None)
        entry = manifest.entries.get(key) if manifest is not None else None
        if isinstance(entry, dict) and entry.get("mismatch"):
            return False  # a check found other content: size and time of the own record can still fit
        rec = self.state.verified.get(key)
        if isinstance(rec, dict) and rec.get("sha256") == f.sha256 and rec.get("size") == st.st_size \
                and rec.get("mtime_ns") == st.st_mtime_ns:
            return True
        engine = getattr(self.studio, "engine", None)
        if f.executable and engine is not None and getattr(engine, "_binary_sha256", None) == f.sha256:
            # The image engine hashed its own binary at start (engine.binary_integrity)
            try:
                if Path(engine.binary).resolve() == path.resolve():
                    return True
            except (OSError, AttributeError):
                pass
        return bool(isinstance(entry, dict) and entry.get("sha256") == f.sha256 and entry.get("size") == st.st_size
                    and entry.get("mtime_ns") == st.st_mtime_ns)

    def record_verified(self, path: Path, sha256: str) -> None:
        try:
            st = path.stat()
        except OSError:
            return
        with self._lock:
            self.state.verified[self.key(path)] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
                                                   "sha256": sha256, "at": now_iso()}
        manifest = getattr(self.studio, "manifest", None)
        if manifest is not None and hasattr(manifest, "record"):
            try:
                manifest.record(path, sha256)
            except Exception:  # noqa: BLE001
                log.exception("Integrity manifest not updated for %s", path)

    def entry_verified(self, e: Entry) -> bool:
        if e.id.startswith("hf-") and (self.dirs.install_dir(e).is_symlink() or any(
                self.dirs.target(e, part).is_symlink() for part in e.files)):
            return False
        if e.is_archive:
            return isinstance(self.state.verified.get(f"entry:{e.id}"), dict)
        for f in e.files:
            if not self.is_verified(e, f, self.dirs.target(e, f)):
                return False
        return True

    def install(self, e: Entry) -> tuple[str, list[dict[str, Any]]]:
        return install_state(e, self.dirs)

    # ---- views ------------------------------------------------------------------------------
    def entry_view(self, e: Entry, hw: hardware.Hardware | None = None, lang: str | None = None,
                   recommended: set[str] | None = None) -> dict[str, Any]:
        hw = hw or self.hw
        plat = catalog_mod.platform_key(hw)
        install, files = self.install(e)
        verified = install == "complete" and self.entry_verified(e)
        for item, f in zip(files, e.files):
            item["verified"] = item["state"] == "complete" and (
                verified or (not f.unpack and self.is_verified(e, f, self.dirs.target(e, f))))
        job = self.jobs.get(e.id)
        job_view = job.view() if job and job.state not in ("done", "canceled") else None
        if job_view is not None and job.progress is None:
            job_view.update(self._disk_progress(files))
        needs = []
        for req in e.requires:
            eng = catalog_mod.engine_for(self.cat, req, hw)
            if eng is not None:
                needs.append({"id": eng.id, "installed": self.install(eng)[0] == "complete"})
        lic = dict(e.license)
        rec = self.state.licenses.get(e.id) if self.state.license_accepted(e) else None
        lic.update({"accepted": rec is not None, "accepted_at": rec.get("accepted_at") if rec else None})
        return {
            "id": e.id,
            # An unpacked archive has no file left whose checksum the catalog knows
            "checkable": not e.is_archive,
            "name": e.name,
            "variant": e.variant_text(lang or i18n.current_lang()),
            "role": e.role,
            "roles": list(e.roles),
            "format": e.format,
            "backend": e.backend,
            "bundle": e.bundle,
            "required": e.required,
            "vision": e.vision,
            "description": e.describe(lang or i18n.current_lang()),
            "license": lic,
            "size_bytes": e.size,
            # what a download still loads; `missing_bytes` adds the room for unpacking (only for the space check)
            "remaining_bytes": remaining_bytes(e, self.dirs) if install != "complete" else 0,
            "missing_bytes": missing_bytes(e, self.dirs) if install != "complete" else 0,
            "min_ram_gb": e.min_ram_gb,
            "recommended_ram_gb": e.recommended_ram_gb,
            "platforms": list(e.platforms),
            "supported": e.supports(plat),
            "render_target": ("Wan-2.2-TI2V-5B-Q8P" if e.id == "wan-2.2-ti2v-5b" else
                              e.id if e.id in ("realesrgan", "wav2lip-96") or e.role in ("control", "lora") or e.raw.get("workspace_profile")
                              or e.backend == "sdcpp" and e.role in ("image", "video", "upscale") else None),
            # stable-diffusion.cpp: this image model can follow an instruction about a picture
            "edits": bool(e.sdcpp and (e.sdcpp.get("capabilities") or {}).get("edit")),
            "compatibility": compatibility.report(self, e, hw, install, verified),
            "fit": (fit := catalog_mod.entry_fit(e, hw)),
            # how long one picture or clip takes without a graphics card
            "guide_seconds": e.guide_seconds("cpu") if (fit or {}).get("fit") == "cpu" else None,
            "recommended": e.id in (recommended or set()),
            "requires": needs,
            "install": install,
            "verified": verified,
            "state": self._state_name(install, verified, job),
            "job": job_view,
            "active": e.id == self.active_chat or (
                e.role == "dictation" and getattr(getattr(getattr(self.studio, "diktat", None), "backend", None),
                                                  "model_dir", None) == self.dirs.install_dir(e)
            ) or (e.role == "embedding" and getattr(getattr(getattr(self.studio, "einbettung", None),
                    "backend", None), "model_dir", None) == self.dirs.install_dir(e)
            ) or (e.role == "image" and e.backend == "sdcpp"
                                                   and e.id == self.active_image()),
            "files": files,
            "path": self.key(self.dirs.install_dir(e)),
            # The full folder, so that a person finds the files on disk
            "folder": str(self.dirs.install_dir(e)),
            "source": e.source,
            # no longer used (catalog `retired`): listed only while on disk, can only be removed
            "retired": e.retired,
            "can_import": bool(not e.retired and not e.is_engine and not e.is_archive and e.root == "models"
                               and compatibility.adapter(e) and not compatibility.unsupported_architecture(e)
                               and not any(p.unpack for p in e.files)),
        }

    @staticmethod
    def _disk_progress(files: list[dict[str, Any]]) -> dict[str, Any]:
        """Progress of a paused download (after a restart) from what is on disk."""
        done = sum(int(f.get("present_bytes") or 0) for f in files)
        total = sum(int(f.get("size") or 0) for f in files)
        return {"bytes_done": done, "bytes_total": total, "progress": round(done / total, 4) if total else None}

    @staticmethod
    def _state_name(install: str, verified: bool, job: Job | None) -> str:
        if job is not None:
            if job.state == "running":
                phase = job.progress.phase if job.progress else "download"
                return {"download": "downloading", "check": "verifying", "verify": "verifying",
                        "unpack": "installing"}.get(phase, "downloading")
            if job.state in ("queued", "paused", "failed"):
                return job.state
        if install == "complete":
            return "installed"
        return "partial" if install == "partial" else "not_installed"

    def list_view(self, all_platforms: bool = False, lang: str | None = None) -> dict[str, Any]:
        if not self._quick_verified:
            self._quick_verified = True
            self.quick_verify()
        hw = self.hw
        plat = catalog_mod.platform_key(hw)
        rec = catalog_mod.recommend(self.cat, hw, "recommended")
        entries = [e for e in self.cat.entries if (all_platforms or e.supports(plat))
                   and not (e.retired and self.install(e)[0] == "missing")]
        return {
            "catalog": {"schema": self.cat.schema, "updated": self.cat.updated, "hosts": list(self.cat.hosts)},
            "platform": plat,
            "backend": hardware.recommended_backend(hw),
            "active": self.active_view(),
            # Saved community models this version cannot use: shown so they can be taken off the list
            "unusable": self.unusable,
            # Files of community models that lost their place in the list (it was damaged)
            "unlisted": [{"id": uid, "size_bytes": sum(folder_size(p) if p.is_dir() else p.stat().st_size
                                                       for p in self._community_files(uid))}
                         for uid in hub.unlisted(self.settings, self.cat)],
            "disk_free_bytes": disk_free(self.settings.models_dir),
            "models": [self.entry_view(e, hw, lang, set(rec.ids)) for e in entries],
        }

    def active_view(self) -> dict[str, Any]:
        llm = getattr(self.studio, "llm", None)
        return {
            "chat": self.active_chat,
            "source": self.active_source,
            "backend": getattr(llm, "backend_id", None),
            "image": self.active_image(),
        }

    def status_view(self) -> dict[str, Any]:
        """Compact block for /api/status (the Mac app and the status bar use it)."""
        downloads = []
        for eid, job in self.jobs.items():
            if job.state in ("queued", "running", "paused", "failed"):
                v = job.view()
                if job.progress is None:
                    v.update(self._disk_progress(self.install(job.entry)[1]))
                downloads.append({"id": eid, "name": job.entry.name, "kind": job.kind, "state": job.state,
                                  "progress": v["progress"], "bytes_done": v["bytes_done"],
                                  "bytes_total": v["bytes_total"], "speed_bps": v["speed_bps"],
                                  "eta_seconds": v["eta_seconds"]})
        return {
            "active_chat": self.active_chat,
            "downloads": downloads,
            "network": bool(REMOTES) or any(j.state == "running" and j.kind == "download" for j in self.jobs.values()),
            "needs_setup": self.needs_setup(),
            "choose_chat": self._choose_chat(),
            # Path of the own models folder while its drive is not connected, else null
            "drive_missing": str(self.settings.models_dir) if self.settings.models_missing else None,
        }

    def needs_setup(self, refresh: bool = False) -> bool:
        """No chat model installed at all (the first-run onboarding shows then)."""
        if self.settings.models_missing:
            return False  # the models are only out of reach: do not offer to download them again
        if self._needs_setup is None or refresh:
            plat = local_platform()
            self._chat_installed = any(
                "chat" in e.roles and e.supports(plat) and self.install(e)[0] == "complete" for e in self.cat.entries)
            self._needs_setup = not self._chat_installed and not self.settings.model_dir.exists()
        return self._needs_setup

    def _choose_chat(self) -> bool:
        """A chat model is installed, but not the active one: the person has to choose it (community
        models are never picked automatically, a canceled download can leave half of the default one)."""
        if self.settings.models_missing or self.needs_setup() or not self._chat_installed or self.active_source == "env":
            return False
        active = self.cat.get(self.active_chat or "")
        if active is None:
            return self.active_source == "none"  # else the default folder holds a model of the person's own
        return self.install(active)[0] != "complete"

    def recommendations(self, lang: str | None = None) -> dict[str, Any]:
        hw = self.hw
        plat = catalog_mod.platform_key(hw)
        free = disk_free(self.settings.models_dir)

        def preset(name: str, extras: bool = True) -> dict[str, Any]:
            sel = catalog_mod.recommend(self.cat, hw, name, extras=extras)
            missing = sum(missing_bytes(e, self.dirs) for e in sel.entries)
            return {
                "ids": sel.ids,
                "chat": sel.chat,
                "image": sel.image,
                "extras": sel.extras,
                "engines": sel.engines,
                "download_bytes": sel.size,
                "remaining_bytes": sum(remaining_bytes(e, self.dirs) for e in sel.entries),
                "missing_bytes": missing,
                "fits_disk": free is None or missing + DISK_MARGIN_BYTES <= free,
                "licenses": [e.id for e in sel.entries if e.license.get("requires_acceptance")
                             and not self.state.license_accepted(e)],
            }

        rec = preset("recommended")

        def option(e: Entry) -> dict[str, Any]:
            fit = catalog_mod.entry_fit(e, hw) or {}
            return {"id": e.id, "name": e.name, "variant": e.variant_text(lang or i18n.current_lang()), "backend": e.backend,
                    "size_bytes": e.size, "fit": fit.get("fit"), "reason": fit.get("reason"),
                    "recommended": e.id in rec["ids"], "installed": self.install(e)[0] == "complete",
                    "vision": e.vision, "description": e.describe(lang or i18n.current_lang())}

        supported = [e for e in self.cat.entries if e.offered(plat)]
        return {
            "platform": plat,
            "hardware": {
                "os": hw.os, "arch": hw.arch, "ram_bytes": hw.ram_bytes, "apple_silicon": hw.apple_silicon,
                "gpus": [{"name": g.name, "vendor": g.vendor, "vram_bytes": g.vram_bytes} for g in hw.gpus],
                "budget": hardware.memory_budget(hw).as_dict(),
            },
            "backend": hardware.recommended_backend(hw),
            "disk_free_bytes": free,
            "needs_setup": self.needs_setup(refresh=True),
            "onboarding_done": self.state.onboarding_done,
            "presets": {"recommended": rec, "without_extras": preset("recommended", extras=False),
                        "minimal": preset("minimal")},
            "chat": [option(e) for e in supported if "chat" in e.roles],
            "image": [option(e) for e in supported if e.role == "image" and not e.raw.get("workspace_profile")],
            "extras": [option(e) for e in supported if e.role in catalog_mod.EXTRA_ROLES],
        }

    # ---- events --------------------------------------------------------------------------------
    def _emit(self, e: Entry, status: bool = False) -> None:
        job = self.jobs.get(e.id)
        install, files = self.install(e)
        verified = install == "complete" and self.entry_verified(e)
        job_view = job.view() if job and job.state not in ("done", "canceled") else None
        if job_view is not None and job.progress is None:
            job_view.update(self._disk_progress(files))
        self.publish("models", {
            "id": e.id,
            "state": self._state_name(install, verified, job),
            "install": install,
            "verified": verified,
            "job": job_view,
        })
        if status:
            self.on_status()

    def _progress(self, job: Job) -> None:
        """Called from the worker thread for every chunk: throttled into the event loop."""
        now = time.monotonic()
        job.sample(now)
        if now - job._last_emit < EMIT_SECONDS or self._loop is None:
            return
        job._last_emit = now
        self._loop.call_soon_threadsafe(self._emit, job.entry)

    def _persist_job(self, job: Job) -> None:
        if job.state in ("paused", "failed") and job.kind == "download":
            self.state.jobs[job.entry.id] = {"state": job.state, "error": job.error, "at": now_iso()}
        else:
            self.state.jobs.pop(job.entry.id, None)
        self.state.save()

    # ---- actions -------------------------------------------------------------------------------
    def accept_license(self, eid: str, accepted: bool = True) -> dict[str, Any]:
        e = self.entry(eid)
        if accepted:
            self.state.licenses[e.id] = {"license": e.license.get("id"), "accepted_at": now_iso()}
        else:
            self.state.licenses.pop(e.id, None)
        self.state.save()
        self._emit(e)
        return self.entry_view(e)

    def _check_supported(self, e: Entry, hw: hardware.Hardware) -> None:
        plat = catalog_mod.platform_key(hw)
        if not e.supports(plat) or (catalog_mod.entry_fit(e, hw) or {}).get("fit") == "unsupported":
            raise ModelError(422, "unsupported", msg("models.unsupported", name=e.name, platform=plat))

    def _check_license(self, e: Entry) -> None:
        if e.license.get("requires_acceptance") and not self.state.license_accepted(e):
            raise ModelError(409, "license_required",
                             msg("models.license_required", name=e.name, license=e.license.get("name", "")),
                             license=e.license)

    def _check_disk(self, entries: list[Entry]) -> None:
        if self.settings.models_missing and any(e.root == "models" for e in entries):
            # The empty folder of a missing drive lies on the internal disk: write nothing into it
            raise ModelError(409, "drive_missing", msg("models.drive_missing", path=self.settings.models_dir))
        by_device: dict[Any, tuple[Path, int]] = {}
        for e in entries:
            root = e.root_dir(self.dirs.models_dir, self.dirs.engine_root)
            probe = root
            while not probe.exists() and probe != probe.parent:
                probe = probe.parent
            try:
                dev = probe.stat().st_dev
            except OSError:
                dev = str(probe)
            path, need = by_device.get(dev, (root, 0))
            by_device[dev] = (path, need + missing_bytes(e, self.dirs))
        for path, need in by_device.values():
            free = disk_free(path)
            if free is not None and need + DISK_MARGIN_BYTES > free:
                raise ModelError(507, "disk_full", msg("models.disk_full", need=fmt_bytes(need + DISK_MARGIN_BYTES),
                                                       free=fmt_bytes(free)),
                                 needed_bytes=need + DISK_MARGIN_BYTES, free_bytes=free)

    def download(self, eid: str, accept_license: bool = False) -> dict[str, Any]:
        """Queue a download (and the engines it needs). Only ever called by a click."""
        from . import enterprise

        e = self.entry(eid)
        if e.retired:
            raise ModelError(410, "retired", msg("models.retired", name=e.name))
        hw = self.hw
        self._check_supported(e, hw)
        if not e.is_engine and (not compatibility.adapter(e) or compatibility.unsupported_architecture(e)):
            raise ModelError(422, "unsupported", msg("models.unsupported", name=e.name, platform=self.platform))
        if accept_license and e.license.get("requires_acceptance") and not self.state.license_accepted(e):
            self.accept_license(e.id, True)
        self._check_license(e)
        todo: list[Entry] = []
        for req in e.requires:
            eng = catalog_mod.engine_for(self.cat, req, hw)
            if eng is None and enterprise.enabled():
                # The policy hides what is not approved: name the engine instead of "does not run here"
                eng = catalog_mod.engine_for(catalog_mod.load(all_entries=True), req, hw)
                if eng is not None:
                    raise ModelError(403, "enterprise", msg("models.engine_not_approved", name=e.name, engine=eng.id))
            if eng is None:
                raise ModelError(422, "unsupported", msg("models.unsupported", name=e.name, platform=catalog_mod.platform_key(hw)))
            if self.install(eng)[0] != "complete":
                self._check_license(eng)
                todo.append(eng)
        job = self.jobs.get(e.id)
        if job is not None and job.state in ("queued", "running"):
            if job.kind == "download":
                return {"queued": [], "model": self.entry_view(e, hw)}
            raise ModelError(409, "job_running", msg("models.job_running", name=e.name))
        if not (self.install(e)[0] == "complete" and self.entry_verified(e)):
            todo.append(e)
        todo = [t for t in todo if not (self.jobs.get(t.id) and self.jobs[t.id].state in ("queued", "running"))]
        if todo:
            self._check_disk(todo)
        queued = []
        if enterprise.enabled():
            if e.id not in enterprise.downloads():
                raise ModelError(403, "enterprise", msg(enterprise.denied()))
            blocked = next((t for t in todo if t.id not in enterprise.downloads()), None)
            if blocked is not None:
                raise ModelError(403, "enterprise", msg("models.engine_not_approved", name=e.name, engine=blocked.id))
        for t in todo:
            self.jobs[t.id] = Job(entry=t, kind="download")
            self.queue.append(t.id)
            queued.append(t.id)
            self._persist_job(self.jobs[t.id])
            self._emit(t)
        self._kick()
        self.on_status()
        return {"queued": queued, "model": self.entry_view(e, hw)}

    def verify(self, eid: str) -> dict[str, Any]:
        e = self.entry(eid)
        job = self.jobs.get(e.id)
        if job is not None and job.state in ("queued", "running"):
            raise ModelError(409, "job_running", msg("models.job_running", name=e.name))
        if self.install(e)[0] == "missing":
            raise ModelError(409, "not_installed", msg("models.not_installed", name=e.name))
        self.jobs[e.id] = Job(entry=e, kind="verify")
        self.queue.append(e.id)
        self._emit(e)
        self._kick()
        return self.entry_view(e)

    def pause(self, eid: str) -> dict[str, Any]:
        e = self.entry(eid)
        job = self.jobs.get(e.id)
        if job is None or job.importing or job.state not in ("queued", "running"):
            raise ModelError(409, "no_job", msg("models.no_job", name=e.name, action=msg("models.action.pause")))
        if job.state == "queued":
            self._dequeue(e.id)
            job.state = "paused" if job.kind == "download" else "canceled"
            self._persist_job(job)
            self._emit(e, status=True)
        else:
            job.control.stop("pause")
        return self.entry_view(e)

    def resume(self, eid: str) -> dict[str, Any]:
        return self.download(eid)

    def cancel(self, eid: str) -> dict[str, Any]:
        e = self.entry(eid)
        job = self.jobs.get(e.id)
        if job is not None and job.state == "running":
            job.control.stop("cancel")
            return self.entry_view(e)
        parts = [f for f in e.files if (self.dirs.target(e, f).with_name(self.dirs.target(e, f).name + ".part")).exists()]
        if job is None and not parts:
            raise ModelError(409, "no_job", msg("models.no_job", name=e.name, action=msg("models.action.cancel")))
        verify_only = job is not None and job.kind == "verify"
        if job is not None:
            self._dequeue(e.id)
            job.state = "canceled"
            self._persist_job(job)
            self.jobs.pop(e.id, None)
        if not verify_only:
            remove_parts(e, self.dirs)
        self._emit(e, status=True)
        return self.entry_view(e)

    def _dequeue(self, eid: str) -> None:
        try:
            while True:
                self.queue.remove(eid)
        except ValueError:
            pass

    # ---- in use? ---------------------------------------------------------------------------
    @contextmanager
    def using(self, e: Entry) -> Iterator[None]:
        """A task reads these files: they cannot go to the Trash meanwhile."""
        self._uses[e.id] += 1
        try:
            yield
        finally:
            self._uses[e.id] -= 1

    def only_chat(self, e: Entry) -> bool:
        """It answers in the chat, and no other installed model could take over."""
        return e.id == self.active_chat and not any(
            o.id != e.id and "chat" in o.roles and not o.retired and o.supports(self.platform)
            and self.install(o)[0] == "complete" for o in self.cat.entries)

    def _busy_reason(self, e: Entry) -> str | None:
        job = self.jobs.get(e.id)
        if job is not None and job.state in ("queued", "running"):
            return "job_running"
        if "chat" in e.roles and e.id == self.active_chat:
            if not self.only_chat(e):
                return "active_model"
            llm = getattr(self.studio, "llm", None)
            if getattr(llm, "loaded", False) or getattr(llm, "busy", False):
                return "in_use"
        if e.retired:
            return None  # never loaded by Studio (the service of its role uses another model)
        if self._uses[e.id]:
            return "in_use"
        s = self.studio
        if s is None:
            return None
        llm = getattr(s, "llm", None)
        if getattr(llm, "guest_id", None) == e.id and (llm.loaded or llm.busy):
            return "in_use"  # still loaded for the next workflow step, for some seconds
        folder = self.dirs.install_dir(e)
        for name in ROLE_SERVICES.get(e.role, ()):
            svc = getattr(s, name, None)
            # Several models can share a role: only the one the service uses is in use
            if (getattr(svc, "loaded", False) or getattr(svc, "busy", False)) \
                    and getattr(getattr(svc, "backend", None), "model_dir", folder) == folder:
                return "in_use"
        # Windows and Linux: a small chat model is also the helper, in a llama-server of its own
        helpers = self._gguf_helpers()
        if any(svc.loaded or svc.busy for svc in helpers if svc.backend.model_dir == folder):
            return "in_use"
        holder = getattr(getattr(s, "workbench", None), "holder", None)
        if holder is not None and getattr(holder, "label", None) == e.name:
            return "in_use"  # songs and singing hold the workbench under the name of their model
        if e.backend in ("drawthings", "sdcpp", "wav2lip") or e.role == "image":
            # Image and video models, upscalers and the image engines: busy while a render runs
            jobs = getattr(s, "jobs", None)
            if (holder is not None and getattr(holder, "kind", None) == "bild") or (jobs is not None and jobs.running()):
                return "in_use"
        if e.is_engine and e.backend == "llamacpp":
            if llm is not None and (llm.loaded or llm.busy) \
                    and (getattr(llm, "guest_id", None) or getattr(llm, "backend_id", None) == "llamacpp"):
                return "in_use"
            # The knowledge model runs its own llama-server (every OS)
            einbettung = getattr(s, "einbettung", None)
            if getattr(getattr(einbettung, "backend", None), "backend_id", None) == "llamacpp" \
                    and getattr(einbettung, "loaded", False):
                return "in_use"
            if any(svc.loaded or svc.busy for svc in helpers):
                return "in_use"
        return None

    async def remove(self, eid: str) -> dict[str, Any]:
        """`delete` for the only chat model too: it leaves the memory first, and Studio is without one afterwards."""
        e = self.entry(eid)
        llm = getattr(self.studio, "llm", None)
        last = "chat" in e.roles and self.only_chat(e)
        if last and llm is not None and llm.loaded and not llm.busy:
            await llm.unload_now()
        out = self.delete(eid)
        if last:
            if self.state.active.get("chat") == eid:
                self.state.active.pop("chat")
                self.state.save()
            await self._use_startup_chat()
            out["model"] = self.entry_view(e)
        return out

    def delete(self, eid: str) -> dict[str, Any]:
        """Move the entry's files to the Trash. A folder of its own goes as a whole."""
        e = self.entry(eid)
        reason = self._busy_reason(e)
        if reason == "job_running":
            raise ModelError(409, reason, msg("models.job_running", name=e.name))
        if reason == "active_model":
            raise ModelError(409, reason, msg("models.active_model", name=e.name))
        if reason == "in_use":
            raise ModelError(409, reason, msg("models.in_use", name=e.name))
        if e.backend == "mlx" and hasattr(getattr(self.studio, "llm", None), "expire_warm"):
            self.studio.llm.expire_warm()
        folder = self.dirs.install_dir(e)
        targets: list[Path]
        if e.is_archive:
            # An unpacked engine build: its folder plus archive leftovers in .downloads/
            targets = [folder] if folder.exists() else []
            for f in e.files:
                t = self.dirs.target(e, f)
                for p in (t, t.with_name(t.name + ".part")):
                    if p.exists():
                        targets.append(p)
        elif self.cat.sharing_folder(e) or e.root == "models" and folder == self.dirs.engine_models_dir:
            targets = []
            for f in e.files:
                t = self.dirs.target(e, f)
                for p in (t, t.with_name(t.name + ".part")):
                    if p.exists():
                        targets.append(p)
        else:
            targets = [folder] if folder.exists() else []
        if not targets:
            raise ModelError(409, "not_installed", msg("models.nothing_installed", name=e.name))
        served = [getattr(getattr(self.studio, n, None), "backend", None) for n in ROLE_SERVICES.get(e.role, ())]
        if not e.retired:  # a retired model is not what the service of its role uses
            self._detach(e)
        helpers = [svc for svc in self._gguf_helpers() if svc.backend.model_dir == folder]
        for svc in helpers:
            svc.backend = None
            svc._set("fehlt")
        trashed = []
        studio_trash: set[Path] = set()
        for p in targets:
            try:
                moved = move_to_trash(p)
                # Windows Recycle Bin: no path to show, a sentence instead
                trashed.append(str(moved) if moved is not None else msg("models.in_recycle_bin", name=p.name))
                if moved is not None and moved.parent.name == ".trash":
                    # A ".trash" folder next to the item (Windows for big files, or another
                    # volume): nobody empties it, so the space is not freed by itself
                    studio_trash.add(moved.parent)
            except OSError as exc:
                raise ModelError(500, "trash_failed", msg("models.trash_failed", name=e.name, error=str(exc))) from exc
        self._forget(targets)
        if hasattr(self.studio, "voices"):
            self.studio.voices.sweep()  # the unpacked copy of a voice goes with it
        self.state.verified.pop(f"entry:{e.id}", None)
        self.state.jobs.pop(e.id, None)
        self.jobs.pop(e.id, None)
        self.state.save()
        self._needs_setup = None
        if any(b is not None and getattr(b, "model_dir", None) == folder for b in served):
            self._attach_other(e)
        if helpers:
            self._use_gguf_helper()
        self._emit(e, status=True)
        notice = None
        if studio_trash:
            notice = msg("models.in_studio_trash", name=e.name, path=", ".join(sorted(str(d) for d in studio_trash)))
        return {"id": e.id, "trashed": trashed, "notice": notice, "model": self.entry_view(e)}

    def _forget(self, removed: list[Path]) -> None:
        """Drop the checksums and the manifest entries of these files and folders."""
        keys = [self.key(p) for p in removed]
        for known in list(self.state.verified):
            if any(known == k or known.startswith(k + "/") for k in keys):
                self.state.verified.pop(known, None)
        manifest = getattr(self.studio, "manifest", None)
        if manifest is not None and hasattr(manifest, "forget"):
            manifest.forget(removed)

    def _community_files(self, eid: str) -> list[Path]:
        """What a community model left behind; its files carry the id: a folder of its own, or an image
        style in the shared folder (Draw Things can split off a "-tensordata" file)."""
        shared = self.dirs.engine_models_dir
        files = [self.settings.models_dir / eid,
                 *(shared / f"{eid}.ckpt{end}" for end in ("", ".part", "-tensordata"))]
        return [p for p in files if p.exists() and not p.is_symlink()]

    def clear_imports(self, entries: Iterable[Entry] | None = None) -> None:
        """Remove the half copies of imports during which Studio was killed.

        Only folders the import itself makes: `.import-<id>~…` beside the file they were meant for,
        with nothing but that copy inside. An import that is running keeps its folder.
        """
        if self.settings.models_missing:
            return
        for e in self.cat.entries if entries is None else entries:
            if e.root != "models":
                continue
            for folder in {self.dirs.target(e, f).parent for f in e.files}:
                try:
                    for old in folder.glob(f".import-{e.id}~*"):
                        # Only now: an import is noted as a job before it makes its folder
                        job = self.jobs.get(e.id)
                        if entries is None and job is not None and job.importing:
                            continue
                        # "._source": what macOS adds on drives without extended attributes
                        if (old.is_dir() and not old.is_symlink()
                                and {p.name for p in old.iterdir()} <= {"source", "._source"}):
                            log.info("Removing the rest of an interrupted import: %s", old)
                            shutil.rmtree(old, ignore_errors=True)
                except OSError as exc:
                    log.warning("Could not look for interrupted imports in %s: %s", folder, exc)

    async def unregister(self, eid: str) -> dict[str, Any]:
        """Take a community model off the list, with its license consent and check result.

        While files are there it stays: they would have no owner and could not be removed.
        Without the models drive nobody knows whether files are there.
        """
        if self.settings.models_missing:
            raise ModelError(409, "drive_missing", msg("models.drive_missing", path=self.settings.models_dir))
        unlisted = eid in hub.unlisted(self.settings, self.cat)
        if unlisted:
            backends = [getattr(getattr(self.studio, name, None), "backend", None)
                        for name in ("llm", *(n for names in ROLE_SERVICES.values() for n in names))]
            if any(getattr(b, "model_dir", None) == self.settings.models_dir / eid for b in backends):
                raise ModelError(409, "in_use", msg("models.in_use", name=eid))
        if eid not in self.unusable and not unlisted:
            e = self.entry(eid)
            if not eid.startswith("hf-"):
                raise ModelError(422, "not_community", msg("models.not_community"))
            job = self.jobs.get(eid)
            if job is not None and job.state in ("queued", "running"):
                raise ModelError(409, "job_running", msg("models.job_running", name=e.name))
            if self.install(e)[0] != "missing":
                raise ModelError(409, "files_left", msg("models.remove_files_first", name=e.name))
            await self._let_go(e)
        elif HUB_ID.fullmatch(eid):
            # This version cannot read the entry any more, or it is gone
            files = self._community_files(eid)
            for path in files:
                try:
                    move_to_trash(path)
                except OSError as exc:
                    raise ModelError(500, "trash_failed", msg("models.trash_failed", name=eid, error=str(exc))) from exc
            self._forget(files)
        if not unlisted and not hub.unregister_model(self, eid):
            raise ModelError(404, "not_found", msg("models.not_found"))
        self.jobs.pop(eid, None)
        for records in (self.state.licenses, self.state.probes, self.state.jobs):
            records.pop(eid, None)
        for role in [r for r, chosen in self.state.active.items() if chosen == eid]:
            self.state.active.pop(role)
        self.state.save()
        self._needs_setup = None
        self.on_status()
        return {"id": eid}

    async def _let_go(self, e: Entry) -> None:
        """The files of this model are gone already: whatever still uses it takes another installed one."""
        s, folder = self.studio, self.dirs.install_dir(e)
        services = [getattr(s, name, None) for name in ROLE_SERVICES.get(e.role, ())]
        using = [svc for svc in services if getattr(getattr(svc, "backend", None), "model_dir", None) == folder]
        llm = getattr(s, "llm", None)
        if llm is not None and e.id in (self.active_chat, llm.guest_id):
            using.append(llm)
        if self._uses[e.id] or any(svc.busy for svc in using):
            raise ModelError(409, "in_use", msg("models.in_use", name=e.name))
        for svc in using:
            await svc.unload()
        if e.id == self.active_chat:
            self.active_chat, self.active_source = None, "none"
            await self._use_startup_chat()
        elif using:
            self._detach(e)
            self._attach_other(e)

    # ---- active chat model ---------------------------------------------------------------
    def _check_imported(self, candidate: Entry) -> None:
        """A model from the Hugging Face search: known design, readable, licence accepted, verified."""
        if not candidate.id.startswith("hf-"):
            return
        if compatibility.unsupported_architecture(candidate):
            raise ModelError(422, "unsupported", msg("models.unsupported", name=candidate.name, platform=self.platform))
        if self.entry_view(candidate)["compatibility"]["reason"] == "invalid":
            raise ModelError(409, "invalid_files", msg("models.invalid_files", name=candidate.name))
        self._check_license(candidate)
        if self.install(candidate)[0] != "complete":
            raise ModelError(409, "not_installed", msg("models.not_installed", name=candidate.name))
        if not self.entry_verified(candidate):  # also False for symlinks
            raise ModelError(409, "files_changed", msg("models.files_changed", name=candidate.name))

    def load_block(self) -> str | None:
        """Why the chosen chat model must not be loaded: a community model whose files changed.

        A borrowed model was checked when it was asked for (`guest`) and does not need the chosen one.
        """
        if getattr(getattr(self.studio, "llm", None), "guest_id", None):
            return None
        e = self.cat.get(self.active_chat or "")
        if e is None or not e.id.startswith("hf-") or self.install(e)[0] != "complete" or self.entry_verified(e):
            return None
        return msg("models.files_changed", name=e.name)

    async def _check_chat(self, e: Entry) -> None:
        hw = await asyncio.to_thread(self.detect)
        if "chat" not in e.roles:
            raise ModelError(422, "not_chat", msg("models.not_chat", name=e.name))
        self._check_supported(e, hw)
        if self.install(e)[0] != "complete":
            raise ModelError(409, "not_installed", msg("models.not_installed", name=e.name))

    def _chat_backend(self, e: Entry) -> Any:
        from .llm_backends import create_llm_backend

        # kill_orphan=False: the running backend shares the PID file and is not an orphan
        # (orphans are stopped once, at startup, in initial_chat_backend)
        backend = create_llm_backend(
            self.settings, model_path=self.dirs.install_dir(e),
            model_format=e.format, display_name=e.name, kill_orphan=False,
        )
        if getattr(backend, "backend_id", None) == "llamacpp" and getattr(backend, "server_bin", None) is None:
            close = getattr(backend, "close", None)
            if close:
                close()
            raise ModelError(409, "engine_missing", msg("models.engine_missing", name=e.name))
        return backend

    async def guest(self, eid: str) -> tuple[Entry, Callable[[], Any]] | None:
        """Another chat model for single answers, the saved choice stays. None: it is the chosen one."""
        e = self.entry(eid)
        if e.id == self.active_chat:
            return None
        await asyncio.to_thread(self._check_imported, e)
        await self._check_chat(e)
        return e, lambda: self._chat_backend(e)

    async def set_active(self, role: str, eid: str) -> dict[str, Any]:
        candidate = self.entry(eid)
        self._check_imported(candidate)
        if role == "embedding":
            if candidate.role != role or candidate.retired:
                raise ModelError(422, "role_unknown", msg("models.role_unknown"))
            self._check_supported(candidate, self.hw)
            if not self.entry_verified(candidate) or self.install(candidate)[0] != "complete":
                raise ModelError(409, "not_installed", msg("models.not_installed", name=candidate.name))
            service = self.studio.einbettung
            if service.busy or self.studio._idle_slot.locked():
                raise ModelError(409, "in_use", msg("models.in_use", name=candidate.name))
            if service.loaded:
                await service.unload()
            if service.busy or self.studio._idle_slot.locked():
                raise ModelError(409, "in_use", msg("models.in_use", name=candidate.name))
            self._use_embedding(candidate)
            self.state.active[role] = eid
            self.state.save()
            self.on_status()
            return {"active": self.active_view(), "model": self.entry_view(candidate)}
        if role == "dictation":
            entry = self.entry(eid)
            self._check_supported(entry, self.hw)
            if entry.role != "dictation":
                raise ModelError(422, "role_unknown", msg("models.role_unknown"))
            if self.install(entry)[0] != "complete" or not self.entry_verified(entry):
                raise ModelError(409, "not_installed", msg("models.not_installed", name=entry.name))
            service = self.studio.diktat
            if service.loaded and not service.busy:
                await service.unload()  # kept ready for the next dictation, nobody is speaking
            if service.busy or service.loaded:
                raise ModelError(409, "in_use", msg("models.in_use", name=entry.name))
            self._use_dictation(entry)
            self.state.active["dictation"] = eid
            self.state.save()
            self.on_status()
            return {"active": self.active_view(), "model": self.entry_view(entry)}
        if role == "image":
            return await asyncio.to_thread(self._set_active_image, eid)
        if role != "chat":
            raise ModelError(422, "role_unknown", msg("models.role_unknown"))
        e = candidate
        await self._check_chat(e)
        from .llm import LLMBusy

        llm = getattr(self.studio, "llm", None)
        assistant = getattr(self.studio, "assistant", None)
        if assistant is not None:
            await assistant.preload_ended()  # loaded only because somebody typed: no reason for a 409
        if llm is not None and llm.busy:
            raise LLMBusy()  # 409 before anything is built; set_backend checks again
        backend = await asyncio.to_thread(self._chat_backend, e)
        if assistant is not None:
            await assistant.preload_ended()
        if llm is not None:
            await llm.set_backend(backend)  # LLMBusy -> 409 (app handler)
        self.active_chat = e.id
        self.active_source = "setting"
        self.state.active["chat"] = e.id
        self.state.save()
        self._needs_setup = None
        self.on_status()
        return {"active": self.active_view(), "model": self.entry_view(e)}

    def _set_active_image(self, eid: str) -> dict[str, Any]:
        """The image model stable-diffusion.cpp renders with (Draw Things has exactly one)."""
        e = self.entry(eid)
        if e.role != "image" or e.backend != "sdcpp":
            raise ModelError(422, "not_image", msg("models.not_image", name=e.name))
        self._check_supported(e, self.detect())
        if self.install(e)[0] != "complete":
            raise ModelError(409, "not_installed", msg("models.not_installed", name=e.name))
        self.state.active["image"] = e.id
        self.state.save()
        self.on_status()
        return {"active": self.active_view(), "model": self.entry_view(e)}

    def active_image(self) -> str | None:
        """Id of the image model the image engine renders with (sd.cpp: chosen or first installed)."""
        engine = getattr(self.studio, "engine", None)
        active_model = getattr(engine, "active_model", None)
        if active_model is not None:
            try:
                entry = active_model()
            except Exception:  # noqa: BLE001 - a view must not fail over this
                return None
            return getattr(entry, "id", None)
        return None

    # ---- after install / delete ------------------------------------------------------------
    def _detach(self, e: Entry) -> None:
        """Let the services that use these files forget them (they are not loaded: checked)."""
        s = self.studio
        if s is None:
            return
        if e.role in ("dictation", "embedding"):
            backend = getattr(getattr(s, "diktat" if e.role == "dictation" else "einbettung", None), "backend", None)
            if getattr(backend, "model_dir", None) != self.dirs.install_dir(e):
                return
            self.state.active.pop(e.role, None)
            self.state.save()
        for name in ROLE_SERVICES.get(e.role, ()):
            svc = getattr(s, name, None)
            if svc is not None and getattr(svc, "backend", None) is not None and not getattr(svc, "loaded", False):
                svc.backend = None
                setter = getattr(svc, "_set", None)
                if setter:
                    setter("fehlt")

    def _gguf_helpers(self) -> list[Any]:
        """The services (helper, image descriptions) that use a GGUF chat model: Windows and Linux."""
        services = [getattr(self.studio, name, None) for name in ROLE_SERVICES["helper"]]
        return [svc for svc in services if getattr(getattr(svc, "backend", None), "backend_id", None) == "llamacpp"]

    def _use_gguf_helper(self) -> None:
        """Windows and Linux: helper and image descriptions take the best small chat model installed."""
        from .helper_llamacpp import HELPER_GGUF, create_helper_backend, helper_folder

        for name, vision in (("helper", False), ("seher", True)):
            svc = getattr(self.studio, name, None)
            if svc is None or svc.loaded or svc.busy:
                continue
            folder = helper_folder(self.settings.models_dir, vision)
            if folder is None or getattr(svc.backend, "model_dir", None) == folder:
                continue
            svc.backend = create_helper_backend(self.settings, vision)
            svc.name = HELPER_GGUF[folder.name] + (" (vision)" if vision else "")
            svc._set("unloaded")

    def _attach_other(self, removed: Entry) -> None:
        """The model of a role is gone: use another installed one of the catalog, if there is one."""
        for e in self.cat.entries:
            if (e.role == removed.role and e.id != removed.id and not e.retired and not e.id.startswith("hf-")
                    and e.supports(self.platform) and self.install(e)[0] == "complete" and self.entry_verified(e)):
                self._attach(e)
                return

    def _attach(self, e: Entry) -> None:
        """Make a freshly installed helper, dictation or knowledge model usable without restart
        (on Windows and Linux the helper is a small chat model)."""
        s = self.studio
        if s is None:
            return
        if e.id.startswith("hf-"):
            return  # Community models require explicit selection.
        folder = self.dirs.install_dir(e)
        try:
            if "chat" in e.roles and e.format == "gguf" and platform_support.small_model_runtime() == "cpu":
                self._use_gguf_helper()
            elif e.role == "helper":
                from .helper import SubprocessHelper
                from .llm import vision_capable
                import sys

                if getattr(s, "helper", None) is not None and s.helper.backend is None:
                    s.helper.backend = SubprocessHelper(folder)
                    s.helper._set("unloaded")
                if getattr(s, "seher", None) is not None and s.seher.backend is None and vision_capable(folder):
                    s.seher.backend = SubprocessHelper(
                        folder, argv=[sys.executable, "-IB", "-m", "studio_server.helper_worker", str(folder), "--sehen"])
                    s.seher._set("unloaded")
            elif e.role == "dictation" and getattr(s, "diktat", None) is not None and s.diktat.backend is None:
                self._use_dictation(e)
            elif e.role == "embedding" and getattr(s, "einbettung", None) is not None and s.einbettung.backend is None:
                self._use_embedding(e)
            elif e.id == onnx_vision.MODELS["ocr"] and getattr(s, "wissen", None) is not None:
                s.wissen.wake(rescan=True)  # the scanned PDFs in the shared folders can be read now
        except Exception:  # noqa: BLE001 - a restart makes it available anyway
            log.exception("Could not attach %s without a restart", e.id)

    def use_choices(self) -> None:
        """Give dictation and knowledge the models the person chose: at start, and when the drive with
        the models is back. A model that is loaded stays: its process would be lost otherwise."""
        for role, use in (("embedding", self._use_embedding), ("dictation", self._use_dictation)):
            e = self.cat.get(self.state.active.get(role) or "")
            service = getattr(self.studio, ROLE_SERVICES[role][0], None)
            if (e is None or e.role != role or e.retired or not e.supports(self.platform)
                    or self.install(e)[0] != "complete" or not self.entry_verified(e)
                    or (e.license.get("requires_acceptance") and not self.state.license_accepted(e))
                    or service is None or service.loaded or service.busy):
                continue
            try:
                use(e)
            except Exception:  # noqa: BLE001 - the other role and the start go on
                log.exception("Could not use the chosen model %s", e.id)

    def _use_dictation(self, entry):
        from .dictation import SubprocessWhisper

        service = self.studio.diktat
        service.backend = SubprocessWhisper(self.dirs.install_dir(entry))
        service.name = entry.name
        service._set("unloaded")

    def _use_embedding(self, entry):
        backend = self._embed_backend(self.dirs.install_dir(entry))
        if backend is None:
            raise ModelError(409, "not_installed", msg("models.not_installed", name=entry.name))
        if entry.id.startswith("hf-"):
            backend.model_name = entry.id
            backend.memory_bytes = entry.runtime_bytes
        service = self.studio.einbettung
        service.backend = backend
        service.name = entry.name
        service._set("unloaded")
        self.studio.wissen.wake(rescan=True)

    def _embed_backend(self, folder: Path):
        """The knowledge backend for this folder: llama.cpp on every OS (knowledge.py)."""
        from . import knowledge

        return knowledge.create_embed_backend(self.settings, folder)

    def record_probe(self, entry, result, architecture=None):
        if not entry or not self.entry_verified(entry):
            return
        previous = self.state.probes.get(entry.id)
        key = compatibility.fingerprint(self, entry, self.hw)
        if isinstance(previous, dict) and previous.get("key") == key:
            architecture = architecture or previous.get("architecture")
            if previous.get("result") == "passed" and result not in ("failed", "invalid"):
                return
        self.state.probes[entry.id] = dict(key=key, result=result, at=now_iso(), architecture=architecture)
        self.state.save()
        self._emit(entry)

    async def drive_back(self) -> None:
        """The drive with the models is connected again: use the models without a restart."""
        self._needs_setup = None
        await asyncio.to_thread(self.clear_imports)
        self.use_choices()  # first: the loop only fills services that have no model
        for e in self.cat.entries:
            if not e.retired and e.supports(self.platform) and self.install(e)[0] == "complete":
                self._attach(e)
        # Which kind of model it is was not readable while the folder was missing
        await self._use_startup_chat()

    async def _use_startup_chat(self, only_new: bool = False) -> None:
        """Use the chat model a restart would start with. It stays an automatic choice: not stored,
        so a better model installed later is still picked. `only_new`: not if it is in use already."""
        from .llm_backends import create_llm_backend

        llm = getattr(self.studio, "llm", None)
        choice = chat_choice(self.settings, self.cat, self.state)
        entry = choice["entry"]
        if llm is None or llm.busy or llm.loaded:
            return
        if only_new and (entry is None or entry.id == self.active_chat):
            return
        backend = await asyncio.to_thread(
            create_llm_backend, self.settings, model_path=choice["path"],
            model_format=entry.format if entry else None,
            display_name=entry.name if entry else choice["path"].name, kill_orphan=False,
        )
        await llm.set_backend(backend)
        self.active_chat = entry.id if entry else None
        self.active_source = choice["source"]
        self.on_status()

    async def _after_install(self, e: Entry) -> None:
        self._needs_setup = None
        self._attach(e)
        llm = getattr(self.studio, "llm", None)
        if e.is_engine and e.backend == "llamacpp" and llm is not None and getattr(llm, "backend_id", None) == "llamacpp":
            # The chat backend was created before the engine existed: give it the new binary
            if getattr(llm.backend, "server_bin", None) is None and self.active_chat and not llm.busy:
                try:
                    await self._use_startup_chat()
                except Exception:  # noqa: BLE001
                    log.exception("Chat backend not refreshed after the llama.cpp install")
        if "chat" in e.roles and not e.id.startswith("hf-"):
            try:
                await self._use_startup_chat(only_new=True)
            except Exception:  # noqa: BLE001 - a restart uses it anyway
                log.exception("New chat model %s not activated", e.id)

    # ---- worker ----------------------------------------------------------------------------
    def _kick(self) -> None:
        """Wake the worker; start it if Studio did not (tests without background workers)."""
        if self._task is None or self._task.done():
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            self._task = loop.create_task(self.run(), name="studio-models")
            return
        if self._wake is not None:
            self._wake.set()

    async def run(self) -> None:
        """Background task: one job at a time, in queue order."""
        self._task = asyncio.current_task()
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        if self.queue:
            self._wake.set()
        await asyncio.to_thread(self.clear_imports)
        try:
            # Now and not at the first chat: until then a locked start could come in between
            await asyncio.to_thread(engine_files.adopt, self.settings.engine_root, self.cat.entries, self.dirs)
        except OSError:
            log.exception("The installed engines could not be noted")
        try:
            while True:
                await self._wake.wait()
                self._wake.clear()
                while self.queue:
                    eid = self.queue.popleft()
                    job = self.jobs.get(eid)
                    if job is None or job.state != "queued":
                        continue
                    await self._run_job(job)
        except asyncio.CancelledError:
            # Server stops: the transfer thread must not keep downloading
            self.close()
            await self.stop_probes()
            raise

    async def _run_job(self, job: Job) -> None:
        e = job.entry
        job.state = "running"
        job.error = None
        job.started_at = now_iso()
        job.progress = Progress(total=e.size, phase="download" if job.kind == "download" else "verify")
        self._current = job
        self._emit(e, status=True)
        try:
            if job.kind == "download":
                if self.install(e)[0] != "complete":
                    self._check_disk([e])
                installer = Installer(
                    self.cat, self.dirs,
                    control=job.control,
                    client_factory=self.client_factory,
                    verified=self.is_verified,
                    on_verified=self.record_verified,
                    on_progress=lambda p, _j=job: self._set_progress(_j, p),
                    engine_link=self.settings.engine_link_name,
                    **({"retry_delays": self.retry_delays} if self.retry_delays is not None else {}),
                )
                await asyncio.to_thread(engine_files.install, installer, e)
                from . import enterprise
                enterprise.audit("download_finished", model=e.id)
                if e.is_archive:
                    with self._lock:
                        self.state.verified[f"entry:{e.id}"] = {"at": now_iso(),
                                                                "files": {f.path: f.sha256 for f in e.files}}
                job.state = "done"
            else:
                results = await asyncio.to_thread(
                    verify_entry, e, self.dirs, job.control,
                    lambda p, _j=job: self._set_progress(_j, p), self.record_verified)
                bad = [r["path"] for r in results if r["state"] == "mismatch"]
                job.result = results
                if bad:
                    self._distrust(e, bad)
                    job.state = "failed"
                    job.error = {"code": "verify_failed",
                                 "message": msg("models.error.verify_failed", count=len(bad), files=", ".join(bad[:5])),
                                 "files": bad}
                else:
                    job.state = "done"
        except asyncio.CancelledError:
            # Server stops while the transfer thread runs: stop it, resumable after the restart
            job.control.stop("shutdown")
            job.state = "paused" if job.kind == "download" else "canceled"
            self._current = None
            self._persist_job(job)
            raise
        except Interrupted as exc:
            if exc.reason == "cancel" and job.kind == "download":
                await asyncio.to_thread(remove_parts, e, self.dirs)
                job.state = "canceled"
            elif job.kind == "verify":
                # a canceled check never touches the files, nor the .part of a paused download
                job.state = "canceled"
            else:
                job.state = "paused"
        except ModelError as exc:
            job.state = "failed"
            job.error = {"code": exc.code, "message": exc.detail, **{k: v for k, v in exc.extra.items()
                                                                     if isinstance(v, (int, str))}}
        except DownloadError as exc:
            log.warning("Download of %s failed: %s %s", e.id, exc.code, exc.info)
            job.state = "failed"
            job.error = error_view(exc)
        except Exception as exc:  # noqa: BLE001
            log.exception("Download of %s failed", e.id)
            job.state = "failed"
            problem = drive_problem(exc) if isinstance(exc, OSError) else None
            job.error = (error_view(DownloadError(problem)) if problem else
                         {"code": "internal", "message": msg("models.error.internal", error=type(exc).__name__)})
        finally:
            self._current = None
            job.finished_at = now_iso()
        self._persist_job(job)
        if job.state == "done":
            if not e.is_engine:
                await compatibility.check_files(self, e)
            if job.kind == "download" or not e.is_engine:
                # Also after a check of the files: that is how an import from the own drive ends
                await self._after_install(e)
        if job.state == "canceled":
            self.jobs.pop(e.id, None)
        self._emit(e, status=True)
        if job.state == "done" and not e.is_engine:
            self._queue_probe(e)

    def _distrust(self, e: Entry, bad: list[str]) -> None:
        """Files with the wrong content: forget that they matched once, so a download replaces them."""
        manifest = getattr(self.studio, "manifest", None)
        for f in e.files:
            if f.path in bad:
                path = self.dirs.target(e, f)
                self.state.verified.pop(self.key(path), None)
                if manifest is not None and hasattr(manifest, "changed"):
                    manifest.changed(path, f.sha256)

    # ---- check of a new model (background) -------------------------------------------------
    def _queue_probe(self, e: Entry) -> None:
        """Load the model once to see whether it runs: apart from the queue, so the next download
        does not wait, and only while nobody uses the workbench (compatibility.run_probe)."""
        if e not in self._probes:
            self._probes.append(e)
        if self._probe_task is None or self._probe_task.done():
            self._probe_task = asyncio.get_running_loop().create_task(self._run_probes(), name="studio-model-check")

    async def _run_probes(self) -> None:
        while self._probes:
            e = self._probes.popleft()
            job = self.jobs.get(e.id)
            if job is not None and job.state in ("queued", "running"):
                continue  # downloaded or checked again: queued again afterwards
            self._probing = e
            try:
                await compatibility.run_probe(self, e)
            except Exception:  # noqa: BLE001
                log.exception("Compatibility check failed for %s", e.id)
                self.record_probe(e, "failed")
            finally:
                self._probing = None

    async def stop_probes(self, e: Entry | None = None) -> None:
        """End the running check (`e`: only if it uses this model or engine) and wait until it is gone."""
        task = self._probe_task
        if e is not None and self._probing is not None and not e.is_engine and self._probing.id != e.id:
            return
        if e is None:
            self._probes.clear()
        if task is None or task.done():
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if self._probes:
            self._probe_task = asyncio.get_running_loop().create_task(self._run_probes(), name="studio-model-check")

    def _set_progress(self, job: Job, p: Progress) -> None:
        job.progress = p
        self._progress(job)

    def quick_verify(self) -> int:
        """Hash the small files (configs, tokenizers) of installed models once: cheap, and
        "verified" is exact afterwards. The weights come from the integrity manifest."""
        from .integrity import sha256_file

        n = 0
        for e in self.cat.entries:
            if e.is_archive:
                continue
            for f in e.files:
                if f.size > QUICK_VERIFY_MAX_BYTES:
                    continue
                target = self.dirs.target(e, f)
                try:
                    if target.stat().st_size != f.size or self.is_verified(e, f, target):
                        continue
                    digest = sha256_file(target)
                except OSError:
                    continue
                if digest == f.sha256:
                    self.record_verified(target, digest)
                    n += 1
        if n:
            self.state.save()
        return n

    def close(self) -> None:
        """Server stops: a running download pauses (resumable after the restart)."""
        job = self._current
        if job is not None:
            job.control.stop("shutdown")
            self.state.jobs[job.entry.id] = {"state": "paused", "error": None, "at": now_iso()}
        for eid in list(self.queue):
            j = self.jobs.get(eid)
            if j is not None and j.kind == "download":
                self.state.jobs[eid] = {"state": "paused", "error": None, "at": now_iso()}
        self.queue.clear()
        self.state.save()


# ---- HTTP API --------------------------------------------------------------------------
class LicenseIn(BaseModel):
    accepted: StrictBool = True


class DownloadIn(BaseModel):
    accept_license: StrictBool = False


class ActiveIn(BaseModel):
    role: str = Field("chat", max_length=20)
    id: str = Field(max_length=100)


class OnboardingIn(BaseModel):
    done: StrictBool = True


def register(app: Any, studio: Any) -> ModelManager:
    """Routes under /api/models; the manager becomes `studio.models`."""
    from fastapi.responses import JSONResponse

    manager = ModelManager(
        studio.settings,
        studio=studio,
        publish=studio.bus.publish,
        on_status=studio.publish_status,
    )
    studio.models = manager

    def observed_output(kind, model_id=None):
        try:
            if kind == "chat":
                # The model that answered: a workflow step can borrow another one
                entry = manager.cat.get(studio.llm.guest_id or manager.active_chat or "")
                backend = studio.llm._live
                path = getattr(backend, "model_path", None) or getattr(backend, "model_dir", None)
                if not entry or path != manager.dirs.install_dir(entry):
                    return
            else:
                # jobs.py names the model that rendered; Draw Things has one for ordinary jobs
                if not model_id and isinstance(studio.engine, DrawThingsEngine):
                    model_id = "qwen-image-2.1"
                entry = manager.cat.get(model_id or "")
            if entry:
                manager.record_probe(entry, "passed")
        except Exception:
            log.exception("Could not save model test status")

    from .engine import DrawThingsEngine
    studio.llm.on_output = observed_output
    studio.jobs.on_output = observed_output
    manager.use_choices()

    @app.exception_handler(ModelError)
    async def model_error(_request: Request, exc: ModelError):
        return JSONResponse({"detail": exc.detail, "code": exc.code, **exc.extra}, status_code=exc.status)

    @app.get("/api/models")
    async def list_models(all: bool = False):
        lang = i18n.current_lang()
        return await asyncio.to_thread(manager.list_view, all, lang)

    @app.get("/api/models/recommendations")
    async def recommendations():
        lang = i18n.current_lang()
        return await asyncio.to_thread(manager.recommendations, lang)

    @app.post(IMPORT + "{model_id}/{index}")
    async def local_component(request: Request, model_id: str, index: int):
        e = manager.entry(model_id)
        manager._check_supported(e, manager.hw)
        manager._check_license(e)

        def invalid():
            return ModelError(422, "invalid_component", msg("models.import_error"))

        if (e.retired or e.is_engine or e.is_archive or e.root != "models" or not compatibility.adapter(e)
                or compatibility.unsupported_architecture(e) or not 0 <= index < len(e.files)):
            raise invalid()
        part = e.files[index]
        dest = manager.dirs.target(e, part)
        if (dest.exists() or dest.is_symlink() or part.unpack
                or request.headers.get("content-length") != str(part.size)
                or not dest.resolve().is_relative_to(manager.settings.models_dir.resolve())):
            raise invalid()
        if manager.jobs.get(e.id) and manager.jobs[e.id].state in ("queued", "running", "paused"):
            raise ModelError(409, "job_running", msg("models.job_running", name=e.name))
        manager._check_disk([e])
        job = Job(entry=e, kind="verify", state="running", importing=True,
                  progress=Progress(total=part.size, file=part.path, phase="import"))
        manager.jobs[e.id] = job
        manager._emit(e)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            # Studio was killed during an earlier import of this model: its half copy is left
            await asyncio.to_thread(manager.clear_imports, [e])
            with tempfile.TemporaryDirectory(prefix=f".import-{e.id}~", dir=dest.parent) as tmp:
                draft = Path(tmp)/"source"
                sha = hashlib.sha256()
                with draft.open("xb") as writer:
                    def store(data):
                        sha.update(data)
                        writer.write(data)

                    async for block in request.stream():
                        if writer.tell()+len(block) > part.size:
                            raise invalid()
                        job.control.check()
                        await asyncio.to_thread(store, block)
                        job.progress.done = writer.tell()
                        manager._progress(job)
                    if writer.tell() != part.size or sha.hexdigest() != part.sha256:
                        raise invalid()
                manager._check_license(e)
                job.control.check()
                # A hard link publishes a fully verified file without ever replacing one.
                try:
                    os.link(draft, dest)
                except OSError as exc:
                    if exc.errno not in (errno.ENOTSUP, errno.EPERM, errno.ENOSYS, errno.EINVAL):
                        raise
                    # Removable volumes such as exFAT cannot publish hard links.
                    # Reserve exclusively and never mark a partial copy as verified.
                    with draft.open("rb") as src, dest.open("xb") as target:
                        try:
                            while chunk := await asyncio.to_thread(src.read, 2**20):
                                job.control.check()
                                await asyncio.to_thread(target.write, chunk)
                            target.flush()
                            job.control.check()
                        except BaseException:
                            if dest.exists() and os.path.samestat(dest.stat(), os.fstat(target.fileno())):
                                target.close()
                                dest.unlink(missing_ok=True)
                            raise
                manager.record_verified(dest, part.sha256)
                manager.state.save()
        except Interrupted as exc:
            raise ModelError(409, "import_canceled", msg("models.import_canceled", name=e.name)) from exc
        except FileExistsError as exc:
            raise invalid() from exc
        except OSError as exc:
            log.warning("Import of %s failed: %s", part.path, exc)
            problem = drive_problem(exc)
            if problem == "disk_full":
                raise ModelError(507, "disk_full", msg("models.import_disk_full")) from exc
            if problem:
                raise ModelError(500, "import_failed", msg(f"models.error.{problem}")) from exc
            raise ModelError(500, "import_failed", msg("models.import_write", error=exc.strerror or str(exc))) from exc
        finally:
            manager.jobs.pop(e.id, None)
            manager._emit(e)
        if manager.install(e)[0] == "complete":
            return manager.verify(e.id)
        return manager.entry_view(e)

    @app.post("/api/models/hub/search")
    async def hub_search(body: hub.Search):
        def discover():
            result = hub.search(body.query, body.format)
            variants = []
            hw = manager.hw
            free = disk_free(manager.settings.models_dir)
            for artifact in result["files"]:
                entry = artifact.entry(manager.cat)
                view = artifact.model_dump()
                view["compatibility"] = compatibility.report(manager, entry, hw, "missing", False, free)
                view["components"] = [dict(filename=p.path, size=p.size, sha256=p.sha256) for p in (entry.files[:-1] if entry.role == "control" else entry.files[1:])] if entry.role in ("image", "video", "control") else []
                variants.append(view)
            return {**result, "files": variants}
        return await asyncio.to_thread(discover)

    @app.post("/api/models/hub/register")
    async def hub_register(body: hub.SingerPack | hub.NativePack | hub.AudioPack | hub.WhisperPack | hub.Embedding | hub.Adapter | hub.ImageVariant | hub.Bundle | hub.Artifact):
        if not hub.REPO.fullmatch(body.repo):
            raise ModelError(422, "invalid_repo", msg("hub.invalid"))
        result = await asyncio.to_thread(hub.search, body.repo, getattr(body, "format", "gguf"))
        if body not in result["files"]:
            raise ModelError(409, "revision_changed", msg("hub.revision_changed"))
        return {"id": hub.register_model(manager, body)}

    @app.post("/api/models/active")
    async def set_active(body: ActiveIn):
        view = await manager.set_active(body.role, body.id)
        if body.role == "image":
            await studio.jobs.refresh_engine()  # each model has its own times
        return view

    @app.post("/api/models/onboarding")
    async def onboarding(body: OnboardingIn):
        manager.state.onboarding_done = body.done
        manager.state.save()
        return {"onboarding_done": manager.state.onboarding_done}

    @app.get("/api/models/{model_id}")
    async def get_model(model_id: str):
        e = manager.entry(model_id)
        lang = i18n.current_lang()
        return await asyncio.to_thread(manager.entry_view, e, None, lang)

    # Actions run on the event loop (they only stat files and publish events); the
    # hardware probe is warmed up in a thread first because its first call can take seconds.
    @app.post("/api/models/{model_id}/license")
    async def license_(model_id: str, body: LicenseIn):
        await asyncio.to_thread(manager.detect)
        return manager.accept_license(model_id, body.accepted)

    @app.post("/api/models/{model_id}/download", status_code=202)
    async def download(model_id: str, body: DownloadIn | None = None):
        await asyncio.to_thread(manager.detect)
        return manager.download(model_id, bool(body and body.accept_license))

    @app.post("/api/models/{model_id}/resume", status_code=202)
    async def resume(model_id: str):
        await asyncio.to_thread(manager.detect)
        return manager.resume(model_id)

    @app.post("/api/models/{model_id}/pause")
    async def pause(model_id: str):
        await asyncio.to_thread(manager.detect)
        return manager.pause(model_id)

    @app.post("/api/models/{model_id}/cancel")
    async def cancel(model_id: str):
        await asyncio.to_thread(manager.detect)
        return manager.cancel(model_id)

    @app.post("/api/models/{model_id}/verify", status_code=202)
    async def verify(model_id: str):
        await asyncio.to_thread(manager.detect)
        return manager.verify(model_id)

    @app.delete("/api/models/{model_id}")
    async def delete(model_id: str):
        await asyncio.to_thread(manager.detect)
        await manager.stop_probes(manager.entry(model_id))
        return await manager.remove(model_id)

    @app.delete("/api/models/{model_id}/registration")
    async def hub_unregister(model_id: str):
        return await manager.unregister(model_id)

    return manager
