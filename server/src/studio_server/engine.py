"""Die Bild-Engine: eine kleine Schnittstelle und die Draw Things Engine.

Studio hat genau eine Bild-Engine, `DrawThingsEngine` (id `drawthings`): das
quelloffene `draw-things-cli` mit den konvertierten .ckpt-Dateien. Sie läuft pro
Bildauftrag als eigener Prozess; ist er beendet, gibt das Betriebssystem den
gesamten Speicher des Bildmodells frei (Speicherregel: nie gleichzeitig mit dem
Textmodell).

Die Schnittstelle (`ImageEngine`) besteht aus: Bereitschaft prüfen (`check`),
Befehl bauen (`build_command`), Fortschritt lesen (`new_progress` -> `update`),
Lauf mit Abbruch (`generate`, SIGTERM an die Prozessgruppe, nach 5 s SIGKILL)
und Ergebnisprüfung (`output_path`, `_finalize_png`). Gemeinsam sind außerdem
private Prompt-Dateien (0600), der Arbeitsordner je Lauf (0700, wird gelöscht),
die PID-Datei für verwaiste Prozesse und die Ablehnung von grauem Rauschen
und einfarbigen Flächen (z. B. Schwarz aus NaN, `is_blank`).

Regeln der Draw Things Engine (Datenschutz und Gleichheit mit den gemessenen
Referenzbildern):

- Immer `--local --offline --no-download-missing` und `--models-dir`: kein
  Cloud-Rechnen, kein Netz, keine Downloads.
- Prompt und Negativ-Prompt gehen über private Dateien (0600), nie über die
  Kommandozeile (ein Prompt, der mit "-" beginnt, ließe sich sonst nicht parsen).
- Die Voreinstellungen werden vollständig per `--config-json` gesetzt. Sampler
  und Seed-Modus sind dort Zahlen (Enum-Index aus config.fbs): DDIM Trailing = 16,
  Scale Alike = 2. Ein String würde mit "Failed to parse configuration" enden.
- Das Programm schreibt die PNG erst ganz am Ende. Abbrechen (SIGTERM an die
  Prozessgruppe) hinterlässt also keine halbe Datei.
- Kann das Programm die Gewichte nicht lesen, rechnet es trotzdem und liefert
  mit Exit 0 graues Rauschen. Darum werden die Modelldateien vor jedem Lauf
  geprüft und das Ergebnis danach auf ein solches Rauschbild untersucht.

Geprüft gegen die Fassung in `ENGINE_VERSION`/`ENGINE_SHA256`; neue Versionen
prüft `enginepruefung` (Seed 42 gegen Referenzbilder), bevor `engine/aktuell` umzieht.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("studio.engine")

# Allgemeiner Name in Meldungen der Oberfläche ("Bild-Engine nicht bereit – …")
ENGINE_LABEL = "Bild-Engine"
# Die eingebaute, geprüfte Fassung: Version und Prüfsumme stehen nur hier.
# Neue Versionen kommen als Ordner engine/<version>/ dazu; welche gilt, sagt der
# Symlink engine/aktuell (siehe `resolve_engine` und `enginepruefung`).
ENGINE_VERSION = "v26.1128.0"
ENGINE_SHA256 = "6e29cdde08ccd07d29b429caf09d5178a5b3d4db30253a680c74ba95f76cc2b3"
ENGINE_BINARY_NAME = "draw-things-cli"
ENGINE_CURRENT_LINK = "aktuell"
ENGINE_RELEASES_FILE = "freigaben.json"

# Diese Optionen schicken Rechenarbeit oder Daten ins Netz. Sie dürfen nie im
# Befehl landen (geprüft vor jedem Start, egal welcher Befehl gebaut wurde).
FORBIDDEN_ARG_PREFIXES = ("--remote", "--cloud", "--api-key", "--download-missing", "--estimate")
REQUIRED_OFFLINE_ARGS = ("--local", "--offline", "--no-download-missing")

DRAWTHINGS_ID = "drawthings"
DRAWTHINGS_LABEL = "Draw Things Engine"

TEXT_ENCODER = "qwen_3_vl_8b_instruct_i8x.ckpt"
AUTOENCODER = "qwen_image_2.1_vae_f16.ckpt"
TURBO_MODEL = "qwen_image_2.1_turbo_i8x.ckpt"
BASE_MODEL = "qwen_image_2.1_i8x.ckpt"

# Erwartete Dateigrößen (Bytes). Kleiner = unvollständig (z. B. noch beim Kopieren).
MODEL_SIZES: dict[str, int] = {
    TURBO_MODEL: 7_174_447_104,
    BASE_MODEL: 7_174_447_104,
    TEXT_ENCODER: 8_778_221_824,
    AUTOENCODER: 662_470_656,
}
REQUIRED_MODELS = [TURBO_MODEL, BASE_MODEL, TEXT_ENCODER, AUTOENCODER]
SQLITE_MAGIC = b"SQLite format 3\x00"

# Voreinstellungen der Draw Things Engine.
PRESETS: dict[str, dict[str, Any]] = {
    "entwurf": {
        "label": "Entwurf",
        "model": TURBO_MODEL,
        "model_name": "Qwen Image 2.1 Turbo",
        "steps": 8,
        "shift": 6.5,
        "resolution_dependent_shift": False,
        # gemessen 16.12.2026, 1216x896: 40,9–47,2 s warm, 54,3 s nach Last
        "measured_seconds": 45.0,
    },
    "final": {
        "label": "Final",
        "model": BASE_MODEL,
        "model_name": "Qwen Image 2.1",
        "steps": 40,
        "shift": 1.0,
        "resolution_dependent_shift": True,
        # gemessen 16.12.2026, 1216x896: 256,9–257,7 s (Dauerleistung, lüfterloses Air)
        "measured_seconds": 257.0,
    },
}

# Messgröße der Startwerte
REFERENCE_PIXELS = 1216 * 896

SIZES: dict[str, tuple[int, int]] = {
    "quer": (1216, 896),
    "hoch": (896, 1216),
    "quadrat": (1024, 1024),
    "breit": (1344, 768),
    "story": (768, 1344),
    # Weitere Formate (16.12.2026): alle Vielfache von 64, rund 1–1,2 Megapixel
    "vier-fuenf": (960, 1216),  # 4:5 (0,79)
    "drei-zwei": (1344, 896),  # 3:2
    "zwei-drei": (896, 1344),  # 2:3
    "kino": (1664, 704),  # 21:9 (2,36)
    "iphone": (704, 1536),  # iPhone-Hintergrund (19,5:9)
}
ALLOWED_SIZES = set(SIZES.values())

# ---- Bild zu Bild (Labor 16.12.2026, LABOR.md b, e, f, g) ---------------------------
# Final als Verfeinerung des Entwurfs: Basismodell, Entwurf als --image in gleicher
# Größe. Stärke 0,55 mit 24 Schritten (die CLI rechnet davon nur ~10) dauert ~70 s
# statt ~257 s; Komposition und Schrift bleiben. Der Regler reicht von 0,35 bis 0,75.
REFINE_STRENGTH = 0.55
REFINE_STRENGTH_MIN = 0.35
REFINE_STRENGTH_MAX = 0.75
REFINE_STEPS = 24
# Bearbeiten per Anweisung und Retusche: Turbo, Stärke 1,0, gleiche Größe (~70 s)
EDIT_STRENGTH = 1.0
# Eigenes Foto als Ausgangsbild: Stärke-Regler (1,0 = Qwen nimmt das Foto als Vorlage
# und folgt dem Prompt; darunter bleibt mehr vom Foto, mit Turbo ab ~0,7 kaum Wirkung)
VORLAGE_STRENGTH = 0.8
VORLAGE_STRENGTH_MIN = 0.3
VORLAGE_STRENGTH_MAX = 1.0
# Hochskalieren eines fertigen Bildes: --image mit Stärke 0 plus Upscaler, ohne Sampling
UPSCALERS: dict[int, str] = {2: "realesrgan_x2plus_f16.ckpt", 4: "realesrgan_x4plus_f16.ckpt"}
# Richtwerte bei 1216x896 für Läufe mit Eingabebild (gemessen im Labor, siehe LABOR.md)
RUN_KIND_SECONDS: dict[str, float] = {
    "final-verfeinern": 71.0,  # Stärke 0,55, 24 Schritte (gemessen 69,5 s)
    "entwurf-bild": 70.0,  # Turbo mit Eingabebild, Stärke 1,0 (gemessen 68,5–70,9 s)
    "hochskalieren-x2": 15.0,  # ESRGAN x2 eines fertigen Bildes (gemessen 15,0 s)
    "hochskalieren-x4": 25.0,  # x4: nicht gemessen, geschätzt
}

GUIDANCE_SCALE = 1.0
SAMPLER_NAME = "DDIM Trailing"
SAMPLER_DDIM_TRAILING = 16
SEED_MODE_NAME = "Scale Alike"
SEED_MODE_SCALE_ALIKE = 2

# VAE-Dekodierung nach dem letzten Schritt (gemessen ~7 s bei 1216x896)
DECODE_SECONDS = 7.0

# Für die Auflösung der Modelle ohne Netz: Einträge für custom.json im Modellordner.
# Ohne sie findet die Engine Qwen Image 2.1 offline nur über einen Katalog-Cache.
CUSTOM_MODELS: list[dict[str, Any]] = [
    {
        "name": "Qwen Image 2.1 Turbo (8-bit S)",
        "version": "qwen_image_2.1",
        "autoencoder": AUTOENCODER,
        "prefix": "",
        "modifier": "kontext",
        "default_scale": 24,
        "hires_fix_scale": 40,
        "file": TURBO_MODEL,
        "upcast_attention": False,
        "text_encoder": TEXT_ENCODER,
        "high_precision_autoencoder": True,
        "objective": {"u": {"condition_scale": 1000}},
        "noise_discretization": {"rf": {"_0": {"sigma_min": 0, "sigma_max": 1, "condition_scale": 1000}}},
        "hugging_face_link": "Qwen/Qwen-Image-2.1-Turbo",
    },
    {
        "name": "Qwen Image 2.1 (8-bit S)",
        "version": "qwen_image_2.1",
        "autoencoder": AUTOENCODER,
        "prefix": "",
        "modifier": "kontext",
        "default_scale": 24,
        "hires_fix_scale": 40,
        "file": BASE_MODEL,
        "upcast_attention": False,
        "text_encoder": TEXT_ENCODER,
        "high_precision_autoencoder": True,
        "objective": {"u": {"condition_scale": 1000}},
        "noise_discretization": {
            "rf": {"_0": {"sigma_min": 0, "sigma_max": 1, "condition_scale": 1000, "shift_terminal": 0.02}}
        },
        "hugging_face_link": "Qwen/Qwen-Image-2.1",
    },
]

# Diesen Ordner kann die (ad hoc signierte) Engine nicht lesen; sie liefert dann Rauschen.
FORBIDDEN_MODELS_DIR_PART = "Library/Containers/com.liuliu.draw-things"

ANSI_RE = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")
SAMPLING_RE = re.compile(r"Sampling\.\.\.\s*(\d+)\s*/\s*(\d+)")
TOTAL_RE = re.compile(r"Total generation time[^:]*:\s*([\d.]+)\s*(ms|s)\b")
WROTE_RE = re.compile(r"^Wrote:\s*(.+?)\s*$")
UUID_RE = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")

MAX_LINE_BYTES = 64 * 1024
STDERR_TAIL_LINES = 40
TERMINATE_GRACE_SECONDS = 5.0
DEFAULT_TIMEOUT_SECONDS = 30 * 60

# Restzeit: mittlere Dauer der letzten Schritte. Das lüfterlose Air wird unter
# Last langsamer (gemessen 4 -> 7 s pro Schritt), der Anfang wäre zu optimistisch.
RATE_WINDOW_STEPS = 5

# Wärmemodell für die Restzeit (LABOR.md l): Das Air drosselt nach ~60 s Volllast.
# r(t) = r0 · (1 + (F − 1) · clamp((t − 30 s) / 90 s, 0, 1)); r0 = Mittel der ersten
# 3 Schritte, t = Zeit seit Schritt 1. F (Dauerleistung / kühler Start) lernt Studio aus
# langen Läufen (timing.Waerme), Startwert 1,8 aus dem Labor.
THERMAL_RAMP_START = 30.0
THERMAL_RAMP_SECONDS = 90.0
THERMAL_FACTOR = 1.8
THERMAL_FIRST_STEPS = 3
# Ab diesem Verhältnis (letzte Schritte / erste Schritte) heißt der Chip „warm“
WARM_RATIO = 1.25

# Nur diese Umgebungsvariablen erbt der Engine-Prozess (kein DRAWTHINGS_API_KEY o. Ä.).
ENV_KEEP = ("HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "__CF_USER_TEXT_ENCODING")
SAFE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

PHASE_WAITING = "wartet"
PHASE_LOADING = "laedt_modell"
PHASE_SAMPLING = "rechnet"
PHASE_SAVING = "speichert"

NOT_READY = f"{ENGINE_LABEL} nicht bereit – "


# ---- Fehler -----------------------------------------------------------------
class EngineError(Exception):
    """Der Lauf ist fehlgeschlagen (Auftrag -> fehler)."""


class EngineUnavailable(EngineError):
    """Engine oder Modelle fehlen (Auftrag wartet und wird später erneut versucht)."""


class EngineCancelled(EngineError):
    """Der Lauf wurde auf Wunsch abgebrochen."""


# ---- Voreinstellungen und Aufruf (Draw Things) --------------------------------
def preset_config(
    preset: str,
    *,
    steps: int | None = None,
    upscaler: str | None = None,
    upscale_factor: int | None = None,
) -> dict[str, Any]:
    """Vollständige Überschreibung für `--config-json` (JSGenerationConfiguration).

    `steps` überschreibt die Schrittzahl (Final als Verfeinerung: 24). `upscaler`
    mit `upscale_factor` hängt einen ESRGAN-Hochskalierer an (Datei im Modellordner).
    """
    p = PRESETS[preset]
    config = {
        "steps": int(steps if steps is not None else p["steps"]),
        "guidanceScale": GUIDANCE_SCALE,
        "sampler": SAMPLER_DDIM_TRAILING,
        "shift": p["shift"],
        "resolutionDependentShift": p["resolution_dependent_shift"],
        "seedMode": SEED_MODE_SCALE_ALIKE,
        "strength": 1,
        "batchCount": 1,
        "batchSize": 1,
        "hiresFix": False,
        "upscaler": "",
        "refinerModel": "",
        "faceRestoration": "",
        "loras": [],
        "controls": [],
        "tiledDiffusion": False,
        "tiledDecoding": False,
        "teaCache": False,
        "cfgZeroStar": False,
        "sharpness": 0,
        "clipSkip": 1,
        "stochasticSamplingGamma": 0.3,
        "causalInference": 0,
        "expandPromptToJson": False,
        "compressionArtifacts": "disabled",
        "colorCalibration": "none",
        "usesSolAttention": False,
    }
    if upscaler:
        config["upscaler"] = upscaler
        config["upscalerScaleFactor"] = int(upscale_factor or 2)
    return config


@dataclass
class RunOptions:
    """Zusätze für einen Lauf mit Eingabebildern (alles optional).

    - `images`: Pfade für `--image`. Das erste ist die Arbeitsfläche, wenn es genau
      die Ausgabegröße hat; weitere (oder eines in anderem Seitenverhältnis) wirken
      als Referenz.
    - `strength`: `--strength` (nur mit Eingabebild). 1,0 = Bearbeiten/Füllen,
      0,55 = Verfeinern, 0 = nur Hochskalieren.
    - `steps`: Schrittzahl statt der Voreinstellung (die CLI rechnet bei Stärke < 1
      nur einen Teil davon; der Fortschritt liest N aus „Sampling... k / N“).
    - `model`: anderes Modell als die Voreinstellung.
    - `upscaler`/`upscale_factor`: ESRGAN; die Ausgabe ist dann `upscale_factor`-mal so groß.
    """

    images: list[Path] = field(default_factory=list)
    strength: float | None = None
    steps: int | None = None
    model: str | None = None
    upscaler: str | None = None
    upscale_factor: int = 1

    def output_size(self, width: int, height: int) -> tuple[int, int]:
        f = self.upscale_factor if self.upscaler else 1
        return width * f, height * f


def build_argv(
    *,
    binary: Path,
    models_dir: Path,
    preset: str,
    width: int,
    height: int,
    seed: int,
    prompt_file: Path,
    negative_prompt_file: Path | None,
    output: Path,
    options: RunOptions | None = None,
) -> list[str]:
    p = PRESETS[preset]
    opts = options or RunOptions()
    argv = [
        str(binary),
        "generate",
        "--local",
        "--offline",
        "--no-download-missing",
        "--models-dir",
        str(models_dir),
        "--model",
        opts.model or p["model"],
        "--prompt-file",
        str(prompt_file),
    ]
    # Immer setzen (auch leer), damit kein empfohlener Negativ-Prompt greift.
    if negative_prompt_file is not None:
        argv += ["--negative-prompt-file", str(negative_prompt_file)]
    else:
        argv += ["--negative-prompt", ""]
    config = preset_config(preset, steps=opts.steps, upscaler=opts.upscaler, upscale_factor=opts.upscale_factor)
    argv += [
        "--config-json",
        json.dumps(config, separators=(",", ":")),
        "--width",
        str(int(width)),
        "--height",
        str(int(height)),
        "--seed",
        str(int(seed) & 0xFFFFFFFF),
    ]
    for image in opts.images:
        argv += ["--image", str(image)]
    if opts.images:
        strength = 1.0 if opts.strength is None else float(opts.strength)
        argv += ["--strength", f"{min(1.0, max(0.0, strength)):.2f}"]
    argv += ["-o", str(output)]
    return argv


def offline_violation(argv: list[str]) -> str | None:
    """Grund, warum dieser Befehl nicht offline ist, sonst None."""
    for arg in argv[1:]:
        flag = arg.split("=", 1)[0]
        if flag.startswith(FORBIDDEN_ARG_PREFIXES):
            return f"Unerlaubte Option {flag}"
    missing = [a for a in REQUIRED_OFFLINE_ARGS if a not in argv]
    if missing:
        return "Fehlende Option " + ", ".join(missing)
    return None


def decode_seconds(width: int, height: int, reference: float = DECODE_SECONDS) -> float:
    return reference * (width * height) / REFERENCE_PIXELS


# ---- Ausgabe lesen -------------------------------------------------------------
class LineSplitter:
    """Zerlegt den Ausgabestrom in Zeilen (\\n oder \\r), ohne ANSI-Steuercodes.

    Unvollständige Zeilen bleiben bis zum nächsten Stück im Puffer, damit auch
    ein geteiltes UTF-8-Zeichen oder eine geteilte Escape-Sequenz heil bleibt.
    """

    def __init__(self) -> None:
        self._buf = b""

    def feed(self, data: bytes) -> list[str]:
        self._buf += data
        parts = re.split(rb"[\r\n]", self._buf)
        self._buf = parts.pop()
        if len(self._buf) > MAX_LINE_BYTES:
            self._buf = self._buf[-MAX_LINE_BYTES:]
        return [line for line in (self._clean(p) for p in parts) if line]

    def flush(self) -> list[str]:
        rest, self._buf = self._buf, b""
        line = self._clean(rest)
        return [line] if line else []

    @staticmethod
    def _clean(raw: bytes) -> str:
        return ANSI_RE.sub(b"", raw).decode("utf-8", errors="replace").strip()


@dataclass
class EngineProgress:
    """Echter Fortschritt eines Laufs, aus den Zeilen der Engine gelesen.

    `step` ist der Schritt, der gerade gerechnet wird; `step - 1` Schritte sind
    fertig. Die Draw Things Engine meldet "Sampling... k / N", wenn Schritt k
    beginnt.
    """

    steps: int
    width: int
    height: int
    started: float
    phase: str = PHASE_LOADING
    step: int | None = None
    sampling_started: float | None = None
    step_started: float | None = None
    finishing_started: float | None = None
    wrote: str | None = None
    total_seconds: float | None = None
    lines: int = 0
    # Dauer der VAE-Dekodierung bei 1216x896 (je Engine gemessen)
    decode_reference: float = DECODE_SECONDS
    # Beginn je Schritt (Schritt -> Zeitpunkt), für die Restzeit aus den letzten Schritten
    step_marks: dict[int, float] = field(default_factory=dict)

    def update(self, line: str, now: float) -> bool:
        """Eine bereinigte Zeile verarbeiten. True, wenn sich etwas geändert hat."""
        self.lines += 1
        m = SAMPLING_RE.search(line)
        if m:
            k, n = int(m.group(1)), int(m.group(2))
            if n > 0:
                self.steps = n
            return self._enter_step(k, now)
        if line.startswith("Finishing") or line.startswith("Generated"):
            return self._enter_saving(now)
        if line.startswith("Starting") or line.startswith("Processing"):
            if self.phase != PHASE_LOADING:
                self.phase = PHASE_LOADING
                return True
            return False
        m = WROTE_RE.match(line)
        if m:
            self.wrote = m.group(1)
            return True
        m = TOTAL_RE.search(line)
        if m:
            value = float(m.group(1))
            self.total_seconds = value / 1000 if m.group(2) == "ms" else value
            return True
        return False

    def _enter_step(self, k: int, now: float) -> bool:
        """Schritt k beginnt (k-1 sind fertig)."""
        k = max(1, min(k, self.steps))
        if self.phase == PHASE_SAMPLING and self.step == k:
            return False
        if self.phase == PHASE_SAVING:
            return False
        if self.sampling_started is None or k == 1:
            self.sampling_started = now
            self.step_marks = {}
        self.phase = PHASE_SAMPLING
        self.step = k
        self.step_started = now
        self.step_marks[k] = now
        return True

    def _enter_saving(self, now: float) -> bool:
        if self.phase != PHASE_SAVING:
            self.phase = PHASE_SAVING
            self.step = self.steps
            self.finishing_started = now
            return True
        return False

    @property
    def sampling_seen(self) -> bool:
        return self.sampling_started is not None

    @property
    def done_steps(self) -> int:
        if self.phase == PHASE_SAVING:
            return self.steps
        if self.phase == PHASE_SAMPLING and self.step:
            return self.step - 1
        return 0

    def progress(self) -> float:
        if self.phase == PHASE_SAVING:
            return 0.99
        if not self.steps:
            return 0.0
        return round(min(0.99, self.done_steps / self.steps), 4)

    def step_rate(self) -> float | None:
        """Sekunden pro Schritt, sobald mindestens 2 Schritte fertig sind.

        Mittel über die letzten RATE_WINDOW_STEPS fertigen Schritte: Wird der
        Chip unter Last langsamer, zieht die Restzeit mit.
        """
        done = self.done_steps if self.phase == PHASE_SAMPLING else 0
        if done < 2 or self.step is None or self.step_started is None:
            return None
        k = self.step
        j = max(1, k - RATE_WINDOW_STEPS)
        start = self.step_marks.get(j)
        if start is None:  # Zwischenstand fehlt (Zeilen zusammengefasst): ab Beginn
            j, start = 1, self.sampling_started
        if start is None or k <= j:
            return None
        elapsed = self.step_started - start
        if elapsed <= 0:
            return None
        return elapsed / (k - j)

    def first_rate(self) -> float | None:
        """r0: mittlere Dauer der ersten 3 Schritte (kühler Chip), sobald Schritt 4 begonnen hat."""
        if self.sampling_started is None:
            return None
        end = self.step_marks.get(THERMAL_FIRST_STEPS + 1)
        start = self.step_marks.get(1, self.sampling_started)
        if end is None or end <= start:
            return None
        return (end - start) / THERMAL_FIRST_STEPS

    def final_rate(self) -> float | None:
        """Mittlere Dauer der letzten 5 Schritte eines fertigen Laufs (Dauerleistung)."""
        end = self.finishing_started
        if end is None or self.steps <= RATE_WINDOW_STEPS:
            return None
        start = self.step_marks.get(self.steps - RATE_WINDOW_STEPS + 1)
        if start is None or end <= start:
            return None
        return (end - start) / RATE_WINDOW_STEPS

    @property
    def sampling_seconds(self) -> float | None:
        if self.sampling_started is None or self.finishing_started is None:
            return None
        return max(0.0, self.finishing_started - self.sampling_started)

    def chip_warm(self) -> bool:
        """Werden die Schritte spürbar langsamer als am Anfang (Drosselung)?"""
        rate, r0 = self.step_rate(), self.first_rate()
        return rate is not None and r0 is not None and rate >= WARM_RATIO * r0

    def thermal_left(self, now: float, factor: float) -> float | None:
        """Sekunden bis zum letzten Schritt nach dem Wärmemodell (ohne Dekodieren), sonst None."""
        r0 = self.first_rate()
        if r0 is None or self.sampling_started is None or self.step_started is None:
            return None
        factor = max(1.0, factor)
        t = self.step_started - self.sampling_started  # Beginn des laufenden Schritts
        total = 0.0
        for _ in range(max(0, self.steps - self.done_steps)):
            ramp = min(1.0, max(0.0, (t - THERMAL_RAMP_START) / THERMAL_RAMP_SECONDS))
            r = r0 * (1 + (factor - 1) * ramp)
            total += r
            t += r
        return max(0.0, total - (now - self.step_started))

    def remaining(self, now: float, expected_total: float, thermal_factor: float | None = None) -> float:
        decode = decode_seconds(self.width, self.height, self.decode_reference)
        if self.phase == PHASE_SAVING:
            since = now - (self.finishing_started or now)
            return max(0.0, decode - since)
        from_expected = max(0.0, expected_total - (now - self.started))
        rate = self.step_rate()
        if rate is not None and self.step_started is not None:
            left = max(0.0, (self.steps - self.done_steps) * rate - (now - self.step_started)) + decode
            if thermal_factor is not None:
                # Wärmemodell (LABOR.md l): angezeigt wird max(Modell, letzte 5 Schritte).
                # Lieber leicht zu pessimistisch als ein „Fertig gegen …“, das nicht hält.
                model = self.thermal_left(now, thermal_factor)
                if model is not None:
                    return max(left, model + decode)
            if expected_total > 0 and self.steps:
                # Die ersten Schritte laufen auf dem kühlen Chip schneller als der Rest
                # (gemessen: Final 4 -> 7 s/Schritt). Die gelernte
                # Gesamtdauer (Dauerleistung) zählt darum anfangs mit und verliert mit
                # jedem fertigen Schritt an Gewicht. Nie unter der reinen Schritt-Rechnung.
                w = self.done_steps / self.steps
                return left + (1 - w) * max(0.0, from_expected - left)
            return left
        return from_expected


@dataclass
class EngineResult:
    path: Path  # RGB-PNG im Arbeitsordner, bereit zum Verschieben in die Galerie
    seconds: float  # von der Engine gemeldete Gesamtzeit (sonst gemessene Zeit)
    workdir: Path
    engine: str = DRAWTHINGS_ID  # id der Engine, die das Bild gerechnet hat


@dataclass
class EngineStatus:
    ready: bool
    detail: str | None = None
    models_missing: list[str] = field(default_factory=list)
    # Probleme je Datei/Ordner (intern, für die Auftragsprüfung); "_engine" = Programm
    problems: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"ready": self.ready, "detail": self.detail, "models_missing": list(self.models_missing)}

    def blocking(self, preset: str) -> str | None:
        """Hinweis, falls diese Voreinstellung gerade nicht laufen kann."""
        if self.problems.get("_engine"):
            return self.problems["_engine"]
        needed = (PRESETS[preset]["model"], TEXT_ENCODER, AUTOENCODER)
        bad = [f for f in needed if f in self.problems]
        if not bad:
            return None
        return NOT_READY + " ".join(self.problems[f] for f in bad)


def _model_problem(path: Path, expected_size: int | None) -> str | None:
    name = path.name
    try:
        st = path.stat()
    except FileNotFoundError:
        return f"{name} fehlt."
    except OSError:
        return f"{name} ist nicht lesbar (Zugriffsrechte prüfen)."
    if not path.is_file():
        return f"{name} ist keine Datei."
    if expected_size and st.st_size < expected_size:
        return f"{name} ist unvollständig (wird die Datei noch kopiert?)."
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            head = os.read(fd, len(SQLITE_MAGIC))
        finally:
            os.close(fd)
    except OSError:
        return f"{name} ist nicht lesbar (Zugriffsrechte prüfen)."
    if head != SQLITE_MAGIC:
        return f"{name} ist keine gültige Modelldatei."
    return None


def is_degenerate(path: Path) -> bool:
    """Graues Rauschen, das die Engine bei unlesbaren Gewichten liefert.

    Gemessen: Mittelwert aller Kanäle ~126-128, Streuung der groben Struktur
    (32x32 verkleinert) unter 4. Echte Bilder liegen weit darüber; eine helle
    Fläche (z. B. weißer Hintergrund) fällt wegen des Mittelwerts nicht darunter.
    """
    from PIL import Image, ImageStat

    with Image.open(path) as im:
        small = im.convert("RGB").resize((32, 32), Image.Resampling.BOX)
    stat = ImageStat.Stat(small)
    flat = max(stat.stddev) < 6.0
    mid_gray = all(abs(m - 127.5) < 14 for m in stat.mean)
    return flat and mid_gray


def is_blank(path: Path) -> bool:
    """Fläche ohne Inhalt in beliebiger Helligkeit (schwarz, weiß, dunkelgrau …).

    Z. B. Schwarz aus NaN-Latents: Die Engine endet dabei trotzdem mit Exit 0.
    Die grobe Struktur (32x32 verkleinert) UND die volle Auflösung sind dann
    praktisch konstant. Ein echtes Motiv, selbst auf weißem Grund, hat in beiden
    Maßen deutlich mehr Streuung.
    """
    from PIL import Image, ImageStat

    with Image.open(path) as im:
        rgb = im.convert("RGB")
    small = rgb.resize((32, 32), Image.Resampling.BOX)
    coarse_flat = max(ImageStat.Stat(small).stddev) < 1.5
    return coarse_flat and max(ImageStat.Stat(rgb).stddev) < 3.0


# ---- Gemeinsame Schnittstelle -----------------------------------------------
class ImageEngine:
    """Eine Bild-Engine als eigener Prozess pro Auftrag.

    Unterklassen setzen `id`, `label`, `version` und implementieren `check`,
    `build_command` und bei Bedarf `new_progress`, `environment`,
    `error_message`, `output_path`, `metadata` sowie die Hooks
    `_before_run`/`_after_run`.
    """

    id: str = "engine"
    label: str = ENGINE_LABEL
    # Kurzname in Meldungen ("Bild-Engine fehlt: …")
    short_label: str = ENGINE_LABEL
    version: str | None = None
    # Ausgabeströme, aus denen der Fortschritt gelesen wird
    progress_streams: tuple[str, ...] = ("stdout",)
    # Ausgabeströme, deren letzte Zeilen in Fehlermeldungen einfließen
    tail_streams: tuple[str, ...] = ("stderr",)
    # Wird ein Negativ-Prompt an die Engine übergeben (als private Datei)?
    uses_negative_prompt: bool = True
    # Muss jeder Befehl --local --offline --no-download-missing enthalten?
    offline_args_required: bool = True
    # Mac wach halten, solange der Prozess läuft: (pid) -> Griff; release(Griff) am Ende
    keep_awake: Callable[[int], Any] | None = None
    keep_awake_release: Callable[[Any], None] | None = None

    def __init__(
        self,
        *,
        binary: Path,
        work_dir: Path,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.binary = Path(binary).expanduser()
        self.work_dir = Path(work_dir)
        self.timeout_seconds = timeout_seconds
        self.clock = clock

    # ---- von Unterklassen ------------------------------------------------
    def check(self) -> EngineStatus:  # pragma: no cover - abstrakt
        raise NotImplementedError

    def build_command(
        self,
        *,
        preset: str,
        width: int,
        height: int,
        seed: int,
        prompt_file: Path,
        negative_prompt_file: Path | None,
        output: Path,
        options: RunOptions | None = None,
    ) -> list[str]:  # pragma: no cover - abstrakt
        raise NotImplementedError

    def new_progress(self, preset: str, width: int, height: int, steps: int | None = None) -> EngineProgress:
        n = int(PRESETS[preset]["steps"]) if steps is None else int(steps)
        return EngineProgress(steps=n, width=width, height=height, started=self.clock())

    def environment(self) -> dict[str, str]:
        return _engine_env()

    def error_message(self, code: int, tail: list[str]) -> str:
        return _error_message(code, tail)

    def output_path(self, progress: EngineProgress, workdir: Path, output: Path) -> Path:
        """Nach Exit 0: Pfad der fertigen PNG (oder EngineError)."""
        if progress.wrote is None:
            raise EngineError(f"Die {ENGINE_LABEL} hat kein Bild geschrieben.")
        return output

    def describe(self, preset: str) -> dict[str, Any]:
        """Modell je Voreinstellung (für /api/presets)."""
        p = PRESETS[preset]
        return {"model": p["model"], "model_name": p["model_name"], "steps": p["steps"]}

    def metadata(self, preset: str, options: RunOptions | None = None) -> dict[str, Any]:
        """Einstellungen für die Metadaten eines Bildes."""
        return {"engine": self.id, "engine_label": self.label, "engine_version": self.version}

    def upscaler_problem(self, factor: int) -> str | None:
        """Grund, warum Hochskalieren mit diesem Faktor nicht geht (Datei fehlt), sonst None."""
        return "Diese Bild-Engine kann nicht hochskalieren."

    def _before_run(self) -> Any:
        return None

    def _after_run(self, state: Any, normal_exit: bool) -> None:
        return None

    # ---- Arbeitsordner ---------------------------------------------------
    def clean_work_dir(self) -> None:
        """Reste abgebrochener Läufe (Prompts, halbe Bilder) entfernen."""
        try:
            entries = list(self.work_dir.iterdir())
        except FileNotFoundError:
            return
        for entry in entries:
            if entry.is_dir() and entry.name.startswith(("lauf-", "eingabe-")):
                shutil.rmtree(entry, ignore_errors=True)

    # ---- Verwaiste Engine (Server hart beendet) -------------------------------
    @property
    def pid_file(self) -> Path:
        return self.work_dir / "engine.pid"

    def _record_pid(self, pid: int) -> None:
        """PID und Startzeit des laufenden Engine-Prozesses festhalten (für kill_orphan)."""
        try:
            self.work_dir.mkdir(parents=True, exist_ok=True)
            data = {
                "pid": pid,
                "lstart": _process_lstart(pid),
                "binary": self.binary.name,
                "comm": _process_comm(pid),
                "engine": self.id,
            }
            tmp = self.pid_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.pid_file)
        except OSError:
            log.exception("engine.pid konnte nicht geschrieben werden")

    def _clear_pid(self, pid: int) -> None:
        try:
            data = json.loads(self.pid_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and data.get("pid") == pid:
            self.pid_file.unlink(missing_ok=True)

    def kill_orphan(self, grace_seconds: float = TERMINATE_GRACE_SECONDS) -> bool:
        """Eine Engine, die einen harten Serverabbruch überlebt hat, beenden.

        Läuft beim Start, bevor der Arbeitsordner geleert wird. Sonst rechnet sie
        unbemerkt weiter (~10-16 GB) und die Speicherregel bricht. True = beendet.
        """
        try:
            data = json.loads(self.pid_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            self.pid_file.unlink(missing_ok=True)
            return False
        killed = False
        pid = data.get("pid") if isinstance(data, dict) else None
        if isinstance(pid, int) and pid > 1 and _alive(pid):
            lstart = _process_lstart(pid)
            same = bool(data.get("lstart")) and lstart == data.get("lstart")
            if not data.get("lstart"):  # Startzeit unbekannt: am Programmnamen erkennen
                comm = _process_comm(pid)
                if data.get("comm"):
                    same = bool(comm) and comm == data.get("comm")
                else:
                    same = bool(comm) and Path(comm).name == (data.get("binary") or self.binary.name)
            if same:
                log.warning("Verwaiste %s (PID %s) wird beendet", ENGINE_LABEL, pid)
                for sig, wait in ((signal.SIGTERM, grace_seconds), (signal.SIGKILL, 2.0)):
                    try:
                        os.killpg(pid, sig)
                    except ProcessLookupError:
                        break
                    except PermissionError:
                        try:
                            os.kill(pid, sig)
                        except ProcessLookupError:
                            break
                    deadline = time.monotonic() + wait
                    while time.monotonic() < deadline and _alive(pid):
                        time.sleep(0.05)
                    if not _alive(pid):
                        break
                killed = not _alive(pid)
        self.pid_file.unlink(missing_ok=True)
        return killed

    # ---- Lauf ----------------------------------------------------------------
    async def generate(
        self,
        *,
        preset: str,
        prompt: str,
        negative_prompt: str,
        width: int,
        height: int,
        seed: int,
        on_progress: Callable[[EngineProgress], None] | None = None,
        cancel: asyncio.Event | None = None,
        options: RunOptions | None = None,
    ) -> EngineResult:
        """Ein Bild rechnen. Wirft EngineError, EngineUnavailable oder EngineCancelled."""
        if preset not in PRESETS:
            raise EngineError("Unbekannte Qualität.")
        if (width % 64) or (height % 64):
            raise EngineError("Bildgröße muss ein Vielfaches von 64 sein.")
        opts = options or RunOptions()
        status = await asyncio.to_thread(self.check)
        hint = status.blocking(preset)
        if hint:
            raise EngineUnavailable(hint)
        if opts.upscaler:
            problem = self.upscaler_problem(opts.upscale_factor)
            if problem:
                raise EngineError(problem)
        for image in opts.images:
            if not Path(image).is_file():
                raise EngineError("Das Eingabebild fehlt (wurde es gelöscht?).")

        self.work_dir.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix="lauf-", dir=self.work_dir))  # 0700
        ok = False
        try:
            prompt_file = _private_file(workdir / "prompt.txt", prompt)
            neg_file = None
            if negative_prompt and self.uses_negative_prompt:
                neg_file = _private_file(workdir / "negativ.txt", negative_prompt)
            raw = workdir / "roh.png"
            argv = self.build_command(
                preset=preset,
                width=width,
                height=height,
                seed=seed,
                prompt_file=prompt_file,
                negative_prompt_file=neg_file,
                output=raw,
                options=opts,
            )
            # Hochskalieren ohne Sampling: kein Schritt (Fortschritt: Laden, dann Speichern)
            steps = 0 if (opts.upscaler and opts.strength == 0) else opts.steps
            progress = self.new_progress(preset, width, height, steps)
            if on_progress:
                on_progress(progress)
            seconds, produced = await self._run(argv, workdir, raw, progress, on_progress, cancel)
            if not produced.is_file():
                raise EngineError(f"Die {ENGINE_LABEL} hat kein Bild geschrieben.")
            final = workdir / "bild.png"
            out_w, out_h = opts.output_size(width, height)
            await asyncio.to_thread(_finalize_png, produced, final, out_w, out_h)
            ok = True
            return EngineResult(path=final, seconds=seconds, workdir=workdir, engine=self.id)
        finally:
            if not ok:
                shutil.rmtree(workdir, ignore_errors=True)

    def discard(self, result: EngineResult) -> None:
        shutil.rmtree(result.workdir, ignore_errors=True)

    async def _run(
        self,
        argv: list[str],
        workdir: Path,
        output: Path,
        progress: EngineProgress,
        on_progress: Callable[[EngineProgress], None] | None,
        cancel: asyncio.Event | None,
    ) -> tuple[float, Path]:
        violation = offline_violation(argv) if self.offline_args_required else None
        if violation:
            # Nie ins Netz: lieber den Auftrag scheitern lassen
            raise EngineError(f"Die {ENGINE_LABEL} würde nicht offline laufen ({violation}).")
        hook_state = self._before_run()
        started = self.clock()
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(workdir),
                env=self.environment(),
                start_new_session=True,  # eigene Prozessgruppe: Abbrechen trifft alles
            )
        except FileNotFoundError as exc:
            self._after_run(hook_state, False)
            raise EngineUnavailable(f"{self.short_label} fehlt: {self.binary} nicht gefunden.") from exc
        except PermissionError as exc:
            self._after_run(hook_state, False)
            raise EngineUnavailable(f"{self.short_label} ist nicht ausführbar: {self.binary}") from exc
        except OSError as exc:
            self._after_run(hook_state, False)
            raise EngineUnavailable(f"{self.short_label} ließ sich nicht starten: {exc}") from exc

        tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        readers = [
            asyncio.create_task(self._read_stream(
                stream, progress if name in self.progress_streams else None, on_progress,
                tail if name in self.tail_streams else None))
            for name, stream in (("stdout", proc.stdout), ("stderr", proc.stderr))
        ]
        wait_task = asyncio.create_task(proc.wait())
        cancel_task = asyncio.create_task(cancel.wait()) if cancel is not None else None
        normal_exit = False
        produced = output
        awake = None
        if self.keep_awake is not None:
            try:
                awake = self.keep_awake(proc.pid)  # caffeinate -i -w <pid>
            except Exception:  # noqa: BLE001 - Wachhalten ist Kür
                log.exception("caffeinate für den Engine-Lauf fehlgeschlagen")
        try:
            await asyncio.to_thread(self._record_pid, proc.pid)
            waiters = {wait_task} | ({cancel_task} if cancel_task else set())
            done, _ = await asyncio.wait(waiters, timeout=self.timeout_seconds, return_when=asyncio.FIRST_COMPLETED)
            if wait_task not in done:
                await self._terminate(proc)
                if cancel_task is not None and cancel_task in done:
                    raise EngineCancelled("Abgebrochen.")
                minutes = round(self.timeout_seconds / 60)
                raise EngineError(f"Die {ENGINE_LABEL} hat nach {minutes} Minuten nicht fertig gerechnet.")
            await _finish_readers(*readers)
            code = proc.returncode
            normal_exit = code == 0
            if code != 0:
                raise EngineError(self.error_message(code, list(tail)))
            produced = self.output_path(progress, workdir, output)
        finally:
            if proc.returncode is None:
                # z. B. Server wird beendet (CancelledError): Prozessgruppe sauber beenden
                await self._terminate(proc)
            if proc.returncode is not None:
                self._clear_pid(proc.pid)
            for t in (*readers, wait_task, cancel_task):
                if t is not None and not t.done():
                    t.cancel()
            if awake is not None and self.keep_awake_release is not None:
                try:
                    self.keep_awake_release(awake)
                except Exception:  # noqa: BLE001
                    pass
            self._after_run(hook_state, normal_exit)
        # Dauer für timing.json und die Metadaten: Studio-Wanduhr vom Prozessstart
        # bis zum Ende (Programmstart, Laden, Rechnen, Dekodieren, Speichern) = die
        # Zeit, die man wartet. Die Selbstauskunft von draw-things-cli ("Total
        # generation time") beginnt erst im Programm; sie bleibt in
        # progress.total_seconds.
        return self.clock() - started, produced

    async def _read_stream(
        self,
        stream: asyncio.StreamReader,
        progress: EngineProgress | None,
        on_progress: Callable[[EngineProgress], None] | None,
        tail: deque[str] | None,
    ) -> None:
        splitter = LineSplitter()
        while True:
            chunk = await stream.read(4096)
            lines = splitter.feed(chunk) if chunk else splitter.flush()
            changed = False
            if tail is not None:
                tail.extend(lines)
            if progress is not None:
                for line in lines:
                    if progress.update(line, self.clock()):
                        changed = True
            if changed and on_progress:
                try:
                    on_progress(progress)
                except Exception:  # noqa: BLE001 - Anzeige darf den Lauf nicht stören
                    log.exception("Fortschritt konnte nicht gemeldet werden")
            if not chunk:
                return

    async def _terminate(self, proc: asyncio.subprocess.Process) -> None:
        """SIGTERM an die Prozessgruppe, nach einer Gnadenfrist SIGKILL."""
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if proc.returncode is not None:
                return
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                pass
            except PermissionError:
                try:
                    proc.send_signal(sig)
                except ProcessLookupError:
                    pass
            try:
                await asyncio.wait_for(asyncio.shield(proc.wait()), TERMINATE_GRACE_SECONDS)
                return
            except asyncio.TimeoutError:
                continue


# ---- Versionen: Ordner plus Symlink ----------------------------------------------
@dataclass
class EngineChoice:
    """Welche Engine gilt: Programm, Version und erwartete Prüfsumme."""

    binary: Path
    version: str
    sha256: str | None
    released: bool
    via_link: bool


def read_releases(engine_root: Path) -> dict[str, dict[str, Any]]:
    """engine/freigaben.json: {version: {sha256, geprueft_am, ergebnis}} (von enginepruefung)."""
    try:
        data = json.loads((Path(engine_root) / ENGINE_RELEASES_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)}


def release_sha256(engine_root: Path, version: str) -> str | None:
    """Freigegebene Prüfsumme einer Version (eingebaut oder aus freigaben.json).

    Für die eingebaute Version gilt immer ENGINE_SHA256: Wer das Programm im
    engine-Ordner tauschen kann, kann auch freigaben.json ändern. Die Datei zählt
    nur für Versionen ohne eingebaute Prüfsumme.
    """
    entry = read_releases(engine_root).get(version)
    sha = entry.get("sha256") if entry else None
    listed = sha.strip().lower() if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha.strip().lower()) else None
    if version == ENGINE_VERSION:
        if listed is not None and listed != ENGINE_SHA256:
            log.warning("engine/%s nennt für %s eine andere Prüfsumme als Cloudfree Studio; es gilt die eingebaute",
                        ENGINE_RELEASES_FILE, version)
        return ENGINE_SHA256
    return listed


def resolve_engine(engine_root: Path) -> EngineChoice:
    """engine/aktuell -> engine/<version>/draw-things-cli; ohne Symlink die eingebaute Version.

    Der Symlink wird beim Start aufgelöst: Ein Umschalten gilt erst nach einem
    Neustart, und ein laufender Server rechnet nie mit einem halb getauschten Programm.
    """
    root = Path(engine_root).expanduser()
    link = root / ENGINE_CURRENT_LINK
    if link.exists():
        target = link.resolve()
        version = target.name
        binary = target / ENGINE_BINARY_NAME
        via_link = True
    else:
        version = ENGINE_VERSION
        binary = root / ENGINE_VERSION / ENGINE_BINARY_NAME
        via_link = False
    sha = release_sha256(root, version)
    return EngineChoice(binary=binary, version=version, sha256=sha, released=sha is not None, via_link=via_link)


def installed_versions(engine_root: Path) -> list[str]:
    """Versionsordner unter engine/ (mit draw-things-cli darin)."""
    root = Path(engine_root).expanduser()
    try:
        entries = sorted(p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink()
                         and (p / ENGINE_BINARY_NAME).is_file())
    except OSError:
        return []
    return entries


# ---- Draw Things Engine -------------------------------------------------------
class DrawThingsEngine(ImageEngine):
    """`draw-things-cli` mit den konvertierten .ckpt-Dateien (ohne App, offline)."""

    id = DRAWTHINGS_ID
    label = DRAWTHINGS_LABEL
    version = ENGINE_VERSION
    # Bei CFG 1,0 rechnet die Engine den negativen Zweig nicht (Labor a: gleicher Seed
    # mit und ohne Negativ-Prompt weicht nur im Laufrauschen ab). Darum geht immer
    # `--negative-prompt ""` mit, damit auch kein empfohlener Negativ-Prompt greift.
    uses_negative_prompt = False

    def __init__(
        self,
        *,
        binary: Path,
        models_dir: Path,
        work_dir: Path,
        model_sizes: dict[str, int] | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        cli_temp_dir: Path | None | bool = True,
        side_effect_dir: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        expected_sha256: str | None = None,
        version: str | None = None,
        released: bool = True,
    ) -> None:
        super().__init__(binary=binary, work_dir=work_dir, timeout_seconds=timeout_seconds, clock=clock)
        # Version aus dem Ordnernamen (engine/<version>/); ohne Angabe die eingebaute
        self.version = version or ENGINE_VERSION
        # Für eine neue Version ohne Freigabe (enginepruefung) sind Bildaufträge gesperrt
        self.released = released
        self.models_dir = Path(models_dir).expanduser()
        # Erwartete Prüfsumme des Programms (None = nicht prüfen, z. B. in Tests)
        self.expected_sha256 = (expected_sha256 or "").strip().lower() or None
        self._binary_key: tuple[int, int, int] | None = None
        self._binary_sha256: str | None = None
        self.model_sizes = MODEL_SIZES if model_sizes is None else model_sizes
        # Ordner, in dem die Engine je Lauf <UUID>/config.sqlite3 anlegt (True = ermitteln)
        self._cli_temp_dir = cli_temp_dir
        # Leerer Ordner, den die Engine nebenbei anlegt (~/Documents/Models)
        self.side_effect_dir = side_effect_dir if side_effect_dir is not None else Path.home() / "Documents" / "Models"

    # ---- Zustand -------------------------------------------------------------
    def check(self) -> EngineStatus:
        """Programm und Modelldateien prüfen (schnell, liest nur wenige Bytes)."""
        problems: dict[str, str] = {}
        if not self.binary.is_file():
            problems["_engine"] = f"{ENGINE_LABEL} fehlt: {self.binary} nicht gefunden."
        elif not os.access(self.binary, os.X_OK):
            problems["_engine"] = f"{ENGINE_LABEL} ist nicht ausführbar: {self.binary}"
        elif not self.released:
            problems["_engine"] = (
                f"Die {ENGINE_LABEL} {self.version} ist noch nicht freigegeben. Erst prüfen: "
                f"scripts/engine-pruefen.sh {self.version} --freigeben"
            )
        elif self.binary_integrity()["state"] == "abweichend":
            problems["_engine"] = (
                f"Die {ENGINE_LABEL} weicht von der geprüften Fassung {self.version} ab "
                "(Prüfsumme stimmt nicht). Bildaufträge sind gesperrt."
            )

        models_dir = self.models_dir
        missing: list[str] = []
        if FORBIDDEN_MODELS_DIR_PART in str(models_dir.resolve()):
            problems["_engine"] = (
                "Der Modellordner liegt im geschützten Container einer anderen App und ist für "
                f"die {ENGINE_LABEL} nicht lesbar. STUDIO_ENGINE_MODELS auf einen eigenen Ordner setzen."
            )
        elif not models_dir.is_dir():
            missing = list(REQUIRED_MODELS)
            for name in REQUIRED_MODELS:
                problems[name] = f"{name} fehlt."
            problems.setdefault("_dir", f"Modellordner fehlt: {models_dir}")
        else:
            for name in REQUIRED_MODELS:
                problem = _model_problem(models_dir / name, self.model_sizes.get(name))
                if problem:
                    problems[name] = problem
                    missing.append(name)
            if not self._ensure_custom_json():
                problems["_engine"] = (
                    f"custom.json im Modellordner fehlt und ließ sich nicht anlegen ({models_dir})."
                )

        details: list[str] = []
        if "_engine" in problems:
            details.append(problems["_engine"])
        if "_dir" in problems:
            details.append(problems["_dir"])
        elif missing:
            details.extend(problems[m] for m in missing)
        problems.pop("_dir", None)
        ready = not problems
        detail = None if ready else NOT_READY + " ".join(details)
        return EngineStatus(ready=ready, detail=detail, models_missing=missing, problems=problems)

    def binary_integrity(self, refresh: bool = True) -> dict[str, Any]:
        """sha256 des Programms gegen die geprüfte Fassung (neu gerechnet, wenn sich die Datei ändert).

        refresh=False liefert nur das letzte Ergebnis (für /api/status, ohne zu hashen).
        """
        if not self.expected_sha256:
            return {"state": "ungeprueft", "sha256": None, "expected": None}
        if not refresh and self._binary_key is not None:
            actual = self._binary_sha256
            state = "ok" if actual == self.expected_sha256 else ("abweichend" if actual else "fehlt")
            return {"state": state, "sha256": _short(actual), "expected": _short(self.expected_sha256)}
        try:
            st = self.binary.stat()
        except OSError:
            self._binary_key = None
            self._binary_sha256 = None
            return {"state": "fehlt", "sha256": None, "expected": _short(self.expected_sha256)}
        key = (st.st_size, st.st_mtime_ns, st.st_ino)
        if key != self._binary_key:
            from .integrity import sha256_file

            try:
                self._binary_sha256 = sha256_file(self.binary)
            except OSError:
                self._binary_sha256 = None
            self._binary_key = key
            if self._binary_sha256 and self._binary_sha256 != self.expected_sha256:
                log.warning("draw-things-cli weicht von der geprüften Prüfsumme ab")
        actual = self._binary_sha256
        state = "ok" if actual == self.expected_sha256 else ("abweichend" if actual else "fehlt")
        return {"state": state, "sha256": _short(actual), "expected": _short(self.expected_sha256)}

    def _ensure_custom_json(self) -> bool:
        """custom.json mit den beiden Qwen-Image-Einträgen anlegen bzw. ergänzen."""
        path = self.models_dir / "custom.json"
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            existing = []
        except (OSError, ValueError):
            log.warning("custom.json im Modellordner ist nicht lesbar, bleibt unverändert")
            return False
        if not isinstance(existing, list):
            return False
        files = {e.get("file") for e in existing if isinstance(e, dict)}
        additions = [e for e in CUSTOM_MODELS if e["file"] not in files]
        if not additions:
            return True
        try:
            fd, tmp = tempfile.mkstemp(prefix=".custom.json.", dir=self.models_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(existing + additions, f, ensure_ascii=False, indent=1)
                f.write("\n")
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except OSError:
            log.exception("custom.json konnte nicht geschrieben werden")
            return False
        return True

    # ---- Aufruf ----------------------------------------------------------------
    def build_command(self, *, preset, width, height, seed, prompt_file, negative_prompt_file, output, options=None):
        return build_argv(
            binary=self.binary,
            models_dir=self.models_dir,
            preset=preset,
            width=width,
            height=height,
            seed=seed,
            prompt_file=prompt_file,
            negative_prompt_file=negative_prompt_file,
            output=output,
            options=options,
        )

    def upscaler_problem(self, factor: int) -> str | None:
        name = UPSCALERS.get(int(factor))
        if name is None:
            return "Hochskalieren geht nur mit 2× oder 4×."
        path = self.models_dir / name
        try:
            size = path.stat().st_size
        except OSError:
            return f"Der Hochskalierer fehlt: {name} liegt nicht im Modellordner."
        if size < 1_000_000:
            return f"Der Hochskalierer {name} ist unvollständig."
        return None

    def metadata(self, preset: str, options: RunOptions | None = None) -> dict[str, Any]:
        p = PRESETS[preset]
        opts = options or RunOptions()
        model = opts.model or p["model"]
        names = {TURBO_MODEL: "Qwen Image 2.1 Turbo", BASE_MODEL: "Qwen Image 2.1"}
        return {
            **super().metadata(preset, options),
            "model": model,
            "model_name": names.get(model, p["model_name"]),
            "steps": int(opts.steps if opts.steps is not None else p["steps"]),
            "seed_mode": SEED_MODE_NAME,
            "shift": p["shift"],
            "resolution_dependent_shift": p["resolution_dependent_shift"],
            "sampler": SAMPLER_NAME,
            "guidance_scale": GUIDANCE_SCALE,
        }

    # ---- Aufräumen nach Abbruch --------------------------------------------
    def _before_run(self) -> tuple[set[str], bool]:
        return self._cli_temp_snapshot(), self.side_effect_dir.exists()

    def _after_run(self, state: tuple[set[str], bool], normal_exit: bool) -> None:
        temp_before, side_effect_existed = state
        if not normal_exit:
            self._cleanup_cli_temp(temp_before)
        self._cleanup_side_effect(side_effect_existed)

    def _cli_temp_root(self) -> Path | None:
        if self._cli_temp_dir is True:
            self._cli_temp_dir = _darwin_user_temp_dir()
        return self._cli_temp_dir or None  # type: ignore[return-value]

    def _cli_temp_snapshot(self) -> set[str]:
        root = self._cli_temp_root()
        if root is None:
            return set()
        try:
            return {e.name for e in root.iterdir() if UUID_RE.match(e.name)}
        except OSError:
            return set()

    def _cleanup_cli_temp(self, before: set[str]) -> None:
        """Nach Abbruch bleibt <UUID>/config.sqlite3 liegen (TMPDIR wird ignoriert)."""
        root = self._cli_temp_root()
        if root is None:
            return
        try:
            entries = [e for e in root.iterdir() if UUID_RE.match(e.name) and e.name not in before]
        except OSError:
            return
        for entry in entries:
            try:
                if not entry.is_dir() or entry.is_symlink():
                    continue
                names = [c.name for c in entry.iterdir()]
                if names and all(n.startswith("config.sqlite3") for n in names):
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                continue

    def _cleanup_side_effect(self, existed_before: bool) -> None:
        """Die Engine legt einen leeren Ordner ~/Documents/Models an. Neu und leer: wieder weg."""
        if existed_before:
            return
        try:
            self.side_effect_dir.rmdir()  # nur wenn leer
        except OSError:
            pass


# Älterer Name
Engine = DrawThingsEngine


# ---- Hilfen ------------------------------------------------------------------
def _short(value: str | None) -> str | None:
    return f"{value[:8]}…{value[-5:]}" if value else None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _ps_field(pid: int, field_name: str) -> str:
    try:
        out = subprocess.run(
            ["/bin/ps", "-o", f"{field_name}=", "-p", str(pid)],
            capture_output=True, text=True, timeout=3, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip()


def _process_lstart(pid: int) -> str:
    """Startzeit laut ps: unterscheidet den Prozess von einem späteren mit gleicher PID."""
    return _ps_field(pid, "lstart")


def _process_comm(pid: int) -> str:
    return _ps_field(pid, "comm")


def _private_file(path: Path, text: str) -> Path:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def _engine_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in ENV_KEEP or k.startswith("LC_")}
    env["PATH"] = SAFE_PATH
    return env


def _darwin_user_temp_dir() -> Path | None:
    try:
        out = subprocess.run(
            ["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"],
            capture_output=True, text=True, timeout=2, check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(out) if out and Path(out).is_dir() else None


async def _finish_readers(*tasks: asyncio.Task) -> None:
    """Restliche Ausgabe lesen. Hält ein Enkelprozess die Pipe offen, nicht ewig warten."""
    try:
        await asyncio.wait_for(asyncio.gather(*tasks), 5.0)
    except asyncio.TimeoutError:
        log.warning("Ausgabe der Bild-Engine nicht vollständig gelesen")


def signal_name(code: int) -> str | None:
    """Name des Signals bei Exit-Code < 0 oder 128+n (Absturz), sonst None."""
    if code < 0 or code in (133, 134, 137, 139):
        sig = -code if code < 0 else code - 128
        try:
            return signal.Signals(sig).name
        except ValueError:
            return f"Signal {sig}"
    return None


def _error_message(code: int, stderr: list[str]) -> str:
    text = "\n".join(stderr)
    first_error = next((line[len("Error:"):].strip() for line in stderr if line.startswith("Error:")), "")
    name = signal_name(code)
    if name:
        return f"Die {ENGINE_LABEL} ist abgestürzt ({name})."
    if code == 64 or "Could not resolve --model" in text:
        return f"Die {ENGINE_LABEL} findet das Modell nicht. custom.json im Modellordner prüfen."
    if "Missing model files" in text:
        files = [line.lstrip("- ").strip() for line in stderr if line.lstrip().startswith("- ")]
        return "Modelldateien fehlen: " + (", ".join(files) if files else "siehe Modellordner") + "."
    if "multiples of 64" in text:
        return "Bildgröße muss ein Vielfaches von 64 sein."
    if "configuration override JSON" in text:
        return f"Die {ENGINE_LABEL} hat die Einstellungen nicht angenommen."
    detail = first_error or (stderr[-1] if stderr else "")
    detail = detail[:300]
    return f"Die {ENGINE_LABEL} meldet einen Fehler (Code {code})" + (f": {detail}" if detail else ".")


def _degenerate_message(kind: str) -> str:
    """Fehlertext für ein unbrauchbares Ergebnis: "noise" (graues Rauschen) oder "blank" (einfarbig).

    Draw Things liefert beides, wenn es die Gewichte nicht lesen kann.
    """
    what = "nur graues Rauschen" if kind == "noise" else "ein leeres, einfarbiges Bild"
    return (
        f"Die {ENGINE_LABEL} hat {what} geliefert. Die Modelldateien sind "
        "vermutlich nicht lesbar (Zugriffsrechte des Modellordners prüfen)."
    )


def _finalize_png(
    raw: Path,
    final: Path,
    width: int,
    height: int,
) -> None:
    """Ergebnis prüfen und als RGB-PNG ablegen (die Engine schreibt Alpha).

    Verworfen werden graues Rauschen (`is_degenerate`) und einfarbige Flächen
    (`is_blank`, z. B. Schwarz aus NaN). Die Engine endet dabei mit Exit 0;
    ohne diese Prüfung landete ein kaputtes Blatt als "fertig" in der Galerie
    und in timing.json.
    """
    from PIL import Image

    try:
        with Image.open(raw) as im:
            im.load()
            size = im.size
            rgb = im.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise EngineError(f"Das Bild der {ENGINE_LABEL} ist nicht lesbar.") from exc
    if size != (width, height):
        raise EngineError(f"Die {ENGINE_LABEL} hat ein Bild in falscher Größe geliefert ({size[0]}×{size[1]}).")
    kind = "noise" if is_degenerate(raw) else "blank" if is_blank(raw) else None
    if kind:
        raise EngineError(_degenerate_message(kind))
    tmp = final.with_name(f".{final.name}.tmp")
    with open(tmp, "wb") as f:
        rgb.save(f, "PNG")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, final)
    try:
        raw.unlink()
    except OSError:
        pass
