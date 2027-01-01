"""Image queue: one worker, jobs one after another, real progress from the image engine."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import secrets
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field, ValidationError

from . import enterprise, i18n, image_tools
from .engine import (
    ALLOWED_SIZES,
    EDIT_STRENGTH,
    PHASE_LOADING,
    PHASE_SAMPLING,
    PHASE_WAITING,
    DEFAULT_PRESET,
    PRESETS,
    THERMAL_FACTOR,
    TURBO_MODEL,
    UPSCALERS,
    VORLAGE_STRENGTH,
    VORLAGE_STRENGTH_MAX,
    VORLAGE_STRENGTH_MIN,
    EngineCancelled,
    EngineError,
    EngineProgress,
    EngineResult,
    EngineStatus,
    EngineUnavailable,
    ImageEngine,
    RunOptions,
    preset_id,
)
from .events import EventBus
from .i18n import msg
from .images import ImageStore

if TYPE_CHECKING:
    from .operations import Betrieb
    from .diagnostics import Metrics
    from .templates import FigurenStore, VorlagenStore
from .llm import LLMService
from .storage import RESCUED, aside_name, keep_copy, now_iso, parse_json, readable_part, remember, replace, write_json
from .timing import Timing, Waerme, change_kind
from .workbench import Holder, Workbench

# Engine id of stable-diffusion.cpp (image_sdcpp.SDCPP_ID): no heat model for it
SDCPP_ENGINE_ID = "sdcpp"

WAITING = "wartet"
UNLOADING = "laedt_modell"
RUNNING = "druckt"
DONE = "fertig"
FAILED = "fehler"
CANCELLED = "abgebrochen"

ACTIVE_STATES = {UNLOADING, RUNNING}
TERMINAL_STATES = {DONE, FAILED, CANCELLED}
# What "Again" takes over from a job (everything that determines the image)
RETRY_KEYS = ("native", "native_meta", "tuning", "art", "prompt", "prompt_raw", "prompt_scene", "preset", "run_preset", "width", "height", "steps",
              "strength", "model", "source_image_id", "vorlage", "mask_id", "references", "upscale", "figuren",
              "anweisung", "seed", "parent_id", "group", "group_index", "group_size", "projekt_id", "projekt_stil",
              "chat_id", "storyboard_id", "shot_id")

RECENT_LIMIT = 20
# Origin of a job (chat tool, storyboard, project, night shift): stored on the job and the image
ORIGIN_KEYS = ("chat_id", "storyboard_id", "shot_id", "projekt_id", "nachtschicht_id")
# Jobs whose prompt gets a project's image style (edit/retouch are instructions)
STYLE_ARTS = ("text", "vorlage")
KEEP_TERMINAL = 500
MAX_SEED = 2**32 - 1

# Kind of a job (what happens to input images), see LABOR.md:
# text = prompt only; bearbeiten = instruction on an image (strength 1.0); retusche = the same, only inside a mask; hochskalieren
# = ESRGAN without sampling; vorlage = own photo as the source image with a strength.
ARTS = ("text", "bearbeiten", "retusche", "hochskalieren", "vorlage")
# Gone with the second quality level: older jobs and images can still carry it
REFINE = "verfeinern"
MAX_VARIANTS = 4
# Upscaled images may be at most this wide (5K wallpaper: 5120 px)
MAX_UPSCALED_SIDE = 6144

i18n.register({
    # Notes and reasons on a waiting job (shown in the queue)
    "jobs.note.wait_for_text": {
        "en": "Waiting until the running chat answer is finished.",
        "de": "Wartet, bis die laufende Chat-Antwort fertig ist.",
    },
    "jobs.note.recovered": {"en": "Queued again after an error.", "de": "Nach einem Fehler noch einmal eingereiht."},
    "jobs.note.restarted": {
        "en": "Queued again after a restart.",
        "de": "Nach einem Neustart noch einmal eingereiht.",
    },
    "jobs.hold.user_paused": {
        "en": "You paused the queue.",
        "de": "Du hast die Warteschlange angehalten.",
    },
    "jobs.hold.later_after_others": {
        "en": "Create later: starts when the other jobs are finished.",
        "de": "Später erstellen: startet, wenn die anderen Aufträge fertig sind.",
    },
    "jobs.hold.schedule": {
        "en": "A schedule that has waited long enough goes first, then it continues.",
        "de": "Ein Zeitplan, der lange genug gewartet hat, ist zuerst dran, danach geht es weiter.",
    },
    "jobs.hold.memory_deadline": {"en": "{reason} Starts at {time} at the latest.", "de": "{reason} Startet spätestens {time}."},
    "jobs.holder": {"en": "Image job {sheet} is being made", "de": "Bildauftrag {sheet} entsteht gerade"},
    # Errors (HTTP details and job errors)
    "jobs.not_found": {"en": "Job not found.", "de": "Auftrag nicht gefunden."},
    "jobs.tuning": {
        "en": "Your own number of steps and strength of the description work only for new images from text.",
        "de": "Eine eigene Zahl der Schritte und Stärke der Beschreibung gehen nur für neue Bilder aus Text.",
    },
    "jobs.unknown_quality": {"en": "Unknown quality. Allowed: entwurf.", "de": "Unbekannte Qualität. Erlaubt: entwurf."},
    "jobs.unknown_later": {
        "en": "Unknown value for “Create later”. Allowed: netzteil (on power), nacht (at night).",
        "de": "Unbekannter Wert für „Später erstellen“. Erlaubt: netzteil (am Strom), nacht (nachts).",
    },
    "jobs.unknown_kind": {"en": "Unknown kind. Allowed: {allowed}.", "de": "Unbekannte Art. Erlaubt: {allowed}."},
    "jobs.source_needed": {"en": "The source image is missing.", "de": "Dafür fehlt das Ausgangsbild."},
    "jobs.source_gone": {"en": "The source image does not exist (anymore).", "de": "Das Ausgangsbild gibt es nicht (mehr)."},
    "jobs.source_not_png": {
        "en": "This image is not a PNG and cannot be used as a source image.",
        "de": "Dieses Bild ist kein PNG und lässt sich nicht als Ausgangsbild nutzen.",
    },
    "jobs.mask_missing": {
        "en": "The mask is missing. First mark the area that should change.",
        "de": "Die Maske fehlt. Markier zuerst die Stelle, die sich ändern soll.",
    },
    "jobs.mask_empty": {
        "en": "The mask is empty. First mark the area that should change.",
        "de": "Die Maske ist leer. Markier zuerst die Stelle, die sich ändern soll.",
    },
    "jobs.upscale_factor": {"en": "Enlarging works with 2× or 4×.", "de": "Vergrößern geht mit 2× oder 4×."},
    "jobs.already_upscaled": {"en": "This image is already enlarged.", "de": "Dieses Bild ist schon vergrößert."},
    "jobs.too_large": {
        "en": "That is too large (at most {max} pixels per side).",
        "de": "So groß geht es nicht (höchstens {max} Pixel Kante).",
    },
    "jobs.too_many_references": {"en": "At most three reference images per job.", "de": "Höchstens drei Referenzbilder pro Auftrag."},
    "jobs.photo_needed": {"en": "The photo is missing.", "de": "Dafür fehlt das Foto."},
    "jobs.photo_gone": {
        "en": "The photo does not exist (anymore). Please upload it again.",
        "de": "Das Foto gibt es nicht (mehr). Bitte neu hochladen.",
    },
    "jobs.unknown_role": {"en": "Unknown role. Allowed: ausgang, referenz.", "de": "Unbekannte Rolle. Erlaubt: ausgang, referenz."},
    "jobs.photo_strength": {
        "en": "The strength for a photo is between 0.3 and 1.0.",
        "de": "Die Stärke für ein Foto liegt zwischen 0,3 und 1,0.",
    },
    "jobs.retry_only_failed": {
        "en": "Only failed or cancelled jobs can be started again.",
        "de": "Nur fehlgeschlagene oder abgebrochene Aufträge lassen sich erneut starten.",
    },
    "jobs.restore_only_cancelled": {
        "en": "Only cancelled jobs can be put back into the queue.",
        "de": "Nur abgebrochene Aufträge lassen sich in die Warteschlange zurücklegen.",
    },
    "jobs.variants_range": {"en": "Variants: 2 to {max}.", "de": "Varianten: 2 bis {max}."},
    "jobs.already_finished": {"en": "The job has already finished.", "de": "Der Auftrag ist schon beendet."},
    "jobs.final_gone": {
        "en": "The second, finer image no longer exists: every image is made with Qwen Image 2.1 Turbo right away.",
        "de": "Das zweite, feinere Bild gibt es nicht mehr: Jedes Bild entsteht gleich mit Qwen Image 2.1 Turbo.",
    },
    "jobs.only_waiting_move": {"en": "Only waiting jobs can be moved.", "de": "Nur wartende Aufträge lassen sich verschieben."},
    "jobs.not_waiting": {"en": "{sheet} is no longer waiting.", "de": "{sheet} wartet nicht mehr."},
    "jobs.not_waiting_unnamed": {"en": "The job is no longer waiting.", "de": "Der Auftrag wartet nicht mehr."},
    "jobs.unexpected": {"en": "Unexpected error: {error}", "de": "Unerwarteter Fehler: {error}"},
    "jobs.unload_failed": {
        "en": "The chat model could not be unloaded: {error}",
        "de": "Das Chatmodell konnte nicht entladen werden: {error}",
    },
    "jobs.save_failed": {"en": "The image could not be saved: {error}", "de": "Bild konnte nicht gespeichert werden: {error}"},
    "jobs.source_gone_trash": {
        "en": "The source image no longer exists (in the Trash?).",
        "de": "Das Ausgangsbild gibt es nicht mehr (Papierkorb?).",
    },
    "jobs.input_gone.mask": {
        "en": "The mask no longer exists. Please upload it again.",
        "de": "Die Maske gibt es nicht mehr. Bitte neu hochladen.",
    },
    "jobs.input_gone.photo": {
        "en": "The photo no longer exists. Please upload it again.",
        "de": "Das Foto gibt es nicht mehr. Bitte neu hochladen.",
    },
    "jobs.input_gone.reference": {
        "en": "The reference photo no longer exists. Please upload it again.",
        "de": "Das Referenzfoto gibt es nicht mehr. Bitte neu hochladen.",
    },
})

LATER_MODES = ("netzteil", "nacht")
# A render that starts this soon after the last one finds the chip still warm (throttle learning)
WARM_START_SECONDS = 300.0
# Kind of the hold when the queue was stopped by hand (button "Pause"): no new job starts
USER_PAUSE_KIND = "nutzer"

log = logging.getLogger("studio.jobs")


def _blocking(status: Any, job: dict[str, Any]) -> str | None:
    """`status.blocking` for this job: preset plus job kind (an upscale needs no image model).

    Test fakes and older statuses take only the preset.
    """
    if job.get("native"):
        return status.problems.get("_engine")
    preset = job.get("run_preset") or job["preset"]
    try:
        params = inspect.signature(status.blocking).parameters
    except (TypeError, ValueError):
        params = {}
    if "kind" in params:
        return status.blocking(preset, kind=job.get("art"))
    return status.blocking(preset)


class _Native(BaseModel, extra="allow"):
    name: str


class _Stored(BaseModel, extra="allow", strict=True, allow_inf_nan=False):
    """What the queue relies on in a row of jobs.json, which can come from a restored backup.

    `id` becomes part of a folder name and `model` an argument of the engine."""

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    state: Literal["wartet", "laedt_modell", "druckt", "fertig", "fehler", "abgebrochen"]
    sheet: str
    prompt: str
    preset: str
    width: int
    height: int
    seed: int
    created_at: str | None = None
    finished_at: str | None = None
    art: str | None = None
    run_preset: str | None = None
    model: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,199}$")
    engine: str | None = None
    spaeter: str | None = None
    note: str | None = None
    hold: str | None = None
    hold_kind: str | None = None
    error: str | None = None
    error_detail: str | None = None
    source_image_id: str | None = None
    parent_id: str | None = None
    mask_id: str | None = None
    group: str | None = None
    image_id: str | None = None
    chat_id: str | None = None
    storyboard_id: str | None = None
    shot_id: str | None = None
    projekt_id: str | None = None
    nachtschicht_id: str | None = None
    retry_of: str | None = None
    prompt_raw: str | None = None
    expected_seconds: float | None = None
    progress: float | None = None
    steps: int | None = None
    strength: float | None = None
    upscale: int | None = None
    order: float | None = None
    native: _Native | None = None
    native_meta: dict[str, Any] | None = None
    tuning: dict[str, Any] | None = None
    vorlage: dict[str, Any] | None = None
    references: list[dict[str, Any]] | None = None


def _usable(row: Any) -> bool:
    try:
        _Stored.model_validate(row)
    except (ValidationError, RecursionError):
        return False
    return True


# Error texts that quote a program or an exception: catalog key -> placeholder of the quote
QUOTING_ERRORS = {
    "engine.error_code_detail": "detail",
    "engine.model_files_missing": "files",
    "jobs.unexpected": "error",
    "jobs.unload_failed": "error",
    "jobs.save_failed": "error",
}


def _without_quote(text: str) -> str:
    """The error without the words of the engine, which can repeat the prompt.

    Recognized by the text, so it also works for jobs that an older version stored."""
    for key, name in QUOTING_ERRORS.items():
        for template in i18n.all_langs(key):
            pattern = re.escape(template).replace(re.escape("{" + name + "}"), "(?P<quote>.*)")
            found = re.fullmatch(re.sub(r"\\{\w+\\}", ".*?", pattern), text, re.DOTALL)
            if found:
                return text[:found.start("quote")] + "…" + text[found.end("quote"):]
    return text


def _split_error(job: dict[str, Any]) -> None:
    """Leave only Studio's own words in `error`: the diagnostics, chats and lists read it.

    The whole text stays in `error_detail` for the job's own card (`JobManager.view`)."""
    if job.get("error") and (short := _without_quote(job["error"])) != job["error"]:
        job.update(error=short, error_detail=job["error"])


