"""Bild-Warteschlange: ein Worker, Aufträge nacheinander, echter Fortschritt aus der Bild-Engine."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from . import bildwerk
from .engine import (
    ALLOWED_SIZES,
    EDIT_STRENGTH,
    ENGINE_LABEL,
    PHASE_LOADING,
    PHASE_SAMPLING,
    PHASE_WAITING,
    PRESETS,
    REFINE_STEPS,
    THERMAL_FACTOR,
    REFINE_STRENGTH,
    REFINE_STRENGTH_MAX,
    REFINE_STRENGTH_MIN,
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
)
from .events import EventBus
from .images import ImageStore

if TYPE_CHECKING:
    from .betrieb import Betrieb
    from .diagnose import Metrics
    from .vorlagen import FigurenStore, VorlagenStore
from .llm import LLMService
from .storage import now_iso, write_json
from .timing import Timing, Waerme
from .workbench import Holder, Workbench

WAITING = "wartet"
UNLOADING = "laedt_modell"
RUNNING = "druckt"
DONE = "fertig"
FAILED = "fehler"
CANCELLED = "abgebrochen"

ACTIVE_STATES = {UNLOADING, RUNNING}
TERMINAL_STATES = {DONE, FAILED, CANCELLED}
# Was „Erneut“ von einem Auftrag übernimmt (alles, was das Bild bestimmt)
RETRY_KEYS = ("art", "prompt", "prompt_raw", "prompt_scene", "preset", "run_preset", "width", "height", "steps",
              "strength", "model", "source_image_id", "vorlage", "mask_id", "references", "upscale", "figuren",
              "anweisung", "seed", "parent_id", "group", "group_index", "group_size", "projekt_id", "projekt_stil")

RECENT_LIMIT = 20
# Herkunft eines Auftrags (Chat-Werkzeug, Storyboard, Projekt, Nachtschicht): steht am Auftrag und am Bild
ORIGIN_KEYS = ("chat_id", "storyboard_id", "shot_id", "projekt_id", "nachtschicht_id")
# Aufträge, an deren Prompt der Bildstil eines Projekts gehört (Bearbeiten/Retusche sind Anweisungen)
STYLE_ARTS = ("text", "vorlage", "verfeinern")
KEEP_TERMINAL = 500
MAX_SEED = 2**32 - 1

# Art eines Auftrags (was mit Eingabebildern passiert), siehe LABOR.md:
# text = nur Prompt; verfeinern = Final aus dem Entwurf (img2img); bearbeiten = Anweisung
# auf ein Bild (Turbo, Stärke 1,0); retusche = dasselbe nur in einer Maske; hochskalieren
# = ESRGAN ohne Sampling; vorlage = eigenes Foto als Ausgangsbild mit Stärke.
ARTS = ("text", "verfeinern", "bearbeiten", "retusche", "hochskalieren", "vorlage")
MAX_VARIANTS = 4
# Hochskalierte Bilder dürfen höchstens so breit werden (5K-Hintergrund: 5120 px)
MAX_UPSCALED_SIDE = 6144

WAIT_FOR_TEXT_NOTE = "Wartet, bis die laufende Chat-Antwort fertig ist."
RECOVERED_NOTE = "Nach einem Fehler im Bild-Worker erneut eingereiht."
LATER_MODES = ("netzteil", "nacht")
# Warteschlange von Hand angehalten (Knopf „Pausieren“): kein neuer Auftrag startet
# Startet ein Render so kurz nach dem letzten, ist der Chip noch warm (Lernen der Drosselung)
WARM_START_SECONDS = 300.0
USER_PAUSE_GATE = ("nutzer", "Pausiert: Du hast die Warteschlange angehalten. Der laufende Auftrag rechnet zu Ende.")

log = logging.getLogger("studio.jobs")


class _Run:
    """Laufender Auftrag: Abbruchwunsch und Ende."""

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
    ) -> None:
        self.jobs_file = jobs_file
        # Gelernter Drosselfaktor des Chips für die Restzeit (LABOR.md l)
        self.waerme = waerme or Waerme(jobs_file.parent / "waerme.json", THERMAL_FACTOR)
        # Warteschlange von Hand pausiert (bleibt über einen Neustart erhalten)
        self.user_paused = False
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
        # Betriebsregeln (Akku, Platz, Speicher, Später rechnen); None = keine
        self.ops = ops
        self.metrics = metrics
        # Eigene Fotos und Masken (daten/vorlagen) und Figuren („@Mia“)
        self.vorlagen = vorlagen
        self.figuren = figuren
        # Kleine Modelle (Helfer, Diktat) entladen, wenn ein Render auf Speicher wartet.
        # Liefert True, wenn etwas entladen wurde (dann wird sofort neu gemessen).
        self.free_small_models: Callable[[], Awaitable[bool]] | None = None
        # Bildstil eines Projekts (projekte.py setzt das): Projekt-Id -> Stil oder None
        self.project_style: Callable[[str], str | None] | None = None
        # Beobachter für Aufträge aus dem Chat oder einem Storyboard (bei jeder gespeicherten Änderung)
        self.watchers: list[Callable[[dict[str, Any]], None]] = []
        # Gesundheit des Workers: "idle" (wartet auf Arbeit), "sleeping", "working"
        self.worker_state = "stopped"
        self.worker_heartbeat: float | None = None

        self.jobs: dict[str, dict[str, Any]] = {}
        self.next_sheet = 1
        self.engine_status = EngineStatus(ready=False, detail=f"{ENGINE_LABEL} wird geprüft.")
        self._started: dict[str, float] = {}  # job_id -> clock() beim Start der Engine
        self._progress: dict[str, EngineProgress] = {}  # job_id -> echter Fortschritt
        self._runs: dict[str, _Run] = {}
        self._wake = asyncio.Event()
        self._load()

    # ---- Persistenz -------------------------------------------------------
    def _read_jobs_file(self) -> dict[str, Any]:
        """jobs.json lesen. Ist sie kaputt, bleibt eine Sicherungskopie liegen."""
        try:
            text = self.jobs_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as exc:
            log.error("jobs.json nicht lesbar: %s", exc)
            return {}
        try:
            raw = json.loads(text)
            if not isinstance(raw, dict):
                raise ValueError("kein Objekt")
            return raw
        except ValueError as exc:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = self.jobs_file.with_name(f"{self.jobs_file.name}.defekt-{stamp}")
            try:
                shutil.copy2(self.jobs_file, backup)
                log.error("jobs.json ist beschädigt (%s). Kopie: %s", exc, backup)
            except OSError as copy_exc:
                log.error("jobs.json ist beschädigt (%s), Kopie fehlgeschlagen: %s", exc, copy_exc)
            return {}

    def _load(self) -> None:
        raw = self._read_jobs_file()
        try:
            self.next_sheet = max(1, int(raw.get("next_sheet", 1) or 1))
        except (TypeError, ValueError):
            self.next_sheet = 1
        # Blattnummern werden nie wiederverwendet: auch vorhandene Bilder zählen
        # (falls jobs.json fehlt oder kaputt ist).
        try:
            highest_image = self.images.max_sheet_number()
        except OSError:
            highest_image = 0
        self.next_sheet = max(self.next_sheet, highest_image + 1)
        requeued = False
        self.user_paused = raw.get("pausiert") is True
        for job in raw.get("jobs", []):
            if not isinstance(job, dict) or "id" not in job:
                continue
            if job.get("state") in ACTIVE_STATES:
                # Server wurde während des Auftrags beendet: erneut einreihen
                job.update(state=WAITING, started_at=None, progress=0.0, step_estimate=0,
                           step=None, phase=PHASE_WAITING, note="Nach Neustart erneut eingereiht.")
                requeued = True
            if job.get("state") == WAITING and job.get("engine") != self.engine.id:
                # Wartender Auftrag einer früheren Engine: läuft auf dieser Engine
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
        # Reihenfolge der Warteschlange: Aufträge aus älteren jobs.json bekommen sie nach Alter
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
        write_json(
            self.jobs_file,
            {"next_sheet": self.next_sheet, "pausiert": self.user_paused,
             "jobs": [j for j in jobs if j["id"] not in drop]},
        )

    # ---- Ansichten --------------------------------------------------------
    def view(self, job: dict[str, Any]) -> dict[str, Any]:
        """Auftrag für API und Ereignisse, mit Phase, Schritt und Restzeit."""
        out = dict(job)
        out["engine_label"] = self.engine.label if job.get("engine") == self.engine.id else None
        out.setdefault("art", "text")
        source = self.images.get(job["source_image_id"]) if job.get("source_image_id") else None
        # Live-Vorschau gibt die CLI nicht her (Labor h): die Kachel zeigt das Ausgangsbild gedimmt
        out["source_thumb_url"] = source.get("thumb_url") if source else None
        out["source_sheet"] = source.get("sheet") if source else None
        raw_steps = job.get("steps")
        steps = int(raw_steps) if isinstance(raw_steps, int) else int(PRESETS[job["preset"]]["steps"])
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
                out["remaining_seconds"] = round(prog.remaining(now, expected, self.waerme.factor))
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
        else:  # fehler, abgebrochen
            out.update(phase=None, step=None, remaining_seconds=0, estimated=False)
            out.setdefault("progress", 0.0)
        # älteres Feld, bleibt für bestehende Oberflächen erhalten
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

    def queue_status(self) -> dict[str, Any]:
        run = self.running()
        waiting = self.waiting()
        return {
            "waiting": len(waiting),
            "later": sum(1 for j in waiting if j.get("spaeter")),
            "running": self.view(run) if run else None,
            # von Hand angehalten (Knopf „Pausieren“); Akku/Platz/Engine-Prüfung stehen in betrieb
            "paused": self.user_paused,
        }

    def remaining_seconds(self, job: dict[str, Any]) -> float | None:
        if job["state"] == RUNNING:
            return float(self.view(job)["remaining_seconds"])
        expected = float(job.get("expected_seconds") or 0)
        return expected or None

    # ---- Ereignisse -------------------------------------------------------
    def _publish(self, job: dict[str, Any], save: bool = True) -> None:
        if save and self.watchers and any(job.get(k) for k in ORIGIN_KEYS):
            # Chat-Karte und Storyboard merken sich den Stand ihrer Aufträge
            for watch in list(self.watchers):
                try:
                    watch(job)
                except Exception:  # noqa: BLE001 - der Auftrag selbst geht vor
                    log.exception("Beobachter des Auftrags %s fehlgeschlagen", job.get("sheet"))
        if save:
            try:
                self._save()
            except OSError:
                # z. B. Platte voll: Zustand im Speicher stimmt trotzdem, die
                # Oberfläche soll ihn sehen. Gespeichert wird beim nächsten Mal.
                log.exception("jobs.json konnte nicht geschrieben werden")
        self.bus.publish("job", self.view(job))
        self.on_status()

    def set_engine_status(self, status: EngineStatus) -> None:
        changed = status.as_dict() != self.engine_status.as_dict()
        self.engine_status = status
        if changed:
            self.on_status()

    async def refresh_engine(self) -> EngineStatus:
        """Die Bild-Engine prüfen."""
        status = await asyncio.to_thread(self.engine.check)
        self.set_engine_status(status)
        return status

    def expected_seconds(self, preset: str, width: int, height: int) -> float:
        return round(self.timing.expected(preset, width, height, engine=self.engine.id), 1)

    def expected_for(self, job: dict[str, Any]) -> float:
        """Erwartete Dauer nach Art des Laufs (Verfeinern, Bearbeiten, Hochskalieren haben eigene Messungen)."""
        kind = timing_kind(job)
        return round(self.timing.expected(kind, job["width"], job["height"], engine=self.engine.id), 1)

    # ---- Befehle ----------------------------------------------------------
    def create(
        self,
        *,
        prompt: str,
        preset: str,
        width: int,
        height: int,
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
        """Neuer Auftrag. `origin`: woher er kommt ({"chat_id"} aus dem Chat-Werkzeug,
        {"storyboard_id", "shot_id"} aus einem Storyboard); steht am Auftrag und am Bild."""
        if preset not in PRESETS:
            raise JobError(422, "Unbekannte Qualität. Erlaubt: entwurf, final.")
        if spaeter is not None and spaeter not in LATER_MODES:
            raise JobError(422, "Unbekannter Wert für „Später rechnen“. Erlaubt: netzteil, nacht.")
        spec = self._resolve(prompt=prompt, preset=preset, width=width, height=height, art=art, strength=strength,
                             source_image_id=source_image_id, vorlage=vorlage, mask_id=mask_id, upscale=upscale)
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
            # Bearbeiten/Retusche: der Szenen-Prompt des Originals (für Varianten, Final, Übernehmen)
            spec["prompt_scene"] = prompt_scene
        if prompt_raw and not spec.get("prompt_raw"):
            spec["prompt_raw"] = prompt_raw
        origin = dict(origin or {})
        if not origin.get("projekt_id") and spec.get("source_image_id"):
            # Final, Bearbeitung, Hochskalieren: das Projekt des Ausgangsbildes
            source = self.images.get(spec["source_image_id"])
            if source and source.get("projekt_id"):
                origin["projekt_id"] = source["projekt_id"]
        for key in ORIGIN_KEYS:
            if origin.get(key):
                spec[key] = str(origin[key])
        self._apply_project_style(spec)
        return self._enqueue(spec, seed=int(seed) & MAX_SEED, parent_id=parent_id, spaeter=spaeter)

    def _apply_project_style(self, spec: dict[str, Any]) -> None:
        """Bildstil des Projekts an den Prompt hängen (`prompt_raw` behält den getippten Prompt)."""
        from .projekte import with_style

        pid = spec.get("projekt_id")
        if not pid or spec.get("art", "text") not in STYLE_ARTS or self.project_style is None:
            return
        try:
            stil = self.project_style(str(pid))
        except Exception:  # noqa: BLE001 - ohne Stil rechnen ist besser als gar nicht
            log.exception("Projektstil ließ sich nicht lesen")
            stil = None
        if not stil:
            spec.pop("projekt_stil", None)
            return
        styled = with_style(spec["prompt"], stil)
        if styled != spec["prompt"]:
            spec.setdefault("prompt_raw", spec["prompt"])
            spec["prompt"] = styled
        spec["projekt_stil"] = stil

    def _enqueue(self, spec: dict[str, Any], *, seed: int, parent_id: str | None,
                 spaeter: str | None) -> dict[str, Any]:
        """Neuen Auftrag mit Blattnummer anlegen und in die Schlange stellen."""
        spec = dict(spec)
        steps = spec.pop("steps", None)
        if steps is None:  # Aufträge aus einer älteren jobs.json
            steps = int(PRESETS[spec.get("preset") or "entwurf"]["steps"])
        sheet = f"B-{self.next_sheet:04d}"
        self.next_sheet += 1
        job = {
            "id": secrets.token_hex(8),
            "sheet": sheet,
            "prompt": spec.pop("prompt"),
            # Bei CFG 1,0 wirkungslos (Labor a): wird nicht mehr gespeichert und nicht übergeben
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
            # Bild-Engine (id), beim Start noch einmal festgehalten
            "engine": self.engine.id,
            # "netzteil" | "nacht": erst rechnen, wenn nichts anderes wartet (Später rechnen)
            "spaeter": spaeter,
            # Warum der Auftrag gerade nicht startet (Akku, Platz, Speicher, Später): Text und Art
            "hold": None,
            "hold_kind": None,
            # Platz in der Warteschlange (kleiner = früher); Ziehen und „Als Nächstes“ ändern ihn
            "order": self._next_order(),
            # art, strength, source_image_id, vorlage, mask_id, references, upscale, run_preset, …
            **spec,
        }
        job["expected_seconds"] = self.expected_for(job)
        self.jobs[job["id"]] = job
        self._publish(job)
        self._wake.set()
        return job

    def _resolve(self, *, prompt: str, preset: str, width: int, height: int, art: str, strength: float | None,
                 source_image_id: str | None, vorlage: dict[str, Any] | None, mask_id: str | None,
                 upscale: int | None) -> dict[str, Any]:
        """Auftrag prüfen und vervollständigen (Größe, Modell, Stärke, Eingabebilder)."""
        if art not in ARTS:
            raise JobError(422, "Unbekannte Art. Erlaubt: " + ", ".join(ARTS) + ".")
        spec: dict[str, Any] = {"art": art, "prompt": prompt, "preset": preset, "width": width, "height": height,
                                "steps": int(PRESETS[preset]["steps"]), "strength": None, "source_image_id": None}
        source = None
        if art in ("verfeinern", "bearbeiten", "retusche", "hochskalieren"):
            if not source_image_id:
                raise JobError(422, "Dafür fehlt das Ausgangsbild.")
            source = self.images.get(source_image_id)
            if source is None:
                raise JobError(404, "Das Ausgangsbild gibt es nicht (mehr).")
            if not str(source.get("file") or "").lower().endswith(".png"):
                raise JobError(422, "Dieses Bild ist kein PNG und lässt sich nicht als Ausgangsbild nutzen.")
            src_size = (int(source.get("width") or 0), int(source.get("height") or 0))
            spec.update(source_image_id=source["id"], width=src_size[0], height=src_size[1],
                        parent_id=source.get("job_id"))
            if art != "hochskalieren" and src_size not in ALLOWED_SIZES:
                raise JobError(422, "Hochskalierte Bilder lassen sich nicht weiter bearbeiten. Nimm das Original.")
        if art == "verfeinern":
            s = REFINE_STRENGTH if strength is None else float(strength)
            if not REFINE_STRENGTH_MIN <= s <= REFINE_STRENGTH_MAX:
                raise JobError(422, "Die Stärke fürs Verfeinern liegt zwischen 0,35 und 0,75.")
            spec.update(preset="final", strength=round(s, 2), steps=REFINE_STEPS,
                        seed=source.get("seed") if source else None)
        elif art in ("bearbeiten", "retusche"):
            spec.update(preset="entwurf", strength=EDIT_STRENGTH, steps=int(PRESETS["entwurf"]["steps"]),
                        model=TURBO_MODEL, seed=source.get("seed") if source else None)
            if art == "retusche":
                meta = self.vorlagen.get(mask_id) if (self.vorlagen is not None and mask_id) else None
                if meta is None or meta.get("zweck") != "maske":
                    raise JobError(422, "Die Maske fehlt. Markier zuerst die Stelle, die sich ändern soll.")
                if not meta.get("anteil"):
                    raise JobError(422, "Die Maske ist leer. Markier zuerst die Stelle, die sich ändern soll.")
                spec["mask_id"] = mask_id
        elif art == "hochskalieren":
            assert source is not None
            if upscale not in UPSCALERS:
                raise JobError(422, "Hochskalieren geht mit 2× oder 4×.")
            if source.get("upscale") or source.get("art") == "hochskalieren":
                raise JobError(422, "Dieses Bild ist schon hochskaliert.")
            if max(spec["width"], spec["height"]) * int(upscale) > MAX_UPSCALED_SIDE:
                raise JobError(422, f"So groß geht es nicht (höchstens {MAX_UPSCALED_SIDE} Pixel Kante).")
            problem = self.engine.upscaler_problem(int(upscale))
            if problem:
                raise JobError(409, problem)
            spec.update(preset=source.get("preset") if source.get("preset") in PRESETS else "entwurf",
                        run_preset="entwurf", strength=0.0, steps=0, upscale=int(upscale),
                        prompt=source.get("prompt") or prompt, seed=source.get("seed"))
        elif art == "vorlage" or vorlage:
            spec.update(self._resolve_vorlage(vorlage, preset))
        # Figuren („@Mia“): Beschreibung in den Prompt, Referenzfoto als weiteres Bild
        if art in ("text", "vorlage", "verfeinern") and self.figuren is not None and "@" in spec["prompt"]:
            from .vorlagen import VorlageError

            try:
                text, found = self.figuren.resolve(spec["prompt"])
            except VorlageError as exc:
                raise JobError(exc.status, exc.detail) from exc
            if found:
                spec["prompt_raw"] = spec["prompt"]  # mit „@Name“: für Erneut, Varianten, Übernehmen
                spec["prompt"] = text
                refs = [{"art": "figur", "figur_id": f["id"], "name": f["name"], "vorlage_id": f.get("vorlage_id")}
                        for f in found]
                spec["references"] = [r for r in spec.get("references", []) if r] + [r for r in refs if r["vorlage_id"]]
                spec["figuren"] = [f["name"] for f in found]
                # Konsistente Figuren: fester Seed der ersten Figur, die einen hat (ein Seed im
                # Auftrag selbst geht vor). Bei Verfeinern bleibt der Seed des Entwurfs.
                fixed = _figure_seed(found)
                if fixed is not None and art != "verfeinern":
                    spec["seed"] = fixed
        if len(spec.get("references") or []) > 3:
            raise JobError(422, "Höchstens drei Referenzbilder pro Auftrag.")
        return spec

    def _resolve_vorlage(self, vorlage: dict[str, Any] | None, preset: str) -> dict[str, Any]:
        if not vorlage or not vorlage.get("id"):
            raise JobError(422, "Dafür fehlt das Foto.")
        meta = self.vorlagen.get(str(vorlage["id"])) if self.vorlagen is not None else None
        if meta is None or meta.get("zweck") != "foto":
            raise JobError(422, "Das Foto gibt es nicht (mehr). Bitte neu hochladen.")
        rolle = vorlage.get("rolle") or "ausgang"
        if rolle == "referenz":
            return {"art": "text", "references": [{"art": "foto", "vorlage_id": meta["id"]}]}
        if rolle != "ausgang":
            raise JobError(422, "Unbekannte Rolle. Erlaubt: ausgang, referenz.")
        s = vorlage.get("staerke")
        s = VORLAGE_STRENGTH if s is None else float(s)
        if not VORLAGE_STRENGTH_MIN <= s <= VORLAGE_STRENGTH_MAX:
            raise JobError(422, "Die Stärke für ein Foto liegt zwischen 0,3 und 1,0.")
        steps = REFINE_STEPS if preset == "final" else int(PRESETS["entwurf"]["steps"])
        return {"art": "vorlage", "strength": round(s, 2), "steps": steps,
                "vorlage": {"id": meta["id"], "rolle": "ausgang", "staerke": round(s, 2)}}

    def retry(self, job_id: str) -> dict[str, Any]:
        """„Erneut“: einen fehlgeschlagenen oder abgebrochenen Auftrag mit genau seiner Art neu anlegen.

        Übernimmt Art, Eingabebilder (Ausgangsbild, Foto, Maske, Referenzen), Stärke,
        Anweisung, Seed und Gruppe. Figuren („@Mia“) werden aus dem ursprünglichen Prompt
        neu aufgelöst, damit ihr aktuelles Referenzfoto mitgeht.
        """
        old = self.jobs.get(job_id)
        if old is None:
            raise JobError(404, "Auftrag nicht gefunden.")
        if old["state"] not in (FAILED, CANCELLED):
            raise JobError(409, "Nur fehlgeschlagene oder abgebrochene Aufträge lassen sich erneut starten.")
        spec = {k: json.loads(json.dumps(old[k])) for k in RETRY_KEYS if k in old}
        spec.setdefault("art", "text")
        art = spec["art"]
        if art == "hochskalieren":
            problem = self.engine.upscaler_problem(int(spec.get("upscale") or 2))
            if problem:
                raise JobError(409, problem)
        raw = spec.get("prompt_raw")
        if raw and art in ("text", "vorlage", "verfeinern") and self.figuren is not None:
            from .vorlagen import VorlageError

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
            # Stil wie beim ersten Mal (auch wenn das Projekt ihn inzwischen geändert hat)
            from .projekte import with_style

            spec["prompt"] = with_style(spec["prompt"], spec["projekt_stil"])
        missing = self._missing_input(spec)
        if missing is not None:
            raise JobError(409, missing)
        seed = int(spec.pop("seed", 0) or 0) & MAX_SEED
        parent_id = spec.pop("parent_id", None)
        return self._enqueue(spec, seed=seed, parent_id=parent_id, spaeter=None)

    def create_variants(self, count: int, *, seed: int | None = None, **kw: Any) -> list[dict[str, Any]]:
        """Varianten ×n: n einzelne Aufträge mit Seed s…s+n-1, als Gruppe.

        Einzelaufträge statt batchCount: batchCount ignoriert die CLI, batchSize ist
        langsamer als einzelne Läufe (Labor d). Einzelne Läufe sind bitgenau reproduzierbar.
        """
        if not 2 <= int(count) <= MAX_VARIANTS:
            raise JobError(422, f"Varianten: 2 bis {MAX_VARIANTS}.")
        if seed is None and self.figuren is not None and "@" in str(kw.get("prompt") or ""):
            # Varianten einer Figur starten bei ihrem festen Seed (s…s+3)
            try:
                seed = _figure_seed(self.figuren.resolve(str(kw["prompt"]))[1])
            except Exception:  # noqa: BLE001 - zu viele Figuren meldet create() gleich selbst
                seed = None
        base = secrets.randbelow(MAX_SEED + 1) if seed is None else int(seed)
        group = {"id": "g-" + secrets.token_hex(6), "size": int(count)}
        jobs = []
        for i in range(int(count)):
            jobs.append(self.create(seed=(base + i) & MAX_SEED, group={**group, "index": i + 1}, **kw))
        return jobs

    def cancel(self, job_id: str) -> dict[str, Any]:
        """Wartende Aufträge sofort abbrechen, laufende zum Abbruch anmelden.

        Für laufende Aufträge `cancel_and_wait` benutzen: erst danach ist die
        Engine beendet und die Werkbank frei.
        """
        job = self.jobs.get(job_id)
        if job is None:
            raise JobError(404, "Auftrag nicht gefunden.")
        if job["state"] in TERMINAL_STATES:
            raise JobError(409, "Der Auftrag ist schon beendet.")
        run = self._runs.get(job_id)
        if job["state"] == WAITING:
            # Auch ein wartender Auftrag kann schon einen Lauf haben (Vorprüfung,
            # Warten auf Arbeitsspeicher): dann den Lauf mit abbrechen, sonst startet
            # er nach der Prüfung trotzdem.
            if run is not None:
                run.cancel.set()
            job.update(state=CANCELLED, phase=None, finished_at=now_iso(), note=None, hold=None, hold_kind=None)
            self._publish(job)
            return job
        if run is not None:
            run.cancel.set()
        else:  # sollte nicht vorkommen: aktiver Auftrag ohne Lauf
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
                log.warning("Abbruch von %s dauert länger als erwartet", job.get("sheet"))
        if job["state"] in (DONE, FAILED):
            # Der Lauf war schon fertig (bzw. gescheitert), bevor der Abbruch griff
            raise JobError(409, "Der Auftrag ist schon beendet.")
        return job

    def promote(self, job_id: str, spaeter: str | None = None, art: str = "verfeinern",
                strength: float | None = None, origin: dict[str, Any] | None = None) -> dict[str, Any]:
        """Final aus einem Entwurf: standardmäßig als Verfeinerung des Entwurfsbildes (img2img).

        art="text" rechnet frei neu (Basismodell, 40 Schritte, anderes Bild).
        """
        src = self.jobs.get(job_id)
        if src is None:
            raise JobError(404, "Auftrag nicht gefunden.")
        # Mit „@Figur“ (wird neu aufgelöst) bzw. bei Bearbeitungen der Szenen-Prompt, nicht die Anweisung
        prompt = src.get("prompt_raw") or src.get("prompt_scene") or src["prompt"]
        if art == "verfeinern":
            image_id = src.get("image_id")
            if not image_id or self.images.get(image_id) is None:
                raise JobError(409, "Der Entwurf ist noch nicht fertig. Verfeinern geht erst mit dem Bild; "
                                    "„Frei neu rechnen“ geht sofort.")
            return self.create(prompt=prompt, preset="final", width=src["width"], height=src["height"],
                               seed=src["seed"], parent_id=src["id"], spaeter=spaeter, art="verfeinern",
                               strength=strength, source_image_id=image_id, origin=origin)
        if art != "text":
            raise JobError(422, "Final geht als Verfeinerung oder frei.")
        return self.create(
            prompt=prompt,
            preset="final",
            width=src["width"],
            height=src["height"],
            seed=src["seed"],
            parent_id=src["id"],
            spaeter=spaeter,
            origin={**({"projekt_id": src["projekt_id"]} if src.get("projekt_id") else {}), **(origin or {})},
        )

    def set_later(self, job_id: str, spaeter: str | None) -> dict[str, Any]:
        """Wartenden Auftrag auf „Später rechnen“ setzen oder zurück in die normale Reihe."""
        job = self.jobs.get(job_id)
        if job is None:
            raise JobError(404, "Auftrag nicht gefunden.")
        if job["state"] != WAITING:
            raise JobError(409, "Nur wartende Aufträge lassen sich verschieben.")
        if spaeter is not None and spaeter not in LATER_MODES:
            raise JobError(422, "Unbekannter Wert für „Später rechnen“. Erlaubt: netzteil, nacht.")
        if job.get("spaeter") != spaeter:
            job["spaeter"] = spaeter
            if spaeter is None and job.get("hold_kind") in ("spaeter", "abkuehlen"):
                job.update(hold=None, hold_kind=None)
            self._publish(job)
            self._wake.set()
        return job

    # ---- Warteschlange steuern ---------------------------------------------
    def _waiting_job(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if job is None:
            raise JobError(404, "Auftrag nicht gefunden.")
        if job["state"] != WAITING:
            raise JobError(409, f"{job.get('sheet') or 'Der Auftrag'} wartet nicht mehr.")
        return job

    def reorder(self, ids: list[str]) -> list[dict[str, Any]]:
        """Wartende Aufträge in diese Reihenfolge bringen (Ziehen in der Warteschlange).

        Nur die genannten Aufträge tauschen ihre Plätze untereinander; alle anderen
        bleiben, wo sie sind. So stört ein neuer Auftrag, der gleichzeitig ankommt, nicht.
        """
        wanted = list(dict.fromkeys(ids))
        known = [self.jobs[i] for i in wanted if i in self.jobs]
        if not known:
            raise JobError(404, "Auftrag nicht gefunden.")
        # Wer inzwischen läuft oder fertig ist, fällt heraus; die übrigen ordnen sich trotzdem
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
        """„Als Nächstes“: an den Anfang der Warteschlange (der laufende Auftrag rechnet zu Ende).

        Ein Auftrag mit „Später rechnen“ kommt dabei zurück in die normale Reihe, sonst
        bliebe er trotz „Als Nächstes“ hinter allen anderen.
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
        """Warteschlange anhalten oder fortsetzen. Ein laufender Auftrag rechnet zu Ende."""
        if self.user_paused != paused:
            self.user_paused = paused
            waiting = self.waiting()
            for job in waiting:
                if paused:
                    self._set_hold(job, USER_PAUSE_GATE, publish=False)
                elif job.get("hold_kind") == USER_PAUSE_GATE[0]:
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
            log.exception("jobs.json konnte nicht geschrieben werden")

    def _publish_many(self, jobs: list[dict[str, Any]]) -> None:
        """Mehrere Aufträge einmal speichern, dann je ein Ereignis."""
        if not jobs:
            return
        self._save_quietly()
        for job in jobs:
            self.bus.publish("job", self.view(job))
        self.on_status()

    def wake(self) -> None:
        """Worker neu prüfen lassen (z. B. Netzteil angeschlossen, Akku-Pause vorbei)."""
        self._wake.set()

    # ---- Worker -----------------------------------------------------------
    def _set_hold(self, job: dict[str, Any], gate: tuple[str, str] | None, publish: bool = True) -> None:
        kind, text = gate if gate else (None, None)
        if job.get("hold") != text or job.get("hold_kind") != kind:
            job["hold"] = text
            job["hold_kind"] = kind
            if publish:
                self._publish(job)

    def _next_runnable(self, queue: list[dict[str, Any]], skip: set[str]) -> dict[str, Any] | None:
        """Ersten wartenden Auftrag, der jetzt starten darf (FIFO, ohne Kopfblockade).

        Fehlt nur das Final-Modell, laufen Entwürfe dahinter trotzdem. Übersprungene
        Aufträge bekommen den Hinweis, warum sie warten. Betriebsregeln: Akku-Pause und
        Platzmangel halten alles an; „Später rechnen“ kommt nur dran, wenn sonst nichts
        wartet, am Netzteil (bei „nacht“ nachts) und nach der Abkühlpause.
        """
        status = self.engine_status
        ops = self.ops
        gate = ops.queue_gate() if ops is not None else None
        if self.user_paused:
            gate = USER_PAUSE_GATE
        normal = [j for j in queue if not j.get("spaeter")]
        later = [j for j in queue if j.get("spaeter")]
        chosen: dict[str, Any] | None = None
        for job in normal:
            self._set_hold(job, gate)
            if gate or chosen is not None or job["id"] in skip:
                continue
            hint = status.blocking(job.get("run_preset") or job["preset"])
            if hint is None:
                chosen = job
            else:
                self._set_note(job, hint)
        for job in later:
            reason = gate
            if reason is None and ops is not None:
                reason = ops.later_gate(job.get("spaeter") or "netzteil", others_waiting=bool(normal))
            elif reason is None and normal:
                reason = ("spaeter", "Später rechnen: startet, wenn die anderen Aufträge fertig sind.")
            self._set_hold(job, reason)
            if reason or chosen is not None or job["id"] in skip:
                continue
            hint = status.blocking(job.get("run_preset") or job["preset"])
            if hint is None:
                chosen = job
            else:
                self._set_note(job, hint)
        return chosen

    async def run_worker(self) -> None:
        tried: set[str] = set()  # in dieser Runde schon erfolglos versucht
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
                # Nichts lauffähig: warten (ein neuer Auftrag weckt früher), dann neu prüfen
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
                    log.exception("Prüfung der Bild-Engine fehlgeschlagen")
                continue
            self.worker_state = "working"
            try:
                retry = await self.process(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - der Worker darf nie sterben
                log.exception("Unerwarteter Fehler im Bild-Worker (%s)", job.get("sheet"))
                self._fail_unexpected(job, exc)
                retry = True
            if retry:
                tried.add(job["id"])
            else:
                tried.clear()

    def recover_after_crash(self) -> int:
        """Nach einem Absturz des Workers: hängende Aufträge wieder einreihen.

        Ein Auftrag in einem aktiven Zustand ohne laufenden Lauf gehört niemandem mehr.
        Eine verwaiste Engine wird beendet, dann steht der Auftrag wieder auf „wartet“.
        """
        stale = [j for j in self.jobs.values() if j.get("state") in ACTIVE_STATES and j["id"] not in self._runs]
        if not stale:
            return 0
        try:
            self.engine.kill_orphan()
        except Exception:  # noqa: BLE001
            log.exception("Verwaiste Bild-Engine ließ sich nicht beenden")
        for job in stale:
            self._started.pop(job["id"], None)
            self._progress.pop(job["id"], None)
            job.update(state=WAITING, started_at=None, progress=0.0, step_estimate=0,
                       step=None, phase=PHASE_WAITING, note=RECOVERED_NOTE)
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
                   error=f"Unerwarteter Fehler: {exc}")
        try:
            self._publish(job)
        except Exception:  # noqa: BLE001
            log.exception("Auftrag %s konnte nicht gespeichert werden", job.get("sheet"))
            try:
                self.bus.publish("job", self.view(job))
                self.on_status()
            except Exception:  # noqa: BLE001
                pass

    async def poll_engine(self) -> None:
        """Engine und Modelldateien alle 10 s prüfen (nicht während eines Laufs)."""
        while True:
            if not self.running():
                try:
                    await self.refresh_engine()
                except Exception:  # noqa: BLE001
                    log.exception("Prüfung der Bild-Engine fehlgeschlagen")
            await asyncio.sleep(self.engine_poll_seconds)

    def _set_note(self, job: dict[str, Any], hint: str | None) -> None:
        if job.get("note") != hint:
            job["note"] = hint
            self._publish(job)

    async def process(self, job: dict[str, Any]) -> bool:
        """Einen Auftrag abarbeiten. True = später erneut versuchen (Engine nicht bereit)."""
        status = await self.refresh_engine()
        hint = status.blocking(job.get("run_preset") or job["preset"])
        if hint:
            self._set_note(job, hint)
            return True

        holder = Holder(
            kind="bild",
            # kurz: Pille und Fußzeile nennen die Engine schon (nicht dreimal „Draw Things Engine“)
            label=f"Bildauftrag {job['sheet']} rechnet",
            estimate=float(job.get("expected_seconds") or 0) or None,
            remaining=lambda: self.remaining_seconds(job),
        )

        def on_wait(_info: dict[str, Any]) -> None:
            if job["state"] == WAITING:
                self._set_note(job, WAIT_FOR_TEXT_NOTE)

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
            if job["state"] != WAITING:  # inzwischen abgebrochen
                return False
            # Auch Aufträge aus einer älteren jobs.json laufen auf dieser Engine
            engine = self.engine
            job["engine"] = engine.id
            job["note"] = None
            job["hold"] = None
            job["hold_kind"] = None
            # Eingaben (Ausgangsbild, Foto, Maske, Referenzen) billig prüfen, bevor Qwen
            # entladen wird: fehlt eins (Papierkorb, aufgeräumt), scheitert der Auftrag gleich.
            missing = self._missing_input(job)
            if missing is not None:
                job.update(state=FAILED, phase=None, finished_at=now_iso(), error=missing, hold=None, hold_kind=None)
                self._publish(job)
                return False
            if self.user_paused:
                # Während des Wartens auf die Werkbank pausiert: nicht mehr starten
                return self._requeue(job, USER_PAUSE_GATE)
            if self.ops is not None:
                # Billige Prüfungen (Platz, Akku-Pause, Engine-Prüfung) vor dem Entladen:
                # sonst wird Qwen für einen Render entladen, der gar nicht startet.
                blocked = await self._precheck(job, run)
                if blocked is not None:
                    return blocked
            if self.llm.state != "unloaded":
                job.update(state=UNLOADING, phase=PHASE_LOADING)
                self._publish(job)
                try:
                    await self.llm.unload(reason="bild")
                except Exception as exc:  # noqa: BLE001
                    job.update(state=FAILED, phase=None, finished_at=now_iso(),
                               error=f"Textmodell konnte nicht entladen werden: {exc}")
                    self._publish(job)
                    return False
            if self._cancelled_now(job, run):
                return False
            if self.ops is not None:
                blocked = await self._preflight(job, run)
                if blocked is not None:
                    return blocked
                # Letzte Prüfung direkt vor dem Start (nach Minuten Warten kann sich
                # alles geändert haben): Abbruch, „Später rechnen“, Engine-Prüfung
                gate = self.ops.engine_check_gate()
                if gate is not None:
                    return self._requeue(job, gate)
            if self._cancelled_now(job, run):
                return False
            if self.user_paused:
                # Pausiert, während Qwen entladen wurde oder auf Speicher gewartet: nicht starten
                return self._requeue(job, USER_PAUSE_GATE)

            job["expected_seconds"] = self.expected_for(job)
            try:
                prep, options = await asyncio.to_thread(self._prepare_inputs, job)
            except (JobError, bildwerk.BildwerkError, OSError) as exc:
                if self._cancelled_now(job, run):  # Abbruch während der Vorbereitung: nicht als Fehler
                    return False
                detail = exc.detail if isinstance(exc, JobError) else str(exc)
                job.update(state=FAILED, phase=None, finished_at=now_iso(), error=detail, hold=None, hold_kind=None)
                self._publish(job)
                return False
            if self._cancelled_now(job, run):
                # Abbruch kam, während die Eingabebilder vorbereitet wurden: Engine nicht starten
                if prep is not None:
                    shutil.rmtree(prep, ignore_errors=True)
                return False
            # Chip schon warm (kurz nach einem anderen Render)? Dann taugt der Lauf nicht,
            # um die Drosselung ab kaltem Start zu lernen.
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
                if run.cancel.is_set():  # Abbruch kam während der Prüfung: nicht still neu einreihen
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
                    log.exception("jobs.json konnte nicht geschrieben werden")
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("Bildauftrag %s: unerwarteter Fehler", job["sheet"])
                job.update(state=FAILED, phase=None, finished_at=now_iso(), error=f"Unerwarteter Fehler: {exc}")
            else:
                try:
                    if run.cancel.is_set():
                        # Abbruch kam nach dem Rechnen (beim Speichern): Wunsch gilt, Bild verwerfen
                        job.update(state=CANCELLED, phase=None, finished_at=now_iso(), note=None, error=None)
                    else:
                        await self._store_result(job, result, prep, options,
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
                    self.ops.engine_finished()  # Abkühlpause für „Später rechnen“
            if retry:
                # Engine fehlt mitten im Betrieb: Status gleich aktualisieren
                try:
                    await self.refresh_engine()
                except Exception:  # noqa: BLE001
                    log.exception("Prüfung der Bild-Engine fehlgeschlagen")
            self._publish(job)
        return retry

    def _cancelled_now(self, job: dict[str, Any], run: _Run) -> bool:
        """Wurde der Auftrag inzwischen abgebrochen? Dann als abgebrochen festhalten."""
        if job["state"] == CANCELLED:
            return True
        if run.cancel.is_set():
            job.update(state=CANCELLED, phase=None, finished_at=now_iso(), note=None, hold=None, hold_kind=None)
            self._publish(job)
            return True
        return False

    def _requeue(self, job: dict[str, Any], gate: tuple[str, str] | None) -> bool:
        """Zurück in die Schlange (mit Grund); True = später erneut versuchen."""
        job.update(state=WAITING, phase=PHASE_WAITING)
        if gate is None:
            job.update(hold=None, hold_kind=None)
            self._publish(job)
        else:
            self._set_hold(job, gate)
        self._wake.set()
        return True

    async def _precheck(self, job: dict[str, Any], run: _Run) -> bool | None:
        """Vor dem Entladen von Qwen: Platz frisch prüfen, Akku-Pause, Engine-Prüfung.

        None = weiter; True/False = Rückgabewert für `process` (True: später erneut).
        """
        ops = self.ops
        assert ops is not None
        gate = await asyncio.to_thread(ops.disk_check_now)
        if self._cancelled_now(job, run):
            return False
        if gate is None:
            gate = USER_PAUSE_GATE if self.user_paused else ops.queue_gate()
        if gate is not None:
            return self._requeue(job, gate)
        return None

    async def _preflight(self, job: dict[str, Any], run: _Run) -> bool | None:
        """Direkt vor dem Engine-Start (Werkbank gehalten, Qwen entladen).

        Auf Arbeitsspeicher warten, wenn andere Apps ihn belegen (höchstens
        `memory_wait_max`). None = weiter; True/False = Rückgabewert für `process`
        (True: später erneut).
        """
        ops = self.ops
        assert ops is not None
        started = self.clock()
        while True:
            gate = await asyncio.to_thread(ops.memory_gate, job["preset"])
            if self._cancelled_now(job, run):
                return False
            if gate is None:
                break
            if self.free_small_models is not None:
                # „Klein darf parallel“ gilt nicht, wenn der Render den Platz braucht:
                # untätige kleine Modelle (Helfer, Diktat, Leerlauf) entladen, dann neu messen.
                # In jeder Runde: Ein Modell, das eben noch lud oder sein letztes Token schrieb,
                # ist beim nächsten Mal untätig und geht dann.
                try:
                    if await self.free_small_models():
                        continue
                except Exception:  # noqa: BLE001
                    log.exception("Kleine Modelle ließen sich nicht entladen")
            waited = self.clock() - started
            if waited >= ops.memory_wait_max:
                log.warning("%s startet trotz knappem Arbeitsspeicher (nach %d s Warten)", job["sheet"], waited)
                break
            deadline = datetime.now() + timedelta(seconds=max(0.0, ops.memory_wait_max - waited))
            # Wartet sichtbar in der Schlange (hält aber die Werkbank, Qwen bleibt entladen)
            job.update(state=WAITING, phase=PHASE_WAITING)
            self._set_hold(job, (gate[0], f"{gate[1]} Startet spätestens {deadline.strftime('%H:%M')}."))
            try:
                await asyncio.wait_for(run.cancel.wait(), ops.memory_poll)
            except asyncio.TimeoutError:
                pass
            if self._cancelled_now(job, run):  # auch als wartender Auftrag abgebrochen
                return False
            if job.get("spaeter"):
                # Während des Wartens auf „Später rechnen“ gestellt: zurück in die Schlange
                return self._requeue(job, None)
            if self.user_paused:
                # Während des Wartens auf Speicher pausiert: nicht mehr starten
                return self._requeue(job, USER_PAUSE_GATE)
        if job.get("hold"):
            job.update(hold=None, hold_kind=None)
        return None

    def _warm_start(self) -> bool:
        """Lief die Engine vor weniger als WARM_START_SECONDS? Dann startet der Chip schon warm."""
        ops = self.ops
        end = getattr(ops, "last_engine_end", None) if ops is not None else None
        if end is None:
            return False
        return ops.clock() - end < WARM_START_SECONDS

    def _learn_heat(self, job: dict[str, Any], progress: EngineProgress | None, warm_start: bool = False) -> None:
        """Drosselfaktor aus einem langen Lauf lernen (nur Läufe mit ≥ 2 min Sampling ab kühlem Chip)."""
        if progress is None:
            return
        if warm_start:
            log.info("%s: Chip war beim Start schon warm, Drosselfaktor bleibt", job.get("sheet"))
            return
        try:
            self.waerme.learn(first_rate=progress.first_rate(), last_rate=progress.final_rate(),
                              sampling_seconds=progress.sampling_seconds, steps=progress.steps)
        except Exception:  # noqa: BLE001 - Schätzung ist zweitrangig
            log.exception("Wärme-Messung von %s nicht gespeichert", job.get("sheet"))

    def _record_metrics(self, job: dict[str, Any], result: EngineResult, progress: EngineProgress | None) -> None:
        if self.metrics is None:
            return
        per_step = None
        steps = int(job.get("steps") or PRESETS[job["preset"]]["steps"])
        if progress is not None and progress.sampling_started is not None:
            end = progress.finishing_started or progress.step_started
            if end is not None and progress.steps:
                per_step = max(0.0, end - progress.sampling_started) / progress.steps
                steps = progress.steps
        try:
            self.metrics.record_render(preset=job["preset"] if job.get("art", "text") == "text" else timing_kind(job),
                                       seconds=result.seconds, steps=steps,
                                       seconds_per_step=per_step, sheet=job.get("sheet"))
        except Exception:  # noqa: BLE001 - Messwerte sind zweitrangig
            log.exception("Messwerte des Renders nicht gespeichert")

    def _prepare_inputs(self, job: dict[str, Any]) -> tuple[Path | None, RunOptions | None]:
        """Eingabebilder für den Lauf in einen privaten Ordner legen (im Thread).

        Ausgangsbild exakt in Ausgabegröße, Referenzen in anderem Seitenverhältnis,
        bei der Retusche mit Transparenz an den markierten Stellen.
        """
        art = job.get("art") or "text"
        refs = job.get("references") or []
        if art == "text" and not refs:
            return None, None
        import tempfile

        self.engine.work_dir.mkdir(parents=True, exist_ok=True)
        prep = Path(tempfile.mkdtemp(prefix=f"eingabe-{job['id']}-", dir=self.engine.work_dir))
        try:
            images: list[Path] = []
            w, h = int(job["width"]), int(job["height"])
            if art in ("verfeinern", "bearbeiten", "retusche", "hochskalieren"):
                src = self._source_path(job)
                canvas = prep / "ausgang.png"
                if art == "retusche":
                    mask = self._vorlage_path(job.get("mask_id"), "Die Maske")
                    bildwerk.fit_cover(src, w, h, prep / "original.png")
                    (prep / "maske.png").write_bytes(mask.read_bytes())
                    bildwerk.masked_canvas(prep / "original.png", prep / "maske.png", canvas)
                else:
                    bildwerk.fit_cover(src, w, h, canvas)
                images.append(canvas)
            elif art == "vorlage":
                photo = self._vorlage_path((job.get("vorlage") or {}).get("id"), "Das Foto")
                canvas = prep / "ausgang.png"
                bildwerk.fit_cover(photo, w, h, canvas)
                images.append(canvas)
            for i, ref in enumerate(refs):
                path = self._vorlage_path(ref.get("vorlage_id"), "Das Referenzfoto")
                dest = prep / f"referenz-{i + 1}.png"
                bildwerk.reference_crop(path, w, h, dest)
                images.append(dest)
            upscale = job.get("upscale")
            options = RunOptions(
                images=images,
                strength=job.get("strength") if job.get("strength") is not None else 1.0,
                steps=int(job["steps"]) if job.get("steps") else None,
                model=job.get("model"),
                upscaler=UPSCALERS.get(int(upscale)) if upscale else None,
                upscale_factor=int(upscale or 1),
            )
            return prep, options
        except BaseException:
            shutil.rmtree(prep, ignore_errors=True)
            raise

    def _missing_input(self, job: dict[str, Any]) -> str | None:
        """Fehlt ein Eingabebild des Auftrags? Dann die Fehlermeldung, sonst None (nur Dateiprüfung)."""
        art = job.get("art") or "text"
        try:
            if art in ("verfeinern", "bearbeiten", "retusche", "hochskalieren"):
                self._source_path(job)
                if art == "retusche":
                    self._vorlage_path(job.get("mask_id"), "Die Maske")
            elif art == "vorlage":
                self._vorlage_path((job.get("vorlage") or {}).get("id"), "Das Foto")
            for ref in job.get("references") or []:
                self._vorlage_path(ref.get("vorlage_id"), "Das Referenzfoto")
        except JobError as exc:
            return exc.detail
        return None

    def _source_path(self, job: dict[str, Any]) -> Path:
        source = self.images.get(job.get("source_image_id") or "")
        path = self.images.media_path(source["file"]) if source else None
        if path is None:
            raise JobError(404, "Das Ausgangsbild gibt es nicht mehr (Papierkorb?).")
        return path

    def _vorlage_path(self, vorlage_id: str | None, what: str) -> Path:
        path = self.vorlagen.path(vorlage_id) if (self.vorlagen is not None and vorlage_id) else None
        if path is None:
            raise JobError(404, f"{what} gibt es nicht mehr. Bitte neu hochladen.")
        return path

    def vorlagen_in_use(self) -> set[str]:
        """Vorlagen und Masken, die nicht beendete Aufträge noch brauchen (nicht aufräumen)."""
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

    async def _store_result(self, job: dict[str, Any], result: EngineResult, prep: Path | None = None,
                            options: RunOptions | None = None, progress: EngineProgress | None = None) -> None:
        engine = self.engine
        try:
            self.timing.record(timing_kind(job), job["width"], job["height"], result.seconds, engine=engine.id)
        except Exception:  # noqa: BLE001 - Schätzung ist zweitrangig, das Bild nicht
            log.exception("timing.json konnte nicht geschrieben werden")
        art = job.get("art") or "text"
        out_w, out_h = options.output_size(job["width"], job["height"]) if options else (job["width"], job["height"])
        meta = {
            "job_id": job["id"],
            "parent_id": job.get("parent_id"),
            "prompt": job["prompt"],
            "preset": job["preset"],
            "width": out_w,
            "height": out_h,
            "seed": job["seed"],
            # engine (id), engine_label, engine_version, model, steps, sampler, …
            **engine.metadata(job.get("run_preset") or job["preset"], options),
            "seconds": round(result.seconds, 1),
            "created_at": now_iso(),
            "art": art,
        }
        for key in ("strength", "source_image_id", "group", "group_index", "group_size", "figuren", "anweisung",
                    "prompt_raw", "prompt_scene", *ORIGIN_KEYS):
            if job.get(key) is not None:
                meta[key] = job[key]
        if job.get("vorlage"):
            meta["vorlage"] = {"rolle": "ausgang", "staerke": job["vorlage"].get("staerke")}
        if job.get("references"):
            meta["referenzen"] = len(job["references"])
        if progress is not None and progress.steps and art != "text":
            meta["steps_sampled"] = progress.steps  # die CLI rechnet bei Stärke < 1 nur einen Teil
        source = self.images.get(job["source_image_id"]) if job.get("source_image_id") else None
        if art == "hochskalieren":
            meta["upscale"] = job.get("upscale")
            meta["upscaler"] = options.upscaler if options else None
            meta.pop("strength", None)
            if source:
                # Gleiches Bild, nur größer: Modell, Schritte und Stärke des Originals
                for key in ("model", "model_name", "steps", "strength", "prompt_raw", "prompt_scene", "anweisung",
                            "figuren"):
                    if source.get(key) is not None:
                        meta[key] = source[key]
        try:
            # Pillow-Arbeit und PNG neu schreiben (bis 6144 px Kante) im Thread, nie auf der Ereignisschleife
            await asyncio.to_thread(self._postprocess_file, art, result.path, prep,
                                    bildwerk.metadata_items({**meta, "sheet": job["sheet"]}))
        except Exception as exc:  # noqa: BLE001
            log.exception("Bild %s konnte nicht nachbearbeitet werden", job["sheet"])
            job.update(state=FAILED, phase=None, finished_at=now_iso(),
                       error=f"Bild konnte nicht gespeichert werden: {exc}")
            return
        try:
            image = self.images.adopt(result.path, meta, job["sheet"])
        except Exception as exc:  # noqa: BLE001
            log.exception("Bild %s konnte nicht gespeichert werden", job["sheet"])
            job.update(state=FAILED, phase=None, finished_at=now_iso(),
                       error=f"Bild konnte nicht gespeichert werden: {exc}")
        else:
            job.update(state=DONE, phase=None, finished_at=now_iso(), image_id=image["id"],
                       progress=1.0, step=job["steps"], step_estimate=job["steps"])
            self.bus.publish("image", self.images.decorate(image))

    @staticmethod
    def _postprocess_file(art: str, path: Path, prep: Path | None, items: dict[str, str]) -> None:
        if art == "retusche" and prep is not None:
            # Außerhalb der Maske das Original zurückmischen (Labor f: außen bitgleich)
            bildwerk.blend_back(prep / "original.png", path, prep / "maske.png", path)
        path.write_bytes(bildwerk.add_png_text(path.read_bytes(), items))

    async def _tick(self, job: dict[str, Any]) -> None:
        """Während des Laufs höchstens alle tick_seconds (0,5 s) ein Ereignis senden."""
        try:
            while job["state"] == RUNNING:
                await asyncio.sleep(self.tick_seconds)
                if job["state"] == RUNNING:
                    self.bus.publish("job", self.view(job))
        except asyncio.CancelledError:
            pass


def _figure_seed(found: list[dict[str, Any]]) -> int | None:
    """Fester Seed der ersten gefundenen Figur, die „gleicher Seed“ an hat."""
    for f in found:
        seed = f.get("seed")
        if f.get("fester_seed", True) and isinstance(seed, int) and not isinstance(seed, bool):
            return int(seed) & MAX_SEED
    return None


def timing_kind(job: dict[str, Any]) -> str:
    """Schlüssel für timing.json: Läufe mit Eingabebild dauern anders als reine Prompt-Läufe."""
    art = job.get("art") or "text"
    if art == "hochskalieren":
        return f"hochskalieren-x{int(job.get('upscale') or 2)}"
    if art == "verfeinern" or (art == "vorlage" and job.get("preset") == "final"):
        return "final-verfeinern"
    if art in ("bearbeiten", "retusche", "vorlage"):
        return "entwurf-bild"
    return job["preset"]


def _sheet_number(sheet: Any) -> int | None:
    if isinstance(sheet, str) and sheet.startswith("B-"):
        try:
            return int(sheet[2:])
        except ValueError:
            return None
    return None


def _is_order(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
