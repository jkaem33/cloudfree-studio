"""FastAPI-App: alle Routen unter /api, Medien unter /media, sonst die SPA."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Any, Awaitable, Callable, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sse_starlette import EventSourceResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .assistant import Assistant, AssistantError
from .betrieb import ENGINE_CHECK_LOCK, Betrieb, KeepAwake, folder_size
from .chats import ChatStore
from .config import MODEL_NAME, Settings, load_settings
from .diagnose import Metrics, versions
from .engine import (
    ALLOWED_SIZES,
    ENGINE_CURRENT_LINK,
    PRESETS,
    SIZES,
    DrawThingsEngine,
    ImageEngine,
    installed_versions,
    read_releases,
)
from .events import EventBus, sse
from .export import export_name, iter_export
from .images import ImageStore
from .integrity import ModelManifest
from .jobs import FAILED, MAX_SEED, JobError, JobManager
from .protokoll import ErrorRing, attach, detach
from .llm import LLMBackend, LLMBusy, LLMService, MlxBackend
from .netwatch import NetWatch
from .security import LocalOnlyMiddleware
from .timing import Timing
from .workbench import Workbench

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
SSE_PING_SECONDS = 15
# Gesundheitsprüfung der Hintergrundaufgaben (Worker & Co.)
HEALTH_SECONDS = 30.0
RESTART_DELAYS = (1.0, 2.0, 5.0, 10.0, 30.0)
# Belegung der Ordner (für die Diagnose) höchstens so oft neu messen
USAGE_CACHE_SECONDS = 60.0

log = logging.getLogger("studio.app")


# ---- Anfrage-Modelle -------------------------------------------------------
class ChatCreateIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class ChatPatchIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    thinking: bool = False


class RegenerateIn(BaseModel):
    # None = wie bei der ursprünglichen Frage
    thinking: bool | None = None


class PromptHelperIn(BaseModel):
    idea: str = Field(min_length=1, max_length=4000)


class JobIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    negative_prompt: str | None = Field(default="", max_length=4000)
    preset: Literal["entwurf", "final"] = "entwurf"
    width: int = 1216
    height: int = 896
    seed: int | None = Field(default=None, ge=0, le=MAX_SEED)
    parent_id: str | None = Field(default=None, max_length=64)
    # "netzteil" | "nacht": erst rechnen, wenn nichts anderes wartet (Später rechnen)
    spaeter: Literal["netzteil", "nacht"] | None = None


class PromoteIn(BaseModel):
    spaeter: Literal["netzteil", "nacht"] | None = None


class JobPatchIn(BaseModel):
    spaeter: Literal["netzteil", "nacht"] | None = None


# ---- Zustand ---------------------------------------------------------------
class Studio:
    def __init__(
        self,
        settings: Settings,
        *,
        llm_backend: LLMBackend | None = None,
        engine: ImageEngine | None = None,
        clock: Callable[[], float] = time.monotonic,
        netwatch: NetWatch | None = None,
        retry_seconds: float = 10.0,
        tick_seconds: float = 0.5,
        engine_poll_seconds: float = 10.0,
        llm_idle_minutes: float | None = None,
        betrieb: Betrieb | None = None,
        keep_awake: KeepAwake | None = None,
        health_seconds: float = HEALTH_SECONDS,
    ) -> None:
        settings.ensure_dirs()
        self.settings = settings
        self.bus = EventBus()
        # Letzte Warnungen und Fehler für die Diagnose (hängt ab start() am Logging)
        self.errors = ErrorRing()
        self.metrics = Metrics(settings.metrics_file)
        self.health_seconds = health_seconds
        # Hintergrundaufgaben: Name -> {"restarts", "last_error", "running"}
        self.health: dict[str, dict[str, Any]] = {}
        self._usage_cache: tuple[float, dict[str, Any]] | None = None
        # Betrieb: caffeinate, Akku, Arbeitsspeicher, Platz, Später rechnen
        self.keep_awake = keep_awake or KeepAwake()
        self.betrieb = betrieb or Betrieb(home=settings.home)
        if self.betrieb.engine_check_lock is None:
            # Läuft scripts/engine-pruefen.sh, startet kein Bildauftrag (zwei Engines auf der GPU)
            self.betrieb.engine_check_lock = settings.engine_root / ENGINE_CHECK_LOCK
        self.betrieb.keep_awake = self.keep_awake
        self.workbench = Workbench(on_change=self.publish_status)
        self.llm = LLMService(
            llm_backend or MlxBackend(settings.model_dir),
            on_change=self.publish_status,
            idle_minutes=settings.llm_idle_minutes if llm_idle_minutes is None else llm_idle_minutes,
            workbench=self.workbench,
        )
        self.engine: ImageEngine = engine or DrawThingsEngine(
            binary=settings.engine_bin,
            models_dir=settings.engine_models_dir,
            work_dir=settings.arbeit_dir,
            expected_sha256=settings.engine_sha256 or None,
            version=settings.engine_version or None,
            released=settings.engine_released,
        )
        # Mac wach halten, solange die Engine rechnet (caffeinate -i -w <pid>)
        self.engine.keep_awake = lambda pid: self.keep_awake.for_pid(pid, "bild")
        self.engine.keep_awake_release = self.keep_awake.release
        # Eine Engine, die einen harten Serverabbruch überlebt hat, zuerst beenden:
        # sonst rechnet sie weiter, während ihr Arbeitsordner gelöscht wird.
        self.engine.kill_orphan()
        # Reste eines abgebrochenen Laufs (Server beendet, Stromausfall) entfernen
        self.engine.clean_work_dir()
        self.images = ImageStore(settings.bilder_dir, settings.bilder_trash_dir, settings.vorschau_dir)
        self.chats = ChatStore(settings.chats_dir, settings.chats_trash_dir, settings.defekt_dir)
        # Antworten, die ein Absturz unterbrochen hat: „Abgebrochen“ mit „Neu erzeugen“
        try:
            self.chats.recover_interrupted()
        except OSError:
            log.exception("Abgebrochene Antworten ließen sich nicht markieren")
        self.timing = Timing(settings.timing_file)
        self.jobs = JobManager(
            jobs_file=settings.jobs_file,
            engine=self.engine,
            llm=self.llm,
            workbench=self.workbench,
            images=self.images,
            timing=self.timing,
            bus=self.bus,
            on_status=self.publish_status,
            clock=clock,
            retry_seconds=retry_seconds,
            tick_seconds=tick_seconds,
            engine_poll_seconds=engine_poll_seconds,
            ops=self.betrieb,
            metrics=self.metrics,
        )
        self.betrieb.on_change = self.publish_status
        self.betrieb.on_resume = self.jobs.wake
        # Erster Stand sofort, damit /api/status nicht erst nach 10 s stimmt
        self.jobs.set_engine_status(self.engine.check())
        self.assistant = Assistant(
            llm=self.llm,
            workbench=self.workbench,
            chats=self.chats,
            keep_awake=self.keep_awake.hold,
            on_stats=self._answer_stats,
            load_gate=self._load_gate,
        )
        # Netzwerk-Selbsttest: Stichproben, solange die Werkbank belegt ist
        self.netwatch = netwatch or NetWatch(
            holder_kind=lambda: self.workbench.holder.kind if self.workbench.holder else None,
            engine_pid_file=lambda: getattr(self.engine, "pid_file", None),
        )
        self.netwatch.on_change = self.publish_status
        # Manifest der Modelldateien: schnell beim Start, Prüfsummen im Hintergrund
        roots = [settings.engine_models_dir, settings.model_dir, settings.modelle_dir]
        self.manifest = ModelManifest(
            settings.manifest_file,
            list(dict.fromkeys(r.expanduser() for r in roots)),
            base=settings.home,
            should_pause=lambda: self.workbench.holder is not None or self.workbench.waiting > 0,
            on_change=self.publish_status,
        )
        self.manifest.quick_check()
        self._tasks: list[asyncio.Task] = []

    def _load_gate(self) -> str | None:
        if self.betrieb.engine_check_pid() is not None:
            return ("Die Bild-Engine wird gerade geprüft (engine-pruefen.sh). Qwen lädt erst danach; "
                    "versuch es gleich noch einmal.")
        return None

    def _answer_stats(self, kind: str, stats: dict[str, Any]) -> None:
        if kind == "chat":
            self.metrics.record_chat(stats)

    def estimates(self) -> dict[str, int]:
        return {key: round(self.timing.expected(key, 1216, 896, engine=self.engine.id)) for key in PRESETS}

    def detailed_estimates(self) -> dict[str, dict[str, Any]]:
        """Je Preset bei 1216x896: {seconds, count, source: "gemessen"|"Richtwert"}."""
        return {key: self.timing.estimate(key, 1216, 896, engine=self.engine.id) for key in PRESETS}

    def engine_view(self) -> dict[str, Any]:
        engine = self.engine
        return {
            "id": engine.id,
            "label": engine.label,
            "version": engine.version,
            **self.jobs.engine_status.as_dict(),
            "estimates": self.detailed_estimates(),
        }

    def llm_view(self) -> dict[str, Any]:
        return {"model": MODEL_NAME, **self.llm.status()}

    def integrity_view(self) -> dict[str, Any]:
        engine_check = getattr(self.engine, "binary_integrity", None)
        return {
            "engine": engine_check(refresh=False) if engine_check else {"state": "ungeprueft", "sha256": None, "expected": None},
            "models": self.manifest.view(),
        }

    def security_view(self) -> dict[str, Any]:
        return {
            "bind": "loopback",
            "network": self.netwatch.view(),
            "integrity": self.integrity_view(),
        }

    def betrieb_view(self) -> dict[str, Any]:
        """Kurzer Betriebszustand für /api/status (aus zwischengespeicherten Messwerten)."""
        return {
            **self.betrieb.view(),
            "worker": self.worker_view(),
            "broken_chats": self.chats.broken_view(),
        }

    def worker_view(self) -> dict[str, Any]:
        info = self.health.get("studio-jobs", {})
        return {
            "state": self.jobs.worker_state,
            "restarts": info.get("restarts", 0),
            "last_restart": info.get("last_restart"),
        }

    def status(self) -> dict[str, Any]:
        return {
            "betrieb": self.betrieb_view(),
            "security": self.security_view(),
            "llm": self.llm_view(),
            "engine": self.engine_view(),
            "queue": self.jobs.queue_status(),
            "workbench": self.workbench.state,
            "estimates": self.estimates(),
            "images_total": self.images.count(),
        }

    def publish_status(self) -> None:
        if self.bus.subscriber_count:
            self.bus.publish("status", self.status())

    # ---- Hintergrundaufgaben mit Neustart -----------------------------------------
    def _spawn_supervised(self, name: str, factory: Callable[[], Awaitable[None]]) -> None:
        self.health[name] = {"restarts": 0, "last_restart": None, "last_error": None}
        self._tasks.append(asyncio.create_task(self._supervise(name, factory), name=name))

    async def _supervise(self, name: str, factory: Callable[[], Awaitable[None]]) -> None:
        """Aufgabe laufen lassen; stirbt sie, nach kurzer Pause neu starten."""
        info = self.health[name]
        while True:
            try:
                await factory()
                problem = "Aufgabe hat sich beendet"
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("Hintergrundaufgabe %s ist abgestürzt und wird neu gestartet", name)
                problem = f"{type(exc).__name__}: {str(exc)[:200]}"
            else:
                log.error("Hintergrundaufgabe %s hat sich beendet und wird neu gestartet", name)
            delay = RESTART_DELAYS[min(info["restarts"], len(RESTART_DELAYS) - 1)]
            info["restarts"] += 1
            info["last_error"] = problem
            from .storage import now_iso

            info["last_restart"] = now_iso()
            if name == "studio-jobs":
                try:
                    self.jobs.recover_after_crash()
                except Exception:  # noqa: BLE001
                    log.exception("Aufträge nach dem Worker-Absturz nicht wieder eingereiht")
            self.publish_status()
            await asyncio.sleep(delay)

    async def _health_loop(self) -> None:
        """Hängt der Worker untätig, obwohl Aufträge warten (verlorenes Wecken)? Dann wecken."""
        while True:
            await asyncio.sleep(self.health_seconds)
            try:
                if self.jobs.worker_state == "idle" and self.jobs.waiting():
                    log.warning("Bild-Worker war untätig, obwohl Aufträge warten: geweckt")
                    self.jobs.wake()
            except Exception:  # noqa: BLE001
                log.exception("Gesundheitsprüfung fehlgeschlagen")

    async def start(self, workers: bool = True) -> None:
        attach(self.errors)
        if workers:
            self._spawn_supervised("studio-jobs", self.jobs.run_worker)
            self._spawn_supervised("studio-engine-status", self.jobs.poll_engine)
            self._spawn_supervised("studio-netwatch", self.netwatch.run)
            self._spawn_supervised("studio-manifest", self.manifest.run)
            self._spawn_supervised("studio-betrieb", self.betrieb.run)
            self._tasks.append(asyncio.create_task(self._health_loop(), name="studio-health"))

    async def stop(self) -> None:
        self.manifest.stop()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except BaseException:  # noqa: BLE001
                pass
        self._tasks.clear()
        await self.assistant.shutdown()
        self.llm.shutdown()
        self.keep_awake.stop_all()
        detach(self.errors)

    # ---- Diagnose -------------------------------------------------------------------
    def usage(self) -> dict[str, Any]:
        """Belegung der Studio-Ordner in Bytes (zwischengespeichert, läuft im Thread)."""
        now = time.monotonic()
        if self._usage_cache and now - self._usage_cache[0] < USAGE_CACHE_SECONDS:
            return self._usage_cache[1]
        st = self.settings
        parts = {
            "bilder": folder_size(st.bilder_dir),
            "vorschau": folder_size(st.vorschau_dir),
            "papierkorb": folder_size(st.bilder_trash_dir) + folder_size(st.chats_trash_dir),
            "chats": max(0, folder_size(st.chats_dir) - folder_size(st.chats_trash_dir)),
            "modelle": folder_size(st.modelle_dir),
            "engine": folder_size(st.engine_root),
            "logs": folder_size(st.logs_dir),
        }
        self._usage_cache = (now, parts)
        return parts

    def engine_update_view(self) -> dict[str, Any]:
        root = self.settings.engine_root
        link = root / ENGINE_CURRENT_LINK
        releases = read_releases(root)
        return {
            "version": self.engine.version,
            "binary": _home_relative(self.settings.home, getattr(self.engine, "binary", None)),
            "link": ENGINE_CURRENT_LINK if link.is_symlink() else None,
            "installed": [
                {"version": v, "released": v in releases or v == self.engine.version and self.settings.engine_released}
                for v in installed_versions(root)
            ],
            "released": bool(getattr(self.engine, "released", True)),
        }

    def recent_job_errors(self, limit: int = 10) -> list[dict[str, Any]]:
        failed = [j for j in self.jobs.jobs.values() if j.get("state") == FAILED and j.get("error")]
        failed.sort(key=lambda j: j.get("finished_at") or "", reverse=True)
        return [
            {"at": j.get("finished_at"), "sheet": j.get("sheet"), "preset": j.get("preset"), "message": str(j["error"])[:300]}
            for j in failed[:limit]
        ]

    def diagnose_slow(self) -> dict[str, Any]:
        """Teile der Diagnose, die Platte oder Unterprozesse brauchen (im Thread).

        Fasst nur Dateisystem und eigene Caches an, keine Zustände, die die
        Ereignisschleife gleichzeitig ändert (Aufträge, Chats, caffeinate, Messwerte).
        """
        return {
            "versions": versions(),
            "engine": self.engine_update_view(),
            "usage": self.usage(),
        }

    def diagnose(self, slow: dict[str, Any] | None = None) -> dict[str, Any]:
        """Diagnose zusammensetzen; auf der Ereignisschleife aufrufen."""
        slow = slow if slow is not None else self.diagnose_slow()
        return {
            "versions": slow["versions"],
            "engine": slow["engine"],
            "metrics": self.metrics.view(),
            "errors": self.errors.items(),
            "job_errors": self.recent_job_errors(),
            "tasks": {name: dict(info) for name, info in self.health.items()},
            "betrieb": self.betrieb_view(),
            "usage": slow["usage"],
            "log_file": _home_relative(self.settings.home, self.settings.logs_dir / "studio.log"),
        }


def _home_relative(home, path) -> str | None:
    """Pfad relativ zum Studio-Ordner (für die Anzeige, ohne Benutzernamen)."""
    if path is None:
        return None
    try:
        return str(os.path.relpath(path, home)) if str(path).startswith(str(home)) else str(path)
    except ValueError:
        return str(path)


# ---- App -------------------------------------------------------------------
def create_app(
    settings: Settings | None = None,
    *,
    llm_backend: LLMBackend | None = None,
    engine: ImageEngine | None = None,
    start_workers: bool = True,
    **studio_kwargs: Any,
) -> FastAPI:
    settings = settings or load_settings()
    studio = Studio(settings, llm_backend=llm_backend, engine=engine, **studio_kwargs)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await studio.start(workers=start_workers)
        try:
            yield
        finally:
            await studio.stop()

    app = FastAPI(title="Studio", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.studio = studio
    app.add_middleware(LocalOnlyMiddleware, port=settings.port)

    # ---- Fehler auf Deutsch ----------------------------------------------
    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if exc.status_code == 404 and detail in (None, "Not Found"):
            detail = "Nicht gefunden."
        elif exc.status_code == 405 and detail in (None, "Method Not Allowed"):
            detail = "Methode nicht erlaubt."
        return JSONResponse({"detail": detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError):
        return JSONResponse({"detail": _german_validation(exc)}, status_code=422)

    @app.exception_handler(JobError)
    async def job_error(_request: Request, exc: JobError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    @app.exception_handler(LLMBusy)
    async def llm_busy(_request: Request, exc: LLMBusy):
        return JSONResponse({"detail": exc.detail}, status_code=409)

    @app.exception_handler(AssistantError)
    async def assistant_error(_request: Request, exc: AssistantError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    # ---- Status & Ereignisse ---------------------------------------------
    @app.get("/api/status")
    async def get_status():
        return studio.status()

    @app.post("/api/llm/unload")
    async def unload_llm():
        # bereit -> entladen; schon entladen -> nichts tun; lädt/antwortet -> 409
        await studio.llm.unload_now()
        return studio.llm_view()

    @app.get("/api/presets")
    async def get_presets():
        engine = studio.engine
        return {
            "engine": engine.id,
            "presets": [
                {
                    "id": key,
                    "label": p["label"],
                    **engine.describe(key),
                    "expected_seconds": {
                        name: round(studio.timing.expected(key, w, h, engine=engine.id))
                        for name, (w, h) in SIZES.items()
                    },
                }
                for key, p in PRESETS.items()
            ],
            "sizes": [{"id": name, "width": w, "height": h} for name, (w, h) in SIZES.items()],
        }

    @app.get("/api/events")
    async def events(request: Request):
        async def stream():
            with studio.bus.subscribe() as q:
                yield sse("status", studio.status())
                while True:
                    event, data = await q.get()
                    yield sse(event, data)

        return EventSourceResponse(stream(), ping=SSE_PING_SECONDS, headers=SSE_HEADERS)

    # ---- Sicherheit --------------------------------------------------------
    @app.get("/api/sicherheit")
    async def get_security():
        return studio.security_view()

    @app.post("/api/sicherheit/modelle/pruefen", status_code=202)
    async def verify_models():
        if not studio.manifest.request_full_check():
            raise HTTPException(409, "Die Prüfung läuft schon.")
        return studio.security_view()

    @app.post("/api/sicherheit/modelle/uebernehmen")
    async def accept_models():
        if studio.manifest.running:
            raise HTTPException(409, "Die Prüfung läuft gerade. Bitte warte, bis sie fertig ist.")
        studio.manifest.accept_current()
        return studio.security_view()

    # ---- Betrieb & Diagnose -------------------------------------------------
    @app.get("/api/diagnose")
    async def get_diagnose():
        # Ordnergrößen und Versionen kosten einen Moment: im Thread. Der Rest
        # (Aufträge, Chats, caffeinate) wird auf der Ereignisschleife gelesen,
        # damit kein Dict während des Iterierens wächst.
        slow = await asyncio.to_thread(studio.diagnose_slow)
        return studio.diagnose(slow)

    @app.get("/api/export")
    async def get_export(chats: bool = True, bilder: bool = True):
        if not chats and not bilder:
            raise HTTPException(422, "Wähl Chats, Bilder oder beides.")
        name = export_name()
        return StreamingResponse(
            iter_export(chats=studio.chats if chats else None, images=studio.images if bilder else None),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
        )

    # ---- Chats ------------------------------------------------------------
    def chat_view(chat: dict[str, Any]) -> dict[str, Any]:
        generating = studio.assistant.is_generating(chat["id"])
        messages = chat.get("messages") or []
        if generating:
            # Die mitlaufend gesicherte Teilantwort zeigt die Oberfläche selbst (live oder „antwortet …“)
            messages = [m for m in messages if not m.get("partial")]
        return {**chat, "messages": messages, "generating": generating}

    @app.get("/api/chats")
    async def list_chats():
        return [{**c, "generating": studio.assistant.is_generating(c["id"])} for c in studio.chats.list()]

    @app.post("/api/chats", status_code=201)
    async def create_chat(body: ChatCreateIn | None = None):
        return chat_view(studio.chats.create(body.title if body else None))

    @app.get("/api/chats/{chat_id}")
    async def get_chat(chat_id: str):
        chat = studio.chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, "Chat nicht gefunden.")
        return chat_view(chat)

    @app.patch("/api/chats/{chat_id}")
    async def patch_chat(chat_id: str, body: ChatPatchIn):
        if not body.title.strip():
            raise HTTPException(422, "Titel darf nicht leer sein.")
        chat = studio.chats.rename(chat_id, body.title)
        if chat is None:
            raise HTTPException(404, "Chat nicht gefunden.")
        return chat_view(chat)

    @app.delete("/api/chats/{chat_id}", status_code=204)
    async def delete_chat(chat_id: str):
        studio.assistant.stop_chat(chat_id)
        if not studio.chats.delete(chat_id):
            raise HTTPException(404, "Chat nicht gefunden.")
        return Response(status_code=204)

    @app.post("/api/chats/{chat_id}/messages")
    async def post_message(chat_id: str, body: MessageIn):
        content = body.content.strip()
        if not content:
            raise HTTPException(422, "Die Nachricht ist leer.")
        run = studio.assistant.start_chat(chat_id, content, body.thinking)
        return EventSourceResponse(
            studio.assistant.stream(run, stop_on_disconnect=False),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    @app.post("/api/chats/{chat_id}/regenerate")
    async def regenerate(chat_id: str, body: RegenerateIn | None = None):
        run = studio.assistant.start_regenerate(chat_id, body.thinking if body else None)
        return EventSourceResponse(
            studio.assistant.stream(run, stop_on_disconnect=False),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    @app.get("/api/chats/{chat_id}/stream")
    async def resume_stream(
        chat_id: str,
        after: int = Query(0, ge=0, description="Letzte empfangene Ereignisnummer"),
        run: str | None = Query(None, max_length=64, description="Lauf-ID aus der SSE-id"),
    ):
        """Antwort-Stream fortsetzen: fehlende Ereignisse nach `after`, danach live."""
        if studio.chats.get(chat_id) is None:
            raise HTTPException(404, "Chat nicht gefunden.")
        found = studio.assistant.find_run(chat_id, run)
        if found is None:
            raise HTTPException(404, "In diesem Chat entsteht gerade keine Antwort.")
        return EventSourceResponse(
            studio.assistant.stream(found, stop_on_disconnect=False, after=after),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    @app.post("/api/chats/{chat_id}/stop")
    async def stop_chat(chat_id: str):
        if studio.chats.get(chat_id) is None:
            raise HTTPException(404, "Chat nicht gefunden.")
        return {"stopped": studio.assistant.stop_chat(chat_id)}

    @app.post("/api/prompt-helper")
    async def prompt_helper(body: PromptHelperIn):
        idea = body.idea.strip()
        if not idea:
            raise HTTPException(422, "Die Idee ist leer.")
        run = studio.assistant.start_prompt_helper(idea)
        return EventSourceResponse(
            studio.assistant.stream(run, stop_on_disconnect=True),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    # ---- Aufträge ---------------------------------------------------------
    @app.get("/api/jobs")
    async def list_jobs():
        return studio.jobs.list()

    @app.post("/api/jobs", status_code=201)
    async def create_job(body: JobIn):
        prompt = body.prompt.strip()
        if not prompt:
            raise HTTPException(422, "Der Prompt ist leer.")
        if (body.width, body.height) not in ALLOWED_SIZES:
            allowed = ", ".join(f"{w}×{h}" for w, h in SIZES.values())
            raise HTTPException(422, f"Ungültige Bildgröße. Erlaubt: {allowed}.")
        # parent_id ist nur ein Verweis (z. B. Galerie-Bild -> Final). Der Ausgangsauftrag
        # darf schon aus jobs.json herausgefallen sein, deshalb hier keine Prüfung.
        job = studio.jobs.create(
            prompt=prompt,
            negative_prompt=(body.negative_prompt or "").strip(),
            preset=body.preset,
            width=body.width,
            height=body.height,
            seed=body.seed,
            parent_id=body.parent_id,
            spaeter=body.spaeter,
        )
        return studio.jobs.view(job)

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str):
        job = studio.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Auftrag nicht gefunden.")
        return studio.jobs.view(job)

    @app.delete("/api/jobs/{job_id}")
    async def cancel_job(job_id: str):
        # wartend: sofort; laufend: Engine beenden, Teildateien löschen, Werkbank freigeben
        return studio.jobs.view(await studio.jobs.cancel_and_wait(job_id))

    @app.patch("/api/jobs/{job_id}")
    async def patch_job(job_id: str, body: JobPatchIn):
        # Später rechnen an/aus für einen wartenden Auftrag
        return studio.jobs.view(studio.jobs.set_later(job_id, body.spaeter))

    @app.post("/api/jobs/{job_id}/final", status_code=201)
    async def promote_job(job_id: str, body: PromoteIn | None = None):
        return studio.jobs.view(studio.jobs.promote(job_id, spaeter=body.spaeter if body else None))

    # ---- Galerie ----------------------------------------------------------
    @app.get("/api/images")
    async def list_images(cursor: str | None = Query(default=None, max_length=200), limit: int = Query(default=50, ge=1, le=200)):
        return studio.images.list(cursor=cursor or None, limit=limit)

    @app.get("/api/images/{image_id}")
    async def get_image(image_id: str):
        image = studio.images.get(image_id)
        if image is None:
            raise HTTPException(404, "Bild nicht gefunden.")
        return image

    @app.delete("/api/images/{image_id}", status_code=204)
    async def delete_image(image_id: str):
        if not studio.images.delete(image_id):
            raise HTTPException(404, "Bild nicht gefunden.")
        studio.bus.publish("image_deleted", {"id": image_id})
        studio.publish_status()
        return Response(status_code=204)

    @app.get("/media/vorschau/{filename}")
    async def media_thumb(filename: str):
        # gleiche Prüfung wie /media: nur Dateinamen aus medien/bilder
        path = await asyncio.to_thread(studio.images.thumb_path, filename)
        if path is None:
            raise HTTPException(404, "Datei nicht gefunden.")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.get("/media/{filename}")
    async def media(filename: str):
        path = studio.images.media_path(filename)
        if path is None:
            raise HTTPException(404, "Datei nicht gefunden.")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    # ---- SPA --------------------------------------------------------------
    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def spa(full_path: str):
        if full_path == "api" or full_path.startswith(("api/", "media/")):
            raise HTTPException(404, "Nicht gefunden.")
        static = settings.static_dir.resolve()
        index = static / "index.html"
        if full_path:
            candidate = (static / full_path).resolve()
            if candidate.is_file() and static in candidate.parents:
                cache = (
                    "public, max-age=31536000, immutable"
                    if full_path.startswith("assets/")
                    else "no-cache"
                )
                return FileResponse(candidate, headers={"Cache-Control": cache})
        if index.is_file():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return HTMLResponse(
            "<!doctype html><html lang='de'><meta charset='utf-8'><title>Studio</title>"
            "<body style='font-family:system-ui;padding:2rem'><h1>Studio</h1>"
            "<p>Die Oberfläche ist noch nicht gebaut. Bitte <code>./start.sh</code> ausführen.</p>"
            "<p>Die API läuft unter <code>/api/status</code>.</p></body></html>",
            status_code=503,
        )

    return app


_FIELD_NAMES = {
    "content": "Nachricht",
    "thinking": "Denken",
    "idea": "Idee",
    "prompt": "Prompt",
    "negative_prompt": "Negativ-Prompt",
    "preset": "Qualität",
    "width": "Breite",
    "height": "Höhe",
    "seed": "Seed",
    "parent_id": "Ausgangsauftrag",
    "spaeter": "Später rechnen",
    "title": "Titel",
    "limit": "Anzahl",
    "cursor": "Cursor",
}


def _german_validation(exc: RequestValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "Ungültige Anfrage."
    err = errors[0]
    loc = [str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path")]
    field = _FIELD_NAMES.get(loc[-1], loc[-1]) if loc else None
    kind = err.get("type", "")
    if kind == "missing":
        return f"Feld „{field}“ fehlt." if field else "Anfrage unvollständig."
    if kind in ("string_too_short",):
        return f"„{field}“ darf nicht leer sein."
    if kind in ("string_too_long",):
        return f"„{field}“ ist zu lang."
    if kind == "literal_error" and field == "Qualität":
        return "Unbekannte Qualität. Erlaubt: entwurf, final."
    if kind in ("json_invalid", "model_attributes_type", "dict_type"):
        return "Ungültiges JSON in der Anfrage."
    if field:
        return f"Ungültiger Wert für „{field}“."
    return "Ungültige Anfrage."