def _to_turbo(job: dict[str, Any]) -> bool:
    """Rewrite a stored order for the former second quality level ("final": Qwen Image 2.1
    with 40 steps) so that it runs with Turbo. False if there is nothing to do."""
    if job.get("preset") in PRESETS:
        return False
    job["preset"] = DEFAULT_PRESET
    if not job.get("native") and job.get("art") != "hochskalieren":
        # Steps and guidance were meant for the other model
        job["steps"] = int(PRESETS[DEFAULT_PRESET]["steps"])
        tuning = {k: v for k, v in (job.get("tuning") or {}).items() if k not in ("steps", "guidance")}
        if tuning:
            job["tuning"] = tuning
        else:
            job.pop("tuning", None)
    return True


def user_pause_gate() -> tuple[str, str]:
    """(kind, text) of a hand-paused queue, in the current language."""
    return (USER_PAUSE_KIND, msg("jobs.hold.user_paused"))


# German texts, kept for old imports; the code uses the catalog
WAIT_FOR_TEXT_NOTE = i18n.msg("jobs.note.wait_for_text", "de")
RECOVERED_NOTE = i18n.msg("jobs.note.recovered", "de")
USER_PAUSE_GATE = (USER_PAUSE_KIND, i18n.msg("jobs.hold.user_paused", "de"))


class _Run:
    """Running job: cancel request and end."""

    def __init__(self) -> None:
        self.cancel = asyncio.Event()
        self.finished = asyncio.Event()


