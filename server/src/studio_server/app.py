"""FastAPI-App: alle Routen unter /api, Medien unter /media, sonst die SPA."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from sse_starlette import EventSourceResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .assistant import Assistant, AssistantError
from .auth import COOKIE_NAME, SESSION_SECONDS, AccessMiddleware, AuthManager, is_local_request, load_or_create_code, load_or_create_secret
from .chats import ChatStore
from .config import MODEL_NAME, Settings, load_settings
from .engine import ALLOWED_SIZES, PRESETS, SIZES, DrawThingsEngine, ImageEngine
from .events import EventBus, sse
from .images import ImageStore
from .jobs import MAX_SEED, JobError, JobManager
from .llm import LLMBackend, LLMBusy, LLMService, MlxBackend
from .timing import Timing
from .workbench import Workbench

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
SSE_PING_SECONDS = 15


# ---- Anfrage-Modelle -------------------------------------------------------
class LoginIn(BaseModel):
    code: str = Field(max_length=64)


class ChatCreateIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class ChatPatchIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    thinking: bool = False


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


# ---- Zustand ---------------------------------------------------------------
class Studio:
    def __init__(
        self,
        settings: Settings,
        *,
        llm_backend: LLMBackend | None = None,
        engine: ImageEngine | None = None,
        clock: Callable[[], float] = time.monotonic,
        auth_clock: Callable[[], float] = time.time,
        retry_seconds: float = 10.0,
        tick_seconds: float = 0.5,
        engine_poll_seconds: float = 10.0,
        llm_idle_minutes: float | None = None,
    ) -> None:
        settings.ensure_dirs()
        self.settings = settings
        self.bus = EventBus()
        self.auth = AuthManager(
            code=load_or_create_code(settings.code_file),
            secret=load_or_create_secret(settings.session_key_file),
            clock=auth_clock,
        )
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
        )
        # Eine Engine, die einen harten Serverabbruch überlebt hat, zuerst beenden:
        # sonst rechnet sie weiter, während ihr Arbeitsordner gelöscht wird.
        self.engine.kill_orphan()
        # Reste eines abgebrochenen Laufs (Server beendet, Stromausfall) entfernen
        self.engine.clean_work_dir()
        self.images = ImageStore(settings.bilder_dir, settings.bilder_trash_dir, settings.vorschau_dir)
        self.chats = ChatStore(settings.chats_dir, settings.chats_trash_dir)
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
        )
        # Erster Stand sofort, damit /api/status nicht erst nach 10 s stimmt
        self.jobs.set_engine_status(self.engine.check())
        self.assistant = Assistant(llm=self.llm, workbench=self.workbench, chats=self.chats)
        self._tasks: list[asyncio.Task] = []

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

    def status(self) -> dict[str, Any]:
        return {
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

    async def start(self, workers: bool = True) -> None:
        if workers:
            self._tasks.append(asyncio.create_task(self.jobs.run_worker(), name="studio-jobs"))
            self._tasks.append(asyncio.create_task(self.jobs.poll_engine(), name="studio-engine-status"))

    async def stop(self) -> None:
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
    app.add_middleware(AccessMiddleware, get_auth=lambda: studio.auth)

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

    # ---- Zugang -----------------------------------------------------------
    @app.get("/api/session")
    async def session(request: Request):
        local, ok = studio.auth.is_authenticated(_client_ip(request), dict(request.headers))
        return {"local": local, "authenticated": ok}

    @app.post("/api/login")
    async def login(body: LoginIn, request: Request, response: Response):
        ip = _client_ip(request) or "?"
        wait = studio.auth.locked_seconds(ip)
        if wait:
            raise HTTPException(
                429,
                f"Zu viele Fehlversuche. Bitte in {wait} s erneut versuchen.",
                headers={"Retry-After": str(wait)},
            )
        if not studio.auth.check_code(ip, body.code):
            wait = studio.auth.locked_seconds(ip)
            if wait:
                raise HTTPException(
                    429,
                    f"Zu viele Fehlversuche. Bitte in {wait} s erneut versuchen.",
                    headers={"Retry-After": str(wait)},
                )
            raise HTTPException(401, "Zugangscode falsch.")
        response.set_cookie(
            COOKIE_NAME,
            studio.auth.issue_session(),
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=False,
            path="/",
        )
        local = is_local_request(_client_ip(request), request.headers.get("host"))
        return {"local": local, "authenticated": True}

    @app.post("/api/logout")
    async def logout(response: Response):
        response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict")
        return {"ok": True}

    # ---- Chats ------------------------------------------------------------
    def chat_view(chat: dict[str, Any]) -> dict[str, Any]:
        return {**chat, "generating": studio.assistant.is_generating(chat["id"])}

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

    @app.post("/api/jobs/{job_id}/final", status_code=201)
    async def promote_job(job_id: str):
        return studio.jobs.view(studio.jobs.promote(job_id))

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


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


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
    "title": "Titel",
    "code": "Zugangscode",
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
