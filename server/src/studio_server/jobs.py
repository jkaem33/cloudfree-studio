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
from typing import TYPE_CHECKING, Any, Callable

from .engine import (
    ENGINE_LABEL,
    PHASE_LOADING,
    PHASE_WAITING,
    PRESETS,
    EngineCancelled,
    EngineError,
    EngineProgress,
    EngineResult,
    EngineStatus,
    EngineUnavailable,
    ImageEngine,
)
from .events import EventBus
from .images import ImageStore

if TYPE_CHECKING:
    from .betrieb import Betrieb
    from .diagnose import Metrics
from .llm import LLMService
from .storage import now_iso, write_json
from .timing import Timing
from .workbench import Holder, Workbench

WAITING = "wartet"
UNLOADING = "laedt_modell"
RUNNING = "druckt"
DONE = "fertig"
FAILED = "fehler"
CANCELLED = "abgebrochen"

ACTIVE_STATES = {UNLOADING, RUNNING}
TERMINAL_STATES = {DONE, FAILED, CANCELLED}

RECENT_LIMIT = 20
KEEP_TERMINAL = 500
MAX_SEED = 2**32 - 1

WAIT_FOR_TEXT_NOTE = "Wartet, bis die laufende Chat-Antwort fertig ist."
RECOVERED_NOTE = "Nach einem Fehler im Bild-Worker erneut eingereiht."
LATER_MODES = ("netzteil", "nacht")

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
    ) -> None:
        self.jobs_file = jobs_file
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
                    job["expected_seconds"] = self.expected_seconds(job["preset"], job["width"], job["height"])
                except (KeyError, TypeError, ValueError):
                    pass
                requeued = True
            self.jobs[job["id"]] = job
            n = _sheet_number(job.get("sheet"))
            if n is not None and n >= self.next_sheet:
                self.next_sheet = n + 1
        if requeued:
            self._save()

    def _save(self) -> None:
        jobs = sorted(self.jobs.values(), key=lambda j: j.get("created_at") or "")
        terminal = [j for j in jobs if j.get("state") in TERMINAL_STATES]
        drop = {j["id"] for j in terminal[:-KEEP_TERMINAL]} if len(terminal) > KEEP_TERMINAL else set()
        for jid in drop:
            self.jobs.pop(jid, None)
        write_json(
            self.jobs_file,
            {"next_sheet": self.next_sheet, "jobs": [j for j in jobs if j["id"] not in drop]},
        )

    # ---- Ansichten --------------------------------------------------------
    def view(self, job: dict[str, Any]) -> dict[str, Any]:
        """Auftrag für API und Ereignisse, mit Phase, Schritt und Restzeit."""
        out = dict(job)
        out["engine_label"] = self.engine.label if job.get("engine") == self.engine.id else None
        steps = int(job.get("steps") or PRESETS[job["preset"]]["steps"])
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
                out["remaining_seconds"] = round(prog.remaining(now, expected))
                out["estimated"] = not prog.sampling_seen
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
            key=lambda j: (j.get("created_at") or "", j.get("sheet") or ""),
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
        }

    def remaining_seconds(self, job: dict[str, Any]) -> float | None:
        if job["state"] == RUNNING:
            return float(self.view(job)["remaining_seconds"])
        expected = float(job.get("expected_seconds") or 0)
        return expected or None

    # ---- Ereignisse -------------------------------------------------------
    def _publish(self, job: dict[str, Any], save: bool = True) -> None:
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
    ) -> dict[str, Any]:
        if preset not in PRESETS:
            raise JobError(422, "Unbekannte Qualität. Erlaubt: entwurf, final.")
        if spaeter is not None and spaeter not in LATER_MODES:
            raise JobError(422, "Unbekannter Wert für „Später rechnen“. Erlaubt: netzteil, nacht.")
        if seed is None:
            seed = secrets.randbelow(MAX_SEED + 1)
        sheet = f"B-{self.next_sheet:04d}"
        self.next_sheet += 1
        job = {
            "id": secrets.token_hex(8),
            "sheet": sheet,
            "prompt": prompt,
            "negative_prompt": negative_prompt or "",
            "preset": preset,
            "width": width,
            "height": height,
            "seed": int(seed),
            "state": WAITING,
            "phase": PHASE_WAITING,
            "created_at": now_iso(),
            "started_at": None,
            "finished_at": None,
            "expected_seconds": self.expected_seconds(preset, width, height),
            "progress": 0.0,
            "step": None,
            "step_estimate": 0,
            "steps": PRESETS[preset]["steps"],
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
        }
        self.jobs[job["id"]] = job
        self._publish(job)
        self._wake.set()
        return job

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

    def promote(self, job_id: str, spaeter: str | None = None) -> dict[str, Any]:
        src = self.jobs.get(job_id)
        if src is None:
            raise JobError(404, "Auftrag nicht gefunden.")
        return self.create(
            prompt=src["prompt"],
            negative_prompt=src.get("negative_prompt") or "",
            preset="final",
            width=src["width"],
            height=src["height"],
            seed=src["seed"],
            parent_id=src["id"],
            spaeter=spaeter,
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

    def wake(self) -> None:
        """Worker neu prüfen lassen (z. B. Netzteil angeschlossen, Akku-Pause vorbei)."""
        self._wake.set()

    # ---- Worker -----------------------------------------------------------
    def _set_hold(self, job: dict[str, Any], gate: tuple[str, str] | None) -> None:
        kind, text = gate if gate else (None, None)
        if job.get("hold") != text or job.get("hold_kind") != kind:
            job["hold"] = text
            job["hold_kind"] = kind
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
        normal = [j for j in queue if not j.get("spaeter")]
        later = [j for j in queue if j.get("spaeter")]
        chosen: dict[str, Any] | None = None
        for job in normal:
            self._set_hold(job, gate)
            if gate or chosen is not None or job["id"] in skip:
                continue
            hint = status.blocking(job["preset"])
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
            hint = status.blocking(job["preset"])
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
        hint = status.blocking(job["preset"])
        if hint:
            self._set_note(job, hint)
            return True

        holder = Holder(
            kind="bild",
            label=f"Bildauftrag {job['sheet']} läuft in der {ENGINE_LABEL}",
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

            job["expected_seconds"] = self.expected_seconds(job["preset"], job["width"], job["height"])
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
                    preset=job["preset"],
                    prompt=job["prompt"],
                    negative_prompt=job.get("negative_prompt") or "",
                    width=job["width"],
                    height=job["height"],
                    seed=job["seed"],
                    on_progress=on_progress,
                    cancel=run.cancel,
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
                        self._store_result(job, result)
                        self._record_metrics(job, result, last_progress[0] if last_progress else None)
                finally:
                    engine.discard(result)
            finally:
                ticker.cancel()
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
            gate = ops.queue_gate()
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
        if job.get("hold"):
            job.update(hold=None, hold_kind=None)
        return None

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
            self.metrics.record_render(preset=job["preset"], seconds=result.seconds, steps=steps,
                                       seconds_per_step=per_step, sheet=job.get("sheet"))
        except Exception:  # noqa: BLE001 - Messwerte sind zweitrangig
            log.exception("Messwerte des Renders nicht gespeichert")

    def _store_result(self, job: dict[str, Any], result: EngineResult) -> None:
        engine = self.engine
        try:
            self.timing.record(job["preset"], job["width"], job["height"], result.seconds, engine=engine.id)
        except Exception:  # noqa: BLE001 - Schätzung ist zweitrangig, das Bild nicht
            log.exception("timing.json konnte nicht geschrieben werden")
        meta = {
            "job_id": job["id"],
            "parent_id": job.get("parent_id"),
            "prompt": job["prompt"],
            "negative_prompt": job.get("negative_prompt") or "",
            "preset": job["preset"],
            "width": job["width"],
            "height": job["height"],
            "seed": job["seed"],
            # engine (id), engine_label, engine_version, model, steps, sampler, …
            **engine.metadata(job["preset"]),
            "seconds": round(result.seconds, 1),
            "created_at": now_iso(),
        }
        try:
            image = self.images.adopt(result.path, meta, job["sheet"])
        except Exception as exc:  # noqa: BLE001
            log.exception("Bild %s konnte nicht gespeichert werden", job["sheet"])
            job.update(state=FAILED, phase=None, finished_at=now_iso(),
                       error=f"Bild konnte nicht gespeichert werden: {exc}")
        else:
            job.update(state=DONE, phase=None, finished_at=now_iso(), image_id=image["id"],
                       progress=1.0, step=job["steps"], step_estimate=job["steps"])
            self.bus.publish("image", image)

    async def _tick(self, job: dict[str, Any]) -> None:
        """Während des Laufs höchstens alle tick_seconds (0,5 s) ein Ereignis senden."""
        try:
            while job["state"] == RUNNING:
                await asyncio.sleep(self.tick_seconds)
                if job["state"] == RUNNING:
                    self.bus.publish("job", self.view(job))
        except asyncio.CancelledError:
            pass


def _sheet_number(sheet: Any) -> int | None:
    if isinstance(sheet, str) and sheet.startswith("B-"):
        try:
            return int(sheet[2:])
        except ValueError:
            return None
    return None
