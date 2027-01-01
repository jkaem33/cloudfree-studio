"""The image engine: a small interface and the Draw Things Engine.

Studio has exactly one image engine, `DrawThingsEngine` (id `drawthings`): the
open-source `draw-things-cli` with the converted .ckpt files. It runs as its own
process per image job; when that ends, the operating system frees all the memory
of the image model (memory rule: never at the same time as the text model).
Further engines plug in through `image_engines.py`.

The interface (`ImageEngine`) consists of: checking readiness (`check`), building
the command (`build_command`), reading progress (`new_progress` -> `update`), a run
with cancelling (`generate`, SIGTERM to the process group, SIGKILL after 5 s) and
checking the result (`output_path`, `_finalize_png`). Also shared: private prompt
files (0600), the work folder per run (0700, deleted afterwards), the PID file for
orphaned processes and rejecting gray noise and single-color areas (e.g. black from
NaN, `is_blank`).

Rules of the Draw Things Engine (privacy and sameness with the measured reference
images):

- Always `--local --offline --no-download-missing` and `--models-dir`: no cloud
  rendering, no network, no downloads.
- Prompt and negative prompt go through private files (0600), never through the
  command line (a prompt starting with "-" could not be parsed otherwise).
- The presets are set completely via `--config-json`. Sampler and seed mode are
  numbers there (enum index from config.fbs): DDIM Trailing = 16, Scale Alike = 2.
  A string would end with "Failed to parse configuration".
- The program writes the PNG only at the very end. Cancelling (SIGTERM to the
  process group) therefore leaves no half-written file.
- If the program cannot read the weights, it renders anyway and returns gray noise
  with exit 0. So the model files are checked before every run and the result is
  checked for such a noise image afterwards.

Checked against the version in `ENGINE_VERSION`/`ENGINE_SHA256`; `engine_check`
checks new versions (seed 42 against reference images) before `engine/current`
(legacy: `engine/aktuell`) moves.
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
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from . import i18n, platform_support
from .i18n import msg

log = logging.getLogger("studio.engine")

i18n.register({
    # Generic name in UI messages ("Image engine not ready – …")
    "engine.label": {"en": "Image engine", "de": "Bild-Engine"},
    "engine.not_ready_prefix": {"en": "Image engine not ready – ", "de": "Bild-Engine nicht bereit – "},
    "engine.checking": {"en": "Image engine is being checked.", "de": "Bild-Engine wird geprüft."},
    # Model files (check)
    "engine.file_missing": {"en": "{name} is missing.", "de": "{name} fehlt."},
    "engine.file_unreadable": {
        "en": "Studio is not allowed to read {name}. Check who may open this file.",
        "de": "Studio darf {name} nicht lesen. Prüf, wer diese Datei öffnen darf.",
    },
    "engine.not_a_file": {"en": "{name} is not a file.", "de": "{name} ist keine Datei."},
    "engine.file_incomplete": {
        "en": "{name} is incomplete (is the file still being copied?).",
        "de": "{name} ist unvollständig (wird die Datei noch kopiert?).",
    },
    "engine.file_invalid": {"en": "{name} is not a valid model file.", "de": "{name} ist keine gültige Modelldatei."},
    "engine.binary_missing": {"en": "{label} is missing: {binary} not found.", "de": "{label} fehlt: {binary} nicht gefunden."},
    "engine.binary_not_executable": {"en": "{label} is not executable: {binary}", "de": "{label} ist nicht ausführbar: {binary}"},
    "engine.start_failed": {"en": "{label} could not be started: {error}", "de": "{label} ließ sich nicht starten: {error}"},
    "engine.not_released": {
        "en": "Version {version} of the image engine has not been checked for Studio yet, so it does not make images. Studio brings the checked version with it: install it on the Models page.",
        "de": "Die Version {version} der Bild-Engine ist für Studio noch nicht geprüft und macht deshalb keine Bilder. Die geprüfte Version installierst du auf der Seite „Modelle“.",
    },
    "engine.checksum_mismatch": {
        "en": "The image engine is not the version Studio has checked ({version}), so it makes no images. Remove it on the Models page and install it again.",
        "de": "Die Bild-Engine ist nicht die Fassung, die für Studio geprüft ist ({version}), deshalb macht sie keine Bilder. Entfern sie auf der Seite „Modelle“ und installier sie neu.",
    },
    "engine.models_dir_protected": {
        "en": "The folder with the image models belongs to another app, and the system does not let Studio read it. Put the models into a folder of their own.",
        "de": "Der Ordner mit den Bildmodellen gehört einer anderen App, und das System lässt Studio dort nicht lesen. Leg die Modelle in einen eigenen Ordner.",
    },
    "engine.models_dir_missing": {"en": "Model folder is missing: {path}", "de": "Modellordner fehlt: {path}"},
    "engine.custom_json_failed": {
        "en": "Studio cannot write into the folder with the image models ({path}). Check whether the drive is full or write-protected.",
        "de": "Studio kann in den Ordner mit den Bildmodellen nicht schreiben ({path}). Prüf, ob das Laufwerk voll oder schreibgeschützt ist.",
    },
    # Running
    "engine.unknown_quality": {"en": "Unknown quality.", "de": "Unbekannte Qualität."},
    "engine.size_multiple_64": {"en": "Image size must be a multiple of 64.", "de": "Bildgröße muss ein Vielfaches von 64 sein."},
    "engine.input_missing": {
        "en": "The input image is missing (was it deleted?).",
        "de": "Das Eingabebild fehlt (wurde es gelöscht?).",
    },
    "engine.no_image_written": {"en": "The image engine did not write an image.", "de": "Die Bild-Engine hat kein Bild geschrieben."},
    "engine.not_offline": {
        "en": "The image engine did not start, because it would not have stayed offline ({violation}).",
        "de": "Die Bild-Engine ist nicht gestartet, weil sie nicht offline geblieben wäre ({violation}).",
    },
    "engine.cancelled": {"en": "Cancelled.", "de": "Abgebrochen."},
    "engine.timeout": {
        "en": "The image engine did not finish within {minutes} minutes.",
        "de": "Die Bild-Engine war nach {minutes} Minuten nicht fertig.",
    },
    "engine.crashed": {"en": "The image engine crashed ({signal}).", "de": "Die Bild-Engine ist abgestürzt ({signal})."},
    "engine.model_not_found": {
        "en": "The image engine does not find the image model. Check its files on the Models page or install it again.",
        "de": "Die Bild-Engine findet das Bildmodell nicht. Prüf auf der Seite „Modelle“ seine Dateien oder installier es neu.",
    },
    "engine.model_files_missing": {"en": "Model files are missing: {files}.", "de": "Modelldateien fehlen: {files}."},
    "engine.see_models_dir": {"en": "see the model folder", "de": "siehe Modellordner"},
    "engine.config_rejected": {
        "en": "The image engine did not accept the settings.",
        "de": "Die Bild-Engine hat die Einstellungen nicht angenommen.",
    },
    "engine.error_code": {
        "en": "The image engine reports an error (code {code}).",
        "de": "Die Bild-Engine meldet einen Fehler (Code {code}).",
    },
    "engine.error_code_detail": {
        "en": "The image engine reports an error (code {code}): {detail}",
        "de": "Die Bild-Engine meldet einen Fehler (Code {code}): {detail}",
    },
    "engine.degenerate_noise": {
        "en": "The image became only gray noise. Usually the files of the model are damaged, or Studio is not allowed to read them. Check them on the Models page.",
        "de": "Das Bild wurde nur graues Rauschen. Meist sind dann die Dateien des Modells beschädigt, oder Studio darf sie nicht lesen. Prüf sie auf der Seite „Modelle“.",
    },
    "engine.degenerate_blank": {
        "en": "The image stayed empty and has only one color. Usually the files of the model are damaged, or Studio is not allowed to read them. Check them on the Models page.",
        "de": "Das Bild blieb leer und hat nur eine Farbe. Meist sind dann die Dateien des Modells beschädigt, oder Studio darf sie nicht lesen. Prüf sie auf der Seite „Modelle“.",
    },
    "engine.result_unreadable": {
        "en": "The image from the image engine cannot be read.",
        "de": "Das Bild der Bild-Engine ist nicht lesbar.",
    },
    "engine.wrong_size": {
        "en": "The image engine returned an image of the wrong size ({width}×{height}).",
        "de": "Die Bild-Engine hat ein Bild in falscher Größe geliefert ({width}×{height}).",
    },
    # Upscaling
    "engine.cannot_upscale": {
        "en": "This image engine cannot enlarge images.",
        "de": "Diese Bild-Engine kann nicht vergrößern.",
    },
    "engine.upscale_factor": {
        "en": "Enlarging works only with 2× or 4×.",
        "de": "Vergrößern geht nur mit 2× oder 4×.",
    },
    "engine.upscaler_missing": {
        "en": "The model for enlarging is missing ({name}). Install it on the Models page.",
        "de": "Das Modell zum Vergrößern fehlt ({name}). Installier es auf der Seite „Modelle“.",
    },
    "engine.upscaler_incomplete": {
        "en": "The model for enlarging, {name}, is incomplete. Check it on the Models page.",
        "de": "Das Modell zum Vergrößern, {name}, ist unvollständig. Prüf es auf der Seite „Modelle“.",
    },
})

# Generic name of the base engine (German, kept for old imports); UI texts use msg("engine.label")
ENGINE_LABEL = "Bild-Engine"
# The built-in, checked version: version and checksum are only here.
# New versions are added as folders engine/<version>/; which one applies is set by
# the symlink engine/current or engine/aktuell (see `resolve_engine` and `engine_check`).
ENGINE_VERSION = "v26.1128.0"
ENGINE_SHA256 = "6e29cdde08ccd07d29b429caf09d5178a5b3d4db30253a680c74ba95f76cc2b3"
ENGINE_BINARY_NAME = "draw-things-cli"
ENGINE_CURRENT_LINK = "aktuell"
# Name of that symlink in new installs (English data layout, see config.py)
ENGINE_CURRENT_LINK_EN = "current"
ENGINE_RELEASES_FILE = "freigaben.json"

# These options send computation or data to the network. They must never end up
# in the command (checked before every start, whatever command was built).
FORBIDDEN_ARG_PREFIXES = ("--remote", "--cloud", "--api-key", "--download-missing", "--estimate")
REQUIRED_OFFLINE_ARGS = ("--local", "--offline", "--no-download-missing")

DRAWTHINGS_ID = "drawthings"
DRAWTHINGS_LABEL = "Draw Things Engine"

TEXT_ENCODER = "qwen_3_vl_8b_instruct_i8x.ckpt"
AUTOENCODER = "qwen_image_2.1_vae_f16.ckpt"
TURBO_MODEL = "qwen_image_2.1_turbo_i8x.ckpt"

# Expected file sizes (bytes). Smaller = incomplete (e.g. still being copied).
MODEL_SIZES: dict[str, int] = {
    TURBO_MODEL: 7_174_447_104,
    TEXT_ENCODER: 8_778_221_824,
    AUTOENCODER: 662_470_656,
}
REQUIRED_MODELS = [TURBO_MODEL, TEXT_ENCODER, AUTOENCODER]
SQLITE_MAGIC = b"SQLite format 3\x00"

# How the Draw Things Engine renders. There is one way only: Qwen Image 2.1 Turbo. The key
# "entwurf" is the technical id in the API and in stored jobs and images, never a visible word.
# Up to 3.0 previews there was a second one, "final" (Qwen Image 2.1, 40 steps): see `preset_id`.
PRESETS: dict[str, dict[str, Any]] = {
    "entwurf": {
        "label": "Turbo",
        "model": TURBO_MODEL,
        "model_name": "Qwen Image 2.1 Turbo",
        "steps": 8,
        "shift": 6.5,
        "resolution_dependent_shift": False,
        # measured 2026-12-16, 1216x896: 40.9–47.2 s warm, 54.3 s after load
        "measured_seconds": 45.0,
    },
}
DEFAULT_PRESET = "entwurf"


def preset_id(value: Any) -> str:
    """The preset that renders now. Clients and stored jobs may still say "final"."""
    return value if value in PRESETS else DEFAULT_PRESET


# Size the start values were measured at
REFERENCE_PIXELS = 1216 * 896

SIZES: dict[str, tuple[int, int]] = {
    "quer": (1216, 896),
    "hoch": (896, 1216),
    "quadrat": (1024, 1024),
    "breit": (1344, 768),
    "story": (768, 1344),
    # More formats (2026-12-16): all multiples of 64, about 1–1.2 megapixels
    "vier-fuenf": (960, 1216),  # 4:5 (0.79)
    "drei-zwei": (1344, 896),  # 3:2
    "zwei-drei": (896, 1344),  # 2:3
    "kino": (1664, 704),  # 21:9 (2.36)
    "iphone": (704, 1536),  # iPhone wallpaper (19.5:9)
}
ALLOWED_SIZES = set(SIZES.values())

# ---- Image to image (lab 2026-12-16, LABOR.md b, e, f, g) ---------------------------
# Editing by instruction and retouching: Turbo, strength 1.0, same size (~70 s)
EDIT_STRENGTH = 1.0
# Own photo as the source image: strength slider (1.0 = Qwen takes the photo as a template
# and follows the prompt; below that more of the photo stays, with Turbo hardly any effect from ~0.7)
VORLAGE_STRENGTH = 0.8
VORLAGE_STRENGTH_MIN = 0.3
VORLAGE_STRENGTH_MAX = 1.0
# Upscaling a finished image: --image with strength 0 plus an upscaler, without sampling
UPSCALERS: dict[int, str] = {2: "realesrgan_x2plus_f16.ckpt", 4: "realesrgan_x4plus_f16.ckpt"}
# Guide values at 1216x896 for runs with an input image (measured in the lab, see LABOR.md)
RUN_KIND_SECONDS: dict[str, float] = {
    "entwurf-bild": 70.0,  # Turbo with an input image, strength 1.0 (measured 68.5–70.9 s)
    "hochskalieren-x2": 15.0,  # ESRGAN x2 of a finished image (measured 15.0 s)
    "hochskalieren-x4": 25.0,  # x4: not measured, estimated
}

GUIDANCE_SCALE = 1.0
SAMPLER_NAME = "DDIM Trailing"
SAMPLER_DDIM_TRAILING = 16
SEED_MODE_NAME = "Scale Alike"
SEED_MODE_SCALE_ALIKE = 2

# VAE decoding after the last step (measured ~7 s at 1216x896)
DECODE_SECONDS = 7.0

# To resolve the models without the network: entries for custom.json in the model folder.
# Without them the engine finds Qwen Image 2.1 offline only through a catalog cache.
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
]

# The (ad hoc signed) engine cannot read this folder; it then returns noise.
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

# Remaining time: mean duration of the last steps. The fanless Air gets slower under
# load (measured 4 -> 7 s per step), so the start would be too optimistic.
RATE_WINDOW_STEPS = 5

# Heat model for the remaining time (LABOR.md l): the Air throttles after ~60 s of full load.
# r(t) = r0 · (1 + (F − 1) · clamp((t − 30 s) / 90 s, 0, 1)); r0 = mean of the first
# 3 steps, t = time since step 1. Studio learns F (sustained / cool start) from long
# runs (timing.Waerme), start value 1.8 from the lab.
THERMAL_RAMP_START = 30.0
THERMAL_RAMP_SECONDS = 90.0
THERMAL_FACTOR = 1.8
THERMAL_FIRST_STEPS = 3
# From this ratio (last steps / first steps) the chip counts as "warm"
WARM_RATIO = 1.25

# Only these environment variables reach the engine process (no DRAWTHINGS_API_KEY or the like).
ENV_KEEP = ("HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "__CF_USER_TEXT_ENCODING")
SAFE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
PICTURE_FORMATS = ("PNG", "JPEG", "WEBP")  # what Studio and the engines write; Pillow knows many more
SIDE_FILE_SECONDS = 120  # how long a run is watched for its folder outside the work folder

PHASE_WAITING = "wartet"
PHASE_LOADING = "laedt_modell"
PHASE_SAMPLING = "rechnet"
PHASE_SAVING = "speichert"

# German prefix, kept for old imports; messages use msg("engine.not_ready_prefix")
NOT_READY = f"{ENGINE_LABEL} nicht bereit – "


# ---- Errors -----------------------------------------------------------------
class EngineError(Exception):
    """The run failed (job -> fehler)."""

    code: int | None = None  # exit code, if the engine itself ended with an error

    def __init__(self, *args: Any, reason: str = "") -> None:
        super().__init__(*args)
        self.reason = reason  # "memory", "crashed" or "empty" (it wrote nothing): for a place with its own words for it


class EngineUnavailable(EngineError):
    """Engine or models are missing (the job waits and is tried again later)."""


class EngineCancelled(EngineError):
    """The run was cancelled on request."""


# ---- Presets and invocation (Draw Things) -------------------------------------
def preset_config(
    preset: str,
    *,
    steps: int | None = None,
    upscaler: str | None = None,
    upscale_factor: int | None = None,
) -> dict[str, Any]:
    """Complete override for `--config-json` (JSGenerationConfiguration).

    `steps` overrides the step count (expert settings). `upscaler` with
    `upscale_factor` adds an ESRGAN upscaler (file in the model folder).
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
    """Extras for a run with input images (all optional).

    - `images`: paths for `--image`. The first one is the canvas if it has exactly
      the output size; more (or one in a different aspect ratio) act as references.
    - `strength`: `--strength` (only with an input image). 1.0 = edit/fill,
      0 = upscale only.
    - `steps`: step count instead of the preset's (with strength < 1 the CLI renders
      only part of it; progress reads N from "Sampling... k / N").
    - `model`: a different model than the preset's.
    - `upscaler`/`upscale_factor`: ESRGAN; the output is then `upscale_factor` times as large.
    - `kind`: the job's kind (`art`: text, bearbeiten, retusche, hochskalieren, vorlage). Engines that map kinds to their own options read it (stable-diffusion.cpp);
      Draw Things ignores it (it reads everything from the images and the strength).
    - `mask`: the retouch mask (white = change) next to the canvas; Draw Things ignores it
      (it reads the transparent spots of the canvas).
    - `refit`: the picture to change has a size no model renders: how the result goes back
      into it (image_tools.Refit). Only the queue reads it.
    """

    images: list[Path] = field(default_factory=list)
    strength: float | None = None
    steps: int | None = None
    model: str | None = None
    upscaler: str | None = None
    upscale_factor: int = 1
    kind: str | None = None
    mask: Path | None = None
    tuning: dict[str, Any] = field(default_factory=dict)
    refit: Any = None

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
    # Always set it (even empty), so that no recommended negative prompt applies.
    if negative_prompt_file is not None:
        argv += ["--negative-prompt-file", str(negative_prompt_file)]
    else:
        argv += ["--negative-prompt", ""]
    config = preset_config(preset, steps=opts.steps, upscaler=opts.upscaler, upscale_factor=opts.upscale_factor)
    if "guidance" in opts.tuning:
        config["guidanceScale"] = opts.tuning["guidance"]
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
    """Reason why this command is not offline, else None."""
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


