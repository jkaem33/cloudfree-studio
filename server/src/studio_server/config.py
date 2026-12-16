"""Einstellungen und Pfade. Alles ist über Umgebungsvariablen überschreibbar."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MODEL_NAME = "Qwen3.6 35B-A3B"
DEFAULT_MODEL_FOLDER = "Qwen3.6-35B-A3B-4bit"
# Bild-Engine: engine/aktuell -> engine/<version>/draw-things-cli (Version nur in engine.py)
DEFAULT_ENGINE_ROOT = "engine"
DEFAULT_ENGINE_MODELS = "modelle/drawthings"
# Textmodell nach so vielen Minuten ohne Nutzung entladen (0 = nie automatisch)
DEFAULT_LLM_IDLE_MINUTES = 15.0
# Obergrenze für STUDIO_LLM_IDLE_MINUTES (7 Tage); größere Werte würden die Zeitrechnung sprengen
MAX_LLM_IDLE_MINUTES = 7 * 24 * 60.0

# server/src/studio_server/config.py -> server/
SERVER_DIR = Path(__file__).resolve().parents[2]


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
    # Erwartete sha256 der Bild-Engine; leer = nicht prüfen
    engine_sha256: str = ""
    # Version der Bild-Engine (Ordnername unter engine/); leer = eingebaute Fassung
    engine_version: str = ""
    # False: Version ohne Freigabe (Prüfskript noch nicht gelaufen) -> Bildaufträge gesperrt
    engine_released: bool = True

    @property
    def medien_dir(self) -> Path:
        return self.home / "medien"

    @property
    def bilder_dir(self) -> Path:
        return self.medien_dir / "bilder"

    @property
    def vorschau_dir(self) -> Path:
        return self.medien_dir / "vorschau"

    @property
    def bilder_trash_dir(self) -> Path:
        return self.medien_dir / "papierkorb"

    @property
    def arbeit_dir(self) -> Path:
        """Arbeitsordner der Bild-Engine (gleiches Dateisystem wie bilder/)."""
        return self.medien_dir / ".arbeit"

    @property
    def daten_dir(self) -> Path:
        return self.home / "daten"

    @property
    def chats_dir(self) -> Path:
        return self.daten_dir / "chats"

    @property
    def chats_trash_dir(self) -> Path:
        return self.chats_dir / "papierkorb"

    @property
    def jobs_file(self) -> Path:
        return self.daten_dir / "jobs.json"

    @property
    def timing_file(self) -> Path:
        return self.daten_dir / "timing.json"

    @property
    def modelle_dir(self) -> Path:
        return self.home / "modelle"

    @property
    def engine_root(self) -> Path:
        return self.home / DEFAULT_ENGINE_ROOT

    @property
    def logs_dir(self) -> Path:
        return self.daten_dir / "logs"

    @property
    def defekt_dir(self) -> Path:
        return self.daten_dir / "defekt"

    @property
    def metrics_file(self) -> Path:
        return self.daten_dir / "messwerte.json"

    @property
    def manifest_file(self) -> Path:
        """Manifest der Modelldateien (Größe, Änderungszeit, sha256)."""
        return self.daten_dir / "modell-manifest.json"

    def ensure_dirs(self) -> None:
        for d in (
            self.bilder_dir,
            self.bilder_trash_dir,
            self.vorschau_dir,
            self.daten_dir,
            self.chats_dir,
            self.chats_trash_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        self.arbeit_dir.mkdir(mode=0o700, parents=True, exist_ok=True)


def _idle_minutes(raw: str | None) -> float:
    """STUDIO_LLM_IDLE_MINUTES: Zahl >= 0 (0 = aus), höchstens 7 Tage; Unlesbares fällt auf den Standard zurück."""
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


def _engine_choice(home: Path) -> dict:
    """Programm, Version und Prüfsumme der Bild-Engine (engine/aktuell oder eingebaut)."""
    from .engine import ENGINE_SHA256, ENGINE_VERSION, resolve_engine

    explicit = os.environ.get("STUDIO_ENGINE_BIN")
    if explicit:
        return {
            "engine_bin": Path(explicit).expanduser(),
            "engine_version": ENGINE_VERSION,
            "engine_sha256": os.environ.get("STUDIO_ENGINE_SHA256", ENGINE_SHA256),
            "engine_released": True,
        }
    choice = resolve_engine(home / DEFAULT_ENGINE_ROOT)
    sha = os.environ.get("STUDIO_ENGINE_SHA256")
    return {
        "engine_bin": choice.binary,
        "engine_version": choice.version,
        "engine_sha256": sha if sha is not None else (choice.sha256 or ""),
        "engine_released": choice.released or sha is not None,
    }


def load_settings(**overrides) -> Settings:
    home = Path(overrides.get("home") or os.environ.get("STUDIO_HOME", "~/Projekte/studio")).expanduser()
    model_dir = Path(
        os.environ.get("STUDIO_MODEL_DIR", str(home / "modelle" / DEFAULT_MODEL_FOLDER))
    ).expanduser()
    values = dict(
        home=home,
        model_dir=model_dir,
        **_engine_choice(home),
        engine_models_dir=Path(
            os.environ.get("STUDIO_ENGINE_MODELS", str(home / DEFAULT_ENGINE_MODELS))
        ).expanduser(),
        # Nur Loopback; andere Werte lehnt der Start ab (security.check_bind_host)
        host=os.environ.get("STUDIO_HOST", "127.0.0.1"),
        port=int(os.environ.get("STUDIO_PORT", "8790")),
        static_dir=Path(
            os.environ.get("STUDIO_STATIC_DIR", str(SERVER_DIR / "static"))
        ).expanduser(),
        llm_idle_minutes=_idle_minutes(os.environ.get("STUDIO_LLM_IDLE_MINUTES")),
    )
    values.update(overrides)
    return Settings(**values)
