"""FastAPI-App: alle Routen unter /api, Medien unter /media, sonst die SPA."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Any, Awaitable, Callable, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt
from sse_starlette import EventSourceResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .assistant import Assistant, AssistantError
from .betrieb import ENGINE_CHECK_LOCK, Betrieb, KeepAwake, folder_size
from .chatbilder import MAX_IMAGE_BYTES, MAX_IMAGES_PER_MESSAGE, ChatImageError, ChatImageStore, message_image_ids
from .chatbilder import public as public_chat_image
from .diktat import (
    DIKTAT_IDLE_SECONDS,
    DIKTAT_MEMORY_BYTES,
    DIKTAT_MODEL_FOLDER,
    DIKTAT_NAME,
    MAX_UPLOAD_BYTES as DIKTAT_MAX_BYTES,
    SPRACHEN,
    DiktatError,
    SubprocessWhisper,
    clean_transcript,
    is_silent,
    read_wav,
)
from .chatkontext import PROFILES, ChatContext, ContextError
from .chats import ChatStore
from .chatsuche import QUERY_MAX, ChatSearch
from .dokumente import (
    EXTRACT_TIMEOUT,
    MAX_DOCS_PER_MESSAGE,
    MAX_UPLOAD_BYTES,
    DocumentError,
    DocumentStore,
    extract_isolated,
    find_in_chat,
    public as public_document,
    public_message,
)
from .config import MODEL_NAME, Settings, load_settings
from .diagnose import Metrics, versions
from .einstellungen import Einstellungen, EinstellungenError
from . import bildwerk
from .engine import (
    ALLOWED_SIZES,
    ENGINE_CURRENT_LINK,
    PRESETS,
    REFINE_STEPS,
    REFINE_STRENGTH,
    REFINE_STRENGTH_MAX,
    REFINE_STRENGTH_MIN,
    RUN_KIND_SECONDS,
    SIZES,
    UPSCALERS,
    VORLAGE_STRENGTH,
    VORLAGE_STRENGTH_MAX,
    VORLAGE_STRENGTH_MIN,
    DrawThingsEngine,
    ImageEngine,
    installed_versions,
    read_releases,
)
from .events import EventBus, sse
from .export import export_name, iter_export
from .images import ImageStore, sheet_label, sheet_number
from .integrity import ModelManifest
from .jobs import FAILED, MAX_SEED, JobError, JobManager
from .protokoll import ErrorRing, attach, detach
from .helfer import (
    HELPER_MEMORY_BYTES,
    TITLE_MEMORY_BYTES,
    HELPER_MODEL_FOLDER,
    HELPER_NAME,
    HelperBackend,
    HelperError,
    HelperService,
    SubprocessHelper,
    TitleWriter,
)
from .llm import CONTEXT_LIMIT, CONTEXT_WARN, LLMBackend, LLMBusy, LLMService, MlxBackend, vision_capable
from .netwatch import NetWatch
from .security import PATH_BODY_LIMITS, LocalOnlyMiddleware
from . import speicher
from .storage import read_json
from .timing import Timing
from .vorlagen import (
    MAX_PHOTO_BYTES,
    FigurenStore,
    VorlageError,
    VorlagenStore,
    public_figur,
    public_vorlage,
)
from .workbench import Workbench
from .beschreiben import Describer
from .beschreiben import clean_work_dir as clean_describe_dir
from .wissen_api import register as register_wissen
from .gross_api import Gross
from .gross_api import register as register_gross
from .nachtschicht import Nachtschicht
from .nachtschicht import register as register_nachtschicht
from .projekte import Projekte, helper_context
from .projekte import register as register_projekte
from .leerlauf import IdleGate
from .wissen import (
    EMBED_IDLE_SECONDS,
    EMBED_MEMORY_BYTES,
    EMBED_MODEL_FOLDER,
    EMBED_NAME,
    SubprocessEmbedder,
    Wissen,
    WissenError,
    public_passage,
)

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
SSE_PING_SECONDS = 15
# Gesundheitsprüfung der Hintergrundaufgaben (Worker & Co.)
HEALTH_SECONDS = 30.0
RESTART_DELAYS = (1.0, 2.0, 5.0, 10.0, 30.0)
# So lange wartet das Laden von Qwen, bis ein Leerlauf-Schritt nach dem Stopp endet
IDLE_STOP_WAIT_SECONDS = 5.0
# So oft räumt Studio nie gesendete Dokument-Ablagen weg (älter als 24 h)
DOC_PRUNE_SECONDS = 3600.0
# Belegung der Ordner (für die Diagnose) höchstens so oft neu messen
USAGE_CACHE_SECONDS = 60.0

log = logging.getLogger("studio.app")

# Dokumente im Chat: der Upload darf größer sein als normale Anfragen
DOC_UPLOAD_PATH = "/api/dokumente"
if not any(prefix == DOC_UPLOAD_PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((DOC_UPLOAD_PATH, MAX_UPLOAD_BYTES + 64 * 1024))
# Eigene Fotos (Vorlagen) und gemalte Masken: eigenes Größenlimit
VORLAGE_UPLOAD_PATH = "/api/vorlagen"
if not any(prefix == VORLAGE_UPLOAD_PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((VORLAGE_UPLOAD_PATH, MAX_PHOTO_BYTES + 64 * 1024))
# Bilder im Chat (Qwen sieht sie über mlx-vlm): eigenes Größenlimit wie Fotos
CHAT_IMAGE_UPLOAD_PATH = "/api/chatbilder"
if not any(prefix == CHAT_IMAGE_UPLOAD_PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((CHAT_IMAGE_UPLOAD_PATH, MAX_IMAGE_BYTES + 64 * 1024))
# Diktat: ein WAV mit höchstens 2 min (16 kHz, mono, 16 bit)
DIKTAT_PATH = "/api/diktat"
if not any(prefix == DIKTAT_PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((DIKTAT_PATH, DIKTAT_MAX_BYTES + 64 * 1024))
# Wenn nur ein Dokument ohne Text gesendet wird
DOC_DEFAULT_QUESTION = "Worum geht es? Fasse das Wichtigste kurz zusammen."
DOCS_DEFAULT_QUESTION = "Worum geht es in diesen Dokumenten? Fasse das Wichtigste kurz zusammen."
# Wenn nur ein Bild ohne Text gesendet wird
IMAGE_DEFAULT_QUESTION = "Was ist auf dem Bild zu sehen? Beschreib es kurz."
IMAGES_DEFAULT_QUESTION = "Was ist auf diesen Bildern zu sehen? Beschreib sie kurz."


# ---- Anfrage-Modelle -------------------------------------------------------
Profile = Literal["praezise", "normal", "kreativ"]


class ChatCreateIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    persona_id: str | None = Field(default=None, max_length=40)
    # Projekt (projekte.py): Kontext und Stil gehen an Qwen
    projekt_id: str | None = Field(default=None, max_length=20)


class ChatPatchIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    pinned: bool | None = None
    # None = Standard (keine Persona); Feld weglassen = unverändert
    persona_id: str | None = Field(default=None, max_length=40)
    # None = kein Projekt; Feld weglassen = unverändert
    projekt_id: str | None = Field(default=None, max_length=20)


class MessageIn(BaseModel):
    # leer nur erlaubt, wenn Dokumente dabei sind (dann fragt Studio nach einer Zusammenfassung)
    content: str = Field(max_length=100_000)
    thinking: bool = False
    profile: Profile | None = None
    # Ids aus POST /api/dokumente
    documents: list[str] = Field(default_factory=list, max_length=MAX_DOCS_PER_MESSAGE)
    # Ids aus POST /api/chatbilder
    images: list[str] = Field(default_factory=list, max_length=MAX_IMAGES_PER_MESSAGE)
    # Fundstellen aus den freigegebenen Ordnern dazunehmen (Wissen)
    wissen: bool = False


class RegenerateIn(BaseModel):
    # None = wie bei der ursprünglichen Frage
    thinking: bool | None = None
    profile: Profile | None = None


class EditIn(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    thinking: bool | None = None
    profile: Profile | None = None


class SystemPromptIn(BaseModel):
    # Leer = Standardfassung
    text: str = Field(default="", max_length=20_000)


class PersonaIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    prompt: str = Field(default="", max_length=20_000)
    thinking: bool = False
    profile: Profile | None = None


class PersonaPatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    prompt: str | None = Field(default=None, max_length=20_000)
    thinking: bool | None = None
    profile: Profile | None = None


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class PromptHelperIn(BaseModel):
    idea: str = Field(min_length=1, max_length=4000)
    # Projekt, aus dem der Helfer gestartet wird: Kontext und Stil gehen mit
    projekt_id: str | None = Field(default=None, max_length=20)


class ChatImageFromGalleryIn(BaseModel):
    """„Im Chat besprechen“: ein Bild aus der Galerie als Chat-Bild (bereinigte Kopie)."""
    image_id: str = Field(min_length=1, max_length=128)


class VorlageIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    # ausgang = Ausgangsbild mit Stärke; referenz = nur als Vorbild (anderes Seitenverhältnis)
    rolle: Literal["ausgang", "referenz"] = "ausgang"
    staerke: float | None = Field(default=None, ge=0.0, le=1.0)


class JobIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    # Bei CFG 1,0 wirkungslos (Labor a): wird angenommen, aber nicht mehr verwendet
    negative_prompt: str | None = Field(default="", max_length=4000)
    preset: Literal["entwurf", "final"] = "entwurf"
    width: int = 1216
    height: int = 896
    seed: int | None = Field(default=None, ge=0, le=MAX_SEED)
    parent_id: str | None = Field(default=None, max_length=64)
    # "netzteil" | "nacht": erst rechnen, wenn nichts anderes wartet (Später rechnen)
    spaeter: Literal["netzteil", "nacht"] | None = None
    # text (nur Prompt) | verfeinern (Final aus einem Entwurfsbild, img2img)
    art: Literal["text", "verfeinern"] = "text"
    source_image_id: str | None = Field(default=None, max_length=128)
    # Verfeinern: 0,35 (nah am Entwurf) bis 0,75 (frei)
    strength: float | None = Field(default=None, ge=0.0, le=1.0)
    vorlage: VorlageIn | None = None
    # Projekt (projekte.py): Auftrag und Bild gehören dazu, der Bildstil kommt an den Prompt
    projekt_id: str | None = Field(default=None, max_length=20)


class VariantsIn(JobIn):
    anzahl: int = Field(default=4, ge=2, le=4)


class PromoteIn(BaseModel):
    spaeter: Literal["netzteil", "nacht"] | None = None
    # verfeinern (Standard): Entwurfsbild als Ausgangsbild; text: frei neu rechnen (40 Schritte)
    art: Literal["verfeinern", "text"] = "verfeinern"
    strength: float | None = Field(default=None, ge=0.0, le=1.0)


class ImagePatchIn(BaseModel):
    favorit: bool | None = None
    sterne: int | None = Field(default=None, ge=0, le=5)


class SammelIn(BaseModel):
    """Mehrfachauswahl in der Galerie: eine Aktion für mehrere Bilder."""
    ids: list[str] = Field(min_length=1, max_length=200)
    aktion: Literal["papierkorb", "favorit", "kein_favorit", "wiederherstellen"]


class UpscaleIn(BaseModel):
    faktor: Literal[2, 4] = 2
    spaeter: Literal["netzteil", "nacht"] | None = None


class EditIn2(BaseModel):
    # „Ändern …“: Anweisung als Prompt (Turbo, Stärke 1,0); mit Maske nur an der Stelle
    anweisung: str = Field(min_length=1, max_length=4000)
    mask_id: str | None = Field(default=None, max_length=40)
    seed: int | None = Field(default=None, ge=0, le=MAX_SEED)


class FigurIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    beschreibung: str = Field(default="", max_length=600)
    vorlage_id: str | None = Field(default=None, max_length=40)
    # Konsistente Figuren: fester Seed (fehlt er, würfelt Studio einen) und ob er gilt
    seed: StrictInt | None = None
    fester_seed: StrictBool = True


class FigurPatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    beschreibung: str | None = Field(default=None, max_length=600)
    vorlage_id: str | None = Field(default=None, max_length=40)
    seed: StrictInt | None = None
    fester_seed: StrictBool | None = None


class JobPatchIn(BaseModel):
    spaeter: Literal["netzteil", "nacht"] | None = None


class ReihenfolgeIn(BaseModel):
    """Wartende Aufträge in dieser Reihenfolge (Ziehen in der Warteschlange)."""
    ids: list[str] = Field(min_length=1, max_length=500)


class WarteschlangeIn(BaseModel):
    pausiert: bool


class EinstellungenIn(BaseModel):
    """Nur die gesendeten Felder ändern sich; null heißt bei Leerlauf „Standard“, beim Papierkorb „nie“."""
    leerlauf_minuten: StrictInt | None = None
    standardformat: str | None = Field(default=None, max_length=40)
    papierkorb_tage: StrictInt | None = None
    nacht_ab: StrictInt | None = None
    abkuehlen_minuten: StrictInt | None = None
    bilder_beschreiben: StrictBool | None = None
    wissen_indizieren: StrictBool | None = None
    bilder_im_chat: StrictBool | None = None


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
        helper_backend: HelperBackend | None | str = "auto",
        diktat_backend: Any = "auto",
        seher_backend: Any = "auto",
        embed_backend: Any = "auto",
        wissen_root: Any = None,
        idle_after: float | None = None,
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
        # Leerlaufzeit ohne eigene Einstellung (STUDIO_LLM_IDLE_MINUTES bzw. Testwert)
        self.idle_default = settings.llm_idle_minutes if llm_idle_minutes is None else llm_idle_minutes
        self.llm = LLMService(
            llm_backend or MlxBackend(settings.model_dir),
            on_change=self.publish_status,
            idle_minutes=self.idle_default,
            workbench=self.workbench,
        )
        # Einstellungen aus der Oberfläche (daten/einstellungen.json)
        self.einstellungen = Einstellungen(settings.daten_dir / "einstellungen.json", tuple(SIZES))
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
        self.search = ChatSearch(self.chats)
        # Dokumente im Chat: hochgeladen, aber noch nicht gesendet (nur der Text)
        self.documents = DocumentStore(settings.daten_dir / "dokumente")
        self.prune_documents()
        # Antworten, die ein Absturz unterbrochen hat: „Abgebrochen“ mit „Neu erzeugen“
        try:
            self.chats.recover_interrupted()
        except OSError:
            log.exception("Abgebrochene Antworten ließen sich nicht markieren")
        # Grundanweisung, Personas und Notizen für Qwen (Dateien in daten/)
        self.context = ChatContext(settings.daten_dir)
        self.context.ensure_files()
        # Helfer-Modell (Qwen3.5 4B, eigener Prozess) für KI-Titel; fehlt der Ordner, gibt es keins
        if helper_backend == "auto":
            helper_dir = settings.modelle_dir / HELPER_MODEL_FOLDER
            helper_backend = SubprocessHelper(helper_dir) if helper_dir.is_dir() else None
        self.helper = HelperService(
            helper_backend if not isinstance(helper_backend, str) else None, on_change=self.publish_status
        )
        # Diktat (Whisper, eigener Prozess); fehlt der Ordner, gibt es kein Mikrofon
        if diktat_backend == "auto":
            diktat_dir = settings.modelle_dir / DIKTAT_MODEL_FOLDER
            diktat_backend = SubprocessWhisper(diktat_dir) if diktat_dir.is_dir() else None
        self.diktat = HelperService(
            diktat_backend if not isinstance(diktat_backend, str) else None,
            on_change=self.publish_status,
            name=DIKTAT_NAME,
            idle_seconds=DIKTAT_IDLE_SECONDS,
        )
        # Leerlauf-Arbeit (Paket Wissen): Bildbeschreibungen über das Helfer-Modell mit
        # Bild-Encoder (eigener Prozess, `helfer_worker --sehen`) und Embeddings für den Ordner-Index
        if seher_backend == "auto":
            helper_dir = settings.modelle_dir / HELPER_MODEL_FOLDER
            seher_backend = (
                SubprocessHelper(helper_dir, argv=[sys.executable, "-m", "studio_server.helfer_worker", str(helper_dir), "--sehen"])
                if helper_dir.is_dir() and vision_capable(helper_dir)
                else None
            )
        self.seher = HelperService(
            seher_backend if not isinstance(seher_backend, str) else None,
            on_change=self.publish_status,
            name=f"{HELPER_NAME} mit Bildverständnis",
        )
        if embed_backend == "auto":
            embed_dir = settings.modelle_dir / EMBED_MODEL_FOLDER
            embed_backend = SubprocessEmbedder(embed_dir) if embed_dir.is_dir() else None
        self.einbettung = HelperService(
            embed_backend if not isinstance(embed_backend, str) else None,
            on_change=self.publish_status,
            name=EMBED_NAME,
            idle_seconds=EMBED_IDLE_SECONDS,
        )
        # Bilder im Chat (bereinigte JPEG-Kopien, 1024 px)
        self.chat_images = ChatImageStore(settings.daten_dir / "chatbilder")
        self.titles = TitleWriter(
            self.helper,
            self.chats,
            gate=self._title_gate,
            on_title=lambda chat_id, title: self.bus.publish("chat", {"id": chat_id, "title": title}),
        )
        self.timing = Timing(settings.timing_file)
        # Eigene Fotos und Masken (bereinigte Kopien) und Figuren („@Mia“)
        self.vorlagen = VorlagenStore(settings.daten_dir / "vorlagen")
        self.figuren = FigurenStore(settings.daten_dir / "figuren.json", self.vorlagen)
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
            vorlagen=self.vorlagen,
            figuren=self.figuren,
        )
        self.prune_vorlagen()
        self.apply_settings()
        self.purge_trash()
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
            context=self.context,
            on_first_answer=self.titles.request,
            helper=self.helper,
            helper_gate=self._prompt_helper_gate,
            image_path=self.chat_images.path,
            before_load=self._free_before_qwen,
            free_idle=self._free_idle_work_models,
        )
        # KI-Titel: Ist Qwen3.6 geladen und frei, schreibt es den Titel selbst
        self.titles.use_qwen = self._qwen_free_for_title
        self.titles.qwen_writer = self.assistant.write_title
        # Wartet ein Render auf Speicher, gehen untätige kleine Modelle (Helfer, Diktat) zuerst
        self.jobs.free_small_models = self._free_small_models
        # Große Ideen: Bilder direkt aus dem Chat (Werkzeug „bild_erzeugen“) und Storyboards
        self.gross = Gross(self)
        # Projekte: Chats, Bilder und ein Stil gebündelt, Kontext an Qwen (projekte.py)
        self.projekte = Projekte(self)
        # Nachtschicht: viele Entwürfe über Nacht, Qwen bewertet, die besten werden Finals
        self.nachtschicht = Nachtschicht(self)
        # Leerlauf: nur wenn Studio nichts anderes tut (leerlauf.py), nie über die Werkbank
        self.idle_gate = IdleGate(
            workbench=self.workbench,
            jobs=self.jobs,
            llm=self.llm,
            betrieb=self.betrieb,
            helpers=(self.helper, self.diktat),
            extra=lambda: (
                "Qwen antwortet"
                if self.assistant.chat_runs or self.assistant.summary_runs or self.assistant.storyboard_runs
                or self.assistant.rating_runs
                else None
            ),
            **({"idle_after": idle_after} if idle_after is not None else {}),
        )
        idle_slot = asyncio.Lock()
        self._idle_slot = idle_slot
        # Reste eines abgebrochenen Laufs: verkleinerte Bildkopien fürs Beschreiben
        clean_describe_dir(settings.daten_dir / "leerlauf")
        self.describer = Describer(
            self.seher,
            self.images,
            gate=self.idle_gate,
            slot=idle_slot,
            enabled=lambda: bool(self.einstellungen.get("bilder_beschreiben")),
            memory_gate=lambda: self._small_model_gate(self.seher, HELPER_MEMORY_BYTES),
            work_dir=settings.daten_dir / "leerlauf",
            on_change=self.publish_status,
            on_image=lambda image: self.bus.publish("image_changed", image),
        )
        studio_home = settings.home.expanduser()
        self.wissen = Wissen(
            settings.daten_dir / "wissen",
            home_root=Path(wissen_root or os.environ.get("STUDIO_WISSEN_ROOT") or Path.home()),
            excluded=[settings.daten_dir, settings.medien_dir, settings.modelle_dir, settings.engine_root,
                      studio_home / "daten", studio_home / "medien", studio_home / "modelle", studio_home / "engine"],
            service=self.einbettung,
            gate=self.idle_gate,
            slot=idle_slot,
            enabled=lambda: bool(self.einstellungen.get("wissen_indizieren")),
            memory_gate=lambda: self._small_model_gate(self.einbettung, EMBED_MEMORY_BYTES),
            free_memory=self._free_idle_work_models,
            on_change=self.publish_status,
        )
        # … und halb geschriebene Vektordateien des Ordner-Index
        self.wissen.index.clean_partial()
        # Chat-Bilder: nie gesendete nach 24 h, gesendete ohne Chat (auch nicht im Papierkorb)
        self.prune_chat_images()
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

    def prune_documents(self, now: float | None = None) -> int:
        """Nie gesendete Dokument-Ablagen nach 24 h entfernen (beim Start, stündlich, bei jedem Hochladen)."""
        try:
            return self.documents.prune(now=now)
        except OSError:
            log.exception("Alte Dokument-Ablagen ließen sich nicht aufräumen")
            return 0

    def prune_chat_images(self, now: float | None = None) -> int:
        """Chat-Bilder aufräumen (beim Start und stündlich): nie gesendete nach 24 h, gesendete,
        sobald kein Chat sie mehr zeigt – weder ein Chat noch einer im Papierkorb der Chats."""
        try:
            removed = self.chat_images.prune(now=now)
            removed += self.chat_images.prune_orphans(self.chat_image_ids_in_use(), now=now)
            return removed
        except OSError:
            log.exception("Alte Chat-Bilder ließen sich nicht aufräumen")
            return 0

    def chat_image_ids_in_use(self) -> set[str]:
        """Ids aller Chat-Bilder, die ein Chat zeigt (auch Chats im Papierkorb)."""
        used: set[str] = set()
        for folder in (self.settings.chats_dir, self.settings.chats_trash_dir):
            try:
                files = list(folder.glob("*.json"))
            except OSError:
                continue
            for path in files:
                chat = read_json(path)
                if not isinstance(chat, dict):
                    continue
                for message in chat.get("messages") or []:
                    if isinstance(message, dict):
                        used.update(message_image_ids(message))
        return used

    def vorlagen_keep(self) -> set[str]:
        """Vorlagen, die Aufträge oder Figuren noch brauchen (auf der Ereignisschleife berechnen)."""
        return self.jobs.vorlagen_in_use() | self.figuren.vorlage_ids()

    def prune_vorlagen(self, now: float | None = None, keep: set[str] | None = None) -> int:
        """Fotos und Masken nach 24 h entfernen, wenn kein Auftrag und keine Figur sie braucht.

        Aufräumen darf nie ein Hochladen scheitern lassen: jeder Fehler wird nur protokolliert.
        """
        try:
            if keep is None:
                keep = self.vorlagen_keep()
            return self.vorlagen.prune(keep, now=now)
        except Exception:  # noqa: BLE001
            log.exception("Alte Vorlagen ließen sich nicht aufräumen")
            return 0

    async def prune_vorlagen_async(self) -> int:
        """Keep-Menge auf der Ereignisschleife (Auftragsliste ändert sich dort), Dateiarbeit im Thread."""
        return await asyncio.to_thread(self.prune_vorlagen, None, self.vorlagen_keep())

    async def _document_prune_loop(self) -> None:
        while True:
            await asyncio.sleep(DOC_PRUNE_SECONDS)
            await asyncio.to_thread(self.prune_documents)
            await asyncio.to_thread(self.prune_chat_images)
            await self.prune_vorlagen_async()
            await self.purge_trash_async()

    # ---- Einstellungen ------------------------------------------------------
    def apply_settings(self) -> None:
        """Einstellungen auf Qwen (Leerlauf) und „Später rechnen“ (Nacht, Abkühlen) anwenden."""
        e = self.einstellungen
        if not hasattr(self, "_ops_defaults"):
            # Werte, die Betrieb von sich aus mitbringt (Konstanten oder Testwerte)
            self._ops_defaults = (self.betrieb.night_start_hour, self.betrieb.cooldown_seconds)
        idle = e.get("leerlauf_minuten")
        self.llm.set_idle_minutes(self.idle_default if idle is None else idle)
        night = e.get("nacht_ab")
        cooldown = e.get("abkuehlen_minuten")
        self.betrieb.night_start_hour = self._ops_defaults[0] if night is None else int(night)
        self.betrieb.cooldown_seconds = self._ops_defaults[1] if cooldown is None else float(cooldown) * 60

    def purge_trash(self) -> int:
        """Papierkorb-Frist (nur wenn eingestellt): ältere Bilder endgültig löschen."""
        days = self.einstellungen.get("papierkorb_tage")
        if not days:
            return 0
        try:
            removed = self.images.purge_trash(int(days))
        except OSError:
            log.exception("Papierkorb ließ sich nicht leeren")
            return 0
        if removed:
            log.info("Papierkorb: %d Bilder nach %d Tagen endgültig gelöscht", removed, days)
        return removed

    async def purge_trash_async(self) -> int:
        removed = await asyncio.to_thread(self.purge_trash)
        if removed:
            self.bus.publish("gallery", {"counts": self.images.counts()})
        return removed

    def settings_view(self) -> dict[str, Any]:
        view = self.einstellungen.view()
        # Wirksame Werte (ohne eigene Einstellung gilt der Standard)
        view["wirksam"] = {
            "leerlauf_minuten": self.llm.status()["idle_unload_minutes"],
            "nacht_ab": self.betrieb.night_start_hour,
            "abkuehlen_minuten": round(self.betrieb.cooldown_seconds / 60, 1),
        }
        night, cooldown = self._ops_defaults
        view["standard"] = {"nacht_ab": night, "abkuehlen_minuten": round(cooldown / 60, 1)}
        return {
            **view,
            "leerlauf_standard": self.idle_default,
            "waerme": self.jobs.waerme.view(),
        }

    # ---- Speicher -------------------------------------------------------------
    def _engine_pid(self) -> int | None:
        """PID der laufenden Bild-Engine (aus engine.pid), nur während ein Bildauftrag die Werkbank hält."""
        holder = self.workbench.holder
        if holder is None or holder.kind != "bild":
            return None
        path = getattr(self.engine, "pid_file", None)
        if path is None:
            return None
        try:
            import json as _json

            data = _json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        pid = data.get("pid") if isinstance(data, dict) else None
        return pid if isinstance(pid, int) and pid > 1 else None

    def _helper_pid(self, service: HelperService | None = None) -> int | None:
        service = service or self.helper
        backend = getattr(service, "backend", None)
        proc = getattr(backend, "proc", None)
        if proc is None or service.view().get("state") not in ("ready", "busy", "loading"):
            return None
        try:
            return proc.pid if proc.poll() is None else None
        except Exception:  # noqa: BLE001
            return None

    def memory_view(self) -> dict[str, Any]:
        """Echte Speicherwerte (frisch gemessen, läuft im Thread)."""
        reader = self.betrieb.memory_reader
        memory = dict(self.betrieb.memory)
        if reader is not None:
            try:
                memory = reader()
                self.betrieb.memory = memory
            except Exception:  # noqa: BLE001
                log.exception("Arbeitsspeicher nicht messbar")
        return speicher.view(
            memory=memory,
            llm_state=self.llm.state,
            engine_pid=self._engine_pid(),
            helper_pid=self._helper_pid(),
            diktat_pid=self._helper_pid(self.diktat),
            idle_pids={
                name: pid
                for name, pid in (
                    ("Bildbeschreibung", self._helper_pid(self.seher)),
                    ("Embedding", self._helper_pid(self.einbettung)),
                )
                if pid
            },
        )

    def _load_gate(self) -> str | None:
        if self.betrieb.engine_check_pid() is not None:
            return ("Die Bild-Engine wird gerade geprüft (engine-pruefen.sh). Qwen lädt erst danach; "
                    "versuch es gleich noch einmal.")
        return None

    def _title_gate(self) -> str | None:
        """Darf das Helfer-Modell jetzt einen Titel schreiben? Grund, falls nicht."""
        if self.betrieb.engine_check_pid() is not None:
            return "Engine-Prüfung läuft"
        queue = self.jobs.queue_status()
        if int(queue.get("waiting") or 0) - int(queue.get("later") or 0) > 0:
            return "Bildauftrag wartet"
        if self.llm.state == "loading":
            return "Qwen lädt"
        if self.llm.loaded:
            # Qwen3.6 frei: es schreibt den Titel selbst. Arbeitet es, wartet der Titel; das
            # Helfer-Modell lädt nie daneben (vm_stat zählt Qwens ruhende Seiten als frei).
            if self._qwen_free_for_title():
                return None
            if not self.helper.loaded:
                return "Qwen3.6 arbeitet"
        if not self.helper.loaded:
            # Frisch messen wie der Speicherwächter der Bild-Engine: Der Wert aus der
            # 30-s-Abfrage kann veraltet sein (gerade eben hat ein Render oder Qwen geladen).
            reader = self.betrieb.memory_reader
            if reader is not None:
                try:
                    self.betrieb.memory = reader()
                except Exception:  # noqa: BLE001
                    return "Arbeitsspeicher nicht messbar"
            memory = self.betrieb.memory or {}
            if memory.get("pressure") == "kritisch":
                return "Speicherdruck kritisch"
            if memory.get("pressure") == "erhoeht":
                return "Speicherdruck erhöht"
            free = memory.get("available")
            if free is None and reader is not None:
                return "Arbeitsspeicher nicht messbar"
            if isinstance(free, (int, float)) and free < TITLE_MEMORY_BYTES:
                return "Zu wenig Arbeitsspeicher frei"
        return None

    def _qwen_free_for_title(self) -> bool:
        """Qwen3.6 ist geladen und die Werkbank frei: Qwen schreibt den KI-Titel."""
        return bool(self.llm.loaded and self.workbench.holder is None and not self.workbench.waiting)

    def _small_model_gate(self, service: HelperService, need: int) -> str | None:
        """„Klein darf parallel“: darf ein kleines Modell (Helfer, Diktat) jetzt laufen?

        Nicht während der Engine-Prüfung; vor dem Laden frisch gemessen genug Speicher frei
        und Speicherdruck nicht kritisch. Einen Render oder Qwen3.6 stört es nicht (Labor j).
        """
        if self.betrieb.engine_check_pid() is not None:
            return "Engine-Prüfung läuft"
        if service.loaded:
            return None
        reader = self.betrieb.memory_reader
        if reader is not None:
            try:
                self.betrieb.memory = reader()
            except Exception:  # noqa: BLE001
                return "Arbeitsspeicher nicht messbar"
        memory = self.betrieb.memory or {}
        if memory.get("pressure") == "kritisch":
            return "Speicherdruck kritisch"
        free = memory.get("available")
        if free is None and reader is not None:
            return "Arbeitsspeicher nicht messbar"
        if isinstance(free, (int, float)) and free < need:
            return "Zu wenig Arbeitsspeicher frei"
        return None

    def _prompt_helper_gate(self) -> str | None:
        """Schreibt das Helfer-Modell den Bild-Prompt (None) oder Qwen3.6 (Grund)?

        Ist Qwen3.6 schon geladen und die Werkbank frei, schreibt Qwen3.6 (kein Extra-Speicher,
        bessere Prompts). Sonst der Helfer: Qwen ruht (nicht 20 GB für 100 Wörter laden) oder
        ein Render bzw. eine Antwort hält die Werkbank (Helfer läuft parallel).
        """
        if not self.helper.available:
            return "Kein Helfer-Modell"
        if self.llm.loaded and self.workbench.holder is None and not self.workbench.waiting:
            return "Qwen3.6 ist bereit"
        return self._small_model_gate(self.helper, HELPER_MEMORY_BYTES)

    def prompt_helper_view(self) -> dict[str, Any]:
        """Wer schreibt den Prompt jetzt (für die Oberfläche, ohne frisch zu messen)?"""
        if not self.helper.available:
            return {"model": "qwen", "parallel": False}
        if self.llm.loaded and self.workbench.holder is None and not self.workbench.waiting:
            return {"model": "qwen", "parallel": False}
        if self.betrieb.engine_check_pid() is not None:
            return {"model": "qwen", "parallel": False}
        memory = self.betrieb.memory or {}
        free = memory.get("available")
        if not self.helper.loaded and (
            memory.get("pressure") == "kritisch" or (isinstance(free, (int, float)) and free < HELPER_MEMORY_BYTES)
        ):
            return {"model": "qwen", "parallel": False}
        return {"model": "helfer", "parallel": self.workbench.holder is not None}

    def diktat_view(self) -> dict[str, Any]:
        return {**self.diktat.view(), "available": self.diktat.available}

    async def _unload_idle(self, services: tuple[HelperService, ...], why: str) -> bool:
        freed = False
        for service in services:
            try:
                if await service.unload_if_idle():
                    freed = True
                    log.info("%s entladen (%s)", service.name, why)
            except Exception:  # noqa: BLE001
                log.exception("%s ließ sich nicht entladen", service.name)
        return freed

    async def _free_small_models(self) -> bool:
        """Render wartet auf Speicher: untätige kleine Modelle entladen. True, wenn etwas frei wurde."""
        return await self._unload_idle((self.helper, self.diktat, self.seher, self.einbettung), "für einen Render")

    async def _free_idle_work_models(self) -> bool:
        """Leerlauf-Modelle (Bildbeschreibung, Embedding) entladen, wenn sie gerade nichts tun.

        Für Diktat, Prompt-Helfer und Wissen-Suche, wenn der Speicher knapp ist: Kür weicht dir.
        """
        return await self._unload_idle((self.seher, self.einbettung), "Speicher für dich")

    async def _free_before_qwen(self) -> None:
        """Bevor Qwen3.6 lädt (20 GB, im Bildmodus 23 GB): kleine Modelle aus dem Speicher.

        Die Leerlauf-Arbeit hat der Wächter schon gestoppt (eine Antwort läuft); kurz warten,
        bis ihr Schritt endet, dann untätige Modelle entladen: Bildbeschreibung, Embedding,
        Helfer und Whisper (ein beschäftigter Helfer, z. B. ein KI-Titel, bleibt).
        """
        try:
            await asyncio.wait_for(self._idle_slot.acquire(), IDLE_STOP_WAIT_SECONDS)
        except asyncio.TimeoutError:
            log.info("Leerlauf-Arbeit endete nicht rechtzeitig vor dem Laden von Qwen")
        else:
            self._idle_slot.release()
        await self._unload_idle((self.seher, self.einbettung, self.helper, self.diktat), "vor dem Laden von Qwen")

    async def find_knowledge(self, question: str) -> tuple[list[dict[str, Any]], str | None]:
        """Fundstellen aus den freigegebenen Ordnern für eine Chat-Frage: (Treffer, Hinweis).

        Klappt die Suche nicht (kein Ordner, kein Modell, zu wenig Speicher), geht die Frage
        trotzdem an Qwen, nur ohne Fundstellen; der Hinweis steht dann unter der Frage.
        """
        if not self.wissen.folders.items:
            return [], "Du hast noch keine Ordner für das Wissen freigegeben."
        if not self.wissen.available:
            return [], "Das Embedding-Modell fehlt, deshalb ohne Fundstellen."
        try:
            hits = await self.wissen.search(question)
        except WissenError as exc:
            return [], exc.detail
        self.idle_gate.touch()
        if hits:
            return [public_passage(h) for h in hits], None
        if self.wissen.index.stats()["chunks"] == 0:
            return [], "Deine Ordner sind noch nicht indiziert. Cloudfree Studio macht das, wenn der Mac nichts anderes rechnet."
        return [], "In deinen Ordnern stand nichts Passendes."

    def _answer_stats(self, kind: str, stats: dict[str, Any]) -> None:
        if kind == "chat":
            self.metrics.record_chat(stats)

    def estimates(self) -> dict[str, int]:
        """Erwartete Dauer bei 1216x896: Entwurf, Final und die Läufe mit Eingabebild."""
        keys = [*PRESETS, *RUN_KIND_SECONDS]
        return {key: round(self.timing.expected(key, 1216, 896, engine=self.engine.id)) for key in keys}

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
        # vision: kann Qwen Bilder im Chat ansehen; mode: "text" | "vision" (Bildmodus), solange geladen
        return {"model": MODEL_NAME, **self.llm.status(), "vision": self.llm.vision, "mode": self.llm.mode}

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
            "helper": {**self.helper.view(), "prompt": self.prompt_helper_view()},
            "diktat": self.diktat_view(),
            "leerlauf": self.leerlauf_view(),
            "engine": self.engine_view(),
            "queue": self.jobs.queue_status(),
            "workbench": self.workbench.state,
            "estimates": self.estimates(),
            "images_total": self.images.count(),
        }

    def leerlauf_view(self) -> dict[str, Any]:
        """Bildbeschreibungen und Ordner-Index (Leerlauf-Arbeit)."""
        if not hasattr(self, "wissen"):
            return {}
        return {"beschreiben": self.describer.view(), "wissen": self.wissen.view()}

    def publish_status(self) -> None:
        gate = getattr(self, "idle_gate", None)
        if gate is not None and (self.workbench.holder is not None or self.llm.busy):
            # gerade wird gearbeitet: die Ruhezeit der Leerlauf-Arbeit beginnt danach neu
            gate.touch()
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
            self._spawn_supervised("studio-titel", self.titles.run)
            self._spawn_supervised("studio-dokumente", self._document_prune_loop)
            self._spawn_supervised("studio-beschreiben", self.describer.run)
            self._spawn_supervised("studio-wissen", self.wissen.run)
            self.nachtschicht.recover()
            self._spawn_supervised("studio-nachtschicht", self.nachtschicht.run)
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
        self.helper.shutdown()
        self.diktat.shutdown()
        self.seher.shutdown()
        self.einbettung.shutdown()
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


def edit_prompt(anweisung: str, source: dict[str, Any], masked: bool) -> str:
    """Prompt für „Ändern …“ (wie im Labor, LABOR.md e und f).

    Bearbeiten: die Anweisung plus „der Rest bleibt gleich“. Retusche: Die Engine füllt
    die markierte Fläche neu und sieht dabei das ganze Bild; darum Anweisung plus der
    ursprüngliche Prompt als Beschreibung der Szene.
    """
    text = anweisung.strip()
    if masked:
        scene = str(source.get("prompt_scene") or source.get("prompt") or "").strip()
        return f"{text}\n\n{scene}" if scene else text
    end = "" if text.endswith((".", "!", "?")) else "."
    return f"{text}{end} Keep everything else in the picture exactly the same."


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

    @app.exception_handler(ContextError)
    async def context_error(_request: Request, exc: ContextError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    @app.exception_handler(DocumentError)
    async def document_error(_request: Request, exc: DocumentError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    @app.exception_handler(VorlageError)
    async def vorlage_error(_request: Request, exc: VorlageError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    @app.exception_handler(ChatImageError)
    async def chat_image_error(_request: Request, exc: ChatImageError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    @app.exception_handler(DiktatError)
    async def diktat_error(_request: Request, exc: DiktatError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    @app.exception_handler(WissenError)
    async def wissen_error(_request: Request, exc: WissenError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    # ---- Wissen: Ordner, Leerlauf-Arbeit, Bilder besprechen (wissen_api.py) ----
    register_wissen(app, studio)
    # ---- Bilder aus dem Chat, Storyboards (gross_api.py) ---------------------
    register_gross(app, studio)
    # ---- Projekte (projekte.py) und Nachtschicht (nachtschicht.py) ------------
    register_projekte(app, studio)
    register_nachtschicht(app, studio, get_project=studio.projekte.check_id)

    # ---- Status & Ereignisse ---------------------------------------------
    @app.get("/api/status")
    async def get_status():
        return studio.status()

    @app.get("/api/speicher")
    async def get_memory():
        """Echte Speicherwerte: frei, Studio mit Qwen, Bild-Engine, Helfer, andere Apps."""
        return await asyncio.to_thread(studio.memory_view)

    @app.get("/api/einstellungen")
    async def get_settings_page():
        return studio.settings_view()

    @app.patch("/api/einstellungen")
    async def patch_settings_page(body: EinstellungenIn):
        changes = {k: getattr(body, k) for k in body.model_fields_set}
        try:
            changed = await asyncio.to_thread(studio.einstellungen.update, changes)
        except EinstellungenError as exc:
            raise HTTPException(422, str(exc)) from exc
        if changed:
            studio.apply_settings()
            studio.describer.wake()
            studio.wissen.wake()
            if "papierkorb_tage" in changed:
                await studio.purge_trash_async()
            studio.publish_status()
        return studio.settings_view()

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
            "verfeinern": {"strength": REFINE_STRENGTH, "min": REFINE_STRENGTH_MIN, "max": REFINE_STRENGTH_MAX,
                           "steps": REFINE_STEPS},
            "vorlage": {"strength": VORLAGE_STRENGTH, "min": VORLAGE_STRENGTH_MIN, "max": VORLAGE_STRENGTH_MAX},
            "hochskalieren": [f for f in UPSCALERS if studio.engine.upscaler_problem(f) is None],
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
        return {
            **chat,
            # Dokumente ohne ihren Text (der kommt über /api/chats/{id}/dokumente/{doc})
            "messages": [public_message(m) for m in messages],
            "pinned": bool(chat.get("pinned")),
            "generating": generating,
            "summarizing": studio.assistant.is_summarizing(chat["id"]),
            "persona_id": chat.get("persona_id"),
            "context": {
                "tokens": studio.assistant.context_tokens(chat),
                "limit": CONTEXT_LIMIT,
                "warn_at": int(CONTEXT_LIMIT * CONTEXT_WARN),
            },
        }

    def check_persona(persona_id: str | None) -> str | None:
        if not persona_id:
            return None
        if studio.context.personas.get(persona_id) is None:
            raise HTTPException(422, "Diese Persona gibt es nicht (mehr).")
        return persona_id

    def chat_stream(run) -> EventSourceResponse:
        return EventSourceResponse(
            studio.assistant.stream(run, stop_on_disconnect=False),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    @app.get("/api/chats")
    async def list_chats():
        return [{**c, "generating": studio.assistant.is_generating(c["id"])} for c in studio.chats.list()]

    @app.post("/api/chats", status_code=201)
    async def create_chat(body: ChatCreateIn | None = None):
        persona = check_persona(body.persona_id if body else None)
        projekt = studio.projekte.check_id(body.projekt_id if body else None)
        return chat_view(studio.chats.create(body.title if body else None, persona_id=persona, projekt_id=projekt))

    @app.get("/api/chats/suche")
    async def search_chats(q: str = Query(default="", max_length=QUERY_MAX)):
        """Volltext über Titel, Nachrichten und angehängte Dokumente aller Chats."""
        return await asyncio.to_thread(studio.search.search, q)

    @app.get("/api/chats/{chat_id}")
    async def get_chat(chat_id: str):
        chat = studio.chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, "Chat nicht gefunden.")
        return chat_view(chat)

    @app.patch("/api/chats/{chat_id}")
    async def patch_chat(chat_id: str, body: ChatPatchIn):
        fields = body.model_fields_set
        if not fields:
            raise HTTPException(422, "Nichts zu ändern.")
        if studio.chats.get(chat_id) is None:
            raise HTTPException(404, "Chat nicht gefunden.")
        chat = None
        if "title" in fields:
            if body.title is None or not body.title.strip():
                raise HTTPException(422, "Titel darf nicht leer sein.")
            chat = studio.chats.rename(chat_id, body.title)
        if "persona_id" in fields:
            chat = studio.chats.patch(chat_id, {"persona_id": check_persona(body.persona_id)})
        if "projekt_id" in fields:
            chat = studio.chats.patch(chat_id, {"projekt_id": studio.projekte.check_id(body.projekt_id)})
            studio.bus.publish("projekt", {"id": body.projekt_id or ""})
        if "pinned" in fields:
            if body.pinned is None:
                raise HTTPException(422, "Anheften braucht true oder false.")
            chat = studio.chats.set_pinned(chat_id, body.pinned)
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
        if body.images and not studio.llm.vision:
            raise HTTPException(409, "Qwen kann hier keine Bilder ansehen. Schick die Frage ohne Bild.")
        # Erst prüfen, ob hier überhaupt eine Antwort starten darf (409 belegt, 404 Chat):
        # sonst lädt die Wissen-Suche das Embedding-Modell umsonst
        studio.assistant.check_can_start(chat_id)
        docs = studio.documents.take(body.documents) if body.documents else []
        newly_sent: list[str] = []
        images = await asyncio.to_thread(studio.chat_images.take, body.images, newly_sent) if body.images else []
        try:
            if not content:
                if images and not docs:
                    content = IMAGE_DEFAULT_QUESTION if len(images) == 1 else IMAGES_DEFAULT_QUESTION
                elif not docs:
                    raise HTTPException(422, "Die Nachricht ist leer.")
                else:
                    content = DOC_DEFAULT_QUESTION if len(docs) == 1 else DOCS_DEFAULT_QUESTION
            found, note = await studio.find_knowledge(content) if body.wissen else (None, None)
            run = studio.assistant.start_chat(
                chat_id,
                content,
                body.thinking,
                body.profile,
                documents=docs or None,
                images=images or None,
                wissen=found,
                wissen_hinweis=note,
            )
        except BaseException:
            # Keine Nachricht entstanden (Chat belegt, Kontext voll …): Die Bilder sind wieder
            # „nicht gesendet“, also mit × entfernbar und nach 24 h weg
            if newly_sent:
                await asyncio.to_thread(studio.chat_images.unsend, newly_sent)
            raise
        if body.wissen:
            # die Oberfläche zeigt die Fundstellen gleich unter der Frage
            run.emit("wissen", {"wissen": found or [], "hinweis": note})
        # erst jetzt gehören die Dokumente zur Nachricht; die Ablage wird frei
        for doc in docs:
            studio.documents.discard(doc["id"])
        return chat_stream(run)

    # ---- Dokumente im Chat ---------------------------------------------------
    @app.post(DOC_UPLOAD_PATH, status_code=201)
    async def upload_document(request: Request, name: str = Query(min_length=1, max_length=255)):
        """PDF, TXT oder MD als roher Body; Studio zieht den Text heraus und legt nur ihn ab."""
        studio.prune_documents()
        data = await request.body()
        # PDFs liest ein eigener Prozess, der nach EXTRACT_TIMEOUT beendet wird; abgelegt
        # wird erst danach, ein spätes Ergebnis landet also nie in daten/dokumente.
        extracted = await extract_isolated(name, data, EXTRACT_TIMEOUT)
        doc = await asyncio.to_thread(studio.documents.save, extracted)
        return public_document(doc)

    @app.delete(DOC_UPLOAD_PATH + "/{doc_id}", status_code=204)
    async def discard_document(doc_id: str):
        """Angehängt, aber nicht gesendet: wieder entfernen."""
        if not studio.documents.discard(doc_id):
            raise HTTPException(404, "Dieses Dokument gibt es nicht (mehr).")
        return Response(status_code=204)

    # ---- Bilder im Chat ---------------------------------------------------------
    @app.post(CHAT_IMAGE_UPLOAD_PATH, status_code=201)
    async def upload_chat_image(request: Request, name: str = Query(default="Bild", min_length=1, max_length=255)):
        """Foto als roher Body; Studio legt nur eine bereinigte, verkleinerte JPEG-Kopie ab."""
        if not studio.llm.vision:
            raise HTTPException(409, "Qwen kann hier keine Bilder ansehen: Der Bild-Teil des Modells oder mlx-vlm fehlt.")
        await asyncio.to_thread(studio.chat_images.prune)
        data = await request.body()
        meta = await asyncio.to_thread(studio.chat_images.save, data, name)
        return public_chat_image(meta)

    @app.post(CHAT_IMAGE_UPLOAD_PATH + "/aus-galerie", status_code=201)
    async def chat_image_from_gallery(body: ChatImageFromGalleryIn):
        """„Im Chat besprechen“: Galerie-Bild als Chat-Bild (für eine Nachricht an Qwen)."""
        if not studio.llm.vision:
            raise HTTPException(409, "Qwen kann hier keine Bilder ansehen: Der Bild-Teil des Modells oder mlx-vlm fehlt.")
        image = studio.images.get(body.image_id)
        path = studio.images.media_path(image["file"]) if image is not None and image.get("file") else None
        if image is None or path is None or not path.is_file():
            raise HTTPException(404, "Bild nicht gefunden.")
        data = await asyncio.to_thread(path.read_bytes)
        name = f"{image.get('sheet') or 'Bild'}.png"
        meta = await asyncio.to_thread(studio.chat_images.save, data, name, "galerie")
        return public_chat_image(meta)

    @app.delete(CHAT_IMAGE_UPLOAD_PATH + "/{image_id}", status_code=204)
    async def discard_chat_image(image_id: str):
        """Angehängt, aber nicht gesendet: wieder entfernen."""
        if not studio.chat_images.discard(image_id):
            raise HTTPException(404, "Dieses Bild gibt es nicht (mehr).")
        return Response(status_code=204)

    @app.get(CHAT_IMAGE_UPLOAD_PATH + "/{image_id}")
    async def get_chat_image(image_id: str):
        path = studio.chat_images.path(image_id)
        if path is None:
            raise HTTPException(404, "Dieses Bild gibt es nicht (mehr).")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    # ---- Diktat ------------------------------------------------------------------
    @app.post(DIKTAT_PATH)
    async def dictate(request: Request, sprache: str = Query(default="de", max_length=8)):
        """WAV (16 kHz, mono, 16 bit) -> Text. Die Aufnahme wird nicht gespeichert."""
        if not studio.diktat.available:
            raise HTTPException(409, "Diktieren geht nicht: Das Whisper-Modell fehlt in modelle/.")
        if sprache not in (*SPRACHEN, "auto"):
            raise HTTPException(422, "Unbekannte Sprache. Erlaubt: de, en, auto.")
        data = await request.body()
        pcm, seconds = read_wav(data)
        if is_silent(pcm):
            return {"text": "", "leer": True, "sekunden": seconds}
        blocked = await asyncio.to_thread(studio._small_model_gate, studio.diktat, DIKTAT_MEMORY_BYTES)
        if blocked in ("Zu wenig Arbeitsspeicher frei", "Speicherdruck kritisch") and await studio._free_idle_work_models():
            # Leerlauf-Modelle hielten den Platz: entladen, neu messen
            blocked = await asyncio.to_thread(studio._small_model_gate, studio.diktat, DIKTAT_MEMORY_BYTES)
        if blocked:
            raise HTTPException(503, f"Diktieren geht gerade nicht: {blocked}. Versuch es gleich noch einmal.")
        try:
            result = await studio.diktat.call("transcribe", pcm, None if sprache == "auto" else sprache)
        except HelperError as exc:
            # die Ursache (oft englisch) gehört ins Log, nicht in die Oberfläche
            log.warning("Diktat fehlgeschlagen", exc_info=exc)
            raise HTTPException(503, "Diktieren hat nicht geklappt. Versuch es noch einmal.") from exc
        text = clean_transcript(str(result.get("text") or ""))
        return {"text": text, "leer": not text, "sekunden": seconds, "dauer": result.get("seconds")}

    @app.get("/api/chats/{chat_id}/dokumente/{doc_id}")
    async def get_chat_document(chat_id: str, doc_id: str):
        """Ein gesendetes Dokument mit dem Text aller übernommenen Seiten (für die Seitenansicht)."""
        chat = studio.chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, "Chat nicht gefunden.")
        doc = find_in_chat(chat, doc_id)
        if doc is None:
            raise HTTPException(404, "Dieses Dokument gibt es in diesem Chat nicht.")
        return {k: v for k, v in doc.items() if k != "sha256"}

    @app.post("/api/chats/{chat_id}/regenerate")
    async def regenerate(chat_id: str, body: RegenerateIn | None = None):
        run = studio.assistant.start_regenerate(
            chat_id, body.thinking if body else None, body.profile if body else None
        )
        return chat_stream(run)

    @app.post("/api/chats/{chat_id}/messages/{message_id}/edit")
    async def edit_message(chat_id: str, message_id: str, body: EditIn):
        """Eigene Nachricht ändern; alles danach wird ersetzt (kein Verzweigen)."""
        content = body.content.strip()
        if not content:
            raise HTTPException(422, "Die Nachricht ist leer.")
        if len(message_id) > 64:
            raise HTTPException(404, "Diese Nachricht gibt es nicht (mehr).")
        chat = studio.chats.get(chat_id)
        old = next((m for m in (chat or {}).get("messages") or [] if m.get("id") == message_id), None)
        found = note = None
        if old is not None and ("wissen" in old or "wissen_hinweis" in old) and old.get("content") != content:
            # Die Frage ist neu: Fundstellen dazu neu suchen
            found, note = await studio.find_knowledge(content)
        run = studio.assistant.start_edit(
            chat_id, message_id, content, body.thinking, body.profile, wissen=found, wissen_hinweis=note
        )
        if found is not None:
            run.emit("wissen", {"wissen": found, "hinweis": note})
        return chat_stream(run)

    @app.post("/api/chats/{chat_id}/continue")
    async def continue_answer(chat_id: str):
        """„Weiter“: die an der Längengrenze gekürzte letzte Antwort fortsetzen."""
        return chat_stream(studio.assistant.start_continue(chat_id))

    @app.post("/api/chats/{chat_id}/summarize")
    async def summarize_chat(chat_id: str):
        """„Zusammenfassen und neu weiter“: SSE wie eine Antwort; `done` trägt den neuen Chat."""
        return chat_stream(studio.assistant.start_summary(chat_id))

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
        projekt = studio.projekte.store.get(studio.projekte.check_id(body.projekt_id))
        run = studio.assistant.start_prompt_helper(idea, context=helper_context(projekt))
        return EventSourceResponse(
            studio.assistant.stream(run, stop_on_disconnect=True),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    # ---- Grundanweisung, Personas, Notizen ---------------------------------
    @app.get("/api/grundanweisung")
    async def get_system_prompt():
        return studio.context.system.view()

    @app.put("/api/grundanweisung")
    async def put_system_prompt(body: SystemPromptIn):
        studio.context.system.write(body.text)
        return studio.context.system.view()

    @app.get("/api/personas")
    async def list_personas():
        return {"personas": studio.context.personas.list(), "profiles": list(PROFILES)}

    @app.post("/api/personas", status_code=201)
    async def create_persona(body: PersonaIn):
        return studio.context.personas.create(body.model_dump())

    @app.patch("/api/personas/{persona_id}")
    async def patch_persona(persona_id: str, body: PersonaPatchIn):
        data = {k: getattr(body, k) for k in body.model_fields_set}
        persona = studio.context.personas.update(persona_id, data)
        if persona is None:
            raise HTTPException(404, "Diese Persona gibt es nicht (mehr).")
        return persona

    @app.delete("/api/personas/{persona_id}", status_code=204)
    async def delete_persona(persona_id: str):
        if not studio.context.personas.delete(persona_id):
            raise HTTPException(404, "Diese Persona gibt es nicht (mehr).")
        return Response(status_code=204)

    @app.get("/api/notizen")
    async def list_notes():
        return {"notizen": studio.context.notes.list()}

    @app.post("/api/notizen", status_code=201)
    async def add_note(body: NoteIn):
        return studio.context.notes.add(body.text)

    @app.patch("/api/notizen/{note_id}")
    async def patch_note(note_id: str, body: NoteIn):
        note = studio.context.notes.update(note_id, body.text)
        if note is None:
            raise HTTPException(404, "Diese Notiz gibt es nicht (mehr).")
        return note

    @app.delete("/api/notizen/{note_id}", status_code=204)
    async def delete_note(note_id: str):
        if not studio.context.notes.delete(note_id):
            raise HTTPException(404, "Diese Notiz gibt es nicht (mehr).")
        return Response(status_code=204)

    # ---- Aufträge ---------------------------------------------------------
    @app.get("/api/jobs")
    async def list_jobs():
        return studio.jobs.list()

    def job_args(body: JobIn) -> dict[str, Any]:
        prompt = body.prompt.strip()
        if not prompt:
            raise HTTPException(422, "Der Prompt ist leer.")
        if body.art == "text" and (body.width, body.height) not in ALLOWED_SIZES:
            allowed = ", ".join(f"{w}×{h}" for w, h in SIZES.values())
            raise HTTPException(422, f"Ungültige Bildgröße. Erlaubt: {allowed}.")
        vorlage = body.vorlage.model_dump() if body.vorlage else None
        # parent_id ist nur ein Verweis (z. B. Galerie-Bild -> Final). Der Ausgangsauftrag
        # darf schon aus jobs.json herausgefallen sein, deshalb hier keine Prüfung.
        return dict(
            prompt=prompt,
            preset=body.preset,
            width=body.width,
            height=body.height,
            parent_id=body.parent_id,
            spaeter=body.spaeter,
            art="vorlage" if (vorlage and vorlage["rolle"] == "ausgang" and body.art == "text") else body.art,
            strength=body.strength,
            source_image_id=body.source_image_id,
            vorlage=vorlage,
            origin={"projekt_id": studio.projekte.check_id(body.projekt_id)} if body.projekt_id else None,
        )

    @app.post("/api/jobs", status_code=201)
    async def create_job(body: JobIn):
        job = studio.jobs.create(seed=body.seed, **job_args(body))
        return studio.jobs.view(job)

    @app.post("/api/jobs/varianten", status_code=201)
    async def create_variants(body: VariantsIn):
        """Varianten ×n: n Aufträge mit Seed s…s+n-1 als Gruppe (einzelne Läufe, siehe LABOR.md d)."""
        jobs = studio.jobs.create_variants(body.anzahl, seed=body.seed, **job_args(body))
        return {"group": jobs[0].get("group"), "jobs": [studio.jobs.view(j) for j in jobs]}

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

    @app.post("/api/jobs/reihenfolge")
    async def reorder_jobs(body: ReihenfolgeIn):
        """Warteschlange umsortieren: die genannten wartenden Aufträge in dieser Reihenfolge.

        Aufträge, die inzwischen laufen oder fertig sind, fallen heraus (`uebersprungen`);
        404 nur, wenn keiner der Aufträge bekannt ist.
        """
        jobs = studio.jobs.reorder(body.ids)
        kept = {j["id"] for j in jobs}
        return {"jobs": jobs, "uebersprungen": [i for i in dict.fromkeys(body.ids) if i not in kept]}

    @app.post("/api/jobs/{job_id}/als-naechstes")
    async def job_next(job_id: str):
        """„Als Nächstes“: an den Anfang der Warteschlange (der laufende Auftrag rechnet zu Ende)."""
        return studio.jobs.view(studio.jobs.move_next(job_id))

    @app.get("/api/warteschlange")
    async def get_queue():
        return studio.jobs.queue_status()

    @app.patch("/api/warteschlange")
    async def patch_queue(body: WarteschlangeIn):
        """Warteschlange pausieren oder fortsetzen; ein laufender Auftrag rechnet zu Ende."""
        return studio.jobs.set_paused(body.pausiert)

    @app.post("/api/jobs/{job_id}/erneut", status_code=201)
    async def retry_job(job_id: str):
        """„Erneut“: fehlgeschlagenen/abgebrochenen Auftrag mit seiner Art, seinen Eingabebildern und Figuren neu anlegen."""
        return studio.jobs.view(studio.jobs.retry(job_id))

    @app.post("/api/jobs/{job_id}/final", status_code=201)
    async def promote_job(job_id: str, body: PromoteIn | None = None):
        body = body or PromoteIn()
        return studio.jobs.view(studio.jobs.promote(job_id, spaeter=body.spaeter, art=body.art, strength=body.strength))

    # ---- Galerie ----------------------------------------------------------
    @app.get("/api/images")
    async def list_images(
        cursor: str | None = Query(default=None, max_length=200),
        limit: int = Query(default=50, ge=1, le=200),
        preset: Literal["entwurf", "final"] | None = None,
        favorit: bool | None = None,
        sterne: int | None = Query(default=None, ge=1, le=5),
        q: str | None = Query(default=None, max_length=200),
        stapeln: bool = False,
        gruppe: str | None = Query(default=None, max_length=40),
        projekt: str | None = Query(default=None, max_length=20),
    ):
        """Eine Seite der Galerie. Filter und Suche gelten über alle Bilder (nicht nur geladene Seiten).

        `projekt`: nur Bilder dieses Projekts; die Zahlen (`counts`) gelten dann auch nur dafür."""
        page = studio.images.list(cursor=cursor or None, limit=limit, preset=preset, favorit=favorit,
                                  sterne=sterne, q=q, stapeln=stapeln, gruppe=gruppe, projekt=projekt or None)
        page["counts"] = studio.images.counts(projekt=projekt or None)
        return page

    @app.get("/api/images/blatt/{blatt}")
    async def image_by_sheet(blatt: str):
        """Sprung zu einer Blattnummer (Befehlspalette): „B-0012“, „b12“ oder „12“."""
        number = sheet_number(blatt) if len(blatt) <= 40 else None
        if number is None:
            raise HTTPException(422, "Das ist keine Blattnummer. Schreib zum Beispiel B-0012.")
        image, in_trash = studio.images.by_sheet(number)
        if image is None:
            label = sheet_label(number)
            raise HTTPException(404, f"{label} liegt im Papierkorb." if in_trash else f"{label} gibt es nicht.")
        return image

    @app.post("/api/images/sammel")
    async def images_bulk(body: SammelIn):
        """Mehrfachauswahl: Papierkorb, Favorit an/aus oder Rückgängig (wiederherstellen) für mehrere Bilder.

        `ok` nennt die erledigten IDs, `fehlt` die unbekannten; `images` die geänderten oder
        zurückgeholten Bilder (beim Wiederherstellen evtl. unter neuer ID).
        """
        ids = list(dict.fromkeys(i for i in body.ids if isinstance(i, str)))
        images = studio.images
        # Alle Dateien in einem Thread bewegen (bis zu 200 Bilder): der Server bleibt
        # währenddessen ansprechbar (Fortschritt, Status, Chat-Stream).
        changed: list[dict] = []
        if body.aktion == "papierkorb":
            ok = await asyncio.to_thread(images.delete_many, ids)
            for image_id in ok:
                studio.bus.publish("image_deleted", {"id": image_id})
        elif body.aktion == "wiederherstellen":
            restored = await asyncio.to_thread(images.restore_many, ids)
            ok = [asked for asked, _ in restored]
            changed = [image for _, image in restored]
            for image in changed:
                studio.bus.publish("image", image)
        else:
            favorit = body.aktion == "favorit"

            def mark() -> list[tuple[str, dict]]:
                out = []
                for image_id in ids:
                    image = images.update(image_id, favorit=favorit)
                    if image is not None:
                        out.append((image_id, image))
                return out

            marked = await asyncio.to_thread(mark)
            ok = [image_id for image_id, _ in marked]
            changed = [image for _, image in marked]
            for image in changed:
                studio.bus.publish("image_changed", image)
        done = set(ok)
        missing = [i for i in ids if i not in done]
        if ok and body.aktion in ("papierkorb", "wiederherstellen"):
            studio.publish_status()
        if not ok:
            raise HTTPException(404, "Keines der Bilder gibt es (noch).")
        return {"aktion": body.aktion, "ok": ok, "fehlt": missing, "images": changed}

    @app.get("/api/images/{image_id}")
    async def get_image(image_id: str):
        image = studio.images.get(image_id)
        if image is None:
            raise HTTPException(404, "Bild nicht gefunden.")
        return studio.images.decorate(image)

    @app.patch("/api/images/{image_id}")
    async def patch_image(image_id: str, body: ImagePatchIn):
        """Favorit und Sterne (schreibt in die .json des Bildes)."""
        if not body.model_fields_set:
            raise HTTPException(422, "Nichts zu ändern.")
        image = studio.images.update(image_id, favorit=body.favorit, sterne=body.sterne)
        if image is None:
            raise HTTPException(404, "Bild nicht gefunden.")
        studio.bus.publish("image_changed", image)
        return image

    @app.delete("/api/images/{image_id}", status_code=204)
    async def delete_image(image_id: str):
        """In den Papierkorb (wiederherstellbar über /api/papierkorb/{id}/wiederherstellen)."""
        if not studio.images.delete(image_id):
            raise HTTPException(404, "Bild nicht gefunden.")
        studio.bus.publish("image_deleted", {"id": image_id})
        studio.publish_status()
        return Response(status_code=204)

    @app.get("/api/images/{image_id}/download")
    async def download_image(image_id: str, metadaten: bool = True):
        """PNG mit sprechendem Namen; `metadaten=false` entfernt Prompt, Seed und Modell aus der Datei."""
        image = studio.images.get(image_id)
        path = studio.images.media_path(image["file"]) if image else None
        if image is None or path is None:
            raise HTTPException(404, "Bild nicht gefunden.")
        suffix = os.path.splitext(image["file"])[1].lower() or ".png"
        name = bildwerk.download_name(image, ".png" if suffix == ".png" else suffix)
        if suffix != ".png" and metadaten:
            return FileResponse(path, filename=name, headers={"Cache-Control": "no-store"})

        def build() -> bytes:
            data = path.read_bytes()
            if suffix != ".png":
                # JPEG/WebP (ältere Importe): verlustfrei als PNG ohne EXIF, XMP und ICC
                return bildwerk.clean_png_from_image(data)
            if not metadaten:
                return bildwerk.strip_png_metadata(data)
            if "Description" in bildwerk.read_png_text(data):
                return data
            return bildwerk.add_png_text(data, bildwerk.metadata_items(image))

        try:
            data = await asyncio.to_thread(build)
        except bildwerk.BildwerkError as exc:
            log.warning("Bild %s ließ sich nicht als PNG aufbereiten", image_id, exc_info=exc)
            raise HTTPException(
                422, "Die Bilddatei ließ sich nicht lesen. Versuch es noch einmal; das Original bleibt unverändert."
            ) from exc
        if not metadaten:
            name = os.path.splitext(name)[0] + "_ohne-metadaten.png"
        return Response(data, media_type="image/png", headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        })

    @app.post("/api/images/{image_id}/hochskalieren", status_code=201)
    async def upscale_image(image_id: str, body: UpscaleIn | None = None):
        """ESRGAN 2× (oder 4×) als eigener Auftrag: ~15 s, ohne Sampling (LABOR.md g)."""
        body = body or UpscaleIn()
        image = studio.images.get(image_id)
        if image is None:
            raise HTTPException(404, "Bild nicht gefunden.")
        job = studio.jobs.create(prompt=image.get("prompt") or "Hochskalieren", preset="entwurf", width=0, height=0,
                                 art="hochskalieren", source_image_id=image_id, upscale=body.faktor,
                                 spaeter=body.spaeter)
        return studio.jobs.view(job)

    @app.post("/api/images/{image_id}/aendern", status_code=201)
    async def edit_image(image_id: str, body: EditIn2):
        """„Ändern …“: Anweisung auf das Bild (Turbo, Stärke 1,0). Mit Maske nur an dieser Stelle (Retusche)."""
        anweisung = body.anweisung.strip()
        if not anweisung:
            raise HTTPException(422, "Schreib kurz, was sich ändern soll.")
        source = studio.images.get(image_id)
        if source is None:
            raise HTTPException(404, "Bild nicht gefunden.")
        job = studio.jobs.create(prompt=edit_prompt(anweisung, source, masked=bool(body.mask_id)), preset="entwurf",
                                 width=0, height=0, seed=body.seed, art="retusche" if body.mask_id else "bearbeiten",
                                 source_image_id=image_id, mask_id=body.mask_id, anweisung=anweisung,
                                 prompt_scene=str(source.get("prompt_scene") or source.get("prompt") or "") or None,
                                 prompt_raw=source.get("prompt_raw"))
        return studio.jobs.view(job)

    # ---- Papierkorb (Bilder) ---------------------------------------------------
    @app.get("/api/papierkorb")
    async def list_trash():
        return {"items": await asyncio.to_thread(studio.images.trash_list)}

    @app.post("/api/papierkorb/{entry_id}/wiederherstellen")
    async def restore_image(entry_id: str):
        image = await asyncio.to_thread(studio.images.restore, entry_id)
        if image is None:
            raise HTTPException(404, "Dieses Bild liegt nicht (mehr) im Papierkorb.")
        studio.bus.publish("image", image)
        studio.publish_status()
        return image

    @app.get("/media/papierkorb/vorschau/{filename}")
    async def trash_thumb(filename: str):
        path = await asyncio.to_thread(studio.images.thumb_path, filename, True)
        if path is None:
            raise HTTPException(404, "Datei nicht gefunden.")
        return FileResponse(path, headers={"Cache-Control": "private, no-cache"})

    @app.get("/media/papierkorb/{filename}")
    async def trash_media(filename: str):
        path = studio.images.trash_media_path(filename)
        if path is None:
            raise HTTPException(404, "Datei nicht gefunden.")
        return FileResponse(path, headers={"Cache-Control": "private, no-cache"})

    # ---- Vorlagen (eigene Fotos, Masken) und Figuren ------------------------------
    @app.post(VORLAGE_UPLOAD_PATH, status_code=201)
    async def upload_vorlage(
        request: Request,
        name: str = Query(default="Foto", min_length=1, max_length=255),
        zweck: Literal["foto", "maske"] = "foto",
    ):
        """Foto (PNG, JPEG, WebP, HEIC) oder Maske (PNG) als roher Body; gespeichert wird eine bereinigte PNG."""
        data = await request.body()
        await studio.prune_vorlagen_async()
        meta = await asyncio.to_thread(studio.vorlagen.save, data, name, zweck)
        return public_vorlage(meta)

    @app.get(VORLAGE_UPLOAD_PATH + "/{vorlage_id}/bild")
    async def vorlage_image(vorlage_id: str):
        path = studio.vorlagen.path(vorlage_id)
        if path is None:
            raise HTTPException(404, "Diese Vorlage gibt es nicht (mehr).")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.delete(VORLAGE_UPLOAD_PATH + "/{vorlage_id}", status_code=204)
    async def delete_vorlage(vorlage_id: str):
        if vorlage_id in studio.jobs.vorlagen_in_use() or vorlage_id in studio.figuren.vorlage_ids():
            raise HTTPException(409, "Ein Auftrag oder eine Figur braucht diese Vorlage noch.")
        if not studio.vorlagen.delete(vorlage_id):
            raise HTTPException(404, "Diese Vorlage gibt es nicht (mehr).")
        return Response(status_code=204)

    @app.get("/api/figuren")
    async def list_figuren():
        return {"figuren": [public_figur(f) for f in studio.figuren.list()]}

    @app.post("/api/figuren", status_code=201)
    async def create_figur(body: FigurIn):
        return public_figur(studio.figuren.create(body.model_dump(exclude_none=True)))

    @app.patch("/api/figuren/{figur_id}")
    async def patch_figur(figur_id: str, body: FigurPatchIn):
        data = {k: getattr(body, k) for k in body.model_fields_set}
        figur = studio.figuren.update(figur_id, data)
        if figur is None:
            raise HTTPException(404, "Diese Figur gibt es nicht (mehr).")
        return public_figur(figur)

    @app.delete("/api/figuren/{figur_id}", status_code=204)
    async def delete_figur(figur_id: str):
        if not studio.figuren.delete(figur_id):
            raise HTTPException(404, "Diese Figur gibt es nicht (mehr).")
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
            "<!doctype html><html lang='de'><meta charset='utf-8'><title>Cloudfree Studio</title>"
            "<body style='font-family:system-ui;padding:2rem'><h1>Cloudfree Studio</h1>"
            "<p>Die Oberfläche ist noch nicht gebaut. Bitte <code>./start.sh</code> ausführen.</p>"
            "<p>Die API läuft unter <code>/api/status</code>.</p></body></html>",
            status_code=503,
        )

    return app


_FIELD_NAMES = {
    "content": "Nachricht",
    "documents": "Dokumente",
    "pinned": "Angeheftet",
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
    "strength": "Stärke",
    "staerke": "Stärke",
    "art": "Art",
    "anzahl": "Anzahl",
    "faktor": "Faktor",
    "anweisung": "Anweisung",
    "sterne": "Sterne",
    "favorit": "Favorit",
    "name": "Name",
    "beschreibung": "Beschreibung",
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