# ---- Read the output -----------------------------------------------------------
class LineSplitter:
    """Splits the output stream into lines (\\n or \\r), without ANSI control codes.

    Incomplete lines stay in the buffer until the next piece, so a split UTF-8
    character or a split escape sequence stays intact.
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
    """Real progress of a run, read from the engine's lines.

    `step` is the step being rendered right now; `step - 1` steps are done. The
    Draw Things Engine reports "Sampling... k / N" when step k begins.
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
    # Duration of the VAE decoding at 1216x896 (measured per engine)
    decode_reference: float = DECODE_SECONDS
    # Start per step (step -> time), for the remaining time from the last steps
    step_marks: dict[int, float] = field(default_factory=dict)

    def update(self, line: str, now: float) -> bool:
        """Process one cleaned line. True if something changed."""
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
        """Step k begins (k-1 are done)."""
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
        """Seconds per step as soon as at least 2 steps are done.

        Mean over the last RATE_WINDOW_STEPS finished steps: if the chip gets slower
        under load, the remaining time follows.
        """
        done = self.done_steps if self.phase == PHASE_SAMPLING else 0
        if done < 2 or self.step is None or self.step_started is None:
            return None
        k = self.step
        j = max(1, k - RATE_WINDOW_STEPS)
        start = self.step_marks.get(j)
        if start is None:  # Intermediate state missing (lines merged): from the start
            j, start = 1, self.sampling_started
        if start is None or k <= j:
            return None
        elapsed = self.step_started - start
        if elapsed <= 0:
            return None
        return elapsed / (k - j)

    def first_rate(self) -> float | None:
        """r0: mean duration of the first 3 steps (cool chip), as soon as step 4 has begun."""
        if self.sampling_started is None:
            return None
        end = self.step_marks.get(THERMAL_FIRST_STEPS + 1)
        start = self.step_marks.get(1, self.sampling_started)
        if end is None or end <= start:
            return None
        return (end - start) / THERMAL_FIRST_STEPS

    def final_rate(self) -> float | None:
        """Mean duration of the last 5 steps of a finished run (sustained performance)."""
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
        """Do the steps get noticeably slower than at the start (throttling)?"""
        rate, r0 = self.step_rate(), self.first_rate()
        return rate is not None and r0 is not None and rate >= WARM_RATIO * r0

    def thermal_left(self, now: float, factor: float) -> float | None:
        """Seconds until the last step by the heat model (without decoding), else None."""
        r0 = self.first_rate()
        if r0 is None or self.sampling_started is None or self.step_started is None:
            return None
        factor = max(1.0, factor)
        t = self.step_started - self.sampling_started  # Start of the running step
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
                # Heat model (LABOR.md l): shown is max(model, last 5 steps).
                # Rather slightly too pessimistic than a "Done around …" that does not hold.
                model = self.thermal_left(now, thermal_factor)
                if model is not None:
                    return max(left, model + decode)
            if expected_total > 0 and self.steps:
                # The first steps run faster on the cool chip than the rest
                # (measured: final 4 -> 7 s/step). So the learned total
                # duration (sustained) counts in at first and loses weight with every
                # finished step. Never below the pure step calculation.
                w = self.done_steps / self.steps
                return left + (1 - w) * max(0.0, from_expected - left)
            return left
        return from_expected