class JobError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class JobManager:
    def __init__(
        self,
        *,
        jobs_file: Path,
        engine: ImageEngine,
        llm: LLMService,
        workbench: Workbench,
        images: ImageStore,
        timing: Timing,
        bus: EventBus,
        on_status: Callable[[], None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
        retry_seconds: float = 10.0,
        tick_seconds: float = 0.5,
        engine_poll_seconds: float = 10.0,
        cancel_wait_seconds: float = 20.0,
        ops: "Betrieb | None" = None,
        metrics: "Metrics | None" = None,
        vorlagen: "VorlagenStore | None" = None,
        figuren: "FigurenStore | None" = None,
        waerme: Waerme | None = None,
        broken_dir: Path | None = None,
    ) -> None:
        self.on_output = None
        self.jobs_file = jobs_file
        self.broken_dir = broken_dir or jobs_file.parent / "broken"
        # Learned throttle factor of the chip for the remaining time (LABOR.md l)
        self.waerme = waerme or Waerme(jobs_file.parent / "waerme.json", THERMAL_FACTOR)
        # Queue paused by hand (survives a restart)
        self.user_paused = False
        # (kind, text) while an update waits for the restart (set by the app), else None
        self.update_gate: Callable[[], tuple[str, str] | None] | None = None
        self.engine = engine
        self.llm = llm
        self.workbench = workbench
        self.images = images
        self.timing = timing
        self.bus = bus
        self.on_status = on_status
        self.clock = clock
        self.retry_seconds = retry_seconds
        self.tick_seconds = tick_seconds
        self.engine_poll_seconds = engine_poll_seconds
        self.cancel_wait_seconds = cancel_wait_seconds
        # Operating rules (battery, space, memory, render later); None = none
        self.ops = ops
        self.metrics = metrics
        # Own photos and masks (templates folder) and characters ("@Mia")
        self.vorlagen = vorlagen
        self.figuren = figuren
        # Unload small models (helper, dictation) when a render waits for memory.
        # Returns True if something was unloaded (then it measures again at once).
        self.free_small_models: Callable[[], Awaitable[bool]] | None = None
        # Image style of a project (set by projects.py): project id -> style or None
        self.project_style: Callable[[str], str | None] | None = None
        # Watchers for jobs from the chat or a storyboard (on every saved change)
        self.watchers: list[Callable[[dict[str, Any]], None]] = []
        # Health of the worker: "idle" (waits for work), "sleeping", "working"
        self.worker_state = "stopped"
        self.worker_heartbeat: float | None = None

        self.jobs: dict[str, dict[str, Any]] = {}
        # jobs.json is there but could not be read: the first save moves it aside
        self._unread = False
        self.next_sheet = 1
        self.engine_status = EngineStatus(ready=False, detail=msg("engine.checking"))
        self._started: dict[str, float] = {}  # job_id -> clock() when the engine started
        self._progress: dict[str, EngineProgress] = {}  # job_id -> real progress
        self._runs: dict[str, _Run] = {}
        self._wake = asyncio.Event()
        self._load()

    # ---- Persistence ------------------------------------------------------
    def _read_jobs_file(self) -> dict[str, Any]:
        """Read jobs.json. If it is broken, a copy goes to the damaged files, and the jobs that can be read go on."""
        try:
            data = self.jobs_file.read_bytes()
        except FileNotFoundError:
            return {}
        except OSError as exc:
            # Its jobs may only be out of reach for now: nothing new starts by itself, and the file stays
            log.error("jobs.json is not readable, the queue is paused: %s", exc)
            self._unread = True
            return {"pausiert": True}
        try:
            raw = json.loads(data.decode("utf-8"))
            if not isinstance(raw, dict) or not isinstance(raw.get("jobs", []), list):
                raise ValueError("not a list of jobs")
            safe = parse_json(data)  # without what no answer could send, in a field nobody checks
        except (ValueError, RecursionError) as exc:
            raw = safe = readable_part(data)
            some = isinstance(raw, dict) and isinstance(raw.get("jobs", []), list)
            self._keep_copy(type(exc).__name__, data, bool(some and raw.get("jobs")))
            if not some:
                return {}
        rows = raw.get("jobs", [])
        raw = {**safe, "jobs": [good for good, row in zip(safe.get("jobs", []), rows, strict=True) if _usable(row)]}
        if len(raw["jobs"]) < len(rows):
            self._keep_copy(f"{len(rows) - len(raw['jobs'])} unusable jobs", data, bool(raw["jobs"]))
        return raw

    def _keep_copy(self, reason: str, data: bytes, rescued: bool) -> None:
        try:
            copy = keep_copy(self.jobs_file, self.broken_dir, data)
            log.error("jobs.json is damaged (%s). Copy: %s", reason, copy)
            if rescued:
                remember(self.broken_dir, [copy.name], RESCUED)
        except OSError as exc:
            log.error("jobs.json is damaged (%s), copy failed: %s", reason, exc)
            self._unread = True

    def _load(self) -> None:
        raw = self._read_jobs_file()
        try:
            self.next_sheet = max(1, int(raw.get("next_sheet", 1) or 1))
        except (TypeError, ValueError, OverflowError):
            self.next_sheet = 1
        # Sheet numbers are never reused: existing images count too
        # (in case jobs.json is missing or broken).
        try:
            highest_image = self.images.max_sheet_number()
        except OSError:
            highest_image = 0
        self.next_sheet = max(self.next_sheet, highest_image + 1)
        requeued = False
        self.user_paused = raw.get("pausiert") is True
        for job in raw.get("jobs", []):
            _split_error(job)  # an older version stored the whole text here
            if job.get("state") in ACTIVE_STATES:
                # The server stopped during the job: queue it again
                job.update(state=WAITING, started_at=None, progress=0.0, step_estimate=0,
                           step=None, phase=PHASE_WAITING, note=msg("jobs.note.restarted"))
                requeued = True
            if job.get("state") == WAITING and job.get("art") == REFINE:
                # Ordered as a final from a draft, which no longer exists: the draft is the image
                job.update(state=CANCELLED, phase=None, finished_at=now_iso(), note=msg("jobs.final_gone"))
                requeued = True
            elif job.get("state") == WAITING and _to_turbo(job):
                try:
                    job["expected_seconds"] = self.expected_for(job)
                except (KeyError, TypeError, ValueError):
                    pass
                requeued = True
            if job.get("state") == WAITING and job.get("engine") != self.engine.id:
                # Waiting job of an earlier engine: runs on this engine
                job["engine"] = self.engine.id
                try:
                    job["expected_seconds"] = self.expected_for(job)
                except (KeyError, TypeError, ValueError):
                    pass
                requeued = True
            self.jobs[job["id"]] = job
            n = _sheet_number(job.get("sheet"))
            if n is not None and n >= self.next_sheet:
                self.next_sheet = n + 1
        # Order of the queue: jobs from older jobs.json files get it by age
        unordered = sorted((j for j in self.jobs.values() if not _is_order(j.get("order"))),
                           key=lambda j: (j.get("created_at") or "", j.get("sheet") or ""))
        top = max((float(j["order"]) for j in self.jobs.values() if _is_order(j.get("order"))), default=0.0)
        for i, job in enumerate(unordered, start=1):
            job["order"] = top + i
        if requeued:
            self._save()

    def _next_order(self) -> float:
        return max((float(j["order"]) for j in self.jobs.values() if _is_order(j.get("order"))), default=0.0) + 1

    def _save(self) -> None:
        jobs = sorted(self.jobs.values(), key=lambda j: j.get("created_at") or "")
        terminal = [j for j in jobs if j.get("state") in TERMINAL_STATES]
        drop = {j["id"] for j in terminal[:-KEEP_TERMINAL]} if len(terminal) > KEEP_TERMINAL else set()
        for jid in drop:
            self.jobs.pop(jid, None)
        if self._unread:
            # Renaming needs no right to read it. If even that fails, nothing is written over it.
            try:
                replace(self.jobs_file, aside_name(self.jobs_file, self.broken_dir))
            except FileNotFoundError:
                pass
            self._unread = False
        write_json(
            self.jobs_file,
            {"next_sheet": self.next_sheet, "pausiert": self.user_paused,
             "jobs": [j for j in jobs if j["id"] not in drop]},
        )

    # ---- Views ------------------------------------------------------------
    def view(self, job: dict[str, Any]) -> dict[str, Any]:
        """Job for the API and events, with phase, step and remaining time."""
        out = dict(job)
        detail = out.pop("error_detail", None)
        if out.get("error") and detail:
            out["error"] = detail  # the person's own view of the job shows what the engine said
        out["engine_label"] = self.engine.label if job.get("engine") == self.engine.id else None
        out.setdefault("art", "text")
        source = self.images.get(job["source_image_id"]) if job.get("source_image_id") else None
        # The CLI gives no live preview (lab h): the tile shows the source image dimmed
        out["source_thumb_url"] = source.get("thumb_url") if source else None
        out["source_sheet"] = source.get("sheet") if source else None
        raw_steps = job.get("steps")
        steps = int(raw_steps) if isinstance(raw_steps, int) else int(PRESETS[preset_id(job["preset"])]["steps"])
        expected = float(job.get("expected_seconds") or 0)
        state = job["state"]
        out["steps"] = steps
        if state == RUNNING:
            now = self.clock()
            started = self._started.get(job["id"], now)
            out["elapsed_seconds"] = round(max(0.0, now - started), 1)
            prog = self._progress.get(job["id"])
            if prog is not None:
                out["phase"] = prog.phase
                out["step"] = prog.step if prog.phase != PHASE_LOADING else None
                out["steps"] = prog.steps
                out["progress"] = prog.progress()
                out["remaining_seconds"] = round(prog.remaining(now, expected, self._thermal_factor()))
                out["estimated"] = not prog.sampling_seen
                rate = prog.step_rate() if prog.phase == PHASE_SAMPLING else None
                out["seconds_per_step"] = round(rate, 1) if rate else None
                out["chip_warm"] = bool(rate) and prog.chip_warm()
            else:
                out["phase"] = PHASE_LOADING
                out["step"] = None
                out["progress"] = 0.0
                out["remaining_seconds"] = round(max(0.0, expected - (now - started)))
                out["estimated"] = True
        elif state == UNLOADING:
            out.update(phase=PHASE_LOADING, step=None, progress=0.0,
                       remaining_seconds=round(expected), estimated=True)
        elif state == WAITING:
            out.update(phase=PHASE_WAITING, step=None, progress=0.0,
                       remaining_seconds=round(expected), estimated=True)
        elif state == DONE:
            out.update(phase=None, step=steps, progress=1.0, remaining_seconds=0, estimated=False)
        else:  # fehler (failed), abgebrochen (cancelled)
            out.update(phase=None, step=None, remaining_seconds=0, estimated=False)
            out.setdefault("progress", 0.0)
        # older field, kept for existing interfaces
        out["step_estimate"] = int(out.get("step") or 0)
        return out

    def running(self) -> dict[str, Any] | None:
        for job in self.jobs.values():
            if job["state"] in ACTIVE_STATES:
                return job
        return None

    def waiting(self) -> list[dict[str, Any]]:
        return sorted(
            (j for j in self.jobs.values() if j["state"] == WAITING),
            key=lambda j: (float(j["order"]) if _is_order(j.get("order")) else float("inf"),
                           j.get("created_at") or "", j.get("sheet") or ""),
        )

    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        run = self.running()
        if run:
            out.append(self.view(run))
        out.extend(self.view(j) for j in self.waiting())
        done = sorted(
            (j for j in self.jobs.values() if j["state"] in TERMINAL_STATES),
            key=lambda j: j.get("finished_at") or j.get("created_at") or "",
            reverse=True,
        )
        out.extend(self.view(j) for j in done[:RECENT_LIMIT])
        return out

    def get(self, job_id: str) -> dict[str, Any] | None:
        return self.jobs.get(job_id)

    def latest(self, job_id: str) -> dict[str, Any] | None:
        """The job, or the last one "Try again" made of it: a card in a chat or a storyboard follows it."""
        again = {j["retry_of"]: j for j in self.jobs.values() if j.get("retry_of")}
        job = self.jobs.get(job_id)
        while (newer := again.pop(job["id"] if job else job_id, None)) is not None:
            job = newer
        return job

    def queue_status(self) -> dict[str, Any]:
        run = self.running()
        waiting = self.waiting()
        return {
            "waiting": len(waiting),
            "later": sum(1 for j in waiting if j.get("spaeter")),
            "running": self.view(run) if run else None,
            # paused by hand (button "Pause"); battery/space/engine check are in betrieb
            "paused": self.user_paused,
        }

    def may_start(self) -> bool:
        """Could a waiting job start now? Not in a queue paused by hand, for "Later" or without its model."""
        return not self.user_paused and any(
            not j.get("spaeter") and _blocking(self.engine_status, j) is None for j in self.waiting())

    def remaining_seconds(self, job: dict[str, Any]) -> float | None:
        if job["state"] == RUNNING:
            return float(self.view(job)["remaining_seconds"])
        expected = float(job.get("expected_seconds") or 0)
        return expected or None

    # ---- Events -----------------------------------------------------------
    def _publish(self, job: dict[str, Any], save: bool = True) -> None:
        _split_error(job)  # every failure comes through here before anything stores or reads it
        if save and self.watchers and any(job.get(k) for k in ORIGIN_KEYS):
            # Chat card and storyboard remember the state of their jobs
            for watch in list(self.watchers):
                try:
                    watch(job)
                except Exception:  # noqa: BLE001 - the job itself comes first
                    log.exception("Watcher of job %s failed", job.get("sheet"))
        if save:
            try:
                self._save()
            except OSError:
                # e.g. disk full: the state in memory is still right, the interface
                # should see it. It is saved next time.
                log.exception("Could not write jobs.json")
        self.bus.publish("job", self.view(job))
        self.on_status()

    def set_engine_status(self, status: EngineStatus) -> None:
        changed = status.as_dict() != self.engine_status.as_dict() or status.model != self.engine_status.model
        self.engine_status = status
        try:
            self.engine.last_status = status  # for engine.capabilities() (features in /api/status)
        except AttributeError:
            pass
        if changed:
            self.on_status()
            self.refresh_estimates()

    async def refresh_engine(self) -> EngineStatus:
        """Check the image engine."""
        status = await asyncio.to_thread(self.engine.check)
        self.set_engine_status(status)
        return status

    def expected_seconds(self, preset: str, width: int, height: int) -> float:
        return round(self.timing.expected(preset, width, height, engine=self.engine.id), 1)

    def refresh_estimates(self) -> None:
        """What was learned from a picture, or another model, also counts for those that still wait."""
        changed = []
        for job in self.waiting():
            before = job.get("expected_seconds")
            self._expect(job)
            if job["expected_seconds"] != before:
                changed.append(job)
        self._publish_many(changed)

    def _expect(self, job: dict[str, Any]) -> None:
        """Which model makes this picture, and how long that takes."""
        job["change_model"] = self._change_model(job.get("art") or "text", job.get("references"))
        job["expected_seconds"] = self.expected_for(job)

    def expected_for(self, job: dict[str, Any]) -> float:
        """Expected duration by kind of run (refine, edit and upscale have their own measurements)."""
        kind = timing_kind(job)
        seconds = self.timing.expected(kind, job["width"], job["height"], engine=self.engine.id)
        tuning = job.get("tuning") or {}
        if tuning.get("steps"):
            seconds *= job["steps"] / self._preset_steps(job["preset"])
        if tuning.get("guidance", 1) > 1:
            seconds *= 2  # the engine computes every step a second time without the prompt
        return round(seconds, 1)

    # ---- Commands ---------------------------------------------------------
    def create(
        self,
        *,
        prompt: str,
        preset: str,
        width: int,
        height: int,
        native: dict[str, Any] | None = None,
        tuning: dict[str, Any] | None = None,
        negative_prompt: str = "",
        seed: int | None = None,
        parent_id: str | None = None,
        spaeter: str | None = None,
        art: str = "text",
        strength: float | None = None,
        source_image_id: str | None = None,
        vorlage: dict[str, Any] | None = None,
        mask_id: str | None = None,
        upscale: int | None = None,
        group: dict[str, Any] | None = None,
        anweisung: str | None = None,
        prompt_scene: str | None = None,
        prompt_raw: str | None = None,
        origin: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """New job. `origin`: where it comes from ({"chat_id"} from the chat tool,
        {"storyboard_id", "shot_id"} from a storyboard); stored on the job and the image."""
        if not enterprise.tool_allowed("image"):
            raise JobError(403, msg(enterprise.denied()))
        if preset not in (*PRESETS, "final"):
            raise JobError(422, msg("jobs.unknown_quality"))
        preset = preset_id(preset)  # a client that still orders "final" gets the one way there is
        if spaeter is not None and spaeter not in LATER_MODES:
            raise JobError(422, msg("jobs.unknown_later"))
        spec = self._resolve(prompt=prompt, preset=preset, width=width, height=height, art=art, strength=strength,
                             source_image_id=source_image_id, vorlage=vorlage, mask_id=mask_id, upscale=upscale)
        # The expert view always sends its two sliders; at zero nothing is tuned
        tuning = {key: value for key, value in (tuning or {}).items() if value or key not in ("detail", "denoise")}
        if tuning:
            if art != "text":
                raise JobError(422, msg("jobs.tuning"))
            spec["tuning"] = tuning
            if "steps" in tuning:
                spec["steps"] = tuning["steps"]
        if seed is None:
            seed = spec.pop("seed", None)
        if seed is None:
            seed = secrets.randbelow(MAX_SEED + 1)
        if parent_id is None:
            parent_id = spec.pop("parent_id", None)
        spec.pop("seed", None)
        spec.pop("parent_id", None)
        if group:
            spec.update(group=group["id"], group_index=group["index"], group_size=group["size"])
        if anweisung:
            spec["anweisung"] = anweisung
        if prompt_scene:
            # Edit/retouch: the scene prompt of the original (for variants, take over)
            spec["prompt_scene"] = prompt_scene
        if prompt_raw and not spec.get("prompt_raw"):
            spec["prompt_raw"] = prompt_raw
        origin = dict(origin or {})
        if not origin.get("projekt_id") and spec.get("source_image_id"):
            # Edit, upscale: the project of the source image
            source = self.images.get(spec["source_image_id"])
            if source and source.get("projekt_id"):
                origin["projekt_id"] = source["projekt_id"]
        for key in ORIGIN_KEYS:
            if origin.get(key):
                spec[key] = str(origin[key])
        self._apply_project_style(spec)
        if native is not None:
            from . import creative
            if (art != "text" or vorlage or spec.get("references")
                    or set(tuning) - {"detail", "denoise"}):
                raise JobError(422, msg("creative.setting"))
            if len(spec["prompt"]) > 3000:
                raise JobError(422, msg("creative.prompt_long", count=str(len(spec["prompt"]))))
            try:
                meta = creative.queue_metadata(self.native_studio, native)
                spec.update(native=native, native_meta=meta, steps=meta["steps"])
            except (ValueError, KeyError) as exc:
                raise JobError(422, msg("creative.invalid")) from exc
        return self._enqueue(spec, seed=int(seed) & MAX_SEED, parent_id=parent_id, spaeter=spaeter)

    def _apply_project_style(self, spec: dict[str, Any]) -> None:
        """Append the project's image style to the prompt (`prompt_raw` keeps the typed prompt)."""
        from .projects import with_style

        pid = spec.get("projekt_id")
        if not pid or spec.get("art", "text") not in STYLE_ARTS or self.project_style is None:
            return
        try:
            stil = self.project_style(str(pid))
        except Exception:  # noqa: BLE001 - rendering without the style beats not rendering at all
            log.exception("Could not read the project style")
            stil = None
        if not stil:
            spec.pop("projekt_stil", None)
            return
        styled = with_style(spec["prompt"], stil)
        if styled != spec["prompt"]:
            spec.setdefault("prompt_raw", spec["prompt"])
            spec["prompt"] = styled
        spec["projekt_stil"] = stil

    def reserve_sheet(self) -> str:
        """Allocate on the event loop. Startup also checks the highest gallery sheet."""
        sheet = f"B-{self.next_sheet:04d}"
        self.next_sheet += 1
        return sheet

    def _enqueue(self, spec: dict[str, Any], *, seed: int, parent_id: str | None,
                 spaeter: str | None) -> dict[str, Any]:
        """Create a new job with a sheet number and put it into the queue."""
        spec = dict(spec)
        steps = spec.pop("steps", None)
        if steps is None:  # jobs from an older jobs.json
            steps = int(PRESETS[preset_id(spec.get("preset"))]["steps"])
        sheet = self.reserve_sheet()
        job = {
            "id": secrets.token_hex(8),
            "sheet": sheet,
            "prompt": spec.pop("prompt"),
            # No effect at CFG 1.0 (lab a): no longer stored and not passed on
            "negative_prompt": "",
            "preset": spec.pop("preset"),
            "width": spec.pop("width"),
            "height": spec.pop("height"),
            "seed": seed,
            "state": WAITING,
            "phase": PHASE_WAITING,
            "created_at": now_iso(),
            "started_at": None,
            "finished_at": None,
            "expected_seconds": 0.0,
            "progress": 0.0,
            "step": None,
            "step_estimate": 0,
            "steps": steps,
            "image_id": None,
            "error": None,
            "note": None,
            "parent_id": parent_id,
            # Image engine (id), recorded again at the start
            "engine": self.engine.id,
            # "netzteil" | "nacht": render only when nothing else waits (render later)
            "spaeter": spaeter,
            # Why the job does not start right now (battery, space, memory, later): text and kind
            "hold": None,
            "hold_kind": None,
            # Place in the queue (smaller = earlier); dragging and "Up next" change it
            "order": self._next_order(),
            # art, strength, source_image_id, vorlage, mask_id, references, upscale, run_preset, …
            **spec,
        }
        self._expect(job)
        self.jobs[job["id"]] = job
        self._publish(job)
        self._wake.set()
        return job

    def _resolve(self, *, prompt: str, preset: str, width: int, height: int, art: str, strength: float | None,
                 source_image_id: str | None, vorlage: dict[str, Any] | None, mask_id: str | None,
                 upscale: int | None) -> dict[str, Any]:
        """Check and complete a job (size, model, strength, input images)."""
        if art == REFINE:
            raise JobError(410, msg("jobs.final_gone"))
        if art not in ARTS:
            raise JobError(422, msg("jobs.unknown_kind", allowed=", ".join(ARTS)))
        spec: dict[str, Any] = {"art": art, "prompt": prompt, "preset": preset, "width": width, "height": height,
                                "steps": self._preset_steps(preset), "strength": None, "source_image_id": None}
        source = None
        if art in ("bearbeiten", "retusche", "hochskalieren"):
            if not source_image_id:
                raise JobError(422, msg("jobs.source_needed"))
            source = self.images.get(source_image_id)
            if source is None:
                raise JobError(404, msg("jobs.source_gone"))
            if not str(source.get("file") or "").lower().endswith(".png"):
                raise JobError(422, msg("jobs.source_not_png"))
            src_size = (int(source.get("width") or 1), int(source.get("height") or 1))
            spec.update(source_image_id=source["id"], width=src_size[0], height=src_size[1],
                        parent_id=source.get("job_id"))
            if art != "hochskalieren" and src_size not in ALLOWED_SIZES:
                spec["width"], spec["height"] = image_tools.working_size(*src_size)
        if art in ("bearbeiten", "retusche"):
            spec.update(preset="entwurf", strength=EDIT_STRENGTH, steps=self._preset_steps("entwurf", art),
                        model=TURBO_MODEL, seed=source.get("seed") if source else None)
            if art == "retusche" and mask_id == "outpaint":
                spec["mask_id"] = "outpaint"
            elif art == "retusche":
                meta = self.vorlagen.get(mask_id) if (self.vorlagen is not None and mask_id) else None
                if meta is None or meta.get("zweck") != "maske":
                    raise JobError(422, msg("jobs.mask_missing"))
                if not meta.get("anteil"):
                    raise JobError(422, msg("jobs.mask_empty"))
                spec["mask_id"] = mask_id
        elif art == "hochskalieren":
            assert source is not None
            if upscale not in UPSCALERS:
                raise JobError(422, msg("jobs.upscale_factor"))
            if source.get("upscale") or source.get("art") == "hochskalieren":
                raise JobError(422, msg("jobs.already_upscaled"))
            if max(spec["width"], spec["height"]) * int(upscale) > MAX_UPSCALED_SIDE:
                raise JobError(422, msg("jobs.too_large", max=str(MAX_UPSCALED_SIDE)))
            problem = self.engine.upscaler_problem(int(upscale))
            if problem:
                raise JobError(409, problem)
            spec.update(preset=source.get("preset") if source.get("preset") in PRESETS else "entwurf",
                        run_preset="entwurf", strength=0.0, steps=0, upscale=int(upscale),
                        prompt=source.get("prompt") or prompt, seed=source.get("seed"))
        elif art == "vorlage" or vorlage:
            spec.update(self._resolve_vorlage(vorlage, preset))
        # Characters ("@Mia"): description into the prompt, reference photo as another image
        if art in ("text", "vorlage") and self.figuren is not None and "@" in spec["prompt"]:
            from .templates import VorlageError

            try:
                text, found = self.figuren.resolve(spec["prompt"])
            except VorlageError as exc:
                raise JobError(exc.status, exc.detail) from exc
            if found:
                spec["prompt_raw"] = spec["prompt"]  # with "@Name": for again, variants, take over
                spec["prompt"] = text
                refs = [{"art": "figur", "figur_id": f["id"], "name": f["name"], "vorlage_id": f.get("vorlage_id")}
                        for f in found]
                spec["references"] = [r for r in spec.get("references", []) if r] + [r for r in refs if r["vorlage_id"]]
                spec["figuren"] = [f["name"] for f in found]
                # Consistent characters: fixed seed of the first character that has one (a seed in
                # the job itself wins).
                fixed = _figure_seed(found)
                if fixed is not None:
                    spec["seed"] = fixed
        if len(spec.get("references") or []) > 3:
            raise JobError(422, msg("jobs.too_many_references"))
        # Engines that cannot do this kind (stable-diffusion.cpp without an edit model): 409
        problem = self._art_problem(spec["art"], spec.get("references"))
        if problem:
            raise JobError(409, problem)
        if spec.get("references") and self._change_model(spec["art"], spec["references"]):
            # Another model makes the picture, because the chosen one cannot use the photo
            spec["steps"] = self._preset_steps(preset, spec["art"], spec["references"])
        return spec

    def _change_model(self, art: str, references: Any = None) -> str | None:
        find = getattr(self.engine, "change_model", None)  # test fakes may not have it
        other = find(art, len(references or [])) if find is not None else None
        return other["id"] if other else None

    def _preset_steps(self, preset: str, art: str | None = None, references: Any = None) -> int:
        """Steps of a preset on this engine (Draw Things: PRESETS; sd.cpp: the model's preset)."""
        describe = getattr(self.engine, "describe", None)
        try:
            steps = describe(preset, art, len(references or [])).get("steps") if describe is not None else None
        except Exception:  # noqa: BLE001 - fakes, a broken catalog: the Draw Things value
            steps = None
        return int(steps) if isinstance(steps, int) and not isinstance(steps, bool) and steps > 0 \
            else int(PRESETS[preset]["steps"])

    def _memory_needed(self, job: dict[str, Any]) -> int | None:
        """RAM the engine says this job needs (None: the gate's table). Runs in a thread:
        the engine may detect the hardware the first time."""
        if job.get("native"):
            entry = self.native_studio.models.cat.get(job["native"]["name"])
            return entry.runtime_bytes if entry else None
        fn = getattr(self.engine, "memory_needed", None)  # test fakes may not have it
        if fn is None:
            return None
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            params = {}
        if "kind" in params:
            return fn(job["preset"], kind=job.get("art"), references=len(job.get("references") or []),
                      probe=True)
        return fn(job["preset"])

    def _art_problem(self, art: str, references: Any) -> str | None:
        check = getattr(self.engine, "art_problem", None)  # test fakes may not have it
        return check(art, len(references or [])) if check is not None else None

    def _resolve_vorlage(self, vorlage: dict[str, Any] | None, preset: str) -> dict[str, Any]:
        if not vorlage or not vorlage.get("id"):
            raise JobError(422, msg("jobs.photo_needed"))
        meta = self.vorlagen.get(str(vorlage["id"])) if self.vorlagen is not None else None
        if meta is None or meta.get("zweck") != "foto":
            raise JobError(422, msg("jobs.photo_gone"))
        rolle = vorlage.get("rolle") or "ausgang"
        if rolle == "referenz":
            return {"art": "text", "references": [{"art": "foto", "vorlage_id": meta["id"]}],
                    "vorlage": {"id": meta["id"], "rolle": "referenz"}}
        if rolle != "ausgang":
            raise JobError(422, msg("jobs.unknown_role"))
        s = vorlage.get("staerke")
        s = VORLAGE_STRENGTH if s is None else float(s)
        if not VORLAGE_STRENGTH_MIN <= s <= VORLAGE_STRENGTH_MAX:
            raise JobError(422, msg("jobs.photo_strength"))
        return {"art": "vorlage", "strength": round(s, 2), "steps": int(PRESETS[preset]["steps"]),
                "vorlage": {"id": meta["id"], "rolle": "ausgang", "staerke": round(s, 2)}}

    def retry(self, job_id: str) -> dict[str, Any]:
        """"Again": create a failed or cancelled job anew with exactly its kind.

        Takes over kind, input images (source image, photo, mask, references), strength,
        instruction, seed and group. Characters ("@Mia") are resolved again from the
        original prompt, so their current reference photo goes along.
        """
        old = self.jobs.get(job_id)
        if old is None:
            raise JobError(404, msg("jobs.not_found"))
        if old["state"] not in (FAILED, CANCELLED):
            raise JobError(409, msg("jobs.retry_only_failed"))
        spec = {k: json.loads(json.dumps(old[k])) for k in RETRY_KEYS if k in old}
        spec.setdefault("art", "text")
        art = spec["art"]
        if art == REFINE:
            raise JobError(410, msg("jobs.final_gone"))
        _to_turbo(spec)
        if art == "hochskalieren":
            problem = self.engine.upscaler_problem(int(spec.get("upscale") or 2))
            if problem:
                raise JobError(409, problem)
        problem = self._art_problem(art, spec.get("references"))
        if problem:
            raise JobError(409, problem)
        raw = spec.get("prompt_raw")
        if raw and art in ("text", "vorlage") and self.figuren is not None:
            from .templates import VorlageError

            try:
                text, found = self.figuren.resolve(raw)
            except VorlageError as exc:
                raise JobError(exc.status, exc.detail) from exc
            refs = [r for r in spec.get("references") or [] if r.get("art") != "figur"]
            refs += [{"art": "figur", "figur_id": f["id"], "name": f["name"], "vorlage_id": f.get("vorlage_id")}
                     for f in found if f.get("vorlage_id")]
            spec.update(prompt=text, figuren=[f["name"] for f in found] or None)
            if refs:
                spec["references"] = refs
            else:
                spec.pop("references", None)
        if spec.get("projekt_stil") and art in STYLE_ARTS:
            # Style as the first time (even if the project changed it since)
            from .projects import with_style

            spec["prompt"] = with_style(spec["prompt"], spec["projekt_stil"])
        missing = self._missing_input(spec)
        if missing is not None:
            raise JobError(409, missing)
        seed = int(spec.pop("seed", 0) or 0) & MAX_SEED
        parent_id = spec.pop("parent_id", None)
        return self._enqueue({**spec, "retry_of": old["id"]}, seed=seed, parent_id=parent_id, spaeter=None)

    def create_variants(self, count: int, *, seed: int | None = None, **kw: Any) -> list[dict[str, Any]]:
        """Variants ×n: n single jobs with seeds s…s+n-1, as a group.

        Single jobs instead of batchCount: the CLI ignores batchCount, and batchSize is
        slower than single runs (lab d). Single runs are bit-exactly reproducible.
        """
        if not 2 <= int(count) <= MAX_VARIANTS:
            raise JobError(422, msg("jobs.variants_range", max=str(MAX_VARIANTS)))
        if seed is None and self.figuren is not None and "@" in str(kw.get("prompt") or ""):
            # Variants of a character start at its fixed seed (s…s+3)
            try:
                seed = _figure_seed(self.figuren.resolve(str(kw["prompt"]))[1])
            except Exception:  # noqa: BLE001 - create() reports too many characters itself
                seed = None
        base = secrets.randbelow(MAX_SEED + 1) if seed is None else int(seed)
        group = {"id": "g-" + secrets.token_hex(6), "size": int(count)}
        jobs = []
        for i in range(int(count)):
            jobs.append(self.create(seed=(base + i) & MAX_SEED, group={**group, "index": i + 1}, **kw))
        return jobs

    def cancel(self, job_id: str) -> dict[str, Any]:
        """Cancel waiting jobs at once, mark running ones for cancelling.

        For running jobs use `cancel_and_wait`: only after it the engine has stopped
        and the workbench is free.
        """
        job = self.jobs.get(job_id)
        if job is None:
            raise JobError(404, msg("jobs.not_found"))
        if job["state"] in TERMINAL_STATES:
            raise JobError(409, msg("jobs.already_finished"))
        run = self._runs.get(job_id)
        if job["state"] == WAITING:
            # A waiting job can already have a run too (pre-check, waiting for
            # memory): cancel that run as well, otherwise it starts after the
            # check anyway.
            if run is not None:
                run.cancel.set()
            job.update(state=CANCELLED, phase=None, finished_at=now_iso(), note=None, hold=None, hold_kind=None)
            self._publish(job)
            return job
        if run is not None:
            run.cancel.set()
        else:  # should not happen: active job without a run
            job.update(state=CANCELLED, phase=None, finished_at=now_iso(), note=None)
            self._publish(job)
        return job

    async def cancel_and_wait(self, job_id: str) -> dict[str, Any]:
        job = self.cancel(job_id)
        run = self._runs.get(job_id)
        if run is not None and job["state"] in ACTIVE_STATES:
            try:
                await asyncio.wait_for(asyncio.shield(run.finished.wait()), self.cancel_wait_seconds)
            except asyncio.TimeoutError:
                log.warning("Cancelling %s takes longer than expected", job.get("sheet"))
        if job["state"] in (DONE, FAILED):
            # The run had already finished (or failed) before the cancel took effect
            raise JobError(409, msg("jobs.already_finished"))
        return job

    def cancel_waiting(self, ids: list[str]) -> list[str]:
        """"Cancel all waiting": those of `ids` that still wait. One that has started meanwhile goes on."""
        done = []
        for job_id in dict.fromkeys(ids):
            if (job := self.jobs.get(job_id)) is not None and job["state"] == WAITING:
                self.cancel(job_id)
                done.append(job_id)
        return done

    async def restore_cancelled(self, ids: list[str]) -> list[dict[str, Any]]:
        """"Undo" of a cancel: back to the old places in the queue. A started picture begins again."""
        back = []
        for job_id in dict.fromkeys(ids):
            job = self.jobs.get(job_id)
            if job is None or job["state"] != CANCELLED or job.get("art") == REFINE:
                continue
            if (run := self._runs.get(job_id)) is not None:  # its check still winds down and would cancel it again
                try:
                    await asyncio.wait_for(asyncio.shield(run.finished.wait()), self.cancel_wait_seconds)
                except asyncio.TimeoutError:
                    continue
                if job["state"] != CANCELLED:
                    continue
            job.update(state=WAITING, phase=PHASE_WAITING, started_at=None, finished_at=None, progress=0.0,
                       step=None, step_estimate=0, note=None, error=None)
            self._expect(job)
            if self.user_paused:
                self._set_hold(job, user_pause_gate(), publish=False)
            self._publish(job)
            back.append(job)
        if not back:
            raise JobError(409, msg("jobs.restore_only_cancelled"))
        self._wake.set()
        return back

    def set_later(self, job_id: str, spaeter: str | None) -> dict[str, Any]:
        """Set a waiting job to "Render later" or back into the normal order."""
        job = self.jobs.get(job_id)
        if job is None:
            raise JobError(404, msg("jobs.not_found"))
        if job["state"] != WAITING:
            raise JobError(409, msg("jobs.only_waiting_move"))
        if spaeter is not None and spaeter not in LATER_MODES:
            raise JobError(422, msg("jobs.unknown_later"))
        if job.get("spaeter") != spaeter:
            job["spaeter"] = spaeter
            if spaeter is None and job.get("hold_kind") in ("spaeter", "abkuehlen"):
                job.update(hold=None, hold_kind=None)
            self._publish(job)
            self._wake.set()
        return job

    # ---- Control the queue -----------------------------------------------
    def _waiting_job(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if job is None:
            raise JobError(404, msg("jobs.not_found"))
        if job["state"] != WAITING:
            if job.get("sheet"):
                raise JobError(409, msg("jobs.not_waiting", sheet=job["sheet"]))
            raise JobError(409, msg("jobs.not_waiting_unnamed"))
        return job

    def reorder(self, ids: list[str]) -> list[dict[str, Any]]:
        """Put waiting jobs into this order (dragging in the queue).

        Only the named jobs swap places among themselves; all others stay where they
        are. So a new job that arrives at the same time does not interfere.
        """
        wanted = list(dict.fromkeys(ids))
        known = [self.jobs[i] for i in wanted if i in self.jobs]
        if not known:
            raise JobError(404, msg("jobs.not_found"))
        # Jobs that are running or finished by now drop out; the rest are ordered anyway
        jobs = [j for j in known if j["state"] == WAITING]
        if len(jobs) < 2:
            return [self.view(j) for j in jobs]
        slots = sorted(float(j["order"]) if _is_order(j.get("order")) else self._next_order() for j in jobs)
        changed = []
        for job, slot in zip(jobs, slots):
            if job.get("order") != slot:
                job["order"] = slot
                changed.append(job)
        self._publish_many(changed)
        return [self.view(j) for j in jobs]

    def move_next(self, job_id: str) -> dict[str, Any]:
        """\"Up next": to the front of the queue (the running job finishes).

        A job with "Render later" comes back into the normal order, otherwise it would
        stay behind all others despite "Up next".
        """
        job = self._waiting_job(job_id)
        first = min((float(j["order"]) for j in self.waiting() if _is_order(j.get("order")) and j is not job),
                    default=None)
        if first is not None and (not _is_order(job.get("order")) or float(job["order"]) >= first):
            job["order"] = first - 1
        if job.get("spaeter"):
            job["spaeter"] = None
            if job.get("hold_kind") in ("spaeter", "abkuehlen"):
                job.update(hold=None, hold_kind=None)
        self._publish(job)
        self._wake.set()
        return job

    def set_paused(self, paused: bool) -> dict[str, Any]:
        """Pause or resume the queue. A running job finishes."""
        if self.user_paused != paused:
            self.user_paused = paused
            waiting = self.waiting()
            for job in waiting:
                if paused:
                    self._set_hold(job, user_pause_gate(), publish=False)
                elif job.get("hold_kind") == USER_PAUSE_KIND:
                    job.update(hold=None, hold_kind=None)
            self._publish_many(waiting)
            if not waiting:
                self._save_quietly()
                self.on_status()
            self._wake.set()
        return self.queue_status()

    def _save_quietly(self) -> None:
        try:
            self._save()
        except OSError:
            log.exception("Could not write jobs.json")

    def _publish_many(self, jobs: list[dict[str, Any]]) -> None:
        """Save several jobs once, then one event each."""
        if not jobs:
            return
        self._save_quietly()
        for job in jobs:
            self.bus.publish("job", self.view(job))
        self.on_status()

    def wake(self) -> None:
        """Let the worker check again (e.g. power connected, battery pause over)."""
        self._wake.set()

    # ---- Worker -----------------------------------------------------------
    def _set_hold(self, job: dict[str, Any], gate: tuple[str, str] | None, publish: bool = True) -> None:
        kind, text = gate if gate else (None, None)
        if job.get("hold") != text or job.get("hold_kind") != kind:
            job["hold"] = text
            job["hold_kind"] = kind
            if publish:
                self._publish(job)

    def _other_gate(self) -> tuple[str, str] | None:
        """An update waits for the restart, or a schedule is next (Workbench.turn)."""
        if self.update_gate is not None and (gate := self.update_gate()) is not None:
            return gate
        return ("ablauf", msg("jobs.hold.schedule")) if self.workbench.turn else None

    def _next_runnable(self, queue: list[dict[str, Any]], skip: set[str]) -> dict[str, Any] | None:
        """First waiting job that may start now (FIFO, without head-of-line blocking).

        A job whose model is missing does not hold up those behind it. Skipped jobs
        get a note why they wait. Operating rules: battery pause and lack of space stop
        everything; "Render later" only gets its turn when nothing else waits, on power
        (with "nacht" at night) and after the cool-down pause.
        """
        status = self.engine_status
        ops = self.ops
        gate = ops.queue_gate() if ops is not None else None
        if not enterprise.tool_allowed("image"):
            gate = ("richtlinie", msg(enterprise.denied()))  # ordered before the policy changed: keep, do not render
        if self.user_paused:
            gate = user_pause_gate()
        if gate is None:
            gate = self._other_gate()
        normal = [j for j in queue if not j.get("spaeter")]
        later = [j for j in queue if j.get("spaeter")]
        chosen: dict[str, Any] | None = None
        for job in normal:
            self._set_hold(job, gate)
            if gate or chosen is not None or job["id"] in skip:
                continue
            hint = _blocking(status, job)
            if hint is None:
                chosen = job
            else:
                self._set_note(job, hint)
        for job in later:
            reason = gate
            if reason is None and ops is not None:
                reason = ops.later_gate(job.get("spaeter") or "netzteil", others_waiting=bool(normal))
            elif reason is None and normal:
                reason = ("spaeter", msg("jobs.hold.later_after_others"))
            self._set_hold(job, reason)
            if reason or chosen is not None or job["id"] in skip:
                continue
            hint = _blocking(status, job)
            if hint is None:
                chosen = job
            else:
                self._set_note(job, hint)
        return chosen

    async def run_worker(self) -> None:
        tried: set[str] = set()  # already tried without success in this round
        try:
            await self._worker_loop(tried)
        finally:
            self.worker_state = "stopped"

    async def _worker_loop(self, tried: set[str]) -> None:
        while True:
            self.worker_heartbeat = self.clock()
            queue = self.waiting()
            if not queue:
                tried.clear()
                self._wake.clear()
                self.worker_state = "idle"
                await self._wake.wait()
                continue
            job = self._next_runnable(queue, tried)
            if job is None:
                # Nothing can run: wait (a new job wakes us earlier), then check again
                tried.clear()
                self._wake.clear()
                self.worker_state = "sleeping"
                try:
                    await asyncio.wait_for(self._wake.wait(), self.retry_seconds)
                except asyncio.TimeoutError:
                    pass
                try:
                    await self.refresh_engine()
                except Exception:  # noqa: BLE001
                    log.exception("Checking the image engine failed")
                continue
            self.worker_state = "working"
            try:
                retry = await self.process(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the worker must never die
                log.exception("Unexpected error in the image worker (%s)", job.get("sheet"))
                self._fail_unexpected(job, exc)
                retry = True
            if retry:
                tried.add(job["id"])
            else:
                tried.clear()

    def recover_after_crash(self) -> int:
        """After a crash of the worker: queue hanging jobs again.

        A job in an active state without a running run belongs to nobody anymore. An
        orphaned engine is stopped, then the job is back to "wartet" (waiting).
        """
        stale = [j for j in self.jobs.values() if j.get("state") in ACTIVE_STATES and j["id"] not in self._runs]
        if not stale:
            return 0
        try:
            self.engine.kill_orphan()
        except Exception:  # noqa: BLE001
            log.exception("Could not stop the orphaned image engine")
        for job in stale:
            self._started.pop(job["id"], None)
            self._progress.pop(job["id"], None)
            job.update(state=WAITING, started_at=None, progress=0.0, step_estimate=0,
                       step=None, phase=PHASE_WAITING, note=msg("jobs.note.recovered"))
            self._publish(job)
        self._wake.set()
        return len(stale)

    def worker_view(self) -> dict[str, Any]:
        return {"state": self.worker_state}

    def _fail_unexpected(self, job: dict[str, Any], exc: BaseException) -> None:
        self._started.pop(job["id"], None)
        self._progress.pop(job["id"], None)
        if job.get("state") in TERMINAL_STATES:
            return
        job.update(state=FAILED, phase=None, finished_at=now_iso(), note=None,
                   error=msg("jobs.unexpected", error=exc))
        try:
            self._publish(job)
        except Exception:  # noqa: BLE001
            log.exception("Could not save job %s", job.get("sheet"))
            try:
                self.bus.publish("job", self.view(job))
                self.on_status()
            except Exception:  # noqa: BLE001
                pass

    async def poll_engine(self) -> None:
        """Check the engine and model files every 10 s (not during a run)."""
        while True:
            if not self.running():
                try:
                    await self.refresh_engine()
                except Exception:  # noqa: BLE001
                    log.exception("Checking the image engine failed")
            await asyncio.sleep(self.engine_poll_seconds)

    def _set_note(self, job: dict[str, Any], hint: str | None) -> None:
        if job.get("note") != hint:
            job["note"] = hint
            self._publish(job)

    async def process(self, job: dict[str, Any]) -> bool:
        """Process one job. True = try again later (engine not ready)."""
        status = await self.refresh_engine()
        hint = _blocking(status, job)
        if hint:
            self._set_note(job, hint)
            return True

        holder = Holder(
            kind="bild",
            # short: the pill and the footer already name the engine (not "Draw Things Engine" three times)
            label=msg("jobs.holder", sheet=job["sheet"]),
            estimate=float(job.get("expected_seconds") or 0) or None,
            remaining=lambda: self.remaining_seconds(job),
        )

        def on_wait(_info: dict[str, Any]) -> None:
            if job["state"] == WAITING:
                self._set_note(job, msg("jobs.note.wait_for_text"))

        run = _Run()
        self._runs[job["id"]] = run
        try:
            return await self._process_locked(job, holder, on_wait, run)
        finally:
            self._runs.pop(job["id"], None)
            run.finished.set()

    async def _process_locked(self, job, holder, on_wait, run: _Run) -> bool:
        retry = False
        async with self.workbench.hold(holder, on_wait):
            if job["state"] != WAITING:  # cancelled in the meantime
                return False
            # Jobs from an older jobs.json also run on this engine
            engine = self.engine
            job["engine"] = engine.id
            job["note"] = None
            job["hold"] = None
            job["hold_kind"] = None
            # Check the inputs (source image, photo, mask, references) cheaply before Qwen is
            # unloaded: if one is missing (Trash, cleaned up), the job fails right away.
            missing = self._missing_input(job)
            if missing is not None:
                job.update(state=FAILED, phase=None, finished_at=now_iso(), error=missing, hold=None, hold_kind=None)
                self._publish(job)
                return False
            if self.user_paused:
                # Paused while waiting for the workbench: do not start anymore
                return self._requeue(job, user_pause_gate())
            if self.ops is not None:
                # Cheap checks (space, battery pause, engine check) before unloading:
                # otherwise Qwen is unloaded for a render that does not start at all.
                blocked = await self._precheck(job, run)
                if blocked is not None:
                    return blocked
            if self.llm.state != "unloaded" or self.llm.parked:
                job.update(state=UNLOADING, phase=PHASE_LOADING)
                self._publish(job)
                try:
                    await self.llm.unload(reason="bild")
                except Exception as exc:  # noqa: BLE001
                    job.update(state=FAILED, phase=None, finished_at=now_iso(),
                               error=msg("jobs.unload_failed", error=exc))
                    self._publish(job)
                    return False
            if self._cancelled_now(job, run):
                return False
            if self.ops is not None:
                blocked = await self._preflight(job, run)
                if blocked is not None:
                    return blocked
                # Last check right before the start (after minutes of waiting everything may
                # have changed): cancel, "Render later", engine check
                gate = self.ops.engine_check_gate()
                if gate is not None:
                    return self._requeue(job, gate)
            if self._cancelled_now(job, run):
                return False
            if self.user_paused:
                # Paused while Qwen was unloaded or while waiting for memory: do not start
                return self._requeue(job, user_pause_gate())

            self._expect(job)
            try:
                prep, options = await asyncio.to_thread(self._prepare_inputs, job)
            except (JobError, image_tools.BildwerkError, OSError) as exc:
                if self._cancelled_now(job, run):  # Cancelled during the preparation: not an error
                    return False
                detail = exc.detail if isinstance(exc, JobError) else str(exc)
                job.update(state=FAILED, phase=None, finished_at=now_iso(), error=detail, hold=None, hold_kind=None)
                self._publish(job)
                return False
            if self._cancelled_now(job, run):
                # The cancel came while the input images were prepared: do not start the engine
                if prep is not None:
                    shutil.rmtree(prep, ignore_errors=True)
                return False
            # Chip already warm (shortly after another render)? Then the run is no good
            # for learning the throttling from a cold start.
            warm_start = self._warm_start()
            job.update(state=RUNNING, phase=PHASE_LOADING, started_at=now_iso(), progress=0.0,
                       step=None, step_estimate=0, error=None)
            self._started[job["id"]] = self.clock()
            self._publish(job)
            ticker = asyncio.create_task(self._tick(job))

            last_progress: list[EngineProgress] = []

            def on_progress(p: EngineProgress) -> None:
                self._progress[job["id"]] = p
                if not last_progress:
                    last_progress.append(p)

            try:
                # Which model renders is settled now: choosing another one meanwhile changes only the next job
                described = job.get("native_meta") or engine.metadata(job.get("run_preset") or job["preset"], options)
                if job.get("native"):
                    from . import creative
                    result = await creative.queued(self.native_studio, job, on_progress, run.cancel)
                else:
                    result = await engine.generate(
                        preset=job.get("run_preset") or job["preset"],
                        prompt=job["prompt"],
                        negative_prompt="",
                        width=job["width"],
                        height=job["height"],
                        seed=job["seed"],
                        on_progress=on_progress,
                        cancel=run.cancel,
                        options=options,
                    )
            except EngineCancelled:
                job.update(state=CANCELLED, phase=None, finished_at=now_iso(), note=None, error=None)
            except EngineUnavailable as exc:
                if run.cancel.is_set():  # The cancel came during the check: do not quietly queue it again
                    job.update(state=CANCELLED, phase=None, started_at=None, finished_at=now_iso(),
                               progress=0.0, step=None, step_estimate=0, note=None, error=None)
                else:
                    job.update(state=WAITING, phase=PHASE_WAITING, started_at=None, progress=0.0,
                               step=None, step_estimate=0, note=str(exc))
                    retry = True
            except EngineError as exc:
                job.update(state=FAILED, phase=None, finished_at=now_iso(), error=str(exc))
            except asyncio.CancelledError:
                job.update(state=WAITING, phase=PHASE_WAITING, started_at=None, progress=0.0,
                           step=None, step_estimate=0)
                try:
                    self._save()
                except OSError:
                    log.exception("Could not write jobs.json")
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("Image job %s: unexpected error", job["sheet"])
                job.update(state=FAILED, phase=None, finished_at=now_iso(), error=msg("jobs.unexpected", error=exc))
            else:
                try:
                    if run.cancel.is_set():
                        # The cancel came after rendering (while saving): the request applies, drop the image
                        job.update(state=CANCELLED, phase=None, finished_at=now_iso(), note=None, error=None)
                    else:
                        await self._store_result(job, result, described, prep, options,
                                                 last_progress[0] if last_progress else None)
                        self._record_metrics(job, result, last_progress[0] if last_progress else None)
                        self._learn_heat(job, last_progress[0] if last_progress else None, warm_start)
                finally:
                    engine.discard(result)
            finally:
                ticker.cancel()
                if prep is not None:
                    shutil.rmtree(prep, ignore_errors=True)
                self._started.pop(job["id"], None)
                self._progress.pop(job["id"], None)
                if self.ops is not None:
                    self.ops.engine_finished()  # cool-down pause for "Render later"
            if retry:
                # Engine went missing during operation: update the status right away
                try:
                    await self.refresh_engine()
                except Exception:  # noqa: BLE001
                    log.exception("Checking the image engine failed")
            self._publish(job)
            if job["state"] == DONE:
                self.refresh_estimates()
        return retry

    def _cancelled_now(self, job: dict[str, Any], run: _Run) -> bool:
        """Was the job cancelled in the meantime? Then record it as cancelled."""
        if job["state"] == CANCELLED:
            return True
        if run.cancel.is_set():
            job.update(state=CANCELLED, phase=None, finished_at=now_iso(), note=None, hold=None, hold_kind=None)
            self._publish(job)
            return True
        return False

    def _requeue(self, job: dict[str, Any], gate: tuple[str, str] | None) -> bool:
        """Back into the queue (with a reason); True = try again later."""
        job.update(state=WAITING, phase=PHASE_WAITING)
        if gate is None:
            job.update(hold=None, hold_kind=None)
            self._publish(job)
        else:
            self._set_hold(job, gate)
        self._wake.set()
        return True

    async def _precheck(self, job: dict[str, Any], run: _Run) -> bool | None:
        """Before Qwen is unloaded: check space afresh, battery pause, engine check.

        None = go on; True/False = return value for `process` (True: try again later).
        """
        ops = self.ops
        assert ops is not None
        gate = await asyncio.to_thread(ops.disk_check_now)
        if self._cancelled_now(job, run):
            return False
        if gate is None:
            gate = user_pause_gate() if self.user_paused else ops.queue_gate()
        if gate is None:
            gate = self._other_gate()
        if gate is not None:
            return self._requeue(job, gate)
        return None

    async def _preflight(self, job: dict[str, Any], run: _Run) -> bool | None:
        """Right before the engine starts (workbench held, Qwen unloaded).

        Wait for memory if other apps use it (at most `memory_wait_max`). None = go on;
        True/False = return value for `process` (True: try again later).
        """
        ops = self.ops
        assert ops is not None
        started = self.clock()
        while True:
            needed = await asyncio.to_thread(self._memory_needed, job)
            if needed is None:
                gate = await asyncio.to_thread(ops.memory_gate, job["preset"])
            else:  # the engine knows what its model needs (stable-diffusion.cpp)
                gate = await asyncio.to_thread(ops.memory_gate, job["preset"], needed)
            if self._cancelled_now(job, run):
                return False
            if gate is None:
                break
            if self.free_small_models is not None:
                # "Small may run in parallel" does not apply when the render needs the space:
                # unload idle small models (helper, dictation, idle work), then measure again.
                # In every round: a model that was still loading or writing its last token
                # is idle the next time and goes then.
                try:
                    if await self.free_small_models():
                        continue
                except Exception:  # noqa: BLE001
                    log.exception("Could not unload the small models")
            waited = self.clock() - started
            if waited >= ops.memory_wait_max:
                log.warning("%s starts despite low memory (after waiting %d s)", job["sheet"], waited)
                break
            deadline = datetime.now() + timedelta(seconds=max(0.0, ops.memory_wait_max - waited))
            # Waits visibly in the queue (but holds the workbench, Qwen stays unloaded)
            job.update(state=WAITING, phase=PHASE_WAITING)
            self._set_hold(job, (gate[0], msg("jobs.hold.memory_deadline", reason=gate[1],
                                              time=deadline.strftime("%H:%M"))))
            try:
                await asyncio.wait_for(run.cancel.wait(), ops.memory_poll)
            except asyncio.TimeoutError:
                pass
            if self._cancelled_now(job, run):  # cancelled as a waiting job too
                return False
            if job.get("spaeter"):
                # Set to "Render later" while waiting: back into the queue
                return self._requeue(job, None)
            if self.user_paused:
                # Paused while waiting for memory: do not start anymore
                return self._requeue(job, user_pause_gate())
        if job.get("hold"):
            job.update(hold=None, hold_kind=None)
        return None

    def _warm_start(self) -> bool:
        """Did the engine run less than WARM_START_SECONDS ago? Then the chip starts warm."""
        ops = self.ops
        end = getattr(ops, "last_engine_end", None) if ops is not None else None
        if end is None:
            return False
        return ops.clock() - end < WARM_START_SECONDS

    def _thermal_factor(self) -> float | None:
        """Throttle factor for the remaining time: the heat model is measured on the fanless Air
        with the Draw Things Engine; other engines (stable-diffusion.cpp on a PC) use none."""
        return self.waerme.factor if getattr(self.engine, "id", None) != SDCPP_ENGINE_ID else None

    def _learn_heat(self, job: dict[str, Any], progress: EngineProgress | None, warm_start: bool = False) -> None:
        """Learn the throttle factor from a long run (only runs with ≥ 2 min sampling from a cool chip)."""
        if progress is None or self._thermal_factor() is None:
            return
        if warm_start:
            log.info("%s: chip was already warm at the start, throttle factor unchanged", job.get("sheet"))
            return
        try:
            self.waerme.learn(first_rate=progress.first_rate(), last_rate=progress.final_rate(),
                              sampling_seconds=progress.sampling_seconds, steps=progress.steps)
        except Exception:  # noqa: BLE001 - the estimate is secondary
            log.exception("Heat measurement of %s not saved", job.get("sheet"))

    def _record_metrics(self, job: dict[str, Any], result: EngineResult, progress: EngineProgress | None) -> None:
        if self.metrics is None:
            return
        per_step = None
        steps = int(job.get("steps") or PRESETS[preset_id(job["preset"])]["steps"])
        if progress is not None and progress.sampling_started is not None:
            end = progress.finishing_started or progress.step_started
            if end is not None and progress.steps:
                per_step = max(0.0, end - progress.sampling_started) / progress.steps
                steps = progress.steps
        try:
            self.metrics.record_render(preset=timing_kind(job),
                                       seconds=result.seconds, steps=steps,
                                       seconds_per_step=per_step, sheet=job.get("sheet"))
        except Exception:  # noqa: BLE001 - measurements are secondary
            log.exception("Render metrics not saved")

    def _prepare_inputs(self, job: dict[str, Any]) -> tuple[Path | None, RunOptions | None]:
        """Put the input images for the run into a private folder (in a thread).

        Source image exactly at output size, references in a different aspect ratio,
        for retouching with transparency at the marked spots.
        """
        art = job.get("art") or "text"
        refs = job.get("references") or []
        tuning = job.get("tuning") or {}
        if art == "text" and not refs:
            return None, RunOptions(tuning=tuning, steps=tuning.get("steps")) if tuning else None
        import tempfile

        self.engine.work_dir.mkdir(parents=True, exist_ok=True)
        prep = Path(tempfile.mkdtemp(prefix=f"eingabe-{job['id']}-", dir=self.engine.work_dir))
        try:
            images: list[Path] = []
            w, h = int(job["width"]), int(job["height"])
            refit = None
            if art in ("bearbeiten", "retusche", "hochskalieren"):
                src = self._source_path(job)
                canvas = prep / "ausgang.png"
                outpaint = job.get("mask_id") == "outpaint"
                if art != "hochskalieren" and not outpaint and image_tools.needs_refit(src, w, h):
                    refit = image_tools.fit_for_change(
                        src, w, h, prep, self._vorlage_path(job.get("mask_id"), "mask") if art == "retusche" else None)
                elif art == "retusche":
                    if outpaint:
                        refit = image_tools.outpaint_canvas(src, w, h, prep)
                    else:
                        mask = self._vorlage_path(job.get("mask_id"), "mask")
                        image_tools.fit_cover(src, w, h, prep / "original.png")
                        (prep / "maske.png").write_bytes(mask.read_bytes())
                    image_tools.masked_canvas(prep / "original.png", prep / "maske.png", canvas)
                else:
                    image_tools.fit_cover(src, w, h, canvas)
                    if art == "hochskalieren":
                        image_tools.save_alpha(src, prep / "deckkraft.png")
                images.append(canvas)
            elif art == "vorlage":
                photo = self._vorlage_path((job.get("vorlage") or {}).get("id"), "photo")
                canvas = prep / "ausgang.png"
                image_tools.fit_cover(photo, w, h, canvas)
                images.append(canvas)
            for i, ref in enumerate(refs):
                path = self._vorlage_path(ref.get("vorlage_id"), "reference")
                dest = prep / f"referenz-{i + 1}.png"
                image_tools.reference_crop(path, w, h, dest)
                images.append(dest)
            upscale = job.get("upscale")
            options = RunOptions(
                tuning=tuning, images=images,
                strength=job.get("strength") if job.get("strength") is not None else 1.0,
                steps=int(job["steps"]) if job.get("steps") else None,
                model=job.get("model"),
                upscaler=UPSCALERS.get(int(upscale)) if upscale else None,
                upscale_factor=int(upscale or 1),
                kind=art,
                mask=prep / "maske.png" if art == "retusche" else None,
                refit=refit,
            )
            return prep, options
        except BaseException:
            shutil.rmtree(prep, ignore_errors=True)
            raise

    def _missing_input(self, job: dict[str, Any]) -> str | None:
        """Is an input image of the job missing? Then the error message, else None (file check only)."""
        art = job.get("art") or "text"
        try:
            if art in ("bearbeiten", "retusche", "hochskalieren"):
                self._source_path(job)
                if art == "retusche" and job.get("mask_id") != "outpaint":
                    self._vorlage_path(job.get("mask_id"), "mask")
            elif art == "vorlage":
                self._vorlage_path((job.get("vorlage") or {}).get("id"), "photo")
            for ref in job.get("references") or []:
                self._vorlage_path(ref.get("vorlage_id"), "reference")
        except JobError as exc:
            return exc.detail
        return None

    def _source_path(self, job: dict[str, Any]) -> Path:
        source = self.images.get(job.get("source_image_id") or "")
        path = self.images.media_path(source["file"]) if source else None
        if path is None:
            raise JobError(404, msg("jobs.source_gone_trash"))
        return path

    def _vorlage_path(self, vorlage_id: str | None, what: str) -> Path:
        """Path of an uploaded input; `what` is "mask", "photo" or "reference" (for the message)."""
        path = self.vorlagen.path(vorlage_id) if (self.vorlagen is not None and vorlage_id) else None
        if path is None:
            raise JobError(404, msg("jobs.input_gone." + what))
        return path

    def vorlagen_in_use(self) -> set[str]:
        """Templates and masks that unfinished jobs still need (do not clean them up)."""
        used: set[str] = set()
        for job in self.jobs.values():
            if job.get("state") in TERMINAL_STATES:
                continue
            if job.get("mask_id"):
                used.add(str(job["mask_id"]))
            if (job.get("vorlage") or {}).get("id"):
                used.add(str(job["vorlage"]["id"]))
            for ref in job.get("references") or []:
                if ref.get("vorlage_id"):
                    used.add(str(ref["vorlage_id"]))
        return used

    async def _store_result(self, job: dict[str, Any], result: EngineResult, described: dict[str, Any],
                            prep: Path | None = None, options: RunOptions | None = None, progress: EngineProgress | None = None) -> None:
        engine = self.engine
        try:
            if not job.get("tuning"):
                self.timing.record(timing_kind(job), job["width"], job["height"], result.seconds, engine=engine.id,
                                   model=described.get("model_id"))
        except Exception:  # noqa: BLE001 - the estimate is secondary, the image is not
            log.exception("Could not write timing.json")
        art = job.get("art") or "text"
        refit = options.refit if options else None
        out_w, out_h = (refit.output if refit else options.output_size(job["width"], job["height"]) if options
                        else (job["width"], job["height"]))
        meta = {
            "job_id": job["id"],
            "parent_id": job.get("parent_id"),
            "prompt": job["prompt"],
            "preset": job["preset"],
            "width": out_w,
            "height": out_h,
            "seed": job["seed"],
            # engine (id), engine_label, engine_version, model, steps, sampler, …
            **described,
            "seconds": round(result.seconds, 1),
            "created_at": now_iso(),
            "art": art,
        }
        for key in ("strength", "source_image_id", "group", "group_index", "group_size", "figuren", "anweisung",
                    "prompt_raw", "prompt_scene", *ORIGIN_KEYS):
            if job.get(key) is not None:
                meta[key] = job[key]
        if job.get("vorlage"):
            # The id finds the photo again for similar pictures, as long as Studio still has its copy
            meta["vorlage"] = {k: job["vorlage"][k] for k in ("id", "rolle", "staerke") if k in job["vorlage"]}
        if job.get("references"):
            meta["referenzen"] = len(job["references"])
        if progress is not None and progress.steps and art != "text":
            meta["steps_sampled"] = progress.steps  # with strength < 1 the CLI renders only a part
        source = self.images.get(job["source_image_id"]) if job.get("source_image_id") else None
        if art == "hochskalieren":
            meta["upscale"] = job.get("upscale")
            meta["upscaler"] = options.upscaler if options else None
            meta.pop("strength", None)
            if source:
                # Same image, only larger: model, steps and strength of the original
                for key in ("model", "model_name", "steps", "strength", "prompt_raw", "prompt_scene", "anweisung",
                            "figuren", "vorlage"):
                    if source.get(key) is not None:
                        meta[key] = source[key]
        try:
            if job.get("tuning"):
                meta["tuning"] = job["tuning"]
                await asyncio.to_thread(image_tools.finish_details, result.path, job["tuning"])
            # Pillow work and rewriting the PNG (up to 6144 px per side) in a thread, never on the event loop
            await asyncio.to_thread(self._postprocess_file, art, result.path, prep,
                                    image_tools.metadata_items({**meta, "sheet": job["sheet"]}),
                                    job.get("mask_id") == "outpaint", refit)
        except Exception as exc:  # noqa: BLE001
            log.exception("Could not post-process image %s", job["sheet"])
            job.update(state=FAILED, phase=None, finished_at=now_iso(),
                       error=msg("jobs.save_failed", error=exc))
            return
        try:
            image = self.images.adopt(result.path, meta, job["sheet"])
        except Exception as exc:  # noqa: BLE001
            log.exception("Could not save image %s", job["sheet"])
            job.update(state=FAILED, phase=None, finished_at=now_iso(),
                       error=msg("jobs.save_failed", error=exc))
        else:
            job.update(state=DONE, phase=None, finished_at=now_iso(), image_id=image["id"],
                       progress=1.0, step=job["steps"], step_estimate=job["steps"])
            self.bus.publish("image", self.images.decorate(image))
            if self.on_output and art != "hochskalieren":
                self.on_output("image", (job.get("native") or {}).get("name") or described.get("model_id"))

    @staticmethod
    def _postprocess_file(art: str, path: Path, prep: Path | None, items: dict[str, str],
                          outpaint: bool = False, refit: image_tools.Refit | None = None) -> None:
        if prep is not None and art == "retusche" and (refit is None or refit.window is None):
            # Mix the original back outside the mask (lab f: bit-identical outside)
            image_tools.blend_back(prep / "original.png", path, prep / "maske.png", path,
                                   empty_outside=outpaint)
        if prep is not None and refit is not None:
            image_tools.refit(path, prep, refit)
        if prep is not None and art == "hochskalieren":
            image_tools.put_alpha(path, prep / "deckkraft.png")
        path.write_bytes(image_tools.add_png_text(path.read_bytes(), items))

    async def _tick(self, job: dict[str, Any]) -> None:
        """Send at most one event every tick_seconds (0.5 s) during the run."""
        try:
            while job["state"] == RUNNING:
                await asyncio.sleep(self.tick_seconds)
                if job["state"] == RUNNING:
                    self.bus.publish("job", self.view(job))
        except asyncio.CancelledError:
            pass


def _figure_seed(found: list[dict[str, Any]]) -> int | None:
    """Fixed seed of the first found character that has "same seed" switched on."""
    for f in found:
        seed = f.get("seed")
        if f.get("fester_seed", True) and isinstance(seed, int) and not isinstance(seed, bool):
            return int(seed) & MAX_SEED
    return None


def timing_kind(job: dict[str, Any]) -> str:
    """Key for timing.json: runs with an input image take differently long than prompt-only runs."""
    if job.get("native"):
        return f"native-{job['native']['name']}"  # other models take differently long as well
    art = job.get("art") or "text"
    if art == "hochskalieren":
        return f"hochskalieren-x{int(job.get('upscale') or 2)}"
    if art in ("bearbeiten", "retusche", "vorlage") or job.get("change_model"):
        return change_kind(job.get("change_model"))
    return preset_id(job.get("preset"))


def _sheet_number(sheet: Any) -> int | None:
    if isinstance(sheet, str) and sheet.startswith("B-"):
        try:
            return int(sheet[2:])
        except ValueError:
            return None
    return None


def _is_order(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
