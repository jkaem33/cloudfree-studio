"""Model manager: install, check and remove the catalog's models and engines in the app.

Network: Studio is offline. The only exception is a download the person starts here
(or in `setup.sh`): then the server fetches exactly the files of that catalog entry
from the catalog hosts (Hugging Face, GitHub releases, static.libnnc.org) and nothing
else. A download never starts on its own, not even after a restart: an interrupted
download waits as "paused" until the person resumes it.

API (all JSON, see SPEC.md "Model manager"):

- `GET  /api/models[?all=1]`              catalog + install state + fit + license + jobs
- `GET  /api/models/recommendations`      first-run onboarding: presets for this hardware
- `POST /api/models/active`               {"role": "chat", "id": ...}: switch the chat model
- `POST /api/models/onboarding`           {"done": true}: onboarding finished
- `GET  /api/models/{id}`                 one entry
- `POST /api/models/{id}/license`         {"accepted": true|false}
- `POST /api/models/{id}/download`        {"accept_license"?: true}: queue (engines it needs first)
- `POST /api/models/{id}/pause|resume|cancel|verify`
- `DELETE /api/models/{id}`               move its files to the Trash

Progress: SSE event `models` ({id, state, install, verified, job}), at most 4 per
second per download; `/api/status` has a compact `models` block.

State file: `data/models.json` (legacy `daten/modelle.json`): accepted licenses, the
active chat model, verified files (size, mtime, sha256) and paused/failed downloads.
"""

from __future__ import annotations

import asyncio
import logging
import os
import platform as _platform
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import catalog as catalog_mod
from . import hardware, i18n, platform_support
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
    install_state,
    make_client,
    missing_bytes,
    move_to_trash,
    now_iso,
    remove_parts,
    verify_entry,
)
from .storage import read_json, write_json
from pydantic import BaseModel, Field, StrictBool