@dataclass
class EngineResult:
    path: Path  # RGB PNG in the work folder, ready to be moved into the gallery
    seconds: float  # total time reported by the engine (else the measured time)
    workdir: Path
    engine: str = DRAWTHINGS_ID  # id of the engine that rendered the image


@dataclass
class EngineStatus:
    ready: bool
    detail: str | None = None
    models_missing: list[str] = field(default_factory=list)
    # Problems per file/folder (internal, for checking jobs); "_engine" = the program
    problems: dict[str, str] = field(default_factory=dict)
    # The chosen model, if this engine has several (internal)
    model: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"ready": self.ready, "detail": self.detail, "models_missing": list(self.models_missing)}

    def blocking(self, preset: str, kind: str | None = None) -> str | None:
        """Note if this preset cannot run right now (`kind`: the job kind; unused here)."""
        if self.problems.get("_engine"):
            return self.problems["_engine"]
        needed = (PRESETS[preset]["model"], TEXT_ENCODER, AUTOENCODER)
        bad = [f for f in needed if f in self.problems]
        if not bad:
            return None
        return msg("engine.not_ready_prefix") + " ".join(self.problems[f] for f in bad)


def _model_problem(path: Path, expected_size: int | None) -> str | None:
    name = path.name
    try:
        st = path.stat()
    except FileNotFoundError:
        return msg("engine.file_missing", name=name)
    except OSError:
        return msg("engine.file_unreadable", name=name)
    if not path.is_file():
        return msg("engine.not_a_file", name=name)
    if expected_size and st.st_size < expected_size:
        return msg("engine.file_incomplete", name=name)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        try:
            head = os.read(fd, len(SQLITE_MAGIC))
        finally:
            os.close(fd)
    except OSError:
        return msg("engine.file_unreadable", name=name)
    if head != SQLITE_MAGIC:
        return msg("engine.file_invalid", name=name)
    return None


