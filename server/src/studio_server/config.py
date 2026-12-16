"""Einstellungen und Pfade. Alles ist über Umgebungsvariablen überschreibbar."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MODEL_NAME = "Qwen3.6 35B-A3B"
DEFAULT_MODEL_FOLDER = "Qwen3.6-35B-A3B-4bit"
DEFAULT_ENGINE_BIN = "engine/v26.1128.0/draw-things-cli"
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
    def code_file(self) -> Path:
        return self.daten_dir / "zugangscode.txt"

    @property
    def session_key_file(self) -> Path:
        return self.daten_dir / "sitzungsschluessel.txt"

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


def load_settings(**overrides) -> Settings:
    home = Path(overrides.get("home") or os.environ.get("STUDIO_HOME", "~/Projekte/studio")).expanduser()
    model_dir = Path(
        os.environ.get("STUDIO_MODEL_DIR", str(home / "modelle" / DEFAULT_MODEL_FOLDER))
    ).expanduser()
    values = dict(
        home=home,
        model_dir=model_dir,
        engine_bin=Path(
            os.environ.get("STUDIO_ENGINE_BIN", str(home / DEFAULT_ENGINE_BIN))
        ).expanduser(),
        engine_models_dir=Path(
            os.environ.get("STUDIO_ENGINE_MODELS", str(home / DEFAULT_ENGINE_MODELS))
        ).expanduser(),
        host=os.environ.get("STUDIO_HOST", "0.0.0.0"),
        port=int(os.environ.get("STUDIO_PORT", "8790")),
        static_dir=Path(
            os.environ.get("STUDIO_STATIC_DIR", str(SERVER_DIR / "static"))
        ).expanduser(),
        llm_idle_minutes=_idle_minutes(os.environ.get("STUDIO_LLM_IDLE_MINUTES")),
    )
    values.update(overrides)
    return Settings(**values)
