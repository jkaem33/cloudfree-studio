"""Settings and paths. Everything can be overridden with environment variables.

Data layout under STUDIO_HOME
-----------------------------
Two layouts exist. All modules get their paths from `Settings` (properties below or
`Settings.data_path(name)`), never by joining folder names themselves.

- **legacy** (German, installs before the bilingual release): `daten/`, `medien/`,
  `modelle/`, `engine/aktuell`. Detected when `daten/` or `modelle/` exists. Such an
  install is never renamed or moved.
- **en** (new installs, empty STUDIO_HOME): `data/`, `media/`, `models/`,
  `engine/current`.

`STUDIO_LAYOUT=legacy|en` forces a layout (tests, special setups). The default
STUDIO_HOME stays `~/Projekte/studio` for compatibility with existing installs,
`setup.sh`, `start.sh` and the Mac app.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from . import i18n

i18n.register({
    "config.models_dir": {
        "en": "STUDIO_MODELS_DIR must be the full path of a folder, for example /Volumes/Drive/models. Now it is: {path}",
        "de": "STUDIO_MODELS_DIR muss der vollständige Pfad eines Ordners sein, zum Beispiel /Volumes/Platte/modelle. Jetzt steht dort: {path}",
    },
})

MODEL_NAME = "Qwen3.6 35B-A3B"
DEFAULT_MODEL_FOLDER = "Qwen3.6-35B-A3B-4bit"
DEFAULT_HOME = "~/Projekte/studio"
# Image engine: engine/<current link> -> engine/<version>/draw-things-cli (version only in engine.py)
DEFAULT_ENGINE_ROOT = "engine"
# Unload the text model after this many idle minutes (0 = never automatically)
DEFAULT_LLM_IDLE_MINUTES = 15.0
# Upper bound for STUDIO_LLM_IDLE_MINUTES (7 days); larger values would break the time math
MAX_LLM_IDLE_MINUTES = 7 * 24 * 60.0

LAYOUT_LEGACY = "legacy"
LAYOUT_EN = "en"
LAYOUTS = (LAYOUT_LEGACY, LAYOUT_EN)

# Top-level folders: logical name -> (legacy, en)
TOP_DIRS: dict[str, tuple[str, str]] = {
    "data": ("daten", "data"),
    "media": ("medien", "media"),
    "models": ("modelle", "models"),
    "engine": ("engine", "engine"),
}
# Symlink to the active image engine version inside engine/
ENGINE_LINKS: tuple[str, str] = ("aktuell", "current")
# Image engine models inside the models folder (same name in both layouts)
ENGINE_MODELS_SUBDIR = "drawthings"

# Files and folders inside data/ (daten/): logical name -> (legacy, en).
# Names a module invents on its own stay inside its own folder (e.g. data/knowledge/...).
DATA_NAMES: dict[str, tuple[str, str]] = {
    "chats": ("chats", "chats"),
    "chats_trash": ("chats/papierkorb", "chats/trash"),
    "jobs": ("jobs.json", "jobs.json"),
    "timing": ("timing.json", "timing.json"),
    "logs": ("logs", "logs"),
    "broken": ("defekt", "broken"),
    "metrics": ("messwerte.json", "metrics.json"),
    "manifest": ("modell-manifest.json", "model-manifest.json"),
    "settings": ("einstellungen.json", "settings.json"),
    "lock": ("studio.lock", "studio.lock"),
    "documents": ("dokumente", "documents"),
    "chat_images": ("chatbilder", "chat-images"),
    "templates": ("vorlagen", "templates"),
    "characters": ("figuren.json", "characters.json"),
    "idle": ("leerlauf", "idle"),
    "knowledge": ("wissen", "knowledge"),
    "storyboards": ("storyboards", "storyboards"),
    "night_shift": ("nachtschicht", "night-shift"),
    "projects": ("projekte.json", "projects.json"),
    "system_prompt": ("grundanweisung.md", "system-prompt.md"),
    # Which base instructions came from a file (chat_context.py)
    "system_prompt_origin": ("system-prompt-origin.json", "system-prompt-origin.json"),
    "personas": ("personas.json", "personas.json"),
    "notes": ("notizen.json", "notes.json"),
    "skills": ("skills.json", "skills.json"),
    # How often each skill was used (skills_api.py)
    "skill_usage": ("skill-usage.json", "skill-usage.json"),
    # What the last import of a package changed, for "Undo" (pack.py)
    "pack_undo": ("pack-undo.json", "pack-undo.json"),
    # Model manager: accepted licenses, active chat model, verified files, paused downloads
    "model_state": ("modelle.json", "models.json"),
    # Local OpenAI-compatible API (local_api.py): on/off and the token (0600)
    "local_api": ("lokale-api.json", "local-api.json"),
    # Saved content of the workspace, mirrored from the browser (workspace_state.py)
    "workspace": ("arbeitsbereich.json", "workspace.json"),
    # Unfinished layers of the image editor (layers.py)
    "layers": ("ebenen", "layers"),
    "schedules": ("schedules.json", "schedules.json"),
    # Known files of the folders that schedules watch (schedule_files.py)
    "schedule_files": ("schedule-files.json", "schedule-files.json"),
    # Connected programs (connections.py) with their environment values (0600)
    "connections": ("connections.json", "connections.json"),
    # Shared folders of the knowledge (the index next to it can be built again)
    "knowledge_folders": ("wissen/ordner.json", "knowledge/ordner.json"),
    "adapters": ("local-adapters.json", "local-adapters.json"),
    "hub_models": ("hub-models.json", "hub-models.json"),
    "projects_trash": ("projekte-papierkorb.json", "projects-papierkorb.json"),
    "render_cache": ("render-cache-v1", "render-cache-v1"),
    # Finished films that no window has received yet (films.py)
    "films": ("finished-films", "finished-films"),
    "heat": ("waerme.json", "waerme.json"),
    # Drive of the own models folder (remember_models_drive)
    "models_drive": ("models-drive.json", "models-drive.json"),
    # Result of the last restore, shown until the person closes it (backup.py)
    "restored": ("wiederherstellung.json", "restore.json"),
    # Automatic backup: folder, rhythm and how the last ones went (backup_auto.py)
    "backup_auto": ("sicherung.json", "backup-auto.json"),
    # Own manners of answering (answer_manners.py)
    "manners": ("answer-manners.json", "answer-manners.json"),
    # Secret of this installation: its backups carry a proof made with it (backup.py)
    "backup_key": ("backup-key.json", "backup-key.json"),
    # Chats with an answer nobody has looked at yet (chat_shelf.py)
    "unseen": ("unseen.json", "unseen.json"),
    # What the last check for a new version found, and since when this version runs (update_check.py)
    "update_check": ("update-check.json", "update-check.json"),
    # Runs of the folder agent, and copies of the files it changed (folder_agent.py, agent_states.py)
    "agent": ("agent", "agent"),
}
# Files and folders inside media/ (medien/)
MEDIA_NAMES: dict[str, tuple[str, str]] = {
    "images": ("bilder", "images"),
    "previews": ("vorschau", "previews"),
    "trash": ("papierkorb", "trash"),
    "work": (".arbeit", ".work"),
    # Clips and films of the video area with their notes (videos.py)
    "videos": ("videos", "videos"),
}


class ConfigError(ValueError):
    """A setting that prevents the start. The text is one sentence for the person."""


# server/src/studio_server/config.py -> server/
SERVER_DIR = Path(__file__).resolve().parents[2]


def detect_layout(home: Path) -> str:
    """legacy if the German folders exist (daten/ or modelle/), else en.

    `STUDIO_LAYOUT=legacy|en` wins. Only reads, never creates or renames anything.
    """
    forced = (os.environ.get("STUDIO_LAYOUT") or "").strip().lower()
    if forced in LAYOUTS:
        return forced
    home = Path(home).expanduser()
    if (home / TOP_DIRS["data"][0]).is_dir() or (home / TOP_DIRS["models"][0]).is_dir():
        return LAYOUT_LEGACY
    return LAYOUT_EN


def _pick(names: tuple[str, str], layout: str) -> str:
    return names[0] if layout == LAYOUT_LEGACY else names[1]


def top_dir(home: Path, name: str, layout: str | None = None) -> Path:
    """Top-level folder ('data', 'media', 'models', 'engine') for this home and layout."""
    home = Path(home).expanduser()
    return home / _pick(TOP_DIRS[name], layout or detect_layout(home))


def engine_link_name(layout: str) -> str:
    return _pick(ENGINE_LINKS, layout)


@dataclass(frozen=True)
class Settings:
    home: Path
    model_dir: Path
    engine_bin: Path
    engine_models_dir: Path
    host: str
    port: int
    static_dir: Path
    llm_idle_minutes: float = DEFAULT_LLM_IDLE_MINUTES
    # Expected sha256 of the image engine; empty = do not check
    engine_sha256: str = ""
    # Image engine version (folder name under engine/); empty = built-in version
    engine_version: str = ""
    # False: version without release (check script not run yet) -> image jobs blocked
    engine_released: bool = True
    # "legacy" (daten/, medien/, modelle/) or "en" (data/, media/, models/); see detect_layout
    layout: str = LAYOUT_LEGACY
    models_root: Path | None = None

    # ---- generic path resolution ------------------------------------------------
    @property
    def is_legacy(self) -> bool:
        return self.layout == LAYOUT_LEGACY

    def top(self, name: str) -> Path:
        return self.home / _pick(TOP_DIRS[name], self.layout)

    def data_path(self, name: str) -> Path:
        """File or folder inside the data folder by logical name (see DATA_NAMES)."""
        return self.data_dir / _pick(DATA_NAMES[name], self.layout)

    def media_path(self, name: str) -> Path:
        """File or folder inside the media folder by logical name (see MEDIA_NAMES)."""
        return self.media_dir / _pick(MEDIA_NAMES[name], self.layout)

    def display_path(self, path: Path) -> str:
        """Path relative to STUDIO_HOME for messages (no user name)."""
        from .platform_support import relative_key

        rel = relative_key(path, self.home)
        return rel if rel is not None else str(path)

    # ---- top-level folders ----------------------------------------------------------
    @property
    def data_dir(self) -> Path:
        return self.top("data")

    @property
    def media_dir(self) -> Path:
        return self.top("media")

    @property
    def models_dir(self) -> Path:
        return self.models_root or self.top("models")

    @property
    def models_missing(self) -> bool:
        """The own models folder (STUDIO_MODELS_DIR) is on a drive that is not connected now.

        Asked again on every use, so Studio works on as soon as the drive is back.
        """
        return self.models_root is not None and _drive_missing(self.models_root, self.data_path("models_drive"))

    @property
    def engine_root(self) -> Path:
        return self.top("engine")

    @property
    def engine_link_name(self) -> str:
        """Name of the symlink to the active engine version ('aktuell' or 'current')."""
        return engine_link_name(self.layout)

    # ---- media ---------------------------------------------------------------------------
    @property
    def images_dir(self) -> Path:
        return self.media_path("images")

    @property
    def previews_dir(self) -> Path:
        return self.media_path("previews")

    @property
    def images_trash_dir(self) -> Path:
        return self.media_path("trash")

    @property
    def work_dir(self) -> Path:
        """Work folder of the image engine (same file system as images/)."""
        return self.media_path("work")

    # ---- data ------------------------------------------------------------------------------
    @property
    def chats_dir(self) -> Path:
        return self.data_path("chats")

    @property
    def chats_trash_dir(self) -> Path:
        return self.data_path("chats_trash")

    @property
    def jobs_file(self) -> Path:
        return self.data_path("jobs")

    @property
    def timing_file(self) -> Path:
        return self.data_path("timing")

    @property
    def logs_dir(self) -> Path:
        return self.data_path("logs")

    @property
    def broken_dir(self) -> Path:
        return self.data_path("broken")

    @property
    def metrics_file(self) -> Path:
        return self.data_path("metrics")

    @property
    def manifest_file(self) -> Path:
        """Manifest of the model files (size, modification time, sha256)."""
        return self.data_path("manifest")

    @property
    def settings_file(self) -> Path:
        return self.data_path("settings")

    @property
    def lock_file(self) -> Path:
        return self.data_path("lock")

    # ---- legacy (German) names, kept so existing callers keep working ------------------------
    @property
    def daten_dir(self) -> Path:
        return self.data_dir

    @property
    def medien_dir(self) -> Path:
        return self.media_dir

    @property
    def modelle_dir(self) -> Path:
        return self.models_dir

    @property
    def bilder_dir(self) -> Path:
        return self.images_dir

    @property
    def vorschau_dir(self) -> Path:
        return self.previews_dir

    @property
    def bilder_trash_dir(self) -> Path:
        return self.images_trash_dir

    @property
    def arbeit_dir(self) -> Path:
        return self.work_dir

    @property
    def defekt_dir(self) -> Path:
        return self.broken_dir

    def ensure_dirs(self) -> None:
        from .platform_support import create_private_folder

        for d in (self.data_dir, self.media_dir):
            create_private_folder(d)
        for d in (
            self.images_dir,
            self.images_trash_dir,
            self.previews_dir,
            self.chats_dir,
            self.chats_trash_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(mode=0o700, parents=True, exist_ok=True)


def _idle_minutes(raw: str | None) -> float:
    """STUDIO_LLM_IDLE_MINUTES: number >= 0 (0 = off), at most 7 days; unreadable -> default."""
    if raw is None or not raw.strip():
        return DEFAULT_LLM_IDLE_MINUTES
    try:
        value = float(raw.strip().replace(",", "."))
    except ValueError:
        return DEFAULT_LLM_IDLE_MINUTES
    if value != value or value in (float("inf"), float("-inf")):  # NaN/inf
        return DEFAULT_LLM_IDLE_MINUTES
    return clamp_idle_minutes(value)


def clamp_idle_minutes(value: float) -> float:
    return min(max(0.0, float(value)), MAX_LLM_IDLE_MINUTES)


def _engine_choice(engine_root: Path) -> dict:
    """Binary, version and checksum of the image engine (engine/<current link> or built-in)."""
    from .engine import ENGINE_SHA256, ENGINE_VERSION, resolve_engine

    explicit = os.environ.get("STUDIO_ENGINE_BIN")
    if explicit:
        return {
            "engine_bin": Path(explicit).expanduser(),
            "engine_version": ENGINE_VERSION,
            "engine_sha256": os.environ.get("STUDIO_ENGINE_SHA256", ENGINE_SHA256),
            "engine_released": True,
        }
    choice = resolve_engine(engine_root)
    sha = os.environ.get("STUDIO_ENGINE_SHA256")
    return {
        "engine_bin": choice.binary,
        "engine_version": choice.version,
        "engine_sha256": sha if sha is not None else (choice.sha256 or ""),
        "engine_released": choice.released or sha is not None,
    }


def default_home() -> Path:
    """STUDIO_HOME, else the default of this OS (platform_support.default_home).

    macOS: DEFAULT_HOME as always. Windows: %LOCALAPPDATA%\\CloudfreeStudio. Linux:
    DEFAULT_HOME if a 1.0 install lives there, else ~/.local/share/cloudfree-studio.
    """
    from .platform_support import default_home as _platform_home

    return _platform_home()


def models_location(home: Path, layout: str) -> Path:
    custom = os.environ.get("STUDIO_MODELS_DIR")
    if not custom:
        return top_dir(home, "models", layout)
    root = Path(custom).expanduser()
    if not root.is_absolute() or root.exists() and not root.is_dir():
        from .preferences import read_language

        lang = read_language(top_dir(home, "data", layout) / _pick(DATA_NAMES["settings"], layout))
        raise ConfigError(i18n.msg("config.models_dir", lang, path=custom))
    return root


def _drive_missing(root: Path, record: Path) -> bool:
    """`root` is not there, or it is only the empty folder its drive is mounted on otherwise.

    Models written into such a folder would fill the internal disk and disappear from view as
    soon as the drive is back.
    """
    from .platform_support import unmounted
    from .storage import read_json

    if not root.is_dir() or unmounted(root):
        return True
    known = read_json(record, {})
    if not isinstance(known, dict) or known.get("path") != str(root) or not known.get("mount"):
        return False
    return not os.path.ismount(known["mount"])


def remember_models_drive(settings: Settings) -> None:
    """Note on which drive the own models folder lives while the drive is there (_drive_missing)."""
    from .platform_support import mount_point
    from .storage import read_json, write_json

    if settings.models_root is None or settings.models_missing:
        return
    mount = mount_point(settings.models_root)
    note = {"path": str(settings.models_root),
            "mount": None if mount == mount_point(settings.home) else str(mount)}
    if read_json(settings.data_path("models_drive")) != note:
        write_json(settings.data_path("models_drive"), note)


def load_settings(**overrides) -> Settings:
    home = Path(overrides.get("home") or default_home()).expanduser()
    layout = overrides.get("layout") or detect_layout(home)
    if layout not in LAYOUTS:
        raise ValueError(f"Unknown layout {layout!r} (expected legacy or en)")
    models = models_location(home, layout)
    model_dir = Path(os.environ.get("STUDIO_MODEL_DIR", str(models / DEFAULT_MODEL_FOLDER))).expanduser()
    values = dict(
        home=home,
        layout=layout,
        model_dir=model_dir,
        models_root=models if os.environ.get("STUDIO_MODELS_DIR") else None,
        **_engine_choice(home / _pick(TOP_DIRS["engine"], layout)),
        engine_models_dir=Path(
            os.environ.get("STUDIO_ENGINE_MODELS", str(models / ENGINE_MODELS_SUBDIR))
        ).expanduser(),
        # Loopback only; other values are rejected at start (security.check_bind_host)
        host=os.environ.get("STUDIO_HOST", "127.0.0.1"),
        port=int(os.environ.get("STUDIO_PORT", "8790")),
        static_dir=Path(
            os.environ.get("STUDIO_STATIC_DIR", str(SERVER_DIR / "static"))
        ).expanduser(),
        llm_idle_minutes=_idle_minutes(os.environ.get("STUDIO_LLM_IDLE_MINUTES")),
    )
    values.update(overrides)
    return Settings(**values)


def _shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def main(argv: list[str] | None = None) -> int:
    """`python -m studio_server.config --shell|--json`: resolved paths for scripts.

    `--shell`: KEY='value' lines for eval in sh/bash (setup.sh, start.sh).
    `--json`: the same keys as one JSON object (setup.ps1, start.ps1, desktop shell).
    """
    import argparse
    import json

    parser = argparse.ArgumentParser(prog="studio_server.config", description="Show the resolved Cloudfree Studio paths.")
    parser.add_argument("--shell", action="store_true", help="print KEY='value' lines for eval in a shell")
    parser.add_argument("--json", action="store_true", help="print the values as one JSON object")
    args = parser.parse_args(argv)
    home = default_home()
    layout = detect_layout(home)
    try:
        models = models_location(home, layout)
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    values = {
        "STUDIO_HOME": str(home),
        "STUDIO_LAYOUT": layout,
        "STUDIO_DATA_DIR": str(top_dir(home, "data", layout)),
        "STUDIO_MEDIA_DIR": str(top_dir(home, "media", layout)),
        "STUDIO_MODELS_DIR": str(models),
        "STUDIO_ENGINE_ROOT": str(top_dir(home, "engine", layout)),
        "STUDIO_ENGINE_LINK": engine_link_name(layout),
    }
    if args.json:
        print(json.dumps(values, ensure_ascii=True))
        return 0
    for key, value in values.items():
        print(f"{key}={_shell_quote(value)}" if args.shell else f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