def _as_rgb(source):
    """RGB copy of an open picture or of an image file."""
    from PIL import Image

    if isinstance(source, Image.Image):
        return source.convert("RGB")
    with Image.open(source, formats=PICTURE_FORMATS) as im:
        return im.convert("RGB")


def is_degenerate(path) -> bool:
    """Gray noise that the engine returns for unreadable weights.

    Measured: mean of all channels ~126-128, spread of the coarse structure (scaled
    down to 32x32) below 4. Real images are far above that; a bright area (e.g. a
    white background) does not fall below it because of the mean.
    """
    from PIL import Image, ImageStat

    small = _as_rgb(path).resize((32, 32), Image.Resampling.BOX)
    stat = ImageStat.Stat(small)
    flat = max(stat.stddev) < 6.0
    mid_gray = all(abs(m - 127.5) < 14 for m in stat.mean)
    return flat and mid_gray


def is_blank(path) -> bool:
    """An area without content at any brightness (black, white, dark gray …).

    E.g. black from NaN latents: the engine still ends with exit 0. The coarse
    structure (scaled down to 32x32) AND the full resolution are then practically
    constant. A real motif, even on a white background, has clearly more spread in
    both measures.
    """
    from PIL import Image, ImageStat

    rgb = _as_rgb(path)
    small = rgb.resize((32, 32), Image.Resampling.BOX)
    coarse_flat = max(ImageStat.Stat(small).stddev) < 1.5
    return coarse_flat and max(ImageStat.Stat(rgb).stddev) < 3.0