log = logging.getLogger("studio.models")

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
    "models.disk_full": {
        "en": "Not enough free space: {need} needed, {free} free.",
        "de": "Nicht genug freier Speicher: {need} nötig, {free} frei.",
    },
    "models.job_running": {
        "en": "{name} is being downloaded or checked right now.",
        "de": "{name} wird gerade geladen oder geprüft.",
    },
    "models.not_installed": {"en": "{name} is not installed yet.", "de": "{name} ist noch nicht installiert."},
    "models.not_chat": {"en": "{name} cannot be the chat model.", "de": "{name} kann nicht das Chatmodell sein."},
    "models.role_unknown": {"en": "Only the chat model can be chosen here.", "de": "Hier lässt sich nur das Chatmodell wählen."},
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
        "en": "{name} is the active chat model. Choose another chat model first.",
        "de": "{name} ist das aktive Chatmodell. Bitte zuerst ein anderes Chatmodell wählen.",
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
        "en": "The downloaded file {file} does not match the catalog checksum and was discarded. Try again later.",
        "de": "Die geladene Datei {file} passt nicht zur Prüfsumme im Katalog und wurde verworfen. Später noch einmal versuchen.",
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
        "en": "The drive is full. Free up space and resume the download.",
        "de": "Der Speicher ist voll. Platz schaffen und den Download fortsetzen.",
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
                "active": self.active,
                "onboarding_done": self.onboarding_done,
                "jobs": self.jobs,
                "verified": self.verified,
            }
            try:
                write_json(self.path, data)
            except OSError:
                log.exception("Model state could not be saved")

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
    "default" (the default folder exists), "auto" (the best installed chat model),
    "none" (nothing installed; the default path, which reports "missing" on load).
    """
    try:
        cat = cat or catalog_mod.load()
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
    chosen = cat.get(str(state.active.get("chat") or ""))
    if chosen is not None and "chat" in chosen.roles and chosen.supports(platform):
        if install_state(chosen, dirs)[0] == "complete":
            return {"entry": chosen, "path": dirs.install_dir(chosen), "source": "setting"}
    if settings.model_dir.exists():
        return {"entry": by_path(settings.model_dir), "path": settings.model_dir, "source": "default"}
    installed = [e for e in cat.entries if "chat" in e.roles and e.supports(platform)
                 and install_state(e, dirs)[0] == "complete"]
    if installed:
        preferred = "mlx" if platform == "macos-arm64" else "llamacpp"
        installed.sort(key=lambda e: (e.backend == preferred, e.role == "chat", e.runtime_bytes), reverse=True)
        best = installed[0]
        return {"entry": best, "path": dirs.install_dir(best), "source": "auto"}
    return {"entry": None, "path": settings.model_dir, "source": "none"}


def initial_chat_backend(settings: Settings):
    """The chat backend Studio starts with (see `chat_choice`)."""
    from .llm_backends import create_llm_backend

    choice = chat_choice(settings)
    entry = choice["entry"]
    if entry is None:
        return create_llm_backend(settings, model_path=choice["path"])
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
        self.cat = cat or catalog_mod.load()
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
        self._quick_verified = False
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
        manifest = getattr(self.studio, "manifest", None)
        if manifest is not None:
            entry = manifest.entries.get(key)
            if isinstance(entry, dict) and entry.get("sha256") == f.sha256 and entry.get("size") == st.st_size \
                    and entry.get("mtime_ns") == st.st_mtime_ns and not entry.get("mismatch"):
                return True
        return False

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
            "missing_bytes": missing_bytes(e, self.dirs) if install != "complete" else 0,
            "min_ram_gb": e.min_ram_gb,
            "recommended_ram_gb": e.recommended_ram_gb,
            "platforms": list(e.platforms),
            "supported": e.supports(plat),
            "fit": catalog_mod.entry_fit(e, hw),
            "recommended": e.id in (recommended or set()),
            "requires": needs,
            "install": install,
            "verified": verified,
            "state": self._state_name(install, verified, job),
            "job": job_view,
            "active": e.id == self.active_chat or (e.role == "image" and e.backend == "sdcpp"
                                                   and e.id == self.active_image()),
            "files": files,
            "path": self.key(self.dirs.install_dir(e)),
            "source": e.source,
            # no longer used (catalog `retired`): listed only while on disk, can only be removed
            "retired": e.retired,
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
        }

    def needs_setup(self, refresh: bool = False) -> bool:
        """No chat model installed at all (the first-run onboarding shows then)."""
        if self._needs_setup is None or refresh:
            plat = local_platform()
            self._needs_setup = not any(
                "chat" in e.roles and e.supports(plat) and self.install(e)[0] == "complete" for e in self.cat.entries
            ) and not self.settings.model_dir.exists()
        return self._needs_setup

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
            "image": [option(e) for e in supported if e.role == "image"],
            "extras": [option(e) for e in supported if e.role in catalog_mod.EXTRA_ROLES],
        }

    # ---- events --------------------------------------------------------------------------------
    def _emit(self, e: Entry, status: bool = False) -> None:
        job = self.jobs.get(e.id)
        install, _ = self.install(e)
        verified = install == "complete" and self.entry_verified(e)
        self.publish("models", {
            "id": e.id,
            "state": self._state_name(install, verified, job),
            "install": install,
            "verified": verified,
            "job": job.view() if job and job.state not in ("done", "canceled") else None,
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
        if not e.supports(plat):
            raise ModelError(422, "unsupported", msg("models.unsupported", name=e.name, platform=plat))

    def _check_license(self, e: Entry) -> None:
        if e.license.get("requires_acceptance") and not self.state.license_accepted(e):
            raise ModelError(409, "license_required",
                             msg("models.license_required", name=e.name, license=e.license.get("name", "")),
                             license=e.license)

    def _check_disk(self, entries: list[Entry]) -> None:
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
        e = self.entry(eid)
        if e.retired:
            raise ModelError(410, "retired", msg("models.retired", name=e.name))
        hw = self.hw
        self._check_supported(e, hw)
        if accept_license and e.license.get("requires_acceptance") and not self.state.license_accepted(e):
            self.accept_license(e.id, True)
        self._check_license(e)
        todo: list[Entry] = []
        for req in e.requires:
            eng = catalog_mod.engine_for(self.cat, req, hw)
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
        if job is None or job.state not in ("queued", "running"):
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
    def _busy_reason(self, e: Entry) -> str | None:
        job = self.jobs.get(e.id)
        if job is not None and job.state in ("queued", "running"):
            return "job_running"
        if "chat" in e.roles and e.id == self.active_chat:
            return "active_model"
        if e.retired:
            return None  # never loaded by Studio (the service of its role uses another model)
        s = self.studio
        if s is None:
            return None
        if e.role == "helper":
            for svc in (getattr(s, "helper", None), getattr(s, "seher", None)):
                if svc is not None and getattr(svc, "loaded", False):
                    return "in_use"
        if e.role == "dictation" and getattr(getattr(s, "diktat", None), "loaded", False):
            return "in_use"
        if e.role == "embedding" and getattr(getattr(s, "einbettung", None), "loaded", False):
            return "in_use"
        if e.backend in ("drawthings", "sdcpp"):
            # Image models, upscalers and the image engines: busy while a render runs
            holder = getattr(getattr(s, "workbench", None), "holder", None)
            jobs = getattr(s, "jobs", None)
            if (holder is not None and getattr(holder, "kind", None) == "bild") or (jobs is not None and jobs.running()):
                return "in_use"
        if e.is_engine and e.backend == "llamacpp":
            llm = getattr(s, "llm", None)
            if llm is not None and getattr(llm, "backend_id", None) == "llamacpp" and (llm.loaded or llm.busy):
                return "in_use"
            # The knowledge model runs its own llama-server (every OS)
            einbettung = getattr(s, "einbettung", None)
            if getattr(getattr(einbettung, "backend", None), "backend_id", None) == "llamacpp" \
                    and getattr(einbettung, "loaded", False):
                return "in_use"
        return None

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
        if not e.retired:  # a retired model is not what the service of its role uses
            self._detach(e)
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
        # Forget checksums and the manifest entries of the removed files
        prefix = self.key(folder)
        gone = [k for k in self.state.verified if k == prefix or k.startswith(prefix + "/")
                or any(k == self.key(self.dirs.target(e, f)) for f in e.files)]
        for k in gone:
            self.state.verified.pop(k, None)
        self.state.verified.pop(f"entry:{e.id}", None)
        self.state.jobs.pop(e.id, None)
        self.jobs.pop(e.id, None)
        self.state.save()
        manifest = getattr(self.studio, "manifest", None)
        if manifest is not None and hasattr(manifest, "forget"):
            manifest.forget(targets)
        self._needs_setup = None
        self._emit(e, status=True)
        notice = None
        if studio_trash:
            notice = msg("models.in_studio_trash", name=e.name, path=", ".join(sorted(str(d) for d in studio_trash)))
        return {"id": e.id, "trashed": trashed, "notice": notice, "model": self.entry_view(e)}

    # ---- active chat model ---------------------------------------------------------------
    async def set_active(self, role: str, eid: str) -> dict[str, Any]:
        if role == "image":
            return await asyncio.to_thread(self._set_active_image, eid)
        if role != "chat":
            raise ModelError(422, "role_unknown", msg("models.role_unknown"))
        e = self.entry(eid)
        hw = await asyncio.to_thread(self.detect)
        if "chat" not in e.roles:
            raise ModelError(422, "not_chat", msg("models.not_chat", name=e.name))
        self._check_supported(e, hw)
        if self.install(e)[0] != "complete":
            raise ModelError(409, "not_installed", msg("models.not_installed", name=e.name))
        from .llm import LLMBusy
        from .llm_backends import create_llm_backend

        llm = getattr(self.studio, "llm", None)
        if llm is not None and llm.busy:
            raise LLMBusy()  # 409 before anything is built; set_backend checks again
        # kill_orphan=False: the running backend shares the PID file and is not an orphan
        # (orphans are stopped once, at startup, in initial_chat_backend)
        backend = await asyncio.to_thread(
            create_llm_backend, self.settings, model_path=self.dirs.install_dir(e),
            model_format=e.format, display_name=e.name, kill_orphan=False,
        )
        if getattr(backend, "backend_id", None) == "llamacpp" and getattr(backend, "server_bin", None) is None:
            close = getattr(backend, "close", None)
            if close:
                close()
            raise ModelError(409, "engine_missing", msg("models.engine_missing", name=e.name))
        if llm is not None:
            await llm.set_backend(backend)  # LLMBusy -> 409 (app handler)
        self.active_chat = e.id
        self.active_source = "setting"
        self.state.active["chat"] = e.id
        self.state.save()
        self._needs_setup = None
        self.on_status()
        return {"active": self.active_view(), "model": self.entry_view(e, hw)}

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
        names = {"helper": ("helper", "seher"), "dictation": ("diktat",), "embedding": ("einbettung",)}.get(e.role, ())
        for name in names:
            svc = getattr(s, name, None)
            if svc is not None and getattr(svc, "backend", None) is not None and not getattr(svc, "loaded", False):
                svc.backend = None
                setter = getattr(svc, "_set", None)
                if setter:
                    setter("fehlt")

    def _attach(self, e: Entry) -> None:
        """Make a freshly installed helper, dictation or knowledge model usable without restart."""
        s = self.studio
        if s is None:
            return
        folder = self.dirs.install_dir(e)
        try:
            if e.role == "helper":
                from .helper import SubprocessHelper
                from .llm import vision_capable
                import sys

                if getattr(s, "helper", None) is not None and s.helper.backend is None:
                    s.helper.backend = SubprocessHelper(folder)
                    s.helper._set("unloaded")
                if getattr(s, "seher", None) is not None and s.seher.backend is None and vision_capable(folder):
                    s.seher.backend = SubprocessHelper(
                        folder, argv=[sys.executable, "-m", "studio_server.helper_worker", str(folder), "--sehen"])
                    s.seher._set("unloaded")
            elif e.role == "dictation" and getattr(s, "diktat", None) is not None and s.diktat.backend is None:
                from .dictation import SubprocessWhisper

                s.diktat.backend = SubprocessWhisper(folder)
                s.diktat._set("unloaded")
            elif e.role == "embedding" and getattr(s, "einbettung", None) is not None and s.einbettung.backend is None:
                backend = self._embed_backend(folder)
                if backend is not None:
                    s.einbettung.backend = backend
                    s.einbettung._set("unloaded")
        except Exception:  # noqa: BLE001 - a restart makes it available anyway
            log.exception("Could not attach %s without a restart", e.id)

    def _embed_backend(self, folder: Path):
        """The knowledge backend for this folder: llama.cpp on every OS (knowledge.py)."""
        from . import knowledge

        return knowledge.create_embed_backend(self.settings, folder)

    async def _after_install(self, e: Entry) -> None:
        self._needs_setup = None
        self._attach(e)
        llm = getattr(self.studio, "llm", None)
        if e.is_engine and e.backend == "llamacpp" and llm is not None and getattr(llm, "backend_id", None) == "llamacpp":
            # The chat backend was created before the engine existed: give it the new binary
            if getattr(llm.backend, "server_bin", None) is None and self.active_chat and not llm.busy:
                try:
                    await self.set_active("chat", self.active_chat)
                except Exception:  # noqa: BLE001
                    log.exception("Chat backend not refreshed after the llama.cpp install")
        if "chat" in e.roles and e.role == "chat":
            current = self.cat.get(self.active_chat or "")
            current_ok = current is not None and self.install(current)[0] == "complete"
            if not current_ok and not self.settings.model_dir.exists() and llm is not None and not llm.busy:
                try:
                    await self.set_active("chat", e.id)
                except ModelError as exc:
                    log.info("New chat model %s not activated: %s", e.id, exc.code)
                except Exception:  # noqa: BLE001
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
                await asyncio.to_thread(installer.install, e)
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
            job.error = {"code": "internal", "message": msg("models.error.internal", error=type(exc).__name__)}
        finally:
            self._current = None
            job.finished_at = now_iso()
        self._persist_job(job)
        if job.state == "done" and job.kind == "download":
            await self._after_install(e)
        if job.state == "canceled":
            self.jobs.pop(e.id, None)
        self._emit(e, status=True)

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
    from fastapi import Request
    from fastapi.responses import JSONResponse

    manager = ModelManager(
        studio.settings,
        studio=studio,
        publish=studio.bus.publish,
        on_status=studio.publish_status,
    )
    studio.models = manager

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

    @app.post("/api/models/active")
    async def set_active(body: ActiveIn):
        return await manager.set_active(body.role, body.id)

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
        return manager.delete(model_id)

    return manager
