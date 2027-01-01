"""FastAPI app: all routes under /api, media under /media, everything else is the SPA.

User-visible texts come from the i18n catalog (keys `app.*` in app_messages.py); the
language of a request is the header `X-Cloudfree-Lang`, else the stored setting.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import platform as _platform
import secrets
import sys
import time
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Awaitable, Callable, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt
from sse_starlette import EventSourceResponse
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import enterprise
from .assistant import Assistant, AssistantError
from .operations import ENGINE_CHECK_LOCK, Betrieb, KeepAwake, folder_size
from .chat_images import MAX_IMAGE_BYTES, MAX_IMAGES_PER_MESSAGE, TOKENS_PER_IMAGE, ChatImageError, ChatImageStore
from .chat_images import public as public_chat_image
from .dictation import (
    DIKTAT_IDLE_SECONDS,
    DIKTAT_MEMORY_BYTES,
    DIKTAT_NAME,
    MAX_UPLOAD_BYTES as DIKTAT_MAX_BYTES,
    SPRACHEN,
    DiktatError,
    SubprocessWhisper,
    clean_transcript,
    is_silent,
    read_wav,
    whisper_folder,
)
from .chat_context import PROFILES, ChatContext, ContextError
from .chats import ChatStore, chat_file_ids, course_view, has_foreign_text, last_message_id, passes_on_skill_text, shown_files
from .chat_search import QUERY_MAX, ChatSearch, asks_back
from .documents import (
    EXTRACT_TIMEOUT,
    MAX_DOCS_PER_MESSAGE,
    MAX_UPLOAD_BYTES,
    ORPHAN_AGE,
    WHOLE_CHARS,
    DocumentError,
    DocumentStore,
    DOC_TYPES,
    as_download,
    download_headers,
    extract_isolated,
    find_in_chat,
    prompt_tokens,
    public as public_document,
    public_message,
    text_tokens,
)
from . import app_messages  # noqa: F401 - registers the app.* messages
from . import damage, i18n, preferences
from .config import MODEL_NAME, TOP_DIRS, Settings, load_settings, remember_models_drive
from .i18n import msg
from .diagnostics import Metrics, engine_builds, graphics, versions
from .preferences import Einstellungen, EinstellungenError
from . import image_tools
from .engine import (
    ALLOWED_SIZES,
    PRESETS,
    RUN_KIND_SECONDS,
    SIZES,
    UPSCALERS,
    VORLAGE_STRENGTH,
    VORLAGE_STRENGTH_MAX,
    VORLAGE_STRENGTH_MIN,
    ImageEngine,
    current_link,
    installed_versions,
    read_releases,
)
from .events import EventBus, sse
from .export import export_name, full_title, images_name, iter_export, iter_images, numbered, source_label
from .chat_html import chat_html, file_names as html_file_names, load_image
from .chat_meter import chat_meter
from . import local_api as local_api_module
from .update_check import UPDATE_REMOTES, UpdateError, UpdateLockMiddleware, UpdateManager, current_version
from .images import ImageStore, parse_time, sheet_label, sheet_number
from .integrity import ModelManifest
from .jobs import FAILED, MAX_SEED, JobError, JobManager
from .logs import ErrorRing, attach, detach
from .long_documents import LongDocuments, long_ones, parts_read
from .helper import (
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
from .helper_llamacpp import create_helper_backend
from .llm import CONTEXT_WARN, TEXT_MEMORY_BYTES, LLMBackend, LLMBusy, LLMService, vision_capable
from . import models as models_api
from .model_download import REMOTES as DOWNLOAD_REMOTES
from .image_engines import create_image_engine
from . import catalog, hardware
from . import knowledge as knowledge_module
from . import audio_tools, creative, layers, note_tool, peer, platform_support, research, sources, workflows, workspace_state
from . import answer_manners, chat_flow, chat_hints, chat_shelf, closing, condense
from . import folder_agent, html_run
from .chat_sources import quote_chats
from .netwatch import NetWatch
from .security import PATH_BODY_LIMITS, LocalOnlyMiddleware, api_error_payload, is_api_path
from . import memory_usage
from . import backup, backup_api
from .backup_api import BackupService
from .storage import now_iso, set_aside_view
from .timing import Timing, change_kind
from .templates import (
    MAX_PHOTO_BYTES,
    FigurenStore,
    VorlageError,
    VorlagenStore,
    public_figur,
    public_vorlage,
)
from .workbench import Workbench
from .describe import Describer
from .describe import clean_work_dir as clean_describe_dir
from .knowledge_api import register as register_wissen
from .big_ideas_api import Gross
from .big_ideas_api import register as register_gross
from .night_shift import Nachtschicht
from .night_shift import register as register_nachtschicht
from .projects import Projekte, helper_context
from .projects import register as register_projekte
from .idle import IdleGate
from .knowledge import (
    EMBED_IDLE_SECONDS,
    EMBED_MEMORY_BYTES,
    EMBED_NAME,
    Wissen,
    WissenError,
    public_passage,
    render_passages,
)

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
SSE_PING_SECONDS = 15
# Health check of the background tasks (worker and others)
HEALTH_SECONDS = 15.0
# features.knowledge reads files (stat only): at most this often
FEATURES_CACHE_SECONDS = 5.0
# Desktop shell (Windows/Linux): graceful stop with a token only the shell knows
SHUTDOWN_PATH = "/api/app/shutdown"
SHUTDOWN_HEADER = "X-Studio-Shutdown-Token"
# Stable reason codes of /api/status "features" (the web translates them)
FEATURE_REASONS = (None, "platform", "engine_missing", "model_missing", "license", "not_ready", "hardware", "not_approved")
RESTART_DELAYS = (1.0, 2.0, 5.0, 10.0, 30.0)
# How long loading Qwen waits for an idle step to end after the stop
IDLE_STOP_WAIT_SECONDS = 5.0
# The chat model loads while somebody types if this share of the memory it needs is free. A question
# loads it without a check, so this only keeps a guess from pushing out what other apps use.
PRELOAD_MEMORY_SHARE = 0.7
# How often Studio removes never-sent document uploads (older than 24 h)
DOC_PRUNE_SECONDS = 3600.0
# Measure folder usage (for diagnostics) at most this often
USAGE_CACHE_SECONDS = 60.0

log = logging.getLogger("studio.app")

# Documents in the chat: the upload may be larger than normal requests
DOC_UPLOAD_PATH = "/api/dokumente"
# Compare two documents: below the 2,000,000 at which office_text stops reading, so a cut always shows
COMPARE_MAX_CHARS = 1_900_000
if not any(prefix == DOC_UPLOAD_PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((DOC_UPLOAD_PATH, MAX_UPLOAD_BYTES + 64 * 1024))
# Own photos (reference images) and painted masks: own size limit
VORLAGE_UPLOAD_PATH = "/api/vorlagen"
if not any(prefix == VORLAGE_UPLOAD_PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((VORLAGE_UPLOAD_PATH, MAX_PHOTO_BYTES + 64 * 1024))
# Images in the chat (Qwen sees them via mlx-vlm): own size limit like photos
CHAT_IMAGE_UPLOAD_PATH = "/api/chatbilder"
if not any(prefix == CHAT_IMAGE_UPLOAD_PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((CHAT_IMAGE_UPLOAD_PATH, MAX_IMAGE_BYTES + 64 * 1024))
# Dictation: a WAV of at most 2 min (16 kHz, mono, 16 bit)
DIKTAT_PATH = "/api/diktat"
if not any(prefix == DIKTAT_PATH for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((DIKTAT_PATH, DIKTAT_MAX_BYTES + 64 * 1024))
# Questions used when only documents or images are sent without text: catalog keys
# app.default_question.doc/.docs/.image/.images (in the request language)


# ---- Request models -----------------------------------------------------------
Profile = Literal["praezise", "normal", "kreativ"]
ThinkingLevel = Literal["off", "short", "full"]


class PersonaStyleIn(BaseModel):
    """What the person changed in a chat with a persona; an omitted field stays as it was."""
    thinking_level: ThinkingLevel | None = None
    profile: Profile | None = None

    def given(self) -> dict[str, str]:
        return self.model_dump(exclude_none=True)


class ModeAction(BaseModel):
    action: Literal["standard", "offline", "enterprise", "lock", "backup", "restore"]


class ChatCreateIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    persona_id: str | None = Field(default=None, max_length=40)
    persona_style: PersonaStyleIn | None = None
    # Project (projects.py): context and style go to Qwen
    projekt_id: str | None = Field(default=None, max_length=20)
    # never written to disk (ChatStore.temp)
    temporary: bool = False
    # Manner of answering (answer_manners.py); omitted = the one from the settings
    manner: str | None = Field(default=None, max_length=40)
    # Chats the first message quotes: what is foreign text there stays so here
    quoted_from: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=1000)


class SkillIn(BaseModel):
    # limits with their texts are in skills.py
    name: str = Field(default="", max_length=1000)
    when: str = Field(default="", max_length=2000)
    text: str = Field(default="", max_length=100_000)
    enabled: bool = True
    # The text comes from a file. Nobody can take the mark off here
    imported: Literal[True] | None = None


class AnswerIn(BaseModel):
    content: str = Field(min_length=1, max_length=400_000)


class ChatPatchIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    pinned: bool | None = None
    # None = default (no persona); field omitted = unchanged
    persona_id: str | None = Field(default=None, max_length=40)
    persona_style: PersonaStyleIn | None = None
    # None = no project; field omitted = unchanged
    projekt_id: str | None = Field(default=None, max_length=20)
    # only null: "Discard" for an edit that broke off (ChatStore.put_back)
    interrupted_edit: None = None
    # None or "standard" = no instruction; field omitted = unchanged
    manner: str | None = Field(default=None, max_length=40)


class MessageIn(BaseModel):
    # empty only allowed with documents or images (then Studio asks for a summary)
    content: str = Field(max_length=100_000)
    thinking: bool = False
    # Wins over `thinking`; without it, true means full
    thinking_level: ThinkingLevel | None = None
    profile: Profile | None = None
    # Ids from POST /api/dokumente
    documents: list[str] = Field(default_factory=list, max_length=MAX_DOCS_PER_MESSAGE)
    # Ids from POST /api/chatbilder
    images: list[str] = Field(default_factory=list, max_length=MAX_IMAGES_PER_MESSAGE)
    # Add passages from the shared folders (knowledge)
    wissen: bool = False
    folders: list[str] | None = Field(default=None, min_length=1, max_length=20)
    # Look into earlier chats: always, never, or (None) when the question asks about them
    chats: bool | None = None
    # Skill chosen by hand for this message (id)
    skill: str | None = Field(default=None, max_length=40)
    # Earlier chats chosen with @ (ids); their text goes along (chat_sources.py)
    chat_sources: list[str] = Field(default_factory=list, max_length=20)
    # Search the folders in several rounds first, then write a report (research.py)
    research: bool = False
    # Said in a spoken conversation: a short answer to listen to (talk.py)
    spoken: bool = False


class PreloadIn(BaseModel):
    # None: the first question of a new chat
    chat_id: str | None = Field(default=None, max_length=64)
    # a picture is attached to it
    images: bool = False
    # it will search your knowledge first
    wissen: bool = False


class RegenerateIn(BaseModel):
    # None = as for the original question
    thinking: bool | None = None
    thinking_level: ThinkingLevel | None = None
    profile: Profile | None = None
    # Last message the page shows; if the chat has newer ones, nothing is replaced (409 `stale`)
    last_message_id: str | None = Field(default=None, max_length=64)
    # Another installed chat model for this answer only (id from the catalog)
    model: str | None = Field(default=None, max_length=200)


class EditIn(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    thinking: bool | None = None
    thinking_level: ThinkingLevel | None = None
    profile: Profile | None = None
    last_message_id: str | None = Field(default=None, max_length=64)  # as in RegenerateIn


class SystemPromptIn(BaseModel):
    # Empty = default version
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


class NoteIn(note_tool.NoteChoice):
    text: str = Field(min_length=1, max_length=2000)
    # Only for the chats of this project (null: for every chat); omitted in a change: stays as it is
    projekt_id: str | None = Field(default=None, max_length=20)


class PromptHelperIn(BaseModel):
    idea: str = Field(min_length=1, max_length=4000)
    # Project the helper is started from: context and style come along
    projekt_id: str | None = Field(default=None, max_length=20)


class ChatImageFromGalleryIn(BaseModel):
    """"Discuss in chat": a gallery image as a chat image (cleaned copy)."""
    image_id: str = Field(min_length=1, max_length=128)


class VorlageIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    # ausgang = source image with strength; referenz = only as a model (other aspect ratio)
    rolle: Literal["ausgang", "referenz"] = "ausgang"
    staerke: float | None = Field(default=None, ge=0.0, le=1.0)


class ImageTuning(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    steps: int | None = Field(default=None, ge=4, le=64)
    guidance: float | None = Field(default=None, ge=1, le=7)
    detail: int = Field(default=0, ge=0, le=100)
    denoise: int = Field(default=0, ge=0, le=100)


class JobIn(BaseModel):
    native: creative.QueueModel | None = None
    tuning: ImageTuning | None = None
    prompt: str = Field(min_length=1, max_length=8000)
    # No effect at CFG 1.0 (lab a): accepted but no longer used
    negative_prompt: str | None = Field(default="", max_length=4000)
    # One way to render; "final" from an older client is accepted and means the same
    preset: Literal["entwurf", "final"] = "entwurf"
    width: int = 1216
    height: int = 896
    seed: int | None = Field(default=None, ge=0, le=MAX_SEED)
    parent_id: str | None = Field(default=None, max_length=64)
    # "netzteil" (on power) | "nacht" (at night): render only when nothing else waits (render later)
    spaeter: Literal["netzteil", "nacht"] | None = None
    # text (prompt only) | verfeinern (gone, answers 410)
    art: Literal["text", "verfeinern"] = "text"
    source_image_id: str | None = Field(default=None, max_length=128)
    strength: float | None = Field(default=None, ge=0.0, le=1.0)
    vorlage: VorlageIn | None = None
    # Project (projects.py): job and image belong to it, the image style is added to the prompt
    projekt_id: str | None = Field(default=None, max_length=20)


class VariantsIn(JobIn):
    anzahl: int = Field(default=4, ge=2, le=4)


class PromoteIn(BaseModel):
    spaeter: Literal["netzteil", "nacht"] | None = None
    # Accepted for older clients; the route answers 410
    art: Literal["verfeinern", "text"] = "verfeinern"
    strength: float | None = Field(default=None, ge=0.0, le=1.0)


class ImagePatchIn(BaseModel):
    favorit: bool | None = None
    sterne: int | None = Field(default=None, ge=0, le=5)


class SammelIn(BaseModel):
    """Multi-selection in the gallery: one action for several images."""
    ids: list[str] = Field(min_length=1, max_length=200)
    aktion: Literal["papierkorb", "favorit", "kein_favorit", "wiederherstellen"]


class LeerenIn(BaseModel):
    """Images that leave the Trash of Studio: one, or all of them."""
    ids: list[str] = Field(min_length=1, max_length=100_000)


class UpscaleIn(BaseModel):
    faktor: Literal[2, 4] = 2
    spaeter: Literal["netzteil", "nacht"] | None = None


class EditIn2(BaseModel):
    # "Change …": instruction as prompt (Turbo, strength 1.0); with a mask only at that spot
    anweisung: str = Field(min_length=1, max_length=4000)
    mask_id: str | None = Field(default=None, max_length=40)
    seed: int | None = Field(default=None, ge=0, le=MAX_SEED)


class FigurIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    beschreibung: str = Field(default="", max_length=600)
    vorlage_id: str | None = Field(default=None, max_length=40)
    # Consistent characters: fixed seed (if missing, Studio rolls one) and whether it applies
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
    """Waiting jobs in this order (dragging in the queue)."""
    ids: list[str] = Field(min_length=1, max_length=500)


class WarteschlangeIn(BaseModel):
    pausiert: bool


class EinstellungenIn(BaseModel):
    """Only the sent fields change; null means "default" for idle and "never" for the trash."""
    language: Literal["en", "de"] | None = None
    language_auto: StrictBool | None = None
    leerlauf_minuten: StrictInt | None = None
    standardformat: str | None = Field(default=None, max_length=40)
    papierkorb_tage: StrictInt | None = None
    nacht_ab: StrictInt | None = None
    abkuehlen_minuten: StrictInt | None = None
    bilder_beschreiben: StrictBool | None = None
    wissen_indizieren: StrictBool | None = None
    bilder_im_chat: StrictBool | None = None
    suggest_notes: StrictBool | None = None
    chat_follow_ups: StrictBool | None = None
    chat_recap: StrictBool | None = None
    auto_condense: StrictBool | None = None
    chat_check: StrictBool | None = None
    answer_manner: str | None = Field(default=None, max_length=40)
    usage_overview: StrictBool | None = None


class UpdateApplyIn(BaseModel):
    tag: str = Field(min_length=2, max_length=40)
    confirm: StrictBool = False


class UpdateRestartIn(BaseModel):
    confirm: StrictBool = False


# ---- State ------------------------------------------------------------------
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
        updates: UpdateManager | None = None,
    ) -> None:
        first_language = preferences.first_language(settings)
        settings.ensure_dirs()
        damage.look(settings)
        self.settings = settings
        # Version of the running server (for /api/status, the update check and exports)
        self.version = current_version()
        self.bus = EventBus()
        # Recent warnings and errors for diagnostics (attached to logging from start() on)
        self.errors = ErrorRing()
        self.metrics = Metrics(settings.metrics_file)
        self.health_seconds = health_seconds
        # Background tasks: name -> {"restarts", "last_error", "running"}
        self.health: dict[str, dict[str, Any]] = {}
        self._usage_cache: tuple[float, dict[str, Any]] | None = None
        # Operations: caffeinate, battery, memory, disk space, render later
        self.keep_awake = keep_awake or KeepAwake()
        self.betrieb = betrieb or Betrieb(home=settings.home)
        if self.betrieb.engine_check_lock is None:
            # While scripts/verify-engine.sh runs, no image job starts (two engines on the GPU)
            self.betrieb.engine_check_lock = settings.engine_root / ENGINE_CHECK_LOCK
        self.betrieb.keep_awake = self.keep_awake
        self.workbench = Workbench(on_change=self.publish_status)
        # Workspace render or audio job outside the image queue: {name, done, total} (creative.Progress)
        self.media_job: dict[str, Any] | None = None
        self.media_reports: list[creative.Progress] = []  # everything of that kind that runs now, the newest last
        # Idle time without an own setting (STUDIO_LLM_IDLE_MINUTES or test value)
        self.idle_default = settings.llm_idle_minutes if llm_idle_minutes is None else llm_idle_minutes
        self.llm = LLMService(
            # MLX or llama.cpp, by the model's format (llm_backends.choose_backend)
            # The chosen model from the model manager, else the default folder (models.chat_choice)
            llm_backend or models_api.initial_chat_backend(settings),
            on_change=self.publish_status,
            idle_minutes=self.idle_default,
            workbench=self.workbench,
        )
        if platform_support.IS_MACOS:
            self.llm.resources = self.betrieb
        # Settings from the UI (data/settings.json, legacy daten/einstellungen.json)
        self.einstellungen = Einstellungen(settings.settings_file, tuple(SIZES))
        if first_language:
            self.einstellungen.update({"language": first_language, "language_auto": True})
        # Messages outside a request (background work, status) follow the stored language
        i18n.set_fallback(lambda: self.einstellungen.language)
        # The Draw Things engine (image_engines.py is the seam for other engines)
        self.engine: ImageEngine = engine or create_image_engine(settings)  # type: ignore[assignment]
        # Keep the Mac awake while the engine renders (caffeinate -i -w <pid>)
        self.engine.keep_awake = lambda pid: self.keep_awake.for_pid(pid, "bild")
        self.engine.keep_awake_release = self.keep_awake.release
        # Stop an engine that survived a hard server crash first:
        # otherwise it keeps rendering while its work folder is deleted.
        self.engine.kill_orphan()
        # Remove leftovers of an interrupted run (server stopped, power failure)
        self.engine.clean_work_dir()
        self.workspace = workspace_state.WorkspaceState(settings)
        self.images = ImageStore(settings.images_dir, settings.images_trash_dir, settings.previews_dir, settings.broken_dir)
        self.chats = ChatStore(settings.chats_dir, settings.chats_trash_dir, settings.broken_dir)
        self.search = ChatSearch(self.chats)
        # Documents in the chat: uploaded but not sent yet, and the original files
        self.documents = DocumentStore(settings.data_path("documents"))
        # Of those that are too long for one question, each question gets the parts that fit
        self.long_documents = LongDocuments(self)
        self.prune_documents()
        # Those of temporary chats too, if the last run crashed
        self.prune_originals(min_age=0)
        # Answers a crash interrupted: "Interrupted" with "Regenerate"
        try:
            self.chats.recover_interrupted()
        except OSError:
            log.exception("Could not mark interrupted answers")
        # Base instruction, personas and notes for Qwen (files in the data folder)
        self.context = ChatContext(
            settings.data_dir,
            system_file=settings.data_path("system_prompt"),
            personas_file=settings.data_path("personas"),
            notes_file=settings.data_path("notes"),
            skills_file=settings.data_path("skills"),
            manners_file=settings.data_path("manners"),
            broken_dir=settings.broken_dir,
        )
        self.context.ensure_files()
        # Helper, dictation and image descriptions: MLX on a Mac with Apple silicon, llama.cpp and
        # sherpa-onnx on Windows and Linux. Without a model the service reports "fehlt"; features say why.
        runtime = platform_support.small_model_runtime()
        # Helper model (Qwen3.5 4B, own process) for AI titles; without its folder there is none
        if helper_backend == "auto":
            helper_dir = settings.models_dir / HELPER_MODEL_FOLDER
            if runtime == "cpu":
                helper_backend = create_helper_backend(settings)
            else:
                helper_backend = SubprocessHelper(helper_dir) if runtime and helper_dir.is_dir() and enterprise.usable(helper_dir) else None
        self.helper = HelperService(
            helper_backend if not isinstance(helper_backend, str) else None, on_change=self.publish_status,
            name=getattr(helper_backend, "model_name", HELPER_NAME),
        )
        # Dictation (Whisper, own process); without its folder there is no microphone
        if diktat_backend == "auto":
            diktat_dir = whisper_folder(settings.models_dir)
            diktat_backend = SubprocessWhisper(diktat_dir) if diktat_dir else None
        self.diktat = HelperService(
            diktat_backend if not isinstance(diktat_backend, str) else None,
            on_change=self.publish_status,
            name=getattr(diktat_backend, "model_name", DIKTAT_NAME),
            idle_seconds=DIKTAT_IDLE_SECONDS,
        )
        # Idle work (knowledge package): image descriptions via the helper model with an
        # image encoder (own process, `helper_worker --sehen`) and embeddings for the folder index
        if seher_backend == "auto":
            helper_dir = settings.models_dir / HELPER_MODEL_FOLDER
            seher_backend = create_helper_backend(settings, vision=True) if runtime == "cpu" else (
                SubprocessHelper(helper_dir, argv=[sys.executable, "-m", "studio_server.helper_worker", str(helper_dir), "--sehen"])
                if runtime and helper_dir.is_dir() and vision_capable(helper_dir) and enterprise.usable(helper_dir)
                else None
            )
        self.seher = HelperService(
            seher_backend if not isinstance(seher_backend, str) else None,
            on_change=self.publish_status,
            name=f"{getattr(seher_backend, 'model_name', HELPER_NAME)} (vision)",
        )
        if embed_backend == "auto":
            # llama.cpp on every OS (knowledge.create_embed_backend)
            embed_backend = _auto_embed_backend(settings)
        self.einbettung = HelperService(
            embed_backend if not isinstance(embed_backend, str) else None,
            on_change=self.publish_status,
            name=EMBED_NAME,
            idle_seconds=EMBED_IDLE_SECONDS,
        )
        # Images in the chat (cleaned JPEG copies, 1024 px)
        self.chat_images = ChatImageStore(settings.data_path("chat_images"))
        self.titles = TitleWriter(
            self.helper,
            self.chats,
            gate=self._title_gate,
            on_title=lambda chat_id, title: self.bus.publish("chat", {"id": chat_id, "title": title}),
        )
        self.timing = Timing(settings.timing_file)
        # Own photos and masks (cleaned copies) and characters ("@Mia")
        self.vorlagen = VorlagenStore(settings.data_path("templates"))
        self.figuren = FigurenStore(settings.data_path("characters"), self.vorlagen)
        self.jobs = JobManager(
            jobs_file=settings.jobs_file,
            broken_dir=settings.broken_dir,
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
        self.expire_trash()
        self.betrieb.on_change = self._resources_changed
        self.betrieb.on_resume = self.jobs.wake
        # First state right away, so /api/status is correct before the first 10 s pass
        self.jobs.set_engine_status(self.engine.check())
        self.assistant = Assistant(
            llm=self.llm,
            workbench=self.workbench,
            chats=self.chats,
            keep_awake=self.keep_awake.hold,
            on_stats=self._answer_stats,
            load_gate=self._load_gate,
            missing_model=self._missing_chat_model,
            context=self.context,
            on_first_answer=self.titles.request,
            helper=self.helper,
            helper_gate=self._prompt_helper_gate,
            image_path=self.chat_images.path,
            before_load=self._free_before_qwen,
            free_idle=self._free_idle_work_models,
            preload_gate=self._preload_gate,
        )
        # AI titles: if Qwen3.6 is loaded and free, it writes the title itself
        self.titles.use_qwen = self._qwen_free_for_title
        self.titles.qwen_writer = self.assistant.write_title
        # If a render waits for memory, idle small models (helper, dictation) go first
        self.jobs.free_small_models = self._free_small_models
        # Big ideas: images right from the chat (tool "bild_erzeugen") and storyboards
        self.gross = Gross(self)
        # Projects: chats, images and a style bundled, context to Qwen (projects.py)
        self.projekte = Projekte(self)
        # Notes about the person the model may suggest (note_tool.py)
        self.assistant.suggest_notes = lambda: bool(self.einstellungen.get("suggest_notes"))
        self.research = research.Research(self)
        # Night shift: many drafts overnight, Qwen rates them, the best become finals
        self.nachtschicht = Nachtschicht(self)
        # The recognition in pictures (workflows.py) works on one at a time; how many of the person's wait for it or have it
        self.vision_lock, self.vision_wanted = asyncio.Lock(), 0
        # Idle work: only when Studio does nothing else (idle.py), never via the workbench
        self.idle_gate = IdleGate(
            workbench=self.workbench,
            jobs=self.jobs,
            llm=self.llm,
            betrieb=self.betrieb,
            helpers=(self.helper, self.diktat),
            extra=lambda: (
                msg("app.idle.qwen_answering")
                if self.assistant.chat_runs or self.assistant.summary_runs or self.assistant.storyboard_runs
                or self.assistant.rating_runs or self.assistant.api_runs
                # between `setup --update` and the restart: no worker may import the new code
                else msg("update.locked_short") if self.update_locked()
                else msg("app.idle.recognizing") if self.vision_wanted
                else None
            ),
            **({"idle_after": idle_after} if idle_after is not None else {}),
        )
        idle_slot = asyncio.Lock()
        self._idle_slot = idle_slot
        # Leftovers of an interrupted run: downscaled image copies for describing
        clean_describe_dir(settings.data_path("idle"))
        self.describer = Describer(
            self.seher,
            self.images,
            gate=self.idle_gate,
            slot=idle_slot,
            enabled=lambda: bool(self.einstellungen.get("bilder_beschreiben")),
            memory_gate=lambda: self._small_model_gate(self.seher, self._memory_need(self.seher)),
            work_dir=settings.data_path("idle"),
            on_change=self.publish_status,
            on_image=lambda image: self.bus.publish("image_changed", image),
            yields=lambda at_once: self.wissen.goes_first(at_once),
        )
        studio_home = settings.home.expanduser()
        shared_root = Path(wissen_root or os.environ.get("STUDIO_WISSEN_ROOT") or Path.home()).expanduser()
        self.wissen = Wissen(
            settings.data_path("knowledge"),
            home_root=shared_root,
            # Never index Studio's own folders (both layouts, in case both exist), and nothing else in its folder either:
            # the data from before a restore lies there too. Only if everything of the person is in it, that stays open.
            excluded=[settings.data_dir, settings.media_dir, settings.models_dir, settings.engine_root,
                      *(studio_home / name for names in TOP_DIRS.values() for name in dict.fromkeys(names)),
                      *([] if shared_root.resolve().is_relative_to(studio_home.resolve()) else [studio_home])],
            service=self.einbettung,
            gate=self.idle_gate,
            slot=idle_slot,
            enabled=lambda: bool(self.einstellungen.get("wissen_indizieren")),
            memory_gate=lambda: self._small_model_gate(
                self.einbettung, getattr(self.einbettung.backend, "memory_bytes", EMBED_MEMORY_BYTES)
            ),
            free_memory=self._free_idle_work_models,
            on_change=self.publish_status,
            scan_way=lambda pages, size: workflows.scan_way(self.models, pages, size, folder=True),
            scan_text=lambda data, stop: workflows.scan_text(self, data, stop),
        )
        # … and half-written vector files of the folder index
        self.wissen.index.clean_partial()
        # Chat images: those of temporary chats of the last run, never sent ones after 24 h, sent ones
        # without a chat (not in the trash either)
        try:
            self.chat_images.drop_temporary(self.file_ids_in_use())
        except OSError:
            log.exception("Images of temporary chats could not be deleted")
        self.prune_chat_images()
        self.prune_unfinished()
        # Network self-test: samples while the workbench is busy
        self.netwatch = netwatch or NetWatch(
            holder_kind=lambda: self.workbench.holder.kind if self.workbench.holder else None,
            engine_pid_file=lambda: getattr(self.engine, "pid_file", None),
            # llama-server (llama.cpp backend) is a child process: sample it with the chat,
            # and the embedding llama-server (knowledge) too; on Windows and Linux also the helper's
            # llama-servers and the dictation process
            extra_pids=lambda: [*self.llm.pids(), *(
                pid for service in (self.einbettung, self.helper, self.seher, self.diktat)
                for pid in _backend_pids(service.backend))],
            # connections of a model download or an update check the person started are not a finding
            download_hosts=lambda: DOWNLOAD_REMOTES.hosts() | UPDATE_REMOTES.hosts(),
            update_active=lambda: bool(UPDATE_REMOTES),
        )
        self.netwatch.on_change = self.publish_status
        # Manifest of the model files: fast at start, checksums in the background
        roots = [settings.engine_models_dir, settings.model_dir, settings.models_dir]
        self.manifest = ModelManifest(
            settings.manifest_file,
            list(dict.fromkeys(r.expanduser() for r in roots)),
            base=settings.home,
            should_pause=lambda: self.workbench.holder is not None or self.workbench.waiting > 0,
            on_change=self.publish_status,
        )
        # Without the drive every file would count as missing: checked when it is back
        self._models_missing = settings.models_missing
        if not self._models_missing:
            self.manifest.quick_check()
        self._tasks: list[asyncio.Task] = []
        self._embedding_support: tuple[float, dict[str, Any]] | None = None
        # Update check and update: only on a click (update_check.py)
        self.updates = updates or UpdateManager(logs_dir=settings.logs_dir, version=self.version,
                                                store=settings.data_path("update_check"))
        if self.updates.busy is None:
            self.updates.busy = self._update_busy
        self.updates.before_busy = self.assistant.preload_ended
        self.backups = BackupService(self)
        # From the start of an update until the restart no image job starts (update_check.locked)
        self.jobs.update_gate = lambda: ("update", msg("update.locked_short")) if self.update_locked() else None
        # Local OpenAI-compatible API (local_api.py, registered with the routes)
        self.local_api: Any = None
        # The "done" event of a chat answer carries context fill and meter (chat_meter.py)
        self.assistant.chat_extras = lambda chat: {"context": self.chat_context_info(chat), "meter": chat_meter(chat)}
        self.assistant.on_chat = self.publish_chat

    def chat_context_info(self, chat: dict[str, Any]) -> dict[str, Any]:
        """Context fill of a chat: measured after the last answer, else estimated from the history."""
        limit = self.llm.context_limit
        tokens = self.assistant.context_tokens(chat)
        estimated = False
        if tokens is None and any(
            m.get("role") in ("user", "assistant") and m.get("content") for m in chat.get("messages") or []
        ):
            tokens = self.assistant._estimate_history(chat)
            estimated = True
        warn_at = int(limit * CONTEXT_WARN)
        # the page then says that there is nothing to do, and a full chat still takes a question
        condenses = (tokens or 0) >= warn_at and self.einstellungen.get("auto_condense") and condense.pick(chat, keep=1) is not None
        return {"tokens": tokens, "limit": limit, "warn_at": warn_at, "estimated": estimated, **({"condenses": True} if condenses else {})}

    def update_locked(self) -> bool:
        """An update changed (or is changing) the files on disk: start no new work until the restart."""
        updates = getattr(self, "updates", None)
        return bool(updates is not None and updates.locked)

    def _update_busy(self) -> bool:
        """Something runs that an update must not cut off (answer, image job, download, API)."""
        if self.llm.busy or self.workbench.holder is not None or self.media_job or self.backups.running:
            return True
        if self.jobs.queue_status().get("running") or hasattr(self, "videos") and self.videos.working():
            return True
        models = getattr(self, "models", None)
        if models is not None and any(j.state in ("queued", "running") for j in models.jobs.values()):
            return True
        api = self.local_api
        return bool(api is not None and api.active)

    def prune_documents(self, now: float | None = None) -> int:
        """Remove never-sent document uploads after 24 h (at start, hourly, on every upload).

        Those of a message that is still being written stay."""
        try:
            removed = self.documents.prune(now=now, keep=workspace_state.drafted_ids(self.settings, "documents"))
        except OSError:
            log.exception("Old document uploads could not be cleaned up")
            return 0
        if removed:
            self.prune_originals(now, min_age=0)
        return removed

    def prune_originals(self, now: float | None = None, min_age: float = ORPHAN_AGE) -> int:
        """Remove the files of documents that are neither staged nor shown by a chat (at start and hourly)."""
        try:
            return self.documents.prune_originals(self.file_ids_in_use, now=now, min_age=min_age)
        except OSError:
            log.exception("Original documents could not be cleaned up")
            return 0

    def prune_chat_images(self, now: float | None = None) -> int:
        """Clean up chat images (at start and hourly): never-sent ones after 24 h, sent ones as
        soon as no chat shows them anymore, neither a chat nor one in the chat trash."""
        try:
            removed = self.chat_images.prune(now=now, keep=workspace_state.drafted_ids(self.settings, "images"))
            removed += self.chat_images.prune_orphans(self.file_ids_in_use(), now=now)
            return removed
        except OSError:
            log.exception("Old chat images could not be cleaned up")
            return 0

    def prune_unfinished(self, now: datetime | None = None) -> int:
        """Unfinished work on deleted pictures (at start and hourly). Layers wait in the Trash with their picture;
        the words and strokes of a change wait a day, for "Undo"."""
        # Read before the pictures: work on one that is made right now must not count as left over
        layered, changed = layers.names(self.settings), workspace_state.begun_changes(self.settings)
        # The Trash twice: a picture can move in either direction meanwhile
        trashed = self.images.trash_list()
        known = {str(i.get("id")) for i in self.images.all()}
        trashed += self.images.trash_list()
        if not known and not trashed:
            return 0  # not a single picture: more likely the folder is out of reach than empty
        since = (now or datetime.now(timezone.utc)) - timedelta(days=1)
        fresh = {str(i["image_id"]) for i in trashed if (at := parse_time(i.get("trashed_at"))) is None or at > since}
        if gone := changed - known - fresh:
            try:
                self.workspace.forget_changes(gone)
            except OSError:
                log.exception("Unsent changes of deleted pictures could not be removed")
        left = set(layered) - known - {str(i["image_id"]) for i in trashed}
        return layers.prune(self.settings, lambda name: name not in left)

    def file_ids_in_use(self) -> set[str]:
        """Ids of all chat images and documents a chat shows (temporary chats and chats in the trash included).

        OSError if a folder or a chat cannot be read: then nothing may be removed."""
        used: set[str] = set()
        for chat in list(self.chats.temp.values()):
            used |= chat_file_ids(chat)
        # The trash twice: a chat can move in either direction meanwhile
        for folder in (self.settings.chats_trash_dir, self.settings.chats_dir, self.settings.chats_trash_dir):
            used |= shown_files(folder)
        if (damaged := self.settings.broken_dir / "chats").is_dir():  # what a chat lost with its end is still in the copy
            used |= shown_files(damaged)
        return used

    async def forget_files(self, ids: set[str]) -> None:
        """A chat is gone for good: its images and original documents too, unless another chat (a branch)
        shows them. What cannot be removed now goes with the hourly clean-up or at the next start."""
        def forget() -> None:
            unused = ids - self.file_ids_in_use()
            self.chat_images.forget(unused)
            self.documents.forget(unused)
            self.long_documents.forget(unused)

        if ids:
            try:
                await asyncio.to_thread(forget)
            except OSError:
                log.exception("Images and documents of a deleted chat could not be removed")

    def vorlagen_keep(self) -> set[str]:
        """Reference images that jobs or characters still need (compute on the event loop)."""
        return self.jobs.vorlagen_in_use() | self.figuren.vorlage_ids()

    def prune_vorlagen(self, now: float | None = None, keep: set[str] | None = None) -> int:
        """Remove photos and masks after 24 h when no job and no character needs them.

        Cleaning up must never make an upload fail: every error is only logged.
        """
        try:
            if keep is None:
                keep = self.vorlagen_keep()
            return self.vorlagen.prune(keep, now=now)
        except Exception:  # noqa: BLE001
            log.exception("Old reference images could not be cleaned up")
            return 0

    async def prune_vorlagen_async(self) -> int:
        """Keep set on the event loop (the job list changes there), file work in a thread."""
        return await asyncio.to_thread(self.prune_vorlagen, None, self.vorlagen_keep())

    async def _document_prune_loop(self) -> None:
        while True:
            await asyncio.sleep(DOC_PRUNE_SECONDS)
            await asyncio.to_thread(self.prune_documents)
            await asyncio.to_thread(self.prune_originals)
            await asyncio.to_thread(self.prune_chat_images)
            await self.prune_vorlagen_async()
            await self.expire_trash_async()
            await asyncio.to_thread(self.prune_unfinished)

    # ---- Settings ----------------------------------------------------------
    def apply_settings(self) -> None:
        """Apply settings to Qwen (idle) and "render later" (night, cool-down)."""
        e = self.einstellungen
        if not hasattr(self, "_ops_defaults"):
            # Values operations bring along by themselves (constants or test values)
            self._ops_defaults = (self.betrieb.night_start_hour, self.betrieb.cooldown_seconds)
        idle = e.get("leerlauf_minuten")
        self.llm.set_idle_minutes(self.idle_default if idle is None else idle)
        night = e.get("nacht_ab")
        cooldown = e.get("abkuehlen_minuten")
        self.betrieb.night_start_hour = self._ops_defaults[0] if night is None else int(night)
        self.betrieb.cooldown_seconds = self._ops_defaults[1] if cooldown is None else float(cooldown) * 60

    def purge_trash(self) -> int:
        """The person just confirmed a deadline for the Trash: older images go at once."""
        days = self.einstellungen.get("papierkorb_tage")
        if not days:
            return 0
        try:
            removed = self.images.purge_trash(int(days))
        except OSError:
            log.exception("Could not empty the trash")
            return 0
        if removed:
            log.info("Trash: %d images permanently deleted after %d days", removed, days)
        return removed

    async def purge_trash_async(self) -> int:
        self.expire_videos(at_once=True)
        removed = await asyncio.to_thread(self.purge_trash)
        if removed:
            self.bus.publish("gallery", {"counts": self.images.counts()})
        return removed

    def expire_trash(self) -> tuple[int, int]:
        """Trash deadline (only when set): announce images a day ahead, then delete them for good."""
        days = self.einstellungen.get("papierkorb_tage")
        if not days:
            return 0, 0
        try:
            announced, removed = self.images.expire_trash(int(days))
        except OSError:
            log.exception("Could not work on the trash deadline")
            return 0, 0
        if announced:
            log.info("Trash: announced that %d images will be deleted", announced)
        if removed:
            log.info("Trash: %d images permanently deleted after %d days", removed, days)
        return announced, removed

    def expire_videos(self, at_once: bool = False) -> int:
        announced, removed = self.videos.expire(self.einstellungen.get("papierkorb_tage"), at_once=at_once)
        if announced or removed:
            log.info("Trash: %d videos announced, %d moved to the Trash of the computer", announced, removed)
        return announced + removed

    async def expire_trash_async(self) -> None:
        videos = self.expire_videos()
        announced, removed = await asyncio.to_thread(self.expire_trash)
        if removed:
            self.bus.publish("gallery", {"counts": self.images.counts()})
        if announced or removed or videos:
            self.publish_status()

    def trash_due(self) -> dict[str, Any] | None:
        """What the deadline removes next: `count` pictures and `videos`, the first of them `at`."""
        days = self.einstellungen.get("papierkorb_tage")
        pictures, videos = self.images.trash_due(days), self.videos.due(days)
        if not pictures and not videos:
            return None
        first = min(d for d in (*videos, parse_time(pictures["at"]) if pictures else None) if d)
        return {"count": pictures["count"] if pictures else 0, "videos": len(videos), "at": first.isoformat(), "days": days}

    def settings_view(self) -> dict[str, Any]:
        view = self.einstellungen.view()
        # Effective values (without an own setting the default applies)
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

    # ---- Memory ---------------------------------------------------------------
    def _engine_pid(self) -> int | None:
        """PID of the running image engine (from engine.pid), only while an image job holds the workbench."""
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
        """Real memory values (freshly measured, runs in a thread)."""
        reader = self.betrieb.memory_reader
        memory = dict(self.betrieb.memory)
        if reader is not None:
            try:
                memory = reader()
                self.betrieb.memory = memory
            except Exception:  # noqa: BLE001
                log.exception("Memory cannot be measured")
        return memory_usage.view(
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
            return msg("app.gate.engine_check_load")
        return self.models.load_block() if getattr(self, "models", None) is not None else None

    async def _preload_gate(self, vision: bool, text: bool = False, knowledge: bool = False) -> str | None:
        """May the chat model load before a question comes? None, or a stable reason code.

        Stricter than for a question: nobody has asked for anything yet."""
        reason = self._preload_block()
        if reason or self.llm.fits(vision, text):
            return reason
        # Once more after measuring: an update or another job may have started meanwhile
        return await self._preload_memory(knowledge) or self._preload_block()

    def _preload_block(self) -> str | None:
        """What speaks against a preload apart from the memory."""
        if self.update_locked():
            return "update"
        if self.backups.running:
            return "backup"
        if self.betrieb.engine_check_pid() is not None:
            return "engine_check"
        if self._load_gate() or not self._chat_feature(True)["available"]:
            return "load_blocked"
        if self.media_job or self.jobs.running() or self.jobs.may_start():
            return "image_job"
        if (self.workbench.holder is not None or self.workbench.waiting
                or self.llm.busy or self.llm.unloading or self.llm.guest_id):
            return "busy"
        return "battery" if self.betrieb.on_battery else None

    async def _preload_memory(self, knowledge: bool) -> str | None:
        """Too little memory for a preload? With `knowledge`, the search model must fit beside it."""
        reader = self.betrieb.memory_reader
        if reader is not None:
            try:
                self.betrieb.memory = await asyncio.to_thread(reader)
            except Exception:  # noqa: BLE001
                return "memory"
        memory = self.betrieb.memory or {}
        if memory.get("pressure") in ("erhoeht", "kritisch"):
            return "memory"
        free = memory.get("available")
        if free is None:
            return None if reader is None else "memory"
        size, need = self.chat_memory()
        if self.llm.loaded:
            free += size  # a change of the mode unloads it first
        if (knowledge and self.wissen.available and self.wissen.folders.items
                and free - size < self._memory_need(self.einbettung, EMBED_MEMORY_BYTES)):
            return "memory"  # the search would send the model away again, and the question loads it twice
        return "memory" if free < need else None

    def chat_memory(self) -> tuple[int, int]:
        """What the chosen chat model takes, and how much of it must be free before Studio loads it unasked
        (while somebody types, for the rating of a night shift). The rest comes from what other apps do not use."""
        entry = self.models.cat.get(self.models.active_chat or "")
        size = entry.runtime_bytes if entry else TEXT_MEMORY_BYTES
        need = catalog.entry_fit(entry, self.models.hw)["needed_bytes"] if entry else hardware.needed_bytes(size)
        return size, int(PRELOAD_MEMORY_SHARE * need)

    def _title_gate(self) -> str | None:
        """May the helper model write a title now? The reason if not."""
        if self.betrieb.engine_check_pid() is not None:
            return msg("app.gate.engine_check")
        queue = self.jobs.queue_status()
        if int(queue.get("waiting") or 0) - int(queue.get("later") or 0) > 0:
            return msg("app.gate.image_job_waiting")
        if self.llm.state == "loading":
            return msg("app.gate.qwen_loading")
        if self.llm.loaded:
            # Qwen3.6 free: it writes the title itself. If it is working, the title waits; the
            # helper model never loads next to it (vm_stat counts Qwen's resting pages as free).
            if self._qwen_free_for_title():
                return None
            if not self.helper.loaded:
                return msg("app.gate.qwen_busy")
        if not self.helper.loaded:
            # Measure freshly like the image engine's memory guard: the value from the
            # 30 s poll can be stale (a render or Qwen may have loaded just now).
            reader = self.betrieb.memory_reader
            if reader is not None:
                try:
                    self.betrieb.memory = reader()
                except Exception:  # noqa: BLE001
                    return msg("app.gate.memory_unmeasurable")
            memory = self.betrieb.memory or {}
            if memory.get("pressure") == "kritisch":
                return msg("app.gate.pressure_critical")
            if memory.get("pressure") == "erhoeht":
                return msg("app.gate.pressure_high")
            free = memory.get("available")
            if free is None and reader is not None:
                return msg("app.gate.memory_unmeasurable")
            if isinstance(free, (int, float)) and free < TITLE_MEMORY_BYTES:
                return msg("app.gate.low_memory")
        return None

    def _qwen_free_for_title(self) -> bool:
        """Qwen3.6 is loaded and the workbench is free: Qwen writes the AI title.

        A model borrowed for a workflow step does not count: it would have to go first.
        """
        return bool(self.llm.loaded and not self.llm.guest_id
                    and self.workbench.holder is None and not self.workbench.waiting)

    def _small_model_gate(self, service: HelperService, need: int) -> str | None:
        """"Small may run in parallel": may a small model (helper, dictation) run now?

        Not during the engine check; before loading, enough memory freshly measured as free
        and memory pressure not critical. It does not disturb a render or Qwen3.6 (lab j).
        """
        if self.betrieb.engine_check_pid() is not None:
            return msg("app.gate.engine_check")
        if service.loaded:
            return None
        reader = self.betrieb.memory_reader
        if reader is not None:
            try:
                self.betrieb.memory = reader()
            except Exception:  # noqa: BLE001
                return msg("app.gate.memory_unmeasurable")
        memory = self.betrieb.memory or {}
        if memory.get("pressure") == "kritisch":
            return msg("app.gate.pressure_critical")
        free = memory.get("available")
        if free is None and reader is not None:
            return msg("app.gate.memory_unmeasurable")
        if isinstance(free, (int, float)) and free < need:
            return msg("app.gate.low_memory")
        return None

    def _prompt_helper_gate(self) -> str | None:
        """Does the helper model write the image prompt (None) or Qwen3.6 (reason)?

        If Qwen3.6 is already loaded and the workbench is free, Qwen3.6 writes (no extra memory,
        better prompts). Otherwise the helper: Qwen rests (do not load 20 GB for 100 words) or
        a render or an answer holds the workbench (the helper runs in parallel).
        """
        if not self.helper.available:
            return msg("app.gate.no_helper")
        if self._qwen_free_for_title():
            return msg("app.gate.qwen_ready")
        return self._small_model_gate(self.helper, self._memory_need(self.helper))

    @staticmethod
    def _memory_need(service: HelperService, default: int = HELPER_MEMORY_BYTES) -> int:
        """Free memory a small model needs before loading: what its backend says, else the Mac's figure."""
        return int(getattr(service.backend, "memory_bytes", default))

    def prompt_helper_view(self) -> dict[str, Any]:
        """Who writes the prompt now (for the UI, without measuring freshly)?"""
        if not self.helper.available:
            return {"model": "qwen", "parallel": False}
        if self._qwen_free_for_title():
            return {"model": "qwen", "parallel": False}
        if self.betrieb.engine_check_pid() is not None:
            return {"model": "qwen", "parallel": False}
        memory = self.betrieb.memory or {}
        free = memory.get("available")
        if not self.helper.loaded and (
            memory.get("pressure") == "kritisch" or (isinstance(free, (int, float)) and free < self._memory_need(self.helper))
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
                    log.info("%s unloaded (%s)", service.name, why)
            except Exception:  # noqa: BLE001
                log.exception("Could not unload %s", service.name)
        return freed

    async def _free_small_models(self) -> bool:
        """A render waits for memory: unload idle small models. True if something was freed."""
        return await self._unload_idle((self.helper, self.diktat, self.seher, self.einbettung), "for a render")

    async def _free_idle_work_models(self) -> bool:
        """Unload idle-work models (image description, embedding) when they are doing nothing.

        For dictation, prompt helper and knowledge search when memory is short: extras yield to you,
        also a chat model that was only loaded because somebody typed.
        """
        freed = await self._unload_idle((self.seher, self.einbettung), "memory for the person")
        await self.assistant.preload_ended()
        return await self.llm.drop_preloaded() or freed

    async def _free_before_qwen(self) -> None:
        """Before Qwen3.6 loads (20 GB, 23 GB in image mode): small models out of memory.

        The guard has already stopped the idle work (an answer is running); wait briefly
        until its step ends, then unload idle models: image description, embedding,
        helper and Whisper (a busy helper, e.g. writing an AI title, stays).
        """
        try:
            await asyncio.wait_for(self._idle_slot.acquire(), IDLE_STOP_WAIT_SECONDS)
        except asyncio.TimeoutError:
            log.info("Idle work did not end in time before loading Qwen")
        else:
            self._idle_slot.release()
        await self._unload_idle((self.seher, self.einbettung, self.helper, self.diktat), "before loading Qwen")

    async def find_knowledge(self, question: str, folders: list[str] | None = None) -> tuple[list[dict[str, Any]], str | None]:
        """Passages from the shared folders for a chat question: (hits, note).

        If the search fails (no folder, no model, too little memory), the question still
        goes to Qwen, just without passages; the note then shows below the question.
        """
        if not self.wissen.folders.items:
            return [], msg("app.knowledge.no_folders")
        if not self.wissen.available:
            return [], msg("app.knowledge.no_model")
        if folders is not None and not any(self.wissen.folders.get(f) for f in folders):
            return [], msg("wissen.folders_gone")
        try:
            hits = await self.wissen.search(question, folder=folders) if folders is not None else await self.wissen.search(question)
        except WissenError as exc:
            return [], exc.detail
        except Exception:  # noqa: BLE001 - the question itself must not be lost
            log.exception("Knowledge search failed")
            return [], msg("wissen.search_broken")
        self.idle_gate.touch()
        return [public_passage(h) for h in hits], self.knowledge_note(folders, found=bool(hits))

    def documents_room(self, chat: dict[str, Any], question: dict[str, Any], level: str) -> int:
        """Tokens a question may still take in this chat for documents. A long chat condenses its older part first."""
        assistant = self.assistant
        room = assistant.room(chat, level)
        span = assistant.condenser.plan(chat, question, level) if assistant.condenser is not None else None
        if span:
            room = max(room, assistant.room(assistant.condenser.shadow(chat, span), level))
        return (room - text_tokens(question["content"]) - text_tokens(render_passages(question.get("wissen") or []))
                - TOKENS_PER_IMAGE * len(question.get("images") or []))

    async def parts_for_edit(self, chat: dict[str, Any], old: dict[str, Any], content: str, found: Any, level: str) -> dict[str, Any]:
        """What a changed question gets of long documents, its own and those before it, as fields of the message."""
        before = chat["messages"][: chat["messages"].index(old)]
        now = {**chat, "messages": before}
        room = self.documents_room(now, {**old, "content": content, "wissen": found}, level)
        out: dict[str, Any] = {}
        docs = [d for d in old.get("documents") or [] if isinstance(d, dict)]
        if any(d.get("by_question") for d in docs):
            out["documents"] = await self.long_documents.attach(docs, content, room)
            room -= prompt_tokens(out["documents"])
        elif docs:
            room -= prompt_tokens(docs)
        more = await self.long_documents.follow(now, before, content, room)
        if more or "document_parts" in old:
            out["document_parts"] = more
        return out

    def knowledge_note(self, folders: list[str] | None, *, found: bool) -> str | None:
        """What to know about a search in the folders: nothing fits, or Studio does not know all files yet.
        None: passages were found, and everything is read."""
        unread = self.wissen.unread(folders)
        if not found and self.wissen.index.stats()["chunks"] == 0:
            if unread == 0:
                return msg("app.knowledge.nothing_readable")
            return msg("app.knowledge.being_read" if self.wissen.asked else "app.knowledge.not_indexed")
        key = "app.knowledge.not_all" if found else "app.knowledge.nothing_yet"
        if unread:
            return msg(key if unread > 1 else f"{key}_one", n=unread)
        new = self.wissen.new_folders(folders) if unread is None else 0
        if new:
            return msg(f"{key}_folders" if new > 1 else f"{key}_folder", n=new)
        return None if found else msg("app.knowledge.nothing_found")

    async def find_passages(
        self, question: str, *, knowledge: bool, folders: list[str] | None, chats: bool | None, chat_id: str
    ) -> tuple[list[dict[str, Any]] | None, str | None, bool]:
        """Passages for a chat question: (hits, note, from earlier chats).

        `chats`: True searches the earlier chats, False does not, None only when the question itself
        asks about them (`asks_back`); then it stays silent if nothing is found. A temporary chat
        looks back only when told to. Hits are None if nothing was asked for."""
        current = self.chats.get(chat_id) or {}
        asked = chats is True
        if chats is None:
            chats = not current.get("temporary") and asks_back(question)
        found, note = await self.find_knowledge(question, folders) if knowledge else (None, None)
        if not chats:
            return found, note, False
        try:
            hits = await asyncio.to_thread(self.search.recall, question, exclude=chat_id)
        except Exception:  # noqa: BLE001 - the question itself must not be lost
            log.exception("Search in earlier chats failed")
            hits = []
        if not hits and not asked:
            return found, note, False
        # the best of each first: the last ones make way when the context is short
        both = [dict(p, n=i + 1) for i, p in enumerate([*hits[:3], *(found or []), *hits[3:]])]
        if not hits:
            note = " ".join(n for n in (note, msg("app.chats.nothing_found")) if n)
        return both, note, True

    def _answer_stats(self, kind: str, stats: dict[str, Any]) -> None:
        if kind == "chat":
            self.metrics.record_chat(stats)

    def estimates(self) -> dict[str, int]:
        """Expected duration at 1216x896: from text and the runs with an input image."""
        keys = [*PRESETS, *RUN_KIND_SECONDS]
        return {key: round(self.timing.expected(key, 1216, 896, engine=self.engine.id)) for key in keys}

    def detailed_estimates(self) -> dict[str, dict[str, Any]]:
        """Per preset at 1216x896: {seconds, count, source: "gemessen" (measured) | "Richtwert" (estimate)}."""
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
        # vision: can Qwen look at images in the chat; mode: "text" | "vision" (image mode) while loaded
        return {
            "model": self.llm.model_name or MODEL_NAME,
            # another model that is in the memory for one answer
            "guest": self.llm.live_name if self.llm.guest_id else None,
            **self.llm.status(),
            "vision": self.llm.vision,
            "tools": self.llm.tools,
            "mode": self.llm.mode,
            "backend": self.llm.backend_id,
            # why the last load uses no graphics card although the engine build is made for one
            "cpu_reason": getattr(self.llm.backend, "cpu_reason", None),
        }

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
        """Short operating state for /api/status (from cached measurements)."""
        return {
            **self.betrieb.view(),
            "worker": self.worker_view(),
            "broken_chats": self.chats.broken_view(),
            "broken_files": set_aside_view(self.settings.broken_dir,
                                           self.settings.display_path(self.settings.broken_dir)),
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
            "enterprise": enterprise.enabled(),
            "protection": enterprise.state(),
            "betrieb": self.betrieb_view(),
            "damaged": damage.notice(self),
            "security": self.security_view(),
            "llm": self.llm_view(),
            "helper": {**self.helper.view(), "prompt": self.prompt_helper_view()},
            "diktat": self.diktat_view(),
            "voices": self.voices_view(),
            "leerlauf": self.leerlauf_view(),
            "engine": self.engine_view(),
            "queue": self.jobs.queue_status(),
            "workbench": self.workbench.state,
            "workbench_clip": self.workbench.holder is not None and self.workbench.holder.clip,
            "media_job": self.media_job or self.videos.job(),
            # What an app says before it quits, one sentence each; empty: closing costs nothing
            "closing": closing.sentences(self),
            "estimates": self.estimates(),
            "images_total": self.images.count(),
            "backup_overdue": self.backups.auto.overdue(),
            # what the trash deadline removes next, or None
            "trash_due": self.trash_due(),
            # UI language (also for the Mac app: menus and alerts follow it)
            "language": self.einstellungen.language,
            # Model manager: active chat model, downloads, first-run onboarding (models.py)
            "models": self.models.status_view() if getattr(self, "models", None) is not None else None,
            # What this computer can do (platform, engines, models): the UI hides or explains
            "features": self.features_view(),
            # Version of the running server; local API and update state (cheap, no network)
            "version": self.version,
            "local_api": self.local_api.status_view() if self.local_api is not None else {"enabled": False, "active": 0},
            "connections": self.assistant.connections.status_view() if self.assistant.connections is not None else {"enabled": False, "servers": 0, "running": []},
            "update": self.updates.status_view(),
        }

    # ---- Feature report (2.0: Windows and Linux) ------------------------------------
    def _embedding_support_cached(self) -> dict[str, Any] | None:
        support = getattr(knowledge_module, "embedding_support", None)
        if support is None:
            return None
        now = time.monotonic()
        cached = self._embedding_support
        if cached is not None and now - cached[0] < FEATURES_CACHE_SECONDS:
            return cached[1]
        try:
            value = support(self.settings)
        except Exception:  # noqa: BLE001
            log.exception("Embedding support could not be determined")
            return None
        if not isinstance(value, dict):
            return None
        self._embedding_support = (now, value)
        return value

    def voices_view(self) -> list[dict[str, str]]:
        """The installed voices that read aloud; without one the page takes a voice of the computer."""
        manager = getattr(self, "models", None)
        if manager is None:
            return []
        return [{"id": e.id, "name": e.name} for e in manager.cat.entries
                if e.role == "tts" and e.backend == "sherpa" and not e.retired and e.supports(manager.platform)
                and manager.entry_verified(e) and manager.state.license_accepted(e)
                and manager.install(e)[0] == "complete"]

    def features_view(self) -> dict[str, Any]:
        """`features` in /api/status: what this computer can do, and why not.

        `supported`: possible on this OS/processor in this version at all; `available`:
        usable now. `reason` is a stable code (FEATURE_REASONS), `detail` an optional
        text in the request language. Cheap: no subprocess, no hashing.
        """
        os_name = platform_support.os_name()
        arch = hardware._arch(_platform.machine())
        mlx = platform_support.mlx_supported()
        known_os = os_name in ("macos", "linux", "windows")

        runtime = platform_support.small_model_runtime()

        def small_model(service: HelperService, role: str, missing: str) -> dict[str, Any]:
            if runtime is None:
                return {"supported": False, "available": False, "reason": "platform",
                        "detail": msg("platform.not_supported")}
            reason = detail = None
            if not service.available:
                reason = "model_missing"
                # The Mac's interface has its own words for a missing model
                detail = msg(missing) if runtime == "cpu" else None
                if self._not_approved(role):
                    reason, detail = "not_approved", msg("enterprise.unlisted")
            elif not getattr(service.backend, "engine_installed", True):
                reason, detail = "engine_missing", msg("features.helper_engine_missing")
            return {"supported": True, "available": reason is None, "reason": reason, "detail": detail}

        return {
            "platform": {"os": os_name, "arch": arch, "key": f"{os_name}-{arch}", "apple_silicon": mlx},
            "chat": self._chat_feature(known_os),
            **self._image_features(),
            "knowledge": self._knowledge_feature(mlx),
            "dictation": small_model(self.diktat, "dictation", "features.dictation_model_missing"),
            "helper": small_model(self.helper, "helper", "features.helper_model_missing"),
            "describe": small_model(self.seher, "helper", "features.describe_model_missing"),
        }

    def _not_approved(self, role: str) -> bool:
        """Enterprise: the policy lists no model for this task, so there is nothing to install either."""
        manager = getattr(self, "models", None)
        if manager is None or not enterprise.managed():
            return False
        return not any(role in e.roles and not e.retired and e.supports(manager.platform)
                       and not e.raw.get("workspace_profile") for e in manager.cat.entries)

    def _missing_chat_model(self) -> str | None:
        chat = self._chat_feature(True)
        return chat["detail"] if chat["reason"] in ("model_missing", "not_approved") else None

    def _chat_feature(self, known_os: bool) -> dict[str, Any]:
        backend = self.llm.backend_id
        if not known_os:
            return {"supported": False, "available": False, "backend": backend, "reason": "platform",
                    "detail": msg("platform.not_supported")}
        reason = None
        detail = None
        models = getattr(self, "models", None)
        if self.settings.models_missing:
            reason, detail = "model_missing", msg("models.drive_missing", path=self.settings.models_dir)
        elif models is not None:
            try:
                if models.needs_setup():
                    reason, detail = "model_missing", msg("features.chat_model_missing")
                    if self._not_approved("chat"):
                        reason, detail = "not_approved", msg("features.chat_not_approved")
            except Exception:  # noqa: BLE001
                log.exception("Model state not readable")
        if reason is None and backend == "llamacpp":
            server = getattr(getattr(self.llm, "backend", None), "server_bin", None)
            if server is None or not Path(server).is_file():
                reason, detail = "engine_missing", msg("features.engine_missing")
        return {"supported": True, "available": reason is None, "backend": backend, "reason": reason,
                "detail": detail}

    def _image_features(self) -> dict[str, dict[str, Any]]:
        status = self.jobs.engine_status
        caps_fn = getattr(self.engine, "capabilities", None)
        caps: dict[str, Any] | None = None
        if callable(caps_fn):
            try:
                caps = caps_fn(status)
            except TypeError:
                try:
                    caps = caps_fn()
                except Exception:  # noqa: BLE001
                    log.exception("Engine capabilities not readable")
            except Exception:  # noqa: BLE001
                log.exception("Engine capabilities not readable")
        if not isinstance(caps, dict):
            caps = {}
        supported = bool(caps.get("supported", True))
        ready = bool(status.ready)
        available = supported and ready
        reason = caps.get("reason") if caps.get("reason") in FEATURE_REASONS else None
        if not supported:
            reason = reason or "platform"
        elif not ready and reason is None:
            problems = getattr(status, "problems", None) or {}
            if "_engine" in problems:
                reason = "engine_missing"
            elif status.models_missing or problems:
                reason = "model_missing"
            else:
                reason = "not_ready"
        elif ready:
            reason = None
        # Files that are there but not approved: the engine would refuse them with the first job
        if supported and self._not_approved("image"):
            available, reason = False, "not_approved"
        detail = None
        if not available:
            if reason == "platform":
                detail = caps.get("detail") or msg("features.images_platform")
            elif reason == "not_approved":
                detail = msg("enterprise.unlisted")
            else:
                detail = status.detail or {
                    "engine_missing": msg("features.engine_missing"),
                    "model_missing": msg("features.model_missing"),
                }.get(reason or "")
        upscale_caps = caps.get("upscale")
        if not isinstance(upscale_caps, dict):
            problem = getattr(self.engine, "upscaler_problem", None)
            upscale_caps = {}
            for f in ("2", "4"):
                try:
                    upscale_caps[f] = bool(callable(problem) and problem(int(f)) is None)
                except Exception:  # noqa: BLE001
                    upscale_caps[f] = False
        factors = {f: bool(available and upscale_caps.get(f)) for f in ("2", "4")}
        if not available:
            up_reason, up_detail = reason, detail
        elif not any(factors.values()):
            up_reason, up_detail = (("not_approved", msg("enterprise.unlisted")) if self._not_approved("upscale")
                                    else ("model_missing", msg("features.model_missing")))
        else:
            up_reason, up_detail = None, None
        change_model = getattr(self.engine, "change_model", None)
        changes = {kind: {**other, "seconds": round(self.timing.expected(change_kind(other["id"]), 1216, 896,
                                                                         engine=self.engine.id))}
                   for kind, references in (("bearbeiten", 0), ("retusche", 0), ("referenz", 1))
                   if change_model and (other := change_model(kind, references))}
        images = {
            "supported": supported,
            "available": available,
            "engine": getattr(self.engine, "id", None),
            "reason": reason,
            "detail": detail,
            "model": caps.get("model"),
            "img2img": bool(caps.get("img2img", True)),
            "edit": bool(caps.get("edit", True)) or "bearbeiten" in changes,
            "inpaint": bool(caps.get("inpaint", True)) or "retusche" in changes,
            "references": bool(caps.get("references", True)) or "referenz" in changes,
            # What another installed model does because the chosen one cannot ("referenz": a photo to go by)
            "changes": changes,
        }
        upscale = {
            "supported": supported,
            "available": any(factors.values()),
            "factors": factors,
            "reason": up_reason,
            "detail": up_detail,
        }
        return {"images": images, "upscale": upscale}

    def _knowledge_feature(self, mlx: bool) -> dict[str, Any]:
        service = self.einbettung
        available = bool(service.available)
        backend = getattr(service.backend, "backend_id", None) or ("llamacpp" if service.backend is not None else None)
        support = self._embedding_support_cached()
        if available and support is not None and (support.get("reason") == "engine_missing" or support.get("engine_installed") is False):
            # GGUF model installed, llama.cpp not yet: the backend exists but cannot start
            available = False
        if support is not None:
            supported = bool(support.get("supported"))
            backend = backend or support.get("backend")
            reason = None if available else (support.get("reason") or ("model_missing" if supported else "platform"))
        else:
            # embedding_support failed: knowledge needs llama.cpp (macOS, Linux, Windows)
            supported = available or platform_support.os_name() in ("macos", "linux", "windows")
            reason = None if available else ("model_missing" if supported else "platform")
        if available:
            reason = None
        elif reason == "model_missing" and self._not_approved("embedding"):
            reason = "not_approved"
        detail = {
            "not_approved": msg("enterprise.unlisted"),
            "platform": msg("platform.not_supported"),
            "model_missing": msg("features.model_missing"),
            "engine_missing": msg("features.knowledge_engine_missing"),
        }.get(reason or "")
        return {"supported": supported, "available": available, "backend": backend, "reason": reason,
                "detail": detail}

    def leerlauf_view(self) -> dict[str, Any]:
        """Image descriptions and folder index (idle work)."""
        if not hasattr(self, "wissen"):
            return {}
        return {"beschreiben": self.describer.view(), "wissen": self.wissen.view()}

    def publish_chat(self, chat_id: str, run_id: str | None = None) -> None:
        """An answer started or ended, or another answer was chosen: other windows with this chat follow."""
        chat = self.chats.get(chat_id)
        if chat is not None:
            generating = self.assistant.is_generating(chat_id)
            self.bus.publish("chat", {
                "id": chat_id, "generating": generating, "run": run_id,
                "last_message_id": last_message_id(chat, generating), "unsaved": chat_id in self.chats.unsaved,
            })

    def _resources_changed(self) -> None:
        self.llm.resources_changed()
        self.publish_status()

    def publish_status(self) -> None:
        gate = getattr(self, "idle_gate", None)
        if gate is not None and (self.workbench.holder is not None or self.llm.busy):
            # work is happening right now: the rest period of the idle work starts over afterwards
            gate.touch()
        if self.bus.subscriber_count:
            self.bus.publish("status", self.status())

    # ---- Background tasks with restart --------------------------------------------
    def _spawn_supervised(self, name: str, factory: Callable[[], Awaitable[None]]) -> None:
        self.health[name] = {"restarts": 0, "last_restart": None, "last_error": None}
        self._tasks.append(asyncio.create_task(self._supervise(name, factory), name=name))

    async def _supervise(self, name: str, factory: Callable[[], Awaitable[None]]) -> None:
        """Run a task; if it dies, restart it after a short pause."""
        info = self.health[name]
        while True:
            try:
                await factory()
                problem = msg("app.task.ended")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("Background task %s crashed and is restarted", name)
                problem = f"{type(exc).__name__}: {str(exc)[:200]}"
            else:
                log.error("Background task %s ended and is restarted", name)
            delay = RESTART_DELAYS[min(info["restarts"], len(RESTART_DELAYS) - 1)]
            info["restarts"] += 1
            info["last_error"] = problem
            info["last_restart"] = now_iso()
            if name == "studio-jobs":
                try:
                    self.jobs.recover_after_crash()
                except Exception:  # noqa: BLE001
                    log.exception("Jobs not requeued after the worker crash")
            self.publish_status()
            await asyncio.sleep(delay)

    async def _health_loop(self) -> None:
        """Is the worker idle although jobs are waiting (lost wake-up)? Then wake it."""
        while True:
            await asyncio.sleep(self.health_seconds)
            try:
                if self.jobs.worker_state == "idle" and self.jobs.waiting():
                    log.warning("Image worker was idle although jobs are waiting: woken")
                    self.jobs.wake()
                for chat_id in self.chats.save_unsaved():
                    self.publish_chat(chat_id)
                await self.watch_models_drive()
            except Exception:  # noqa: BLE001
                log.exception("Health check failed")

    async def watch_models_drive(self) -> None:
        """Notice when the drive with the models disappears or comes back."""
        missing = self.settings.models_missing
        if missing == self._models_missing:
            return
        self._models_missing = missing
        log.warning("The drive with the models is %s", "not connected" if missing else "connected again")
        if not missing:
            remember_models_drive(self.settings)
            await self.models.drive_back()
            self.manifest.quick_check()
        self.publish_status()

    async def start(self, workers: bool = True) -> None:
        attach(self.errors)
        if workers:
            self._spawn_supervised("studio-jobs", self.jobs.run_worker)
            self._spawn_supervised("studio-engine-status", self.jobs.poll_engine)
            if self.engine.id == "sdcpp":
                self._tasks.append(asyncio.create_task(self._look_at_graphics(), name="studio-graphics"))
            self._spawn_supervised("studio-netwatch", self.netwatch.run)
            self._spawn_supervised("studio-manifest", self.manifest.run)
            self._spawn_supervised("studio-betrieb", self.betrieb.run)
            self._spawn_supervised("studio-titel", self.titles.run)
            self._spawn_supervised("studio-hints", self.hints.run)
            self._spawn_supervised("studio-dokumente", self._document_prune_loop)
            self._spawn_supervised("studio-beschreiben", self.describer.run)
            self._spawn_supervised("studio-wissen", self.wissen.run)
            self.nachtschicht.recover()
            self._spawn_supervised("studio-nachtschicht", self.nachtschicht.run)
            if hasattr(self, "videos"):
                self._spawn_supervised("studio-videos", self.videos.run_clips)
                self._spawn_supervised("studio-films", self.videos.run_films)
            if getattr(self, "models", None) is not None:
                await asyncio.to_thread(audio_tools.clean_old_voices, self.models)
                self._spawn_supervised("studio-models", self.models.run)
            self._tasks.append(asyncio.create_task(self._health_loop(), name="studio-health"))
            if not enterprise.managed():
                self._spawn_supervised("studio-backup-auto", self.backups.auto.run)
            self._tasks.append(asyncio.create_task(self.backups.finish_kept(), name="studio-backup-kept"))

    async def _look_at_graphics(self) -> None:
        """On a PC the guide times of images depend on the graphics card. Looking for it takes seconds on Windows."""
        hw = await asyncio.to_thread(hardware.detect)
        if "gpu" in hw.unknown:  # right after the start PowerShell can be too slow: look once more
            await asyncio.to_thread(hardware.detect, True)
        await self.jobs.refresh_engine()
        self.publish_status()

    async def stop(self) -> None:
        self.manifest.stop()
        if getattr(self, "models", None) is not None:
            # A running download pauses (resumable after the restart, never on its own)
            self.models.close()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except BaseException:  # noqa: BLE001
                pass
        self._tasks.clear()
        await self.updates.close()
        await self.backups.close()
        if hasattr(self, "folder_agent"):
            await self.folder_agent.shutdown()
        await self.assistant.shutdown()
        self.chats.save_unsaved()
        if self.assistant.connections is not None:
            await self.assistant.connections.shutdown()
        self.llm.shutdown()
        self.helper.shutdown()
        self.diktat.shutdown()
        self.seher.shutdown()
        self.einbettung.shutdown()
        self.keep_awake.stop_all()
        if hasattr(self, "voices"):
            self.voices.clear()
        # Temporary chats end with Studio, and their files with them (after a crash: at the next start)
        files = set().union(*map(chat_file_ids, self.chats.temp.values()))
        self.chats.temp.clear()
        await self.forget_files(files)
        detach(self.errors)

    # ---- Diagnostics ----------------------------------------------------------------
    def usage(self) -> dict[str, Any]:
        """Usage of the Studio folders in bytes (cached, runs in a thread)."""
        now = time.monotonic()
        if self._usage_cache and now - self._usage_cache[0] < USAGE_CACHE_SECONDS:
            return self._usage_cache[1]
        st = self.settings
        videos_trash = folder_size(st.media_path("videos") / "trash")
        parts = {
            "bilder": folder_size(st.images_dir),
            "videos": max(0, folder_size(st.media_path("videos")) - videos_trash),
            # Documents and photos of the chats
            "anhaenge": folder_size(st.data_path("documents")) + folder_size(st.data_path("chat_images")),
            "vorschau": folder_size(st.previews_dir),
            "papierkorb": folder_size(st.images_trash_dir) + folder_size(st.chats_trash_dir) + videos_trash,
            "chats": max(0, folder_size(st.chats_dir) - folder_size(st.chats_trash_dir)),
            "modelle": folder_size(st.models_dir),
            "engine": folder_size(st.engine_root),
            "logs": folder_size(st.logs_dir),
            "knowledge": folder_size(st.data_path("knowledge")),
            # Frames of video jobs that were interrupted: they continue from these
            "render_cache": folder_size(st.data_path("render_cache")),
            # Content from before a restore, and a restore that waits for the restart
            "kept": sum(map(folder_size, (*backup.kept_folders(st), st.home / backup.STAGE))),
        }
        # Everything else in the data and media folder: templates, storyboards, music ...
        inside = ("bilder", "videos", "anhaenge", "vorschau", "papierkorb", "chats", "logs", "knowledge", "render_cache")
        parts["rest"] = max(0, folder_size(st.data_dir) + folder_size(st.media_dir) - sum(parts[k] for k in inside))
        self._usage_cache = (now, parts)
        return parts

    def engine_update_view(self) -> dict[str, Any]:
        root = self.settings.engine_root
        link = current_link(root)
        releases = read_releases(root)
        return {
            "version": self.engine.version,
            "binary": _home_relative(self.settings.home, getattr(self.engine, "binary", None)),
            "link": link.name if link.is_symlink() else None,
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
        """Parts of the diagnostics that need the disk or subprocesses (in a thread).

        Touches only the file system and own caches, no state the event loop changes
        at the same time (jobs, chats, caffeinate, measurements).
        """
        return {
            "versions": [*versions(), *graphics(), *engine_builds(self.settings.engine_root)],
            "engine": self.engine_update_view(),
            "usage": self.usage(),
        }

    def diagnose(self, slow: dict[str, Any] | None = None) -> dict[str, Any]:
        """Assemble the diagnostics; call on the event loop."""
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
    """Prompt for "Change …" (as in the lab, LABOR.md e and f).

    Edit: the instruction plus "the rest stays the same". Retouch: the engine refills the
    marked area and sees the whole image while doing so; hence the instruction plus the
    original prompt as a description of the scene.
    """
    text = anweisung.strip()
    if masked:
        scene = str(source.get("prompt_scene") or source.get("prompt") or "").strip()
        return f"{text}\n\n{scene}" if scene else text
    end = "" if text.endswith((".", "!", "?")) else "."
    return f"{text}{end} Keep everything else in the picture exactly the same."


def _home_relative(home, path) -> str | None:
    """Path relative to the Studio folder (for display, without the user name)."""
    if path is None:
        return None
    rel = platform_support.relative_key(path, home)  # "/" on every OS, like the other keys
    return rel if rel is not None else str(path)


def _auto_embed_backend(settings: Settings) -> Any:
    """Embedding backend for knowledge: knowledge.create_embed_backend (llama.cpp on every OS)."""
    try:
        return knowledge_module.create_embed_backend(settings)
    except Exception:  # noqa: BLE001
        log.exception("Embedding backend could not be created")
        return None


def _backend_pids(backend: Any) -> list[int]:
    pids = getattr(backend, "pids", None)
    if not callable(pids):
        return []
    try:
        return [int(p) for p in pids() if p]
    except Exception:  # noqa: BLE001
        return []


# ---- App -------------------------------------------------------------------
def create_app(
    settings: Settings | None = None,
    *,
    llm_backend: LLMBackend | None = None,
    engine: ImageEngine | None = None,
    start_workers: bool = True,
    shutdown_token: str | None = None,
    **studio_kwargs: Any,
) -> FastAPI:
    """The app. `shutdown_token` (desktop shell, from STUDIO_SHUTDOWN_TOKEN) enables
    POST /api/app/shutdown; without it that route answers 404."""
    enterprise.initialize()
    settings = settings or load_settings()
    studio = Studio(settings, llm_backend=llm_backend, engine=engine, **studio_kwargs)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await studio.start(workers=start_workers)
        watchdog = asyncio.create_task(enterprise.monitor() if enterprise.enabled() else enterprise.follow_app())
        timer = asyncio.create_task(scheduled.serve()) if start_workers and enterprise.tool_allowed("schedules") else None
        try:
            yield
        finally:
            watchdog.cancel()
            await asyncio.gather(watchdog, return_exceptions=True)
            if timer:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
            await studio.stop()

    app = FastAPI(title="Studio", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.studio = studio
    # Innermost: no new work between `setup --update` and the restart (after the security checks)
    app.add_middleware(UpdateLockMiddleware, locked=studio.update_locked)
    app.add_middleware(LocalOnlyMiddleware, port=settings.port)
    # Outermost: the request language also applies to LocalOnlyMiddleware rejections
    app.add_middleware(i18n.LanguageMiddleware, fallback=lambda: studio.einstellungen.language)

    # ---- Errors in the request language ------------------------------------------
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if exc.status_code == 404 and detail in (None, "Not Found"):
            detail = msg("app.not_found")
        elif exc.status_code == 405 and detail in (None, "Method Not Allowed"):
            detail = msg("app.method_not_allowed")
        if is_api_path(request.url.path):
            # local API: OpenAI-shaped errors
            return JSONResponse(api_error_payload(exc.status_code, str(detail)), status_code=exc.status_code,
                                headers=getattr(exc, "headers", None))
        code = {"code": exc.code} if isinstance(exc, sources.FolderAway) else {}
        return JSONResponse({"detail": detail, **code}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(OSError)
    async def disk_error(request: Request, exc: OSError):
        if not platform_support.disk_full(exc):
            raise exc
        log.error("The disk is full: %s %s", request.method, request.url.path)
        if is_api_path(request.url.path):
            return JSONResponse(api_error_payload(507, msg("assistant.disk_full"), "disk_full"), status_code=507)
        return JSONResponse({"detail": msg("assistant.disk_full"), "code": "disk_full"}, status_code=507)

    @app.exception_handler(UpdateError)
    async def update_error(_request: Request, exc: UpdateError):
        return JSONResponse({"detail": exc.detail, "code": exc.code}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if is_api_path(request.url.path):
            return JSONResponse(api_error_payload(400, _validation_message(exc), "invalid_request"), status_code=400)
        return JSONResponse({"detail": _validation_message(exc)}, status_code=422)

    @app.exception_handler(JobError)
    async def job_error(_request: Request, exc: JobError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    @app.exception_handler(LLMBusy)
    async def llm_busy(_request: Request, exc: LLMBusy):
        return JSONResponse({"detail": exc.detail}, status_code=409)

    @app.exception_handler(AssistantError)
    async def assistant_error(_request: Request, exc: AssistantError):
        return JSONResponse({"detail": exc.detail, **({"code": exc.code} if exc.code else {})}, status_code=exc.status)

    @app.exception_handler(ContextError)
    async def context_error(_request: Request, exc: ContextError):
        return JSONResponse({"detail": exc.detail, **exc.extra}, status_code=exc.status)

    @app.exception_handler(DocumentError)
    async def document_error(_request: Request, exc: DocumentError):
        scan = {"code": "scan"} if (exc.key or "").startswith("docs.scan") else {}  # the page can read its pictures
        return JSONResponse({"detail": exc.detail, **scan}, status_code=exc.status)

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

    # ---- Knowledge: folders, idle work, discussing images (knowledge_api.py) ----
    register_wissen(app, studio)
    # ---- Files and earlier chats chosen with @ (sources.py) -----------------------
    sources.register(app, studio)
    note_tool.register(app, studio)
    # ---- Images from the chat, storyboards (big_ideas_api.py) ---------------------
    register_gross(app, studio)
    # ---- Projects (projects.py) and night shift (night_shift.py) ------------
    register_projekte(app, studio)
    register_nachtschicht(app, studio, get_project=studio.projekte.check_id)
    # ---- Hardware (hardware.py): GET /api/hardware ------------------------
    hardware.register(app, studio)
    # ---- Model manager (models.py): /api/models ... --------------------------
    models_api.register(app, studio)
    # ---- Local OpenAI-compatible API (local_api.py): /api/local-api, /v1/... ----
    local_api_module.register(app, studio)
    scheduled = workflows.register(app, studio)
    app.state.schedules = scheduled
    # ---- Agent that works in a folder (folder_agent.py): /api/agent ..., page for HTML with scripts (html_run.py) ---
    studio.folder_agent = folder_agent.register(app, studio)
    html_run.register(app)
    # ---- Saved workspace content (workspace_state.py): /api/workspace/state -----------
    workspace_state.register(app, studio.workspace)
    # ---- Backup and restore (backup_api.py): /api/backup ... --------------------------
    backup_api.register(app, studio)
    from . import films, guided, videos
    creative.register(app, studio)
    studio.videos = videos.register(app, studio)
    studio.expire_videos()
    guided.register(app, studio)
    films.register(app, studio)
    layers.register(app, settings)
    audio_tools.register(app, studio)
    # ---- Manners of answering; bookmarks, archive, unseen answers; what is said beside a chat -----
    answer_manners.register(app, studio)
    chat_shelf.register(app, studio)
    chat_hints.register(app, studio)
    chat_hints.follow(studio)
    # ---- Skills as files, from a chat, and how often they are used -----
    from . import skills_api
    skills_api.register(app, studio)
    # ---- Chats from other AI apps -----
    from . import chat_import_api
    chat_import_api.register(app, studio)
    # ---- "Check Studio", overview of the own use, packages to pass on -----
    from . import pack, self_check, usage
    self_check.register(app, studio)
    usage.register(app, studio)
    pack.register(app, studio)
    # ---- Programs the person connects over MCP: /api/connections, calls in a chat -----
    from . import connections
    studio.assistant.connections = connections.register(app, studio)

    # ---- Status & events ------------------------------------------------
    @app.get("/api/status")
    async def get_status():
        return studio.status()

    # ---- Update check (only on a click) and update (update_check.py) -------------------
    @app.get("/api/update")
    async def get_update():
        """State of the last check and of a running update; never touches the network."""
        return await studio.updates.view()

    @app.post("/api/update/check")
    async def check_update():
        """The person clicked "Check for updates": one request to the GitHub releases API."""
        return await studio.updates.run_check()

    @app.post("/api/update/later", status_code=204)
    async def remind_later():
        """A notice was closed: nobody has looked for a new version for two months, or an update went back."""
        studio.updates.later()
        studio.publish_status()

    @app.post("/api/update/apply", status_code=202)
    async def apply_update(body: UpdateApplyIn):
        if body.confirm is not True:
            raise HTTPException(422, msg("update.confirm"))
        view = await studio.updates.start_apply(body.tag)
        studio.publish_status()
        task = studio.updates._task
        if task is not None:
            task.add_done_callback(lambda _t: studio.publish_status())
        return view

    @app.post("/api/update/restart", status_code=202)
    async def restart_after_update(body: UpdateRestartIn):
        if body.confirm is not True:
            raise HTTPException(422, msg("update.confirm"))
        mode = studio.updates.request_restart()
        log.info("Restart after the update requested (%s)", mode)

        def stop() -> None:
            print(msg(f"update.restart_hint.{mode}", command=platform_support.script_command("start")), flush=True)
            platform_support.request_shutdown()

        return JSONResponse({"restarting": True, "mode": mode}, status_code=202, background=BackgroundTask(stop))

    # ---- Desktop shell (Windows/Linux): graceful stop and change of the mode -------
    def shell_only(request: Request) -> None:
        """Only with the token the desktop shell gave the server at start."""
        if not shutdown_token:
            raise HTTPException(404)
        given = request.headers.get(SHUTDOWN_HEADER) or ""
        if not secrets.compare_digest(given.encode("utf-8"), shutdown_token.encode("utf-8")):
            raise HTTPException(403, msg("shutdown.forbidden"))

    @app.get("/api/app/pending")
    async def app_pending(request: Request):
        """What the page asked for: another mode, the lock, a backup. The shell asks once per second."""
        shell_only(request)
        return {"action": enterprise.wanted()}

    @app.post("/api/app/mode")
    async def app_mode(body: ModeAction):
        if not shutdown_token:
            raise HTTPException(404)
        try:
            enterprise.want(body.action)
        except PermissionError:
            raise HTTPException(403, msg("security.enterprise")) from None
        except ValueError:
            raise HTTPException(409, msg("security.bad_request")) from None
        return JSONResponse({"action": body.action}, status_code=202)

    @app.post(SHUTDOWN_PATH)
    async def app_shutdown(request: Request):
        """Stop the server like Ctrl+C (lifespan stop unloads models, stops children).

        Only with the token the desktop shell gave the server at start (header
        X-Studio-Shutdown-Token); without a configured token the route does not exist.
        """
        shell_only(request)
        log.info("Shutdown requested by the desktop app")

        def stop() -> None:
            print(msg("shutdown.requested"), flush=True)
            platform_support.request_shutdown()

        # After the response is sent: the shell gets its 202 before the server goes away
        return JSONResponse({"stopping": True}, status_code=202, background=BackgroundTask(stop))

    @app.get("/api/speicher")
    async def get_memory():
        """Real memory values: free, Studio with Qwen, image engine, helper, other apps."""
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
            if changed.get("wissen_indizieren") is False:
                studio.wissen.asked = False  # switched off means now, also what a click started
            studio.wissen.wake()
            if changed.get("usage_overview") is False:
                studio.usage_overview.forget()
            if "papierkorb_tage" in changed:
                await studio.purge_trash_async()
                await studio.expire_trash_async()
            if "language" in changed:
                # the engine's state holds finished sentences: write them again in the new language
                with i18n.use_lang(studio.einstellungen.language):
                    await studio.jobs.refresh_engine()
            studio.publish_status()
        return studio.settings_view()

    @app.post("/api/llm/unload")
    async def unload_llm():
        # ready -> unload; already unloaded -> do nothing; loading/answering -> 409
        await studio.llm.unload_now()
        return studio.llm_view()

    @app.post("/api/llm/preload", status_code=202)
    async def preload_llm(body: PreloadIn):
        """The person writes a question: load the model already. A refusal is an answer, not an error."""
        return await studio.assistant.start_preload(body.chat_id, body.images, body.wissen)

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

    # ---- Security --------------------------------------------------------
    @app.get("/api/sicherheit")
    async def get_security():
        return studio.security_view()

    @app.post("/api/sicherheit/modelle/pruefen", status_code=202)
    async def verify_models():
        if not studio.manifest.request_full_check():
            raise HTTPException(409, msg("app.models_check_running"))
        return studio.security_view()

    @app.post("/api/sicherheit/modelle/uebernehmen")
    async def accept_models():
        if studio.manifest.running:
            raise HTTPException(409, msg("app.models_check_busy"))
        studio.manifest.accept_current()
        return studio.security_view()

    # ---- Operations & diagnostics -------------------------------------------------
    @app.get("/api/diagnose")
    async def get_diagnose():
        # Folder sizes and versions take a moment: in a thread. The rest
        # (jobs, chats, caffeinate) is read on the event loop,
        # so that no dict grows while it is iterated.
        slow = await asyncio.to_thread(studio.diagnose_slow)
        return studio.diagnose(slow)

    @app.get("/api/export")
    async def get_export(chats: bool = True, bilder: bool = True, dateien: bool = True, videos: bool = True,
                         lang: Literal["en", "de"] | None = None):
        if not chats and not bilder and not videos:
            raise HTTPException(422, msg("app.export_pick"))
        name = export_name()

        def sent_file(file_id: str) -> Path | None:
            return studio.chat_images.path(file_id) or studio.documents.original(file_id)

        return StreamingResponse(
            iter_export(chats=studio.chats if chats else None, images=studio.images if bilder else None,
                        files=sent_file if dateien else None, videos=studio.videos.finished() if videos else None, lang=lang),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
        )

    # ---- Chats ------------------------------------------------------------
    def chat_view(chat: dict[str, Any]) -> dict[str, Any]:
        generating = studio.assistant.is_generating(chat["id"])
        messages = chat.get("messages") or []
        if generating:
            # The UI shows the continuously saved partial answer itself (live or "answering …")
            messages = [m for m in messages if not m.get("partial")]
        if coming := studio.assistant.preparing.get(chat["id"]):
            changed = coming.question.get("id")
            at = next((i for i, m in enumerate(messages) if changed and m.get("id") == changed), len(messages))
            messages = [*messages[:at], coming.question]
        return {
            # `replaced` only waits on disk for the new answer (ChatStore.put_back), `courses` until one is asked for
            **{k: v for k, v in chat.items() if k not in ("replaced", "courses")},
            # Documents without their text (that comes via /api/chats/{id}/dokumente/{doc})
            "messages": [{**public_message(m, studio.documents.has_original), **({"course": course} if (course := course_view(chat, m.get("id"))) else {})}
                         for m in messages],
            "pinned": bool(chat.get("pinned")),
            "generating": generating,
            "unsaved": chat["id"] in studio.chats.unsaved,
            "summarizing": studio.assistant.is_summarizing(chat["id"]),
            "persona_id": chat.get("persona_id"),
            "persona_style": studio.context.persona_style(chat),
            "context": studio.chat_context_info(chat),
            "meter": chat_meter(chat),
            "condensed": condense.view(chat),
        }

    def check_persona(persona_id: str | None) -> str | None:
        if not persona_id:
            return None
        if studio.context.personas.get(persona_id) is None:
            raise HTTPException(422, msg("app.persona_missing"))
        return persona_id

    def chat_stream(run, stop_on_disconnect: bool = False) -> EventSourceResponse:
        return EventSourceResponse(
            studio.assistant.stream(run, stop_on_disconnect=stop_on_disconnect),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    condense.register(app, studio, chat_stream)
    chat_flow.register(app, studio, chat_stream)

    @app.get("/api/chats")
    async def list_chats():
        rows = [*studio.chats.temporary(), *studio.chats.list()]
        return [{**c, "generating": studio.assistant.is_generating(c["id"])} for c in studio.shelf.rows(rows)]

    @app.post("/api/chats", status_code=201)
    async def create_chat(body: ChatCreateIn | None = None):
        persona = check_persona(body.persona_id if body else None)
        projekt = studio.projekte.check_id(body.projekt_id if body else None)
        # one that is gone meanwhile may have held anything
        quoted = [studio.chats.get(i) for i in dict.fromkeys(body.quoted_from)] if body else []
        return chat_view(studio.chats.create(
            body.title if body else None, persona_id=persona, projekt_id=projekt, temporary=bool(body and body.temporary),
            foreign=any(c is None or has_foreign_text(c) for c in quoted), skilled=any(c is None or passes_on_skill_text(c) for c in quoted),
            manner=answer_manners.for_new_chat(studio, body.manner if body else None),
            persona_style=body.persona_style.given() if body and persona and body.persona_style else None))

    @app.get("/api/chats/suche")
    async def search_chats(q: str = Query(default="", max_length=QUERY_MAX)):
        """Full text over titles, messages and attached documents of all chats."""
        return await asyncio.to_thread(studio.search.search, q)

    # ---- Deleted chats (before the routes with {chat_id}) -------------------------
    @app.get("/api/chats/papierkorb")
    async def list_deleted_chats():
        return {"chats": await asyncio.to_thread(studio.chats.trash_list)}

    @app.delete("/api/chats/papierkorb")
    async def empty_chat_trash():
        """Delete all of them for good."""
        count, files = await asyncio.to_thread(studio.chats.trash_purge)
        await studio.forget_files(files)
        return {"deleted": count}

    @app.get("/api/chats/papierkorb/{key}")
    async def get_deleted_chat(key: str):
        """A deleted chat to read; it stays deleted."""
        chat = studio.chats.trash_get(key)
        if chat is None:
            raise HTTPException(404, msg("app.chat_trash_missing"))
        return {"key": key, "title": chat.get("title"), "deleted_at": chat.get("deleted_at"),
                "messages": [public_message(m, studio.documents.has_original) for m in chat.get("messages") or []]}

    @app.post("/api/chats/papierkorb/{key}/wiederherstellen")
    async def restore_deleted_chat(key: str):
        chat = studio.chats.trash_restore(key)
        if chat is None:
            raise HTTPException(404, msg("app.chat_trash_missing"))
        if chat.get("projekt_id") and studio.projekte.store.get(chat["projekt_id"]) is None:
            chat = studio.chats.patch(chat["id"], {"projekt_id": None}) or chat
        studio.publish_chat(chat["id"])
        return chat_view(chat)

    @app.delete("/api/chats/papierkorb/{key}", status_code=204)
    async def purge_deleted_chat(key: str):
        count, files = studio.chats.trash_purge(key)
        if not count:
            raise HTTPException(404, msg("app.chat_trash_missing"))
        await studio.forget_files(files)
        return Response(status_code=204)

    @app.post("/api/chats/{chat_id}/behalten")
    async def keep_chat(chat_id: str):
        """"Keep this chat": a temporary chat becomes a saved one."""
        chat = studio.chats.keep(chat_id)
        if chat is None:
            raise HTTPException(409, msg("app.chat_not_temporary"))
        await asyncio.to_thread(studio.chat_images.keep, chat_file_ids(chat))
        studio.publish_chat(chat_id)
        return chat_view(chat)

    @app.patch("/api/chats/{chat_id}/messages/{message_id}")
    async def edit_answer(chat_id: str, message_id: str, body: AnswerIn):
        """"Edit as document": the person's version of an answer."""
        studio.assistant.check_can_start(chat_id, as_shown=True)
        content = body.content.strip()
        if not content:
            raise HTTPException(422, msg("app.message_empty"))
        chat = studio.chats.set_answer(chat_id, message_id, content)
        if chat is None:
            raise HTTPException(404, msg("app.answer_missing"))
        studio.publish_chat(chat_id)
        return chat_view(chat)

    @app.get("/api/chats/{chat_id}")
    async def get_chat(chat_id: str):
        try:
            studio.assistant.restore(chat_id)
        except OSError:  # still no space: they keep waiting, the chat is shown without them
            log.exception("Could not put the replaced messages back")
        chat = studio.chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        return chat_view(chat)

    @app.post("/api/chats/{chat_id}/branch/{message_id}", status_code=201)
    async def branch_chat(chat_id: str, message_id: str):
        branch = studio.chats.branch(chat_id, message_id)
        if branch is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        return chat_view(branch)

    @app.post("/api/chats/{chat_id}/messages/{message_id}/versions/{index}/use")
    async def use_answer_version(chat_id: str, message_id: str, index: int):
        """"Use this answer": swap a previous answer with the current one."""
        studio.assistant.check_can_start(chat_id, as_shown=True)
        try:
            chat = studio.chats.use_version(chat_id, message_id, index)
        except ValueError as exc:
            raise HTTPException(409, msg("app.version_cards")) from exc
        if chat is None:
            raise HTTPException(404, msg("app.message_missing"))
        studio.publish_chat(chat_id)
        return chat_view(chat)

    @app.post("/api/chats/{chat_id}/messages/{message_id}/course/{index}")
    async def switch_course(chat_id: str, message_id: str, index: int):
        """An earlier version of a question, with everything that followed it then (and back)."""
        studio.assistant.check_can_start(chat_id, as_shown=True)
        chat = studio.chats.switch_course(chat_id, message_id, index)
        if chat is None:
            raise HTTPException(404, msg("app.message_missing"))
        studio.publish_chat(chat_id)
        return chat_view(chat)

    def chat_persona(chat: dict[str, Any]) -> str | None:
        found = studio.context.personas.get(chat["persona_id"]) if chat.get("persona_id") else None
        return str(found["name"]) if isinstance(found, dict) and found.get("name") else None

    def chat_image(image_id: str) -> tuple[bytes, str] | None:
        path = studio.chat_images.path(image_id)
        return (path.read_bytes(), "image/jpeg") if path is not None else None

    def gallery_image(image_id: str) -> tuple[bytes, str] | None:
        image = studio.images.get(image_id)
        if image is None or not image.get("file"):
            return None
        path = studio.images.thumb_path(image["file"])
        if path is None:
            return None
        mime = {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg"}.get(path.suffix.lower())
        return (path.read_bytes(), mime) if mime else None

    def office_response(chat_id: str, message_id: str | None, fmt: str, lang: str | None) -> Response:
        """The chat as a Word, Excel or PowerPoint file with the content of the HTML export, or only what one answer says."""
        from . import office_export, pptx_export

        chat = studio.chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        now = datetime.now()
        title = str(chat.get("title") or "")

        def ordered_image(image_id: str) -> tuple[bytes, str] | None:
            """An image of the gallery, larger than its preview: it is printed."""
            image = studio.images.get(image_id)
            path = studio.images.media_path(image["file"]) if image and image.get("file") else None
            made = office_export.picture(path.read_bytes(), original=True) if path else None
            return (made.data, f"image/{made.kind}") if made else gallery_image(image_id)

        with i18n.use_lang(lang or i18n.current_lang()):
            if message_id is not None:
                at = next((i for i, m in enumerate(chat["messages"]) if m.get("id") == message_id), None)
                answer = chat["messages"][at] if at is not None else {}
                if answer.get("role") != "assistant" or answer.get("partial"):
                    raise HTTPException(404, msg("app.answer_missing"))
                question = next((m for m in reversed(chat["messages"][:at]) if m.get("role") == "user"), {})
                content, named = numbered(answer.get("content") or "", question.get("wissen") or [])
                title, sources = full_title(chat), [source_label(p) for p in named]
                pictures = []
                for order in answer.get("auftraege") or [] if fmt != "xlsx" else []:
                    loaded = load_image(ordered_image, str(order.get("image_id") or ""))
                    if loaded and (shown := office_export.picture(loaded[0])):
                        pictures.append((shown, str(order.get("prompt") or "")))
                title, data = (pptx_export.answer(content, title, sources, pictures) if fmt == "pptx"
                               else office_export.answer(content, title, fmt, sources, pictures))
            elif fmt == "pptx":
                data = pptx_export.chat(chat, title, now, chat_image, ordered_image)
            else:
                names = office_export.name_only
                data = office_export.export(chat_html(
                    chat, version=studio.version, persona=chat_persona(chat), chat_image=names if fmt == "xlsx" else chat_image,
                    gallery_image=names if fmt == "xlsx" else ordered_image, now=now,
                ), fmt)
        return Response(data, media_type=DOC_TYPES[fmt], headers=download_headers(html_file_names(title, now, fmt)))

    async def sheets_view(data: bytes) -> dict[str, Any]:
        from .office_view import sheets_isolated

        return await sheets_isolated(data)

    async def slides_view(data: bytes) -> dict[str, Any]:
        from .pptx_text import slides_isolated

        return await slides_isolated(data)

    @app.get("/api/chats/{chat_id}/office/{fmt}")
    def office_chat(chat_id: str, fmt: Literal["docx", "xlsx", "pptx"], lang: Literal["en", "de"] | None = None):
        return office_response(chat_id, None, fmt, lang)

    @app.get("/api/chats/{chat_id}/messages/{message_id}/office/{fmt}")
    def office_answer(chat_id: str, message_id: str, fmt: Literal["docx", "xlsx", "pptx"], lang: Literal["en", "de"] | None = None):
        return office_response(chat_id, message_id, fmt, lang)

    @app.get("/api/chats/{chat_id}/office/xlsx/tabellen")
    @app.get("/api/chats/{chat_id}/messages/{message_id}/office/xlsx/tabellen")
    async def office_sheets(chat_id: str, message_id: str | None = None, lang: Literal["en", "de"] | None = None):
        """The sheets of the Excel file these routes make, for the view in the page (office_view.py)."""
        made = await asyncio.to_thread(office_response, chat_id, message_id, "xlsx", lang)
        return await sheets_view(bytes(made.body))

    @app.get("/api/chats/{chat_id}/office/pptx/slides")
    @app.get("/api/chats/{chat_id}/messages/{message_id}/office/pptx/slides")
    async def office_slides(chat_id: str, message_id: str | None = None, lang: Literal["en", "de"] | None = None):
        """The slides of the PowerPoint file these routes make, for the view in the page (pptx_text.py)."""
        made = await asyncio.to_thread(office_response, chat_id, message_id, "pptx", lang)
        return await slides_view(bytes(made.body))

    @app.get("/api/chats/{chat_id}/export.html")
    async def export_chat_html(chat_id: str, lang: Literal["en", "de"] | None = None):
        """The chat as one self-contained offline HTML file (download; chat_html.py)."""
        chat = studio.chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        language = lang or i18n.current_lang()
        now = datetime.now()
        text = await asyncio.to_thread(
            chat_html, chat, lang=language, version=studio.version, persona=chat_persona(chat),
            chat_image=chat_image, gallery_image=gallery_image, now=now,
        )
        return Response(
            text.encode("utf-8"),
            media_type="text/html; charset=utf-8",
            headers=download_headers(html_file_names(str(chat.get("title") or ""), now)),
        )

    @app.patch("/api/chats/{chat_id}")
    async def patch_chat(chat_id: str, body: ChatPatchIn):
        fields = body.model_fields_set
        if not fields:
            raise HTTPException(422, msg("app.nothing_to_change"))
        if studio.chats.get(chat_id) is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        chat = None
        if "title" in fields:
            if body.title is None or not body.title.strip():
                raise HTTPException(422, msg("app.title_empty"))
            chat = studio.chats.rename(chat_id, body.title)
        if "persona_id" in fields:
            # what was changed under the persona before belongs to that one
            chat = studio.chats.patch(chat_id, {"persona_id": check_persona(body.persona_id), "persona_style": None})
        if body.persona_style is not None:
            chat = studio.chats.get(chat_id) or {}
            if studio.context.persona_for(chat) is not None:
                chat = studio.chats.patch(chat_id, {"persona_style": {**(chat.get("persona_style") or {}), **body.persona_style.given()}})
        if "projekt_id" in fields:
            chat = studio.chats.patch(chat_id, {"projekt_id": studio.projekte.check_id(body.projekt_id)})
            studio.bus.publish("projekt", {"id": body.projekt_id or ""})
        if "pinned" in fields:
            if body.pinned is None:
                raise HTTPException(422, msg("app.pinned_bool"))
            chat = studio.chats.set_pinned(chat_id, body.pinned)
        if "manner" in fields:
            chat = studio.chats.patch(chat_id, {"manner": answer_manners.checked(studio, body.manner)})
        if "interrupted_edit" in fields:
            chat = studio.chats.patch(chat_id, {"interrupted_edit": None})
        if chat is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        return chat_view(chat)

    @app.delete("/api/chats/{chat_id}", status_code=204)
    async def delete_chat(chat_id: str, unsent: bool = False):
        """`unsent`: only if nothing was ever said in it, and not into the trash. Answers with what was chosen for it."""
        if unsent:
            chat = None if studio.assistant.is_generating(chat_id) else studio.chats.drop_unsent(chat_id)
            if chat is None:
                raise HTTPException(409, msg("app.chat_not_empty"))
            studio.bus.publish("chat", {"id": chat_id, "deleted": True})
            return JSONResponse({"persona_id": chat.get("persona_id"), "persona_style": studio.context.persona_style(chat),
                                 "changed": chat.get("persona_style"), "manner": chat.get("manner"), "connections": chat.get("connections") or []})
        studio.assistant.stop_chat(chat_id)
        files = chat_file_ids(studio.chats.temp.get(chat_id))
        if not studio.chats.delete(chat_id):
            raise HTTPException(404, msg("app.chat_not_found"))
        studio.llm.forget(chat_id)
        await studio.forget_files(files)
        studio.bus.publish("chat", {"id": chat_id, "deleted": True})
        return Response(status_code=204)

    async def folders_allowed(request: Request) -> None:
        """The answer would show text of files outside Studio's folder, see `security.PROVEN_ONLY`."""
        if await peer.unproven(request.scope):
            raise HTTPException(403, msg("security.account_unknown"))

    @app.post("/api/chats/{chat_id}/messages")
    async def post_message(chat_id: str, body: MessageIn, request: Request):
        content = body.content.strip()
        if body.wissen or body.research:
            await folders_allowed(request)
        if body.images and not studio.llm.vision:
            raise HTTPException(409, msg("app.no_vision_send"))
        # First check whether an answer may start here at all (409 busy, 404 chat):
        # otherwise the knowledge search loads the embedding model for nothing
        chat = studio.assistant.check_can_start(chat_id)
        skill = studio.context.skills.get(body.skill) if body.skill else None
        if body.skill and skill is None:
            raise HTTPException(404, msg("skills.missing"))
        docs = studio.documents.take(body.documents) if body.documents else []
        newly_sent: list[str] = []
        images = await asyncio.to_thread(
            studio.chat_images.take, body.images, newly_sent, bool(chat.get("temporary"))) if body.images else []
        try:
            if not content:
                if images and not docs:
                    content = msg("app.default_question.image" if len(images) == 1 else "app.default_question.images")
                elif not docs:
                    raise HTTPException(422, msg("app.message_empty"))
                else:
                    content = msg("app.default_question.doc" if len(docs) == 1 else "app.default_question.docs")
            folders = studio.projekte.search_folders(chat, body.folders)
            begin = studio.research.begin_with(folders) if body.research else None
            level = body.thinking_level or ("full" if body.thinking else "off")

            async def what_goes_along():
                found, note, from_chats = ([], None, False) if begin else await studio.find_passages(
                    content, knowledge=body.wissen, folders=folders, chats=body.chats, chat_id=chat_id)
                sent = docs
                more: list[dict[str, Any]] = []
                if docs or long_ones(chat["messages"]):
                    free = studio.documents_room(
                        chat, {"role": "user", "content": content, "documents": docs, "images": images, "wissen": found}, level)
                    if docs:
                        sent = await studio.long_documents.attach(docs, content, free * 2 // 3 if body.chat_sources else free)
                        free -= prompt_tokens(sent)
                    more = await studio.long_documents.follow(chat, chat["messages"], content, free)
                earlier: list[dict[str, Any]] = []
                if body.chat_sources:
                    room = studio.assistant.room(chat, level) - prompt_tokens(sent) - text_tokens(content)
                    earlier = await asyncio.to_thread(
                        quote_chats, studio.chats, chat_id, body.chat_sources, content, room)
                return found, note, from_chats, sent, more, earlier

            found, note, from_chats, docs, more, earlier = await studio.assistant.prepare(
                chat_id, {"role": "user", "content": content, "created_at": now_iso(), "documents": docs, "images": images}, what_goes_along())
            run = studio.assistant.start_chat(
                chat_id,
                content,
                body.thinking,
                body.profile,
                documents=docs or None,
                images=images or None,
                wissen=found,
                knowledge_folders=folders if body.wissen or begin else None,
                from_chats=from_chats,
                asked={"folders": body.wissen or body.research, "chats": body.chats},
                skill=skill,
                level=body.thinking_level,
                wissen_hinweis=note,
                chat_sources=earlier or None,
                document_parts=more or None,
                spoken=body.spoken,
                begin=begin,
            )
        except BaseException:
            # No message was created (chat busy, context full …): the images are
            # "not sent" again, so removable with × and gone after 24 h
            if newly_sent:
                await asyncio.to_thread(studio.chat_images.unsend, newly_sent)
            raise
        # only now do the documents belong to the message; the upload slot is freed
        for doc in docs:
            studio.documents.discard(doc["id"])
        return chat_stream(run)

    # ---- Documents in the chat ---------------------------------------------------
    @app.post(DOC_UPLOAD_PATH, status_code=201)
    async def upload_document(request: Request, name: str = Query(min_length=1, max_length=255)):
        """The file as raw body; Studio extracts the text and stores both."""
        await asyncio.to_thread(studio.prune_documents)
        data = await request.body()
        # PDFs are read by an own process that is stopped after EXTRACT_TIMEOUT; storing
        # happens only afterwards, so a late result never lands in the documents folder.
        try:
            extracted = await extract_isolated(name, data, EXTRACT_TIMEOUT, WHOLE_CHARS)
        except DocumentError as exc:
            if exc.scan is None:
                raise
            return JSONResponse(workflows.scan_answer(studio.models, exc.scan, len(data)), status_code=422)
        doc = await asyncio.to_thread(studio.documents.save, extracted, data)
        studio.long_documents.prepare(doc)
        return public_document(doc, studio.documents.has_original(doc["id"]))

    @app.post(DOC_UPLOAD_PATH + "/text")
    async def read_document(request: Request, name: str = Query(min_length=1, max_length=255)):
        """Only the text of a file, for comparing two documents. Nothing is stored. A form feed on a line of its own
        begins a new page of a PDF."""
        doc = await extract_isolated(name, await request.body(), EXTRACT_TIMEOUT, max_chars=COMPARE_MAX_CHARS)
        between = "\n\f\n" if doc["kind"] == "pdf" else "\n\n"
        return {"text": between.join(p["text"] for p in doc["pages"]), "truncated": doc["truncated"]}

    @app.delete(DOC_UPLOAD_PATH + "/{doc_id}", status_code=204)
    async def discard_document(doc_id: str):
        """Attached but not sent: remove again."""
        if not studio.documents.discard(doc_id):
            raise HTTPException(404, msg("app.document_missing"))
        await studio.forget_files({doc_id})
        return Response(status_code=204)

    def staged_document(doc_id: str) -> dict[str, Any]:
        doc = studio.documents.get(doc_id)
        if doc is None:
            raise HTTPException(404, msg("app.document_missing"))
        return doc

    def chat_document(chat_id: str, doc_id: str) -> dict[str, Any]:
        chat = studio.chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        doc = find_in_chat(chat, doc_id)
        if doc is None:
            raise HTTPException(404, msg("app.chat_document_missing"))
        return doc

    def document_pages(doc: dict[str, Any], **more: Any) -> dict[str, Any]:
        return {**{k: v for k, v in doc.items() if k != "sha256"}, **more, "original": studio.documents.has_original(doc["id"])}

    def original_response(doc: dict[str, Any]) -> Response:
        """The uploaded file. Always a download: the page itself decides how to show it."""
        return Response(studio.documents.read_original(doc["id"]), **as_download(str(doc.get("name") or ""), str(doc.get("kind"))))

    async def document_sheets(doc: dict[str, Any]) -> dict[str, Any]:
        if doc.get("kind") != "xlsx":
            raise HTTPException(409, msg("docs.not_xlsx"))
        return await sheets_view(await asyncio.to_thread(studio.documents.read_original, doc["id"]))

    async def document_slides(doc: dict[str, Any]) -> dict[str, Any]:
        if doc.get("kind") != "pptx":
            raise HTTPException(409, msg("docs.not_pptx"))
        return await slides_view(await asyncio.to_thread(studio.documents.read_original, doc["id"]))

    async def document_text(doc: dict[str, Any]) -> dict[str, Any]:
        """All the text of the file, for one that is shown as text (OpenDocument, RTF, old Word)."""
        data = await asyncio.to_thread(studio.documents.read_original, doc["id"])
        return await extract_isolated(str(doc.get("name") or ""), data, EXTRACT_TIMEOUT, WHOLE_CHARS)

    @app.get(DOC_UPLOAD_PATH + "/{doc_id}")
    def get_document(doc_id: str):
        """An attached document that is not sent yet, with the text of its pages; of a long one all that is searched."""
        doc = staged_document(doc_id)
        whole = studio.documents.whole(doc_id)
        return document_pages(doc, **({"pages": whole} if whole else {}))

    @app.get(DOC_UPLOAD_PATH + "/{doc_id}/original")
    def get_document_original(doc_id: str):
        return original_response(staged_document(doc_id))

    @app.get(DOC_UPLOAD_PATH + "/{doc_id}/tabellen")
    async def get_document_sheets(doc_id: str):
        return await document_sheets(staged_document(doc_id))

    @app.get(DOC_UPLOAD_PATH + "/{doc_id}/slides")
    async def get_document_slides(doc_id: str):
        return await document_slides(staged_document(doc_id))

    @app.get(DOC_UPLOAD_PATH + "/{doc_id}/text")
    async def get_document_text(doc_id: str):
        return await document_text(staged_document(doc_id))

    @app.get("/api/chats/{chat_id}/dokumente/{doc_id}")
    async def get_chat_document(chat_id: str, doc_id: str):
        """A sent document with the text the chat model got (for the page view), also what later questions brought of it."""
        doc = chat_document(chat_id, doc_id)
        return document_pages(doc, **parts_read(studio.chats.get(chat_id) or {}, doc))

    @app.get("/api/chats/{chat_id}/dokumente/{doc_id}/original")
    def get_chat_document_original(chat_id: str, doc_id: str):
        return original_response(chat_document(chat_id, doc_id))

    @app.get("/api/chats/{chat_id}/dokumente/{doc_id}/tabellen")
    async def get_chat_document_sheets(chat_id: str, doc_id: str):
        return await document_sheets(chat_document(chat_id, doc_id))

    @app.get("/api/chats/{chat_id}/dokumente/{doc_id}/slides")
    async def get_chat_document_slides(chat_id: str, doc_id: str):
        return await document_slides(chat_document(chat_id, doc_id))

    @app.get("/api/chats/{chat_id}/dokumente/{doc_id}/text")
    async def get_chat_document_text(chat_id: str, doc_id: str):
        return await document_text(chat_document(chat_id, doc_id))

    # ---- Images in the chat ---------------------------------------------------------
    @app.post(CHAT_IMAGE_UPLOAD_PATH, status_code=201)
    async def upload_chat_image(request: Request, name: str | None = Query(default=None, min_length=1, max_length=255)):
        """Photo as raw body; Studio stores only a cleaned, downscaled JPEG copy."""
        if not studio.llm.vision:
            raise HTTPException(409, msg("app.no_vision"))
        await asyncio.to_thread(
            lambda: studio.chat_images.prune(keep=workspace_state.drafted_ids(studio.settings, "images")))
        data = await request.body()
        meta = await asyncio.to_thread(studio.chat_images.save, data, name or msg("chatimages.default_name"))
        return public_chat_image(meta)

    @app.post(CHAT_IMAGE_UPLOAD_PATH + "/aus-galerie", status_code=201)
    async def chat_image_from_gallery(body: ChatImageFromGalleryIn):
        """"Discuss in chat": gallery image as a chat image (for a message to Qwen)."""
        if not studio.llm.vision:
            raise HTTPException(409, msg("app.no_vision"))
        image = studio.images.get(body.image_id)
        path = studio.images.media_path(image["file"]) if image is not None and image.get("file") else None
        if image is None or path is None or not path.is_file():
            raise HTTPException(404, msg("app.image_not_found"))
        data = await asyncio.to_thread(path.read_bytes)
        name = f"{image.get('sheet') or msg('chatimages.default_name')}.png"
        meta = await asyncio.to_thread(studio.chat_images.save, data, name, "galerie")
        return public_chat_image(meta)

    @app.delete(CHAT_IMAGE_UPLOAD_PATH + "/{image_id}", status_code=204)
    async def discard_chat_image(image_id: str):
        """Attached but not sent: remove again."""
        if not studio.chat_images.discard(image_id):
            raise HTTPException(404, msg("app.chat_image_missing"))
        return Response(status_code=204)

    @app.get(CHAT_IMAGE_UPLOAD_PATH + "/{image_id}")
    async def get_chat_image(image_id: str):
        path = studio.chat_images.path(image_id)
        if path is None:
            raise HTTPException(404, msg("app.chat_image_missing"))
        # A copy in the browser's cache would outlive the chat (temporary, or deleted for good)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    # ---- Dictation ------------------------------------------------------------------
    @app.post(DIKTAT_PATH)
    async def dictate(request: Request, sprache: str | None = Query(default=None, max_length=8)):
        """WAV (16 kHz, mono, 16 bit) -> text. The recording is not stored.

        `sprache`: de, en or auto; without it, the UI language."""
        if platform_support.small_model_runtime() is None and not studio.diktat.available:
            raise HTTPException(409, msg("platform.not_supported"))
        if not studio.diktat.available and studio._not_approved("dictation"):
            raise HTTPException(409, msg("enterprise.unlisted"))
        if not studio.diktat.available:
            raise HTTPException(409, msg("app.dictation_no_model", folder=settings.models_dir.name))
        sprache = sprache or i18n.current_lang()
        if sprache not in (*SPRACHEN, "auto"):
            raise HTTPException(422, msg("app.dictation_language"))
        data = await request.body()
        pcm, seconds = read_wav(data)
        if is_silent(pcm):
            return {"text": "", "leer": True, "sekunden": seconds}
        need = studio._memory_need(studio.diktat, DIKTAT_MEMORY_BYTES)
        blocked = await asyncio.to_thread(studio._small_model_gate, studio.diktat, need)
        if blocked in (msg("app.gate.low_memory"), msg("app.gate.pressure_critical")) \
                and await studio._free_idle_work_models():
            # Idle models held the space: unload, measure again
            blocked = await asyncio.to_thread(studio._small_model_gate, studio.diktat, need)
        if blocked:
            raise HTTPException(503, msg("app.dictation_blocked", reason=blocked))
        try:
            result = await studio.diktat.call("transcribe", pcm, None if sprache == "auto" else sprache)
        except HelperError as exc:
            # the cause belongs in the log, not in the UI
            log.warning("Dictation failed", exc_info=exc)
            raise HTTPException(503, msg("app.dictation_failed")) from exc
        text = clean_transcript(str(result.get("text") or ""))
        return {"text": text, "leer": not text, "sekunden": seconds, "dauer": result.get("seconds")}

    @app.post("/api/chats/{chat_id}/regenerate")
    async def regenerate(chat_id: str, body: RegenerateIn | None = None):
        found = await studio.models.guest(body.model) if body and body.model else None
        run = studio.assistant.start_regenerate(
            chat_id, body.thinking if body else None, body.profile if body else None,
            level=body.thinking_level if body else None,
            last_seen=body.last_message_id if body else None,
            guest=(found[0].id, found[1], found[0].name) if found else None,
        )
        if found and run.task is not None:
            # its files stay until the answer is there
            using = studio.models.using(found[0])
            using.__enter__()
            run.task.add_done_callback(lambda _: using.__exit__(None, None, None))
        return chat_stream(run)

    @app.post("/api/chats/{chat_id}/messages/{message_id}/edit")
    async def edit_message(chat_id: str, message_id: str, body: EditIn, request: Request):
        """Change an own message; everything after it is replaced (no branching)."""
        content = body.content.strip()
        if not content:
            raise HTTPException(422, msg("app.message_empty"))
        if len(message_id) > 64:
            raise HTTPException(404, msg("app.message_missing"))
        chat = studio.assistant.check_can_start(chat_id, last_seen=body.last_message_id)
        old = next((m for m in chat["messages"] if m.get("id") == message_id), None)
        passages = begin = documents = None
        if old is not None and old.get("role") == "user" and old.get("content") != content:
            # The question is new: search again, exactly where the person had asked to
            asked = old.get("asked") or {"folders": bool(old.get("wissen") is not None or old.get("wissen_hinweis"))}
            folders = studio.projekte.search_folders(chat, old.get("knowledge_folders"))
            if asked.get("folders") or old.get("research"):
                await folders_allowed(request)
            begin = studio.research.begin_with(folders) if old.get("research") else None
            level = body.thinking_level or ("full" if body.thinking else "off")

            async def what_goes_along():
                passages = ([], None, False) if begin else await studio.find_passages(
                    content, knowledge=bool(asked.get("folders")), folders=folders,
                    chats=asked.get("chats"), chat_id=chat_id)
                return passages, await studio.parts_for_edit(chat, old, content, passages[0], level)

            passages, documents = await studio.assistant.prepare(chat_id, {**old, "content": content}, what_goes_along())
        run = studio.assistant.start_edit(
            chat_id, message_id, content, body.thinking, body.profile, level=body.thinking_level, passages=passages, documents=documents,
            last_seen=body.last_message_id, begin=begin,
        )
        return chat_stream(run)

    @app.post("/api/chats/{chat_id}/continue")
    async def continue_answer(chat_id: str):
        """"Continue": continue the last answer cut at the length limit."""
        return chat_stream(studio.assistant.start_continue(chat_id))

    @app.post("/api/chats/{chat_id}/summarize")
    async def summarize_chat(chat_id: str):
        """"Summarize and continue anew": SSE like an answer; `done` carries the new chat."""
        return chat_stream(studio.assistant.start_summary(chat_id))

    @app.get("/api/chats/{chat_id}/stream")
    async def resume_stream(
        chat_id: str,
        after: int = Query(0, ge=0, description="Letzte empfangene Ereignisnummer"),
        run: str | None = Query(None, max_length=64, description="Run ID from the SSE id"),
    ):
        """Resume the answer stream: missing events after `after`, then live."""
        if studio.chats.get(chat_id) is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        if run is None and (coming := studio.assistant.preparing.get(chat_id)):
            await coming.over.wait()
            found = studio.assistant.chat_runs.get(chat_id)
        else:
            found = studio.assistant.find_run(chat_id, run)
        if found is None:
            raise HTTPException(404, msg("app.no_running_answer"))
        return EventSourceResponse(
            studio.assistant.stream(found, stop_on_disconnect=False, after=after),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    @app.post("/api/chats/{chat_id}/stop")
    async def stop_chat(chat_id: str):
        if studio.chats.get(chat_id) is None:
            raise HTTPException(404, msg("app.chat_not_found"))
        return {"stopped": studio.assistant.stop_chat(chat_id)}

    @app.post("/api/prompt-helper")
    async def prompt_helper(body: PromptHelperIn):
        idea = body.idea.strip()
        if not idea:
            raise HTTPException(422, msg("app.idea_empty"))
        projekt = studio.projekte.store.get(studio.projekte.check_id(body.projekt_id))
        run = studio.assistant.start_prompt_helper(idea, context=helper_context(projekt))
        return EventSourceResponse(
            studio.assistant.stream(run, stop_on_disconnect=True),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    # ---- Base instruction, personas, notes ---------------------------------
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
            raise HTTPException(404, msg("app.persona_missing"))
        return persona

    @app.delete("/api/personas/{persona_id}", status_code=204)
    async def delete_persona(persona_id: str):
        if not studio.context.personas.delete(persona_id):
            raise HTTPException(404, msg("app.persona_missing"))
        return Response(status_code=204)

    @app.get("/api/skills")
    async def list_skills():
        return {"skills": studio.context.skills.list()}

    @app.post("/api/skills", status_code=201)
    async def create_skill(body: SkillIn):
        return studio.context.skills.create(body.model_dump())

    @app.patch("/api/skills/{skill_id}")
    async def patch_skill(skill_id: str, body: SkillIn):
        skill = studio.context.skills.update(skill_id, body.model_dump(exclude_unset=True))
        if skill is None:
            raise HTTPException(404, msg("skills.missing"))
        return skill

    @app.delete("/api/skills/{skill_id}", status_code=204)
    async def delete_skill(skill_id: str):
        if not studio.context.skills.delete(skill_id):
            raise HTTPException(404, msg("skills.missing"))
        return Response(status_code=204)

    @app.get("/api/notizen")
    async def list_notes():
        return {"notizen": studio.context.notes_view()}

    @app.post("/api/notizen", status_code=201)
    async def add_note(body: NoteIn):
        return note_tool.save(studio, body.text, body.projekt_id, body)

    @app.patch("/api/notizen/{note_id}")
    async def patch_note(note_id: str, body: NoteIn):
        move = {"projekt_id": studio.projekte.check_id(body.projekt_id)} if "projekt_id" in body.model_fields_set else {}
        note = studio.context.notes.update(note_id, body.text, **move)
        if note is None:
            raise HTTPException(404, msg("app.note_missing"))
        return note

    @app.delete("/api/notizen/{note_id}", status_code=204)
    async def delete_note(note_id: str):
        if not studio.context.notes.delete(note_id):
            raise HTTPException(404, msg("app.note_missing"))
        return Response(status_code=204)

    # ---- Jobs ------------------------------------------------------------
    @app.get("/api/jobs")
    async def list_jobs():
        return studio.jobs.list()

    def job_args(body: JobIn) -> dict[str, Any]:
        prompt = body.prompt.strip()
        if not prompt:
            raise HTTPException(422, msg("app.prompt_empty"))
        if body.art == "text" and (body.width, body.height) not in ALLOWED_SIZES:
            allowed = ", ".join(f"{w}×{h}" for w, h in SIZES.values())
            raise HTTPException(422, msg("app.bad_size", allowed=allowed))
        vorlage = body.vorlage.model_dump() if body.vorlage else None
        # parent_id is only a reference (e.g. gallery image -> new order). The source job
        # may already have dropped out of jobs.json, so there is no check here.
        return dict(
            prompt=prompt,
            preset=body.preset,
            native=body.native.model_dump() if body.native else None,
            tuning=body.tuning.model_dump(exclude_none=True) if body.tuning else None,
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
        """Variants ×n: n jobs with seeds s…s+n-1 as a group (single runs, see LABOR.md d)."""
        jobs = studio.jobs.create_variants(body.anzahl, seed=body.seed, **job_args(body))
        return {"group": jobs[0].get("group"), "jobs": [studio.jobs.view(j) for j in jobs]}

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str):
        job = studio.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, msg("app.job_not_found"))
        return studio.jobs.view(job)

    @app.delete("/api/jobs/{job_id}")
    async def cancel_job(job_id: str):
        # waiting: at once; running: stop the engine, delete partial files, free the workbench
        return studio.jobs.view(await studio.jobs.cancel_and_wait(job_id))

    @app.patch("/api/jobs/{job_id}")
    async def patch_job(job_id: str, body: JobPatchIn):
        # "Render later" on/off for a waiting job
        return studio.jobs.view(studio.jobs.set_later(job_id, body.spaeter))

    @app.post("/api/jobs/reihenfolge")
    async def reorder_jobs(body: ReihenfolgeIn):
        """Reorder the queue: the named waiting jobs in this order.

        Jobs that are running or finished by now drop out (`uebersprungen`, skipped);
        404 only if none of the jobs is known.
        """
        jobs = studio.jobs.reorder(body.ids)
        kept = {j["id"] for j in jobs}
        return {"jobs": jobs, "uebersprungen": [i for i in dict.fromkeys(body.ids) if i not in kept]}

    @app.post("/api/jobs/abbrechen")
    async def cancel_waiting_jobs(body: ReihenfolgeIn):
        """Cancel those of these jobs that still wait; `ids`: the cancelled ones, for "Undo"."""
        return {"ids": studio.jobs.cancel_waiting(body.ids)}

    @app.post("/api/jobs/zuruecklegen")
    async def restore_cancelled_jobs(body: ReihenfolgeIn):
        """"Undo" of a cancel: the jobs go back to their old places in the queue."""
        return {"jobs": [studio.jobs.view(j) for j in await studio.jobs.restore_cancelled(body.ids)]}

    @app.post("/api/jobs/{job_id}/als-naechstes")
    async def job_next(job_id: str):
        """"Next": to the front of the queue (the running job finishes)."""
        return studio.jobs.view(studio.jobs.move_next(job_id))

    @app.get("/api/warteschlange")
    async def get_queue():
        return studio.jobs.queue_status()

    @app.patch("/api/warteschlange")
    async def patch_queue(body: WarteschlangeIn):
        """Pause or resume the queue; a running job finishes."""
        return studio.jobs.set_paused(body.pausiert)

    @app.post("/api/jobs/{job_id}/erneut", status_code=201)
    async def retry_job(job_id: str):
        """"Again": recreate a failed/cancelled job with its kind, its input images and characters."""
        return studio.jobs.view(studio.jobs.retry(job_id))

    @app.post("/api/jobs/{job_id}/final", status_code=201)
    async def promote_job(job_id: str, body: PromoteIn | None = None):
        """Gone: there is no second quality level any more (the route stays, so that older clients get a reason)."""
        raise HTTPException(410, msg("jobs.final_gone"))

    # ---- Gallery ----------------------------------------------------------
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
        """One page of the gallery. Filters and search apply to all images (not only loaded pages).

        `projekt`: only images of this project; the numbers (`counts`) then apply only to it too."""
        page = studio.images.list(cursor=cursor or None, limit=limit, preset=preset, favorit=favorit,
                                  sterne=sterne, q=q, stapeln=stapeln, gruppe=gruppe, projekt=projekt or None)
        page["counts"] = studio.images.counts(projekt=projekt or None)
        return page

    @app.get("/api/images/blatt/{blatt}")
    async def image_by_sheet(blatt: str):
        """Jump to a sheet number (command palette): "B-0012", "b12" or "12"."""
        number = sheet_number(blatt) if len(blatt) <= 40 else None
        if number is None:
            raise HTTPException(422, msg("app.not_a_sheet"))
        image, in_trash = studio.images.by_sheet(number)
        if image is None:
            label = sheet_label(number)
            raise HTTPException(404, msg("app.sheet_in_trash" if in_trash else "app.sheet_missing", label=label))
        return image

    @app.post("/api/images/sammel")
    async def images_bulk(body: SammelIn):
        """Multi-selection: trash, favorite on/off or undo (restore) for several images.

        `ok` lists the done IDs, `fehlt` the unknown ones; `images` the changed or
        restored images (when restoring possibly under a new ID).
        """
        ids = list(dict.fromkeys(i for i in body.ids if isinstance(i, str)))
        images = studio.images
        # Move all files in one thread (up to 200 images): the server stays
        # responsive meanwhile (progress, status, chat stream).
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
            raise HTTPException(404, msg("app.bulk_none"))
        return {"aktion": body.aktion, "ok": ok, "fehlt": missing, "images": changed}

    @app.get("/api/images/zip")
    async def download_images(ids: str = Query(min_length=1, max_length=60_000), metadaten: bool = True,
                              lang: Literal["en", "de"] | None = None):
        """Several images as one ZIP; `ids` with commas, `metadaten` as for one."""
        chosen = [(image, path) for i in dict.fromkeys(ids.split(","))
                  if (image := studio.images.get(i)) and (path := studio.images.media_path(image["file"]))]
        if not chosen:
            raise HTTPException(404, msg("app.bulk_none"))
        return StreamingResponse(
            iter_images(chosen, metadaten, lang), media_type="application/zip",
            headers=download_headers((name := images_name(lang=lang), name)),
        )

    @app.get("/api/images/{image_id}")
    async def get_image(image_id: str):
        image = studio.images.get(image_id)
        if image is None:
            raise HTTPException(404, msg("app.image_not_found"))
        return studio.images.decorate(image)

    @app.patch("/api/images/{image_id}")
    async def patch_image(image_id: str, body: ImagePatchIn):
        """Favorite and stars (writes into the image's .json)."""
        if not body.model_fields_set:
            raise HTTPException(422, msg("app.nothing_to_change"))
        image = studio.images.update(image_id, favorit=body.favorit, sterne=body.sterne)
        if image is None:
            raise HTTPException(404, msg("app.image_not_found"))
        studio.bus.publish("image_changed", image)
        return image

    @app.delete("/api/images/{image_id}", status_code=204)
    async def delete_image(image_id: str):
        """To the trash (restorable via /api/papierkorb/{id}/wiederherstellen)."""
        if not studio.images.delete(image_id):
            raise HTTPException(404, msg("app.image_not_found"))
        studio.bus.publish("image_deleted", {"id": image_id})
        studio.publish_status()
        return Response(status_code=204)

    @app.get("/api/images/{image_id}/download")
    async def download_image(image_id: str, metadaten: bool = True):
        """PNG with a meaningful name; `metadaten=false` removes prompt, seed and model from the file."""
        image = studio.images.get(image_id)
        path = studio.images.media_path(image["file"]) if image else None
        if image is None or path is None:
            raise HTTPException(404, msg("app.image_not_found"))
        try:
            data = await asyncio.to_thread(image_tools.download_bytes, image, path, metadaten)
        except image_tools.BildwerkError as exc:
            log.warning("Could not prepare image %s as PNG", image_id, exc_info=exc)
            raise HTTPException(422, msg("app.image_unreadable")) from exc
        name = image_tools.download_name(image, path.suffix.lower() if metadaten else msg("app.no_metadata_suffix") + ".png")
        return Response(data, media_type=mimetypes.guess_type(name)[0] or "application/octet-stream", headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        })

    @app.post("/api/images/{image_id}/hochskalieren", status_code=201)
    async def upscale_image(image_id: str, body: UpscaleIn | None = None):
        """ESRGAN 2× (or 4×) as its own job: ~15 s, without sampling (LABOR.md g)."""
        body = body or UpscaleIn()
        image = studio.images.get(image_id)
        if image is None:
            raise HTTPException(404, msg("app.image_not_found"))
        job = studio.jobs.create(prompt=image.get("prompt") or msg("app.upscale_prompt"), preset="entwurf", width=0, height=0,
                                 art="hochskalieren", source_image_id=image_id, upscale=body.faktor,
                                 spaeter=body.spaeter)
        return studio.jobs.view(job)

    @app.post("/api/images/{image_id}/aendern", status_code=201)
    async def edit_image(image_id: str, body: EditIn2):
        """"Change …": instruction on the image (Turbo, strength 1.0). With a mask only at that spot (retouch)."""
        anweisung = body.anweisung.strip()
        if not anweisung:
            raise HTTPException(422, msg("app.edit_instruction_empty"))
        source = studio.images.get(image_id)
        if source is None:
            raise HTTPException(404, msg("app.image_not_found"))
        job = studio.jobs.create(prompt=edit_prompt(anweisung, source, masked=bool(body.mask_id)), preset="entwurf",
                                 width=0, height=0, seed=body.seed, art="retusche" if body.mask_id else "bearbeiten",
                                 source_image_id=image_id, mask_id=body.mask_id, anweisung=anweisung,
                                 prompt_scene=str(source.get("prompt_scene") or source.get("prompt") or "") or None,
                                 prompt_raw=source.get("prompt_raw"))
        return studio.jobs.view(job)

    @app.post("/api/images/{image_id}/aehnliche", status_code=201)
    async def similar_images(image_id: str):
        """Four more like this one: its description, shape, project and own photo, with new seeds."""
        source = studio.images.get(image_id)
        if source is None:
            raise HTTPException(404, msg("app.image_not_found"))
        project = studio.projekte.store.get(source.get("projekt_id"))
        raw = str(source.get("prompt_raw") or "")
        # Without its project, only the full prompt still has the project's style in it. A "@Name"
        # needs the typed one, so that the character's photo goes along again.
        prompt = (raw if raw and (project or "@" in raw) else None) or source.get("prompt_scene") or source.get("prompt")
        if not str(prompt or "").strip():
            raise HTTPException(422, msg("app.prompt_empty"))
        size = (int(source.get("width") or 1), int(source.get("height") or 1))
        width, height = size if size in ALLOWED_SIZES else image_tools.working_size(*size)
        photo, kept = source.get("vorlage"), True
        if photo:
            kept = studio.vorlagen.get(str(photo.get("id"))) is not None
            if not kept:
                # Studio keeps its copy of a photo for a day: after that the picture made from it stands in
                path = studio.images.media_path(source["file"])
                if path is None:
                    raise HTTPException(404, msg("app.image_not_found"))
                data = await asyncio.to_thread(path.read_bytes)
                photo = {**photo, "id": (await asyncio.to_thread(studio.vorlagen.save, data, source["sheet"]))["id"]}
        seed = source.get("seed")
        jobs = studio.jobs.create_variants(
            4, seed=None if seed is None else int(seed) + 1, prompt=str(prompt), preset="entwurf", width=width, height=height,
            art="vorlage" if photo and photo.get("rolle") == "ausgang" else "text", vorlage=photo,
            origin={"projekt_id": project["id"]} if project else None)
        return {"group": jobs[0].get("group"), "jobs": [studio.jobs.view(j) for j in jobs], "photo_kept": kept}

    # ---- Trash (images) ------------------------------------------------------
    @app.get("/api/papierkorb")
    async def list_trash():
        return {"items": await asyncio.to_thread(studio.images.trash_list)}

    @app.post("/api/papierkorb/behalten")
    async def keep_trash():
        """Keep the images and videos the deadline has announced: it starts over for them."""
        count = await asyncio.to_thread(studio.images.keep_trash) + studio.videos.keep_deleted()
        studio.publish_status()
        return {"count": count}

    @app.post("/api/papierkorb/leeren")
    async def empty_trash(body: LeerenIn):
        """These images go to the Trash of the computer. The page named their number and size and asked before."""
        try:
            count, folder = await asyncio.to_thread(studio.images.hand_over, body.ids, msg("app.trash_folder"))
        except OSError as exc:
            log.exception("The images could not go to the Trash of the computer")
            raise HTTPException(409, msg("app.trash_in_use")) from exc
        if not count:
            raise HTTPException(404, msg("app.trash_missing"))
        studio.publish_status()
        return {"count": count, "folder": str(folder) if folder else None}

    @app.post("/api/papierkorb/{entry_id}/wiederherstellen")
    async def restore_image(entry_id: str):
        image = await asyncio.to_thread(studio.images.restore, entry_id)
        if image is None:
            raise HTTPException(404, msg("app.trash_missing"))
        studio.bus.publish("image", image)
        studio.publish_status()
        return image

    @app.get("/media/papierkorb/vorschau/{filename}")
    async def trash_thumb(filename: str):
        path = await asyncio.to_thread(studio.images.thumb_path, filename, True)
        if path is None:
            raise HTTPException(404, msg("app.file_not_found"))
        return FileResponse(path, headers={"Cache-Control": "private, no-cache"})

    @app.get("/media/papierkorb/{filename}")
    async def trash_media(filename: str):
        path = studio.images.trash_media_path(filename)
        if path is None:
            raise HTTPException(404, msg("app.file_not_found"))
        return FileResponse(path, headers={"Cache-Control": "private, no-cache"})

    # ---- Reference images (own photos, masks) and characters ------------------------------
    @app.post(VORLAGE_UPLOAD_PATH, status_code=201)
    async def upload_vorlage(
        request: Request,
        name: str = Query(default="Foto", min_length=1, max_length=255),
        zweck: Literal["foto", "maske"] = "foto",
    ):
        """Photo (PNG, JPEG, WebP, HEIC) or mask (PNG) as raw body; a cleaned PNG is stored."""
        data = await request.body()
        await studio.prune_vorlagen_async()
        meta = await asyncio.to_thread(studio.vorlagen.save, data, name, zweck)
        return public_vorlage(meta)

    @app.get(VORLAGE_UPLOAD_PATH + "/{vorlage_id}/bild")
    async def vorlage_image(vorlage_id: str):
        path = studio.vorlagen.path(vorlage_id)
        if path is None:
            raise HTTPException(404, msg("app.vorlage_missing"))
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.delete(VORLAGE_UPLOAD_PATH + "/{vorlage_id}", status_code=204)
    async def delete_vorlage(vorlage_id: str):
        if vorlage_id in studio.jobs.vorlagen_in_use() or vorlage_id in studio.figuren.vorlage_ids():
            raise HTTPException(409, msg("app.vorlage_in_use"))
        if not studio.vorlagen.delete(vorlage_id):
            raise HTTPException(404, msg("app.vorlage_missing"))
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
            raise HTTPException(404, msg("app.figur_missing"))
        return public_figur(figur)

    @app.delete("/api/figuren/{figur_id}", status_code=204)
    async def delete_figur(figur_id: str):
        if not studio.figuren.delete(figur_id):
            raise HTTPException(404, msg("app.figur_missing"))
        return Response(status_code=204)

    @app.get("/media/vorschau/{filename}")
    async def media_thumb(filename: str):
        # same check as /media: only file names from the images folder
        path = await asyncio.to_thread(studio.images.thumb_path, filename)
        if path is None:
            raise HTTPException(404, msg("app.file_not_found"))
        return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.get("/media/{filename}")
    async def media(filename: str):
        path = studio.images.media_path(filename)
        if path is None:
            raise HTTPException(404, msg("app.file_not_found"))
        return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    # ---- SPA --------------------------------------------------------------
    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def spa(full_path: str):
        if full_path == "api" or full_path.startswith(("api/", "media/")):
            raise HTTPException(404, msg("app.not_found"))
        if full_path == "v1" or full_path.startswith("v1/"):
            # local API paths never fall through to the interface
            api = studio.local_api
            key = "localapi.not_found" if api is not None and api.store.enabled else "localapi.not_enabled"
            return JSONResponse(api_error_payload(404, msg(key), key.split(".", 1)[1]), status_code=404)
        static = settings.static_dir.resolve()
        index = static / "index.html"
        built = _built_file(static, full_path)
        if built is not None and built != index:
            cache = (
                "public, max-age=31536000, immutable"
                if full_path.startswith("assets/")
                else "no-cache"
            )
            return FileResponse(built, headers={"Cache-Control": cache})
        if index.is_file():
            # The page starts in the language of this Studio, before it has asked for the settings
            page = await asyncio.to_thread(index.read_text, "utf-8")
            stored = studio.einstellungen
            lang = f'<html lang="{stored.language}"' + (" data-lang-auto" if stored.get("language_auto") else "")
            return HTMLResponse(page.replace('<html lang="en"', lang, 1), headers={"Cache-Control": "no-cache"})
        lang = i18n.current_lang()
        return HTMLResponse(
            f"<!doctype html><html lang='{lang}'><meta charset='utf-8'><title>Cloudfree Studio</title>"
            "<body style='font-family:system-ui;padding:2rem'><h1>Cloudfree Studio</h1>"
            f"<p>{msg('app.ui_not_built.body', lang, command=platform_support.script_command('start'))}</p>"
            f"<p>{msg('app.ui_not_built.api', lang)}</p></body></html>",
            status_code=503,
        )

    return app


def _built_file(static: Path, name: str) -> Path | None:
    """The file of the interface with this name, or None.

    The name is checked before any file access: any web page may open such an address, and on Windows a
    network path in it would make the server look for the file on another computer.
    """
    if any(c in name for c in "\\:\0") or any(part in ("", ".", "..") for part in name.split("/")):
        return None
    file = (static / name).resolve()
    return file if static in file.parents and file.is_file() else None


def _validation_message(exc: RequestValidationError) -> str:
    """First validation error as one sentence in the request language."""
    errors = exc.errors()
    if not errors:
        return msg("app.validation.invalid")
    err = errors[0]
    loc = [str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path")]
    key = loc[-1] if loc else None
    field = (msg(f"app.field.{key}") if i18n.has(f"app.field.{key}") else key) if key else None
    kind = err.get("type", "")
    if kind == "missing":
        return msg("app.validation.missing_field", field=field) if field else msg("app.validation.incomplete")
    if kind in ("string_too_short",):
        return msg("app.validation.not_empty", field=field)
    if kind in ("string_too_long",):
        return msg("app.validation.too_long", field=field)
    if kind == "literal_error" and key == "preset":
        return msg("app.validation.unknown_quality")
    # a body that is not JSON (or not an object) is "invalid JSON"; a field of the wrong type
    # (e.g. an object where text belongs) is an invalid value for that field
    if kind == "json_invalid" or (kind in ("model_attributes_type", "dict_type") and not field):
        return msg("app.validation.invalid_json")
    ctx = err.get("ctx") or {}
    for limit, which in (("le", "too_large"), ("ge", "too_small")):
        if field and isinstance(ctx.get(limit), int):
            number = f"{ctx[limit]:,}"
            return msg(f"app.validation.{which}", field=field, limit=number if i18n.current_lang() == "en" else number.replace(",", "."))
    if field:
        return msg("app.validation.invalid_value", field=field)
    return msg("app.validation.invalid")