# ---- Shared interface -----------------------------------------------------
class ImageEngine:
    """An image engine as its own process per job.

    Subclasses set `id`, `label`, `version` and implement `check`, `build_command`
    and as needed `new_progress`, `environment`, `error_message`, `output_path`,
    `metadata` and the hooks `_before_run`/`_after_run`.
    """

    id: str = "engine"
    label: str = ENGINE_LABEL
    # Short name in messages ("Image engine is missing: …"); the default follows the UI language
    short_label: str = ENGINE_LABEL
    version: str | None = None
    # Output streams progress is read from
    progress_streams: tuple[str, ...] = ("stdout",)
    # Output streams whose last lines go into error messages
    tail_streams: tuple[str, ...] = ("stderr",)
    # Is a negative prompt passed to the engine (as a private file)?
    uses_negative_prompt: bool = True
    # Must every command contain --local --offline --no-download-missing?
    offline_args_required: bool = True
    # Keep the Mac awake while the process runs: (pid) -> handle; release(handle) at the end
    keep_awake: Callable[[int], Any] | None = None
    keep_awake_release: Callable[[Any], None] | None = None
    # Last result of check() that the job queue saw (jobs.set_engine_status): for capabilities()
    last_status: EngineStatus | None = None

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

    # ---- From subclasses ------------------------------------------------
    def check(self) -> EngineStatus:  # pragma: no cover - abstract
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
    ) -> list[str]:  # pragma: no cover - abstract
        raise NotImplementedError

    def new_progress(self, preset: str, width: int, height: int, steps: int | None = None) -> EngineProgress:
        n = int(PRESETS[preset]["steps"]) if steps is None else int(steps)
        return EngineProgress(steps=n, width=width, height=height, started=self.clock())

    def environment(self) -> dict[str, str]:
        return reduced_env()

    def error_message(self, code: int, tail: list[str]) -> str:
        return _error_message(code, tail)

    def error_reason(self, code: int, tail: list[str]) -> str:
        """`EngineError.reason` of a run that ended with an error."""
        name = signal_name(code)
        # Studio did not end it, so the system did: that is what it does with a program that takes too much memory
        return "memory" if name == "SIGKILL" else "crashed" if name else ""

    def output_path(self, progress: EngineProgress, workdir: Path, output: Path) -> Path:
        """After exit 0: path of the finished PNG (or EngineError)."""
        if progress.wrote is None:
            raise EngineError(msg("engine.no_image_written"), reason="empty")
        return output

    def describe(self, preset: str, kind: str | None = None, references: int = 0) -> dict[str, Any]:
        """Model per preset (for /api/presets) and kind of run."""
        p = PRESETS[preset]
        return {"model": p["model"], "model_name": p["model_name"], "steps": p["steps"]}

    def metadata(self, preset: str, options: RunOptions | None = None) -> dict[str, Any]:
        """Settings for an image's metadata."""
        return {"engine": self.id, "engine_label": self.label, "engine_version": self.version}

    def upscaler_problem(self, factor: int) -> str | None:
        """Reason why upscaling with this factor does not work (file missing), else None."""
        return msg("engine.cannot_upscale")

    def offline_problem(self, argv: list[str]) -> str | None:
        """Reason why this command is not offline (the run is refused), else None."""
        return offline_violation(argv) if self.offline_args_required else None

    def capabilities(self, status: EngineStatus | None = None) -> dict[str, Any]:
        """What this engine can do right now (for /api/status "features").

        Base (Draw Things): every kind of job works; upscaling per factor when its file is
        there. `reason` comes from the last check (`status`, else `last_status`): program
        missing -> "engine_missing", model files -> "model_missing", anything else that
        blocks -> "not_ready"; None when ready or not checked yet. No subprocess, no hashing.
        """
        st = status if status is not None else self.last_status
        reason = None
        if st is not None and not st.ready:
            problems = st.problems or {}
            if "_engine" in problems:
                reason = "engine_missing" if not self.binary.is_file() else "not_ready"
            elif st.models_missing or any(not k.startswith("_") for k in problems):
                reason = "model_missing"
            else:
                reason = "not_ready"
        return {
            "supported": True,
            "available": bool(st.ready) if st is not None else None,
            "reason": reason,
            "model": None,
            "model_name": None,
            "img2img": True,
            "edit": True,
            "inpaint": True,
            "references": True,
            "upscale": {str(f): self.upscaler_problem(f) is None for f in (2, 4)},
        }

    def change_model(self, kind: str, references: int = 0) -> dict[str, str] | None:
        """{id, name} of the installed model that does this run because the chosen one cannot, else None."""
        return None

    def art_problem(self, art: str, references: int = 0) -> str | None:
        """Reason why a job of this kind cannot run on this engine (job -> 409), else None."""
        return None

    def memory_needed(self, preset: str, kind: str | None = None, references: int = 0,
                      probe: bool = False) -> int | None:
        """RAM a run of this preset (and job kind) needs (memory gate); None = the gate's own table."""
        return None

    def verify_models(self, argv: list[str], options: RunOptions) -> None:
        """Enterprise: only approved, unchanged model files (EngineError otherwise). The other modes check nothing here."""

    def message_label(self) -> str:
        """Short name for messages: a subclass's own name, else "Image engine" in the UI language."""
        return msg("engine.label") if self.short_label == ENGINE_LABEL else self.short_label

    def _before_run(self) -> Any:
        return None

    def _after_run(self, state: Any, normal_exit: bool) -> None:
        return None

    async def _watch_side_files(self, pid: int, state: Any) -> None:
        """While the program runs: remember what it creates outside the work folder."""

    # ---- Work folder ----------------------------------------------------
    def clean_work_dir(self) -> None:
        """Remove leftovers of cancelled runs (prompts, half images)."""
        try:
            entries = list(self.work_dir.iterdir())
        except FileNotFoundError:
            return
        for entry in entries:
            # tmp: folders of 3.0 builds that did not name them; they can hold a video and its voice
            if entry.is_dir() and not entry.is_symlink() and entry.name.startswith(("lauf-", "eingabe-", "video-", "tmp")):
                shutil.rmtree(entry, ignore_errors=True)

    # ---- Orphaned engine (server stopped hard) --------------------------------
    @property
    def pid_file(self) -> Path:
        return self.work_dir / "engine.pid"

    def _record_pid(self, pid: int) -> None:
        """Record PID and start time of the running engine process (for kill_orphan)."""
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
            log.exception("Could not write engine.pid")

    def _clear_pid(self, pid: int) -> None:
        try:
            data = json.loads(self.pid_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and data.get("pid") == pid:
            self.pid_file.unlink(missing_ok=True)

    def kill_orphan(self, grace_seconds: float = TERMINATE_GRACE_SECONDS) -> bool:
        """Stop an engine that survived a hard server stop.

        Runs at start, before the work folder is emptied. Otherwise it keeps rendering
        unnoticed (~10-16 GB) and the memory rule breaks. True = stopped.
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
        if platform_support.IS_WINDOWS:
            if isinstance(pid, int) and pid > 1 and platform_support.pid_alive(pid) \
                    and platform_support.same_process(pid, data, self.binary.name):
                log.warning("Stopping orphaned image engine (PID %s)", pid)
                killed = platform_support.terminate_tree(pid, grace_seconds)
            self.pid_file.unlink(missing_ok=True)
            return killed
        if isinstance(pid, int) and pid > 1 and _alive(pid):
            lstart = _process_lstart(pid)
            same = bool(data.get("lstart")) and lstart == data.get("lstart")
            if not data.get("lstart"):  # Start time unknown: recognize it by the program name
                comm = _process_comm(pid)
                if data.get("comm"):
                    same = bool(comm) and comm == data.get("comm")
                else:
                    same = bool(comm) and Path(comm).name == (data.get("binary") or self.binary.name)
            if same:
                log.warning("Stopping orphaned image engine (PID %s)", pid)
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

    # ---- Run ------------------------------------------------------------------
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
        """Render one image. Raises EngineError, EngineUnavailable or EngineCancelled."""
        if preset not in PRESETS:
            raise EngineError(msg("engine.unknown_quality"))
        opts = options or RunOptions()
        # The engines work in steps of 64 pixels. A picture that is only enlarged may have any
        # size (one from the image editor): its edges are repeated for the run and cut off again
        run_w, run_h = -(-width // 64) * 64, -(-height // 64) * 64
        padded = (run_w, run_h) != (width, height)
        if padded and not (opts.upscaler and opts.strength == 0 and opts.images):
            raise EngineError(msg("engine.size_multiple_64"))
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
                raise EngineError(msg("engine.input_missing"))

        self.work_dir.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix="lauf-", dir=self.work_dir))  # 0700
        ok = False
        try:
            prompt_file = _private_file(workdir / "prompt.txt", prompt)
            neg_file = None
            if negative_prompt and self.uses_negative_prompt:
                neg_file = _private_file(workdir / "negativ.txt", negative_prompt)
            raw = workdir / "roh.png"
            if padded:
                canvas = workdir / "canvas.png"
                await asyncio.to_thread(_pad_canvas, Path(opts.images[0]), canvas, run_w, run_h)
                opts = replace(opts, images=[canvas, *opts.images[1:]])
            argv = self.build_command(
                preset=preset,
                width=run_w,
                height=run_h,
                seed=seed,
                prompt_file=prompt_file,
                negative_prompt_file=neg_file,
                output=raw,
                options=opts,
            )
            await asyncio.to_thread(self.verify_models, argv, opts)
            # Upscaling without sampling: no step (progress: loading, then saving)
            steps = 0 if (opts.upscaler and opts.strength == 0) else opts.steps
            progress = self.new_progress(preset, run_w, run_h, steps)
            if on_progress:
                on_progress(progress)
            seconds, produced = await self._run(argv, workdir, raw, progress, on_progress, cancel)
            if not produced.is_file():
                raise EngineError(msg("engine.no_image_written"), reason="empty")
            final = workdir / "bild.png"
            out_w, out_h = opts.output_size(width, height)
            await asyncio.to_thread(_finalize_png, produced, final, *opts.output_size(run_w, run_h),
                                    crop=(out_w, out_h))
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
        violation = self.offline_problem(argv)
        if violation:
            # Never to the network: rather let the job fail
            raise EngineError(msg("engine.not_offline", violation=violation))
        from . import engine_files
        try:
            await asyncio.to_thread(engine_files.verify, argv[0])
        except PermissionError as exc:
            raise EngineError(str(exc)) from exc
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
                # own process group: cancelling hits everything (POSIX: start_new_session=True)
                **platform_support.popen_group_kwargs(),
            )
        except FileNotFoundError as exc:
            self._after_run(hook_state, False)
            raise EngineUnavailable(msg("engine.binary_missing", label=self.message_label(),
                                        binary=self.binary)) from exc
        except PermissionError as exc:
            self._after_run(hook_state, False)
            raise EngineUnavailable(msg("engine.binary_not_executable", label=self.message_label(),
                                        binary=self.binary)) from exc
        except OSError as exc:
            self._after_run(hook_state, False)
            raise EngineUnavailable(msg("engine.start_failed", label=self.message_label(), error=exc)) from exc

        # Windows: the child dies with the server (job object); POSIX: nothing to do
        platform_support.kill_with_parent(proc)
        tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        readers = [
            asyncio.create_task(self._read_stream(
                stream, progress if name in self.progress_streams else None, on_progress,
                tail if name in self.tail_streams else None))
            for name, stream in (("stdout", proc.stdout), ("stderr", proc.stderr))
        ]
        side_task = asyncio.create_task(self._watch_side_files(proc.pid, hook_state))
        wait_task = asyncio.create_task(proc.wait())
        cancel_task = asyncio.create_task(cancel.wait()) if cancel is not None else None
        normal_exit = False
        produced = output
        awake = None
        if self.keep_awake is not None:
            try:
                awake = self.keep_awake(proc.pid)  # caffeinate -i -w <pid>
            except Exception:  # noqa: BLE001 - keeping awake is optional
                log.exception("caffeinate for the engine run failed")
        try:
            await asyncio.to_thread(self._record_pid, proc.pid)
            waiters = {wait_task} | ({cancel_task} if cancel_task else set())
            done, _ = await asyncio.wait(waiters, timeout=self.timeout_seconds, return_when=asyncio.FIRST_COMPLETED)
            if wait_task not in done:
                await self._terminate(proc)
                if cancel_task is not None and cancel_task in done:
                    raise EngineCancelled(msg("engine.cancelled"))
                minutes = round(self.timeout_seconds / 60)
                raise EngineError(msg("engine.timeout", minutes=str(minutes)))
            await _finish_readers(*readers)
            code = proc.returncode
            normal_exit = code == 0
            if code != 0:
                failure = EngineError(self.error_message(code, list(tail)), reason=self.error_reason(code, list(tail)))
                failure.code = code
                raise failure
            produced = self.output_path(progress, workdir, output)
        finally:
            if proc.returncode is None:
                # e.g. the server is stopping (CancelledError): stop the process group cleanly
                await self._terminate(proc)
            if proc.returncode is not None:
                self._clear_pid(proc.pid)
            for t in (*readers, side_task, wait_task, cancel_task):
                if t is not None and not t.done():
                    t.cancel()
            if awake is not None and self.keep_awake_release is not None:
                try:
                    self.keep_awake_release(awake)
                except Exception:  # noqa: BLE001
                    pass
            self._after_run(hook_state, normal_exit)
        # Duration for timing.json and the metadata: Studio wall clock from process start
        # to the end (program start, loading, rendering, decoding, saving) = the
        # time you wait. draw-things-cli's own report ("Total
        # generation time") starts only inside the program; it stays in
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
                except Exception:  # noqa: BLE001 - the display must not disturb the run
                    log.exception("Could not report progress")
            if not chunk:
                return

    async def _terminate(self, proc: asyncio.subprocess.Process) -> None:
        """SIGTERM to the process group, SIGKILL after a grace period (Windows: taskkill /T /F)."""
        if platform_support.IS_WINDOWS:
            await platform_support.terminate_tree_async(proc, TERMINATE_GRACE_SECONDS)
            return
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


# ---- Versions: folder plus symlink --------------------------------------------------
@dataclass
class EngineChoice:
    """Which engine applies: program, version and expected checksum."""

    binary: Path
    version: str
    sha256: str | None
    released: bool
    via_link: bool


def read_releases(engine_root: Path) -> dict[str, dict[str, Any]]:
    """engine/freigaben.json: {version: {sha256, geprueft_am, ergebnis}} (written by engine_check)."""
    try:
        data = json.loads((Path(engine_root) / ENGINE_RELEASES_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)}


def listed_sha256(engine_root: Path, version: str) -> str | None:
    """The checksum of a version in freigaben.json, if it is one."""
    entry = read_releases(engine_root).get(version)
    sha = entry.get("sha256") if entry else None
    return sha.strip().lower() if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha.strip().lower()) else None


def release_sha256(engine_root: Path, version: str) -> str | None:
    """Released checksum of a version (built-in or noted by engine_check).

    Whoever can swap the program in the engine folder can also change freigaben.json. So for
    the built-in version ENGINE_SHA256 always applies, and for another one the list outside
    the Studio folder (`engine_files`).
    """
    listed = listed_sha256(engine_root, version)
    if version == ENGINE_VERSION:
        if listed is not None and listed != ENGINE_SHA256:
            log.warning("engine/%s lists a different checksum for %s than Cloudfree Studio; the built-in one applies",
                        ENGINE_RELEASES_FILE, version)
        return ENGINE_SHA256
    from . import engine_files

    checksum = engine_files.released_sha256(engine_root, version)
    if checksum != listed:
        log.warning("engine/%s lists a different checksum for %s than the one noted at the release: it does not count",
                    ENGINE_RELEASES_FILE, version)
    return checksum


def current_link(engine_root: Path) -> Path:
    """Symlink to the active version: engine/current (new installs) or engine/aktuell (legacy).

    An existing link wins; without one, the layout of STUDIO_HOME decides (config.detect_layout).
    """
    root = Path(engine_root).expanduser()
    for name in (ENGINE_CURRENT_LINK_EN, ENGINE_CURRENT_LINK):
        if (root / name).is_symlink() or (root / name).exists():
            return root / name
    from .config import LAYOUT_LEGACY, detect_layout

    legacy = detect_layout(root.parent) == LAYOUT_LEGACY
    return root / (ENGINE_CURRENT_LINK if legacy else ENGINE_CURRENT_LINK_EN)


def resolve_engine(engine_root: Path) -> EngineChoice:
    """engine/current (legacy: engine/aktuell) -> engine/<version>/draw-things-cli; without a symlink the built-in version.

    The symlink is resolved at start: a switch applies only after a restart, and a
    running server never renders with a half-swapped program.
    """
    root = Path(engine_root).expanduser()
    link = current_link(root)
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
    """Version folders below engine/ (with draw-things-cli inside)."""
    root = Path(engine_root).expanduser()
    try:
        entries = sorted(p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink()
                         and (p / ENGINE_BINARY_NAME).is_file())
    except OSError:
        return []
    return entries


# ---- Draw Things Engine -------------------------------------------------------
class DrawThingsEngine(ImageEngine):
    """`draw-things-cli` with the converted .ckpt files (without the app, offline)."""

    id = DRAWTHINGS_ID
    label = DRAWTHINGS_LABEL
    version = ENGINE_VERSION
    # At CFG 1.0 the engine does not compute the negative branch (lab a: the same seed
    # with and without a negative prompt differs only by run noise). So
    # `--negative-prompt ""` always goes along, so that no recommended negative prompt applies.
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
        # Version from the folder name (engine/<version>/); without one the built-in version
        self.version = version or ENGINE_VERSION
        # For a new version without a release (engine_check) image jobs are blocked
        self.released = released
        self.models_dir = Path(models_dir).expanduser()
        # Expected checksum of the program (None = do not check, e.g. in tests)
        self.expected_sha256 = (expected_sha256 or "").strip().lower() or None
        self._binary_key: tuple[int, int, int] | None = None
        self._binary_sha256: str | None = None
        self.model_sizes = MODEL_SIZES if model_sizes is None else model_sizes
        # Folder where the engine creates <UUID>/config.sqlite3 per run (True = find it out)
        self._cli_temp_dir = cli_temp_dir
        # Empty folder the engine creates on the side (~/Documents/Models)
        self.side_effect_dir = side_effect_dir if side_effect_dir is not None else Path.home() / "Documents" / "Models"

    # ---- State ---------------------------------------------------------------
    def check(self) -> EngineStatus:
        """Check the program and model files (fast, reads only a few bytes)."""
        problems: dict[str, str] = {}
        label = msg("engine.label")
        if not self.binary.is_file():
            problems["_engine"] = msg("engine.binary_missing", label=label, binary=self.binary)
        elif not os.access(self.binary, os.X_OK):
            problems["_engine"] = msg("engine.binary_not_executable", label=label, binary=self.binary)
        elif not self.released:
            problems["_engine"] = msg("engine.not_released", version=self.version)
        elif self.binary_integrity()["state"] == "abweichend":
            problems["_engine"] = msg("engine.checksum_mismatch", version=self.version)

        models_dir = self.models_dir
        missing: list[str] = []
        if FORBIDDEN_MODELS_DIR_PART in models_dir.resolve().as_posix():
            problems["_engine"] = msg("engine.models_dir_protected")
        elif not models_dir.is_dir():
            missing = list(REQUIRED_MODELS)
            for name in REQUIRED_MODELS:
                problems[name] = msg("engine.file_missing", name=name)
            problems.setdefault("_dir", msg("engine.models_dir_missing", path=models_dir))
        else:
            for name in REQUIRED_MODELS:
                problem = _model_problem(models_dir / name, self.model_sizes.get(name))
                if problem:
                    problems[name] = problem
                    missing.append(name)
            if not self._ensure_custom_json():
                problems["_engine"] = msg("engine.custom_json_failed", path=models_dir)

        details: list[str] = []
        if "_engine" in problems:
            details.append(problems["_engine"])
        if "_dir" in problems:
            details.append(problems["_dir"])
        elif missing:
            details.extend(problems[m] for m in missing)
        problems.pop("_dir", None)
        ready = not problems
        detail = None if ready else msg("engine.not_ready_prefix") + " ".join(details)
        return EngineStatus(ready=ready, detail=detail, models_missing=missing, problems=problems)

    def binary_integrity(self, refresh: bool = True) -> dict[str, Any]:
        """sha256 of the program against the checked version (recomputed when the file changes).

        refresh=False returns only the last result (for /api/status, without hashing).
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
                log.warning("draw-things-cli does not match the checked checksum")
        actual = self._binary_sha256
        state = "ok" if actual == self.expected_sha256 else ("abweichend" if actual else "fehlt")
        return {"state": state, "sha256": _short(actual), "expected": _short(self.expected_sha256)}

    def _ensure_custom_json(self) -> bool:
        """Create or complete custom.json with the two Qwen Image entries."""
        path = self.models_dir / "custom.json"
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            existing = []
        except (OSError, ValueError):
            log.warning("custom.json in the model folder is not readable; left unchanged")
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
            log.exception("Could not write custom.json")
            return False
        return True

    # ---- Invocation ------------------------------------------------------------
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

    def verify_models(self, argv: list[str], options: RunOptions) -> None:
        from . import enterprise
        names = [argv[argv.index("--model") + 1], TEXT_ENCODER, AUTOENCODER]
        if options.upscaler:
            names.append(options.upscaler)
        try:
            for name in names:
                enterprise.verify_component(self.models_dir / name)
        except PermissionError as exc:
            raise EngineError(str(exc)) from exc

    def upscaler_problem(self, factor: int) -> str | None:
        name = UPSCALERS.get(int(factor))
        if name is None:
            return msg("engine.upscale_factor")
        path = self.models_dir / name
        try:
            size = path.stat().st_size
        except OSError:
            return msg("engine.upscaler_missing", name=name)
        if size < 1_000_000:
            return msg("engine.upscaler_incomplete", name=name)
        return None

    def metadata(self, preset: str, options: RunOptions | None = None) -> dict[str, Any]:
        p = PRESETS[preset]
        opts = options or RunOptions()
        model = opts.model or p["model"]
        names = {TURBO_MODEL: "Qwen Image 2.1 Turbo"}
        return {
            **super().metadata(preset, options),
            "model": model,
            "model_name": names.get(model, p["model_name"]),
            "steps": int(opts.steps if opts.steps is not None else p["steps"]),
            "seed_mode": SEED_MODE_NAME,
            "shift": p["shift"],
            "resolution_dependent_shift": p["resolution_dependent_shift"],
            "sampler": SAMPLER_NAME,
            "guidance_scale": opts.tuning.get("guidance", GUIDANCE_SCALE),
        }

    # ---- Clean up after cancelling -----------------------------------------
    def _before_run(self) -> tuple[set[str], bool]:
        return self._cli_temp_snapshot(), self.side_effect_dir.exists()

    def _after_run(self, state: tuple[set[str], bool], normal_exit: bool) -> None:
        temp_before, side_effect_existed = state
        if not normal_exit:
            self._cleanup_cli_temp(temp_before)
        self._clean_side_files()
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
        """After a cancel <UUID>/config.sqlite3 is left behind (TMPDIR is ignored)."""
        root = self._cli_temp_root()
        if root is None:
            return
        try:
            entries = [e for e in root.iterdir() if UUID_RE.match(e.name) and e.name not in before]
        except OSError:
            return
        for entry in entries:
            self._remove_side_folder(entry)

    @staticmethod
    def _remove_side_folder(entry: Path) -> bool:
        """Remove <UUID>/config.sqlite3* if nothing else lies in it and no program has it open. True if it is gone."""
        try:
            if entry.is_symlink() or not entry.is_dir():
                return not entry.exists()
            files = list(entry.iterdir())
            # The person can run draw-things-cli too: while it runs, it has its own file open
            if files and all(f.name.startswith("config.sqlite3") for f in files) and _opened_by(files) == set():
                shutil.rmtree(entry)
                return True
        except OSError:
            pass
        return False

    @property
    def side_files(self) -> Path:
        return self.work_dir / "side-files.json"

    async def _watch_side_files(self, pid: int, state: tuple[set[str], bool]) -> None:
        """Note the folder of this run outside the work folder: a server that is killed cannot remove it any more,
        but the next one can. Only a folder whose files this very program has open counts as its own."""
        root = self._cli_temp_root()
        if root is None:
            return
        looks: dict[str, int] = {}
        for _ in range(SIDE_FILE_SECONDS):
            for name in self._cli_temp_snapshot() - state[0]:
                looks[name] = looks.get(name, 0) + 1
                if looks[name] > 10:  # of another program; lsof costs some tenths of a second each time
                    continue
                files = await asyncio.to_thread(lambda folder=root / name: list(folder.glob("config.sqlite3*")))
                if files and pid in (await asyncio.to_thread(_opened_by, files) or ()):
                    try:
                        self.side_files.write_text(json.dumps([name]), encoding="utf-8")
                    except OSError:
                        log.exception("Could not write %s", self.side_files.name)
                    return
            await asyncio.sleep(1)

    def _clean_side_files(self) -> None:
        """Remove the noted folder of the last run, now or at the next start of the server."""
        try:
            names = json.loads(self.side_files.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            names = []
        root = self._cli_temp_root()
        for name in names if isinstance(names, list) and root else ():
            if isinstance(name, str) and UUID_RE.match(name) and not self._remove_side_folder(root / name):
                log.warning("A folder of the image engine in the temporary folder was left: it is in use or holds other files")
        self.side_files.unlink(missing_ok=True)

    def clean_work_dir(self) -> None:
        super().clean_work_dir()
        self._clean_side_files()

    def _cleanup_side_effect(self, existed_before: bool) -> None:
        """The engine creates an empty folder ~/Documents/Models. New and empty: remove it again."""
        if existed_before:
            return
        try:
            self.side_effect_dir.rmdir()  # only if empty
        except OSError:
            pass


# Older name
Engine = DrawThingsEngine


# ---- Helpers ------------------------------------------------------------------
def _short(value: str | None) -> str | None:
    return f"{value[:8]}…{value[-5:]}" if value else None


def _alive(pid: int) -> bool:
    if platform_support.IS_WINDOWS:
        return platform_support.pid_alive(pid)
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
    """Start time according to ps: tells the process apart from a later one with the same PID."""
    if platform_support.IS_WINDOWS:
        return platform_support.process_identity(pid)["lstart"]
    return _ps_field(pid, "lstart")


def _process_comm(pid: int) -> str:
    if platform_support.IS_WINDOWS:
        return platform_support.process_identity(pid)["comm"]
    return _ps_field(pid, "comm")


def _private_file(path: Path, text: str) -> Path:
    # O_BINARY and newline="" keep the bytes exact on Windows (no CRLF translation)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


def reduced_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in ENV_KEEP or k.startswith("LC_")}
    env["PATH"] = SAFE_PATH
    return env


def _opened_by(files: list[Path]) -> set[int] | None:
    """The programs that have one of these files open. None if macOS does not say."""
    if not platform_support.IS_MACOS:  # Draw Things runs only there
        return set()
    try:
        out = subprocess.run(["/usr/sbin/lsof", "-w", "-t", "--", *map(str, files)],
                             capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode and out.stderr.strip():
        return None
    return {int(line) for line in out.stdout.split() if line.isdecimal()}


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
    """Read the remaining output. If a grandchild keeps the pipe open, do not wait forever."""
    try:
        await asyncio.wait_for(asyncio.gather(*tasks), 5.0)
    except asyncio.TimeoutError:
        log.warning("Output of the image engine was not read completely")


# Exit codes 128+n of a shell or wrapper for a program ended by a signal. The numbers are
# the same on macOS and Linux; Windows' `signal` module knows only a few of them, so the
# names are fixed here and the message reads the same on every OS.
CRASH_EXIT_SIGNALS = {133: "SIGTRAP", 134: "SIGABRT", 137: "SIGKILL", 139: "SIGSEGV"}


def signal_name(code: int) -> str | None:
    """Name of the signal for exit code < 0 or 128+n (crash), else None."""
    if code in CRASH_EXIT_SIGNALS:
        return CRASH_EXIT_SIGNALS[code]
    if code < 0:
        try:
            return signal.Signals(-code).name
        except ValueError:
            return f"Signal {-code}"
    return None


def _error_message(code: int, stderr: list[str]) -> str:
    text = "\n".join(stderr)
    first_error = next((line[len("Error:"):].strip() for line in stderr if line.startswith("Error:")), "")
    name = signal_name(code)
    if name:
        return msg("engine.crashed", signal=name)
    if code == 64 or "Could not resolve --model" in text:
        return msg("engine.model_not_found")
    if "Missing model files" in text:
        files = [line.lstrip("- ").strip() for line in stderr if line.lstrip().startswith("- ")]
        return msg("engine.model_files_missing", files=", ".join(files) if files else msg("engine.see_models_dir"))
    if "multiples of 64" in text:
        return msg("engine.size_multiple_64")
    if "configuration override JSON" in text:
        return msg("engine.config_rejected")
    detail = first_error or (stderr[-1] if stderr else "")
    detail = detail[:300]
    if detail:
        return msg("engine.error_code_detail", code=str(code), detail=detail)
    return msg("engine.error_code", code=str(code))


def log_reason(exc: BaseException) -> str:
    """What went wrong, for the log: never a line the engine wrote, it can quote the prompt."""
    if isinstance(exc, EngineError):
        return f"exit code {exc.code}" if exc.code is not None else str(exc)
    return type(exc).__name__


def _degenerate_message(kind: str) -> str:
    """Error text for an unusable result: "noise" (gray noise) or "blank" (single color).

    Draw Things returns both when it cannot read the weights.
    """
    return msg("engine.degenerate_noise" if kind == "noise" else "engine.degenerate_blank")


def result_problem(source) -> str | None:
    """"noise" or "blank" for a picture the engine returns when it cannot read the weights, else None."""
    return "noise" if is_degenerate(source) else "blank" if is_blank(source) else None


def check_result(result, source=None) -> None:
    """Refuse an unusable result. A plain input (white page, black film frame) may give a plain result."""
    kind = result_problem(result)
    if kind and (source is None or result_problem(source) is None):
        raise EngineError(_degenerate_message(kind))


def _pad_canvas(source: Path, target: Path, width: int, height: int) -> None:
    """The picture in the top left corner; its last column and row fill the rest."""
    from PIL import Image

    try:
        with Image.open(source, formats=PICTURE_FORMATS) as im:
            picture = im.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise EngineError(msg("engine.input_missing")) from exc
    w, h = picture.size
    canvas = Image.new("RGB", (width, height))
    canvas.paste(picture, (0, 0))
    if width > w:
        canvas.paste(picture.crop((w - 1, 0, w, h)).resize((width - w, h)), (w, 0))
    if height > h:
        canvas.paste(canvas.crop((0, h - 1, width, h)).resize((width, height - h)), (0, h))
    canvas.save(target, "PNG")


def _finalize_png(
    raw: Path,
    final: Path,
    width: int,
    height: int,
    crop: tuple[int, int] | None = None,
) -> None:
    """Check the result and store it as an RGB PNG (the engine writes alpha).

    Rejected are gray noise (`is_degenerate`) and single-color areas (`is_blank`,
    e.g. black from NaN). The engine ends with exit 0 then; without this check a
    broken sheet would land in the gallery and in timing.json as "done".
    """
    from PIL import Image

    try:
        with Image.open(raw, formats=PICTURE_FORMATS) as im:
            im.load()
            size = im.size
            rgb = im.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise EngineError(msg("engine.result_unreadable")) from exc
    if size != (width, height):
        raise EngineError(msg("engine.wrong_size", width=str(size[0]), height=str(size[1])))
    check_result(raw)
    if crop and crop != size:
        rgb = rgb.crop((0, 0, *crop))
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
