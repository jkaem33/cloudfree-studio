"""The stable-diffusion.cpp image engine (Windows and Linux): `sd-cli` as its own process per job.

On a Mac with Apple silicon Studio keeps the Draw Things Engine (engine.py); this engine
is the default everywhere else (`image_engines.default_image_engine_id`). It plugs into
the same seam: `SdCppEngine` subclasses `engine.ImageEngine`, so the job queue, the work
folder, private prompt files, the PID file for orphans, cancelling and the result checks
(`_finalize_png`: exact size, no gray noise, no single-color sheet) are the shared ones.

Program: the official release build of leejet/stable-diffusion.cpp from the catalog
(`sd.cpp-<os>-x64-<cpu|vulkan|cuda12>`, unpacked to `<engine>/sd.cpp/<build>/`, pointer
`<engine>/sd.cpp/current` as a symlink or a text file). `STUDIO_SDCPP_BIN` names another
`sd-cli` explicitly (tests use a Python fake). `sd-server` (a network server) is never used.

Models: catalog entries with `backend: "sdcpp"` (`role: "image"` / `"upscale"`). Their
`sdcpp` block says which file is the diffusion model per quality preset, which the text
encoder (`--llm`), the VAE and the vision part (`--llm_vision`, for editing), how many
steps with which CFG and sampler, and what the model can do (img2img, edit, inpaint,
references). The active model: `active.image` in the model state file if it is installed,
else the first installed one in catalog order.

How a job kind becomes a command (see SPEC.md and the contract):

- text: `--diffusion-model --llm --vae --prompt-file -W -H --seed --steps --cfg-scale
  [--sampling-method] [--scheduler] [--sigmas] --disable-image-metadata -o`
- verfeinern / vorlage: plus `--init-img <canvas> --strength <s>` (the preset's own steps;
  sd.cpp samples about steps × strength of them)
- bearbeiten (edit by instruction): `-r <canvas>` (+ `--llm_vision`) when the model can edit,
  else the job is refused when it is created (`art_problem` -> 409)
- retusche: `--init-img <opaque canvas> --mask <mask> --strength 1.0`; the mask (white =
  change) comes from the job or from the transparent spots of the canvas
- references (characters, photos): `-r` per image when the model takes references, else
  ignored (metadata `references_ignored`)
- hochskalieren: `-M upscale --upscale-model <file> -i <canvas> -o`; 2x with only an x4
  model = x4, then a Lanczos downscale to exactly 2x

The workspace tools (creative.py, sdcpp_session.py) do not go through `generate` but describe one
run as a `Shot`; `shot_command` turns it into arguments and `shoot` runs it:

- a picture with a chosen catalog model, a first picture, references and styles (LoRA:
  `--lora-model-dir <folder>` plus `<lora:name:weight>` at the end of the prompt file)
- a guided picture: `-m <SD 1.5> --control-net <file> --control-image <map> --control-strength`
- a clip: `-M vid_gen` with `--t5xxl`, `--flow-shift`, `--video-frames`, `--fps`. sd-cli writes the
  frames as numbered PNG files into the folder of the run (lossless, no video codec of the build
  needed); creative.py encodes the MP4
- one enlarged picture: `-M upscale`

Offline: `offline_problem` refuses every option that could reach the network (`--autodl`,
`--allow-download-*`, `--download-threads`, `--rpc-servers`, DGL mode, previews written
elsewhere) and the child gets a filtered environment (no HF_*, no proxies, no SSL config).
`--disable-image-metadata` always: sd.cpp would write the prompt into the PNG; Studio adds
its own metadata afterwards like for Draw Things.

Progress: the bars sd-cli prints on stdout (examples/common + src/core/console_output.cpp at
the pinned build): `\\r  |=====>     | 3/8 - 2.15s/it - ETA 00:12\\033[K`. "k/N" counts finished
steps; bars drawn with "#" are weight loading (MB/s). The final "save result image 0 to
'<path>' (success)" line marks the saved file. Studio's own wall clock is the run time.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import re
import shlex
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from . import catalog as catalog_mod
from . import hardware, i18n, platform_support
from .catalog import Catalog, Entry
from .engine import (
    DEFAULT_TIMEOUT_SECONDS,
    PHASE_SAMPLING,
    PHASE_SAVING,
    PRESETS,
    EngineError,
    EngineProgress,
    EngineStatus,
    ImageEngine,
    RunOptions,
    _error_message,
    signal_name,
)
from .i18n import msg
from .model_download import installed_variant
from .timing import change_kind, register_guides

log = logging.getLogger("studio.sdcpp")

SDCPP_ID = "sdcpp"
SDCPP_LABEL = "stable-diffusion.cpp"
# Folder below the engine root: <engine>/sd.cpp/<build>/ and the pointer <engine>/sd.cpp/current
SDCPP_DIR = "sd.cpp"
CURRENT = "current"
# Program names in a release (sd-cli since 2026; "sd" in older builds). Never sd-server.
BINARY_NAMES = ("sd-cli", "sd")
# What a model must be able to do for a change of a finished picture
CHANGE_NEEDS = {"bearbeiten": "edit", "retusche": "inpaint"}
# Platforms with a build (catalog.sdcpp_build)
SDCPP_PLATFORMS = ("windows-x64", "linux-x64", "windows-arm64", "linux-arm64", "macos-x64")
CPU_TIMEOUT_SECONDS = 120 * 60
GiB = 1024**3
# Compute buffers on top of the weights at about one megapixel (estimate, see HARDWARE.md)
COMPUTE_RESERVE_BYTES = int(1.5 * GiB)
# Below this much graphics memory the VAE decodes in tiles
VAE_TILING_BELOW_BYTES = 8 * GiB
# What a run needs in RAM besides the weights (process, image buffers)
RUN_OVERHEAD_BYTES = 1 * GiB
# The weights fit the GPU: RAM needs only this much (loading goes through the page cache)
GPU_RUN_RAM_BYTES = 4 * GiB
# The model state file of the model manager (models.py): {"active": {"image": <id>}}
STATE_NAME = "model_state"

# Options that can reach the network or write outside the run folder: never passed
FORBIDDEN_PREFIXES = ("--autodl", "--allow-download", "--download-threads", "--rpc-servers", "--preview",
                      "--script", "--hires-upscalers-dir")
FORBIDDEN_MODES = ("dgl",)

# Environment the child may see (everything else, e.g. HF_TOKEN, proxies, SSL_CERT_FILE, is dropped)
ENV_KEEP = (
    "HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "SystemRoot", "WINDIR",
    "SystemDrive", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "ProgramData", "COMSPEC",
    "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "OS",
    "XDG_RUNTIME_DIR", "VK_ICD_FILENAMES", "VK_DRIVER_FILES", "GGML_VK_VISIBLE_DEVICES",
    "CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES", "GPU_DEVICE_ORDINAL",
    # Shader caches: on Linux, Enterprise puts them on the encrypted folder (modes_linux.environment)
    "XDG_CACHE_HOME", "__GL_SHADER_DISK_CACHE_PATH",
)
POSIX_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

# Progress bar of sd-cli: "  |=====>    | 3/8 - 2.15s/it - ETA 00:12" ("#" bars: loading weights)
BAR_RE = re.compile(r"\|([^|]*)\|\s*(\d+)\s*/\s*(\d+)(?:\s*-\s*(.*))?$")
SAVED_RE = re.compile(r"save result image \d+ to '(.+)' \((success|failure)\)")
# sd-cli reads `<lora:name:weight>` anywhere in a prompt, even with an absolute path as the name
LORA_TAG_RE = re.compile(r"<\s*lora\s*:[^<>]*>?", re.IGNORECASE)
# A video keeps every latent frame in graphics memory and decodes them together (estimates)
VIDEO_RESERVE_BYTES = 4 * GiB
VIDEO_TILING_BELOW_BYTES = 16 * GiB
# A clip on the processor, or on a card that has to swap the parts, can take hours (at least this, see `shoot`)
VIDEO_TIMEOUT_SECONDS = 6 * 60 * 60
# Name of the frames of a clip in the folder of the run, and the pattern sd-cli gets (from 0)
FRAME = "bild-{:04d}.png"
FRAME_PATTERN = "bild-%04d.png"
# Options whose value is a model file: checked against the approved list in Enterprise
MODEL_FLAGS = ("--diffusion-model", "-m", "--llm", "--vae", "--llm_vision", "--t5xxl", "--control-net",
               "--upscale-model")
# The negative prompt Wan was trained with (Wan-Video, Apache-2.0; docs/models/wan.md of sd.cpp)
WAN_NEGATIVE = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，"
                "丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，"
                "杂乱的背景，三条腿，背景人很多，倒着走")
LOG_TAG_RE = re.compile(r"^\[[DVIWE?]\]\s*")
LOG_ORIGIN_RE = re.compile(r"\s+---\s+[\w.\-]+:\d+\s*$")
# Windows exit codes (NTSTATUS) of a crash
STATUS_DLL_NOT_FOUND = 0xC0000135
STATUS_ENTRYPOINT_NOT_FOUND = 0xC0000139
# How the backends say that the memory ran out, in small letters
OUT_OF_MEMORY = ("out of memory", "outofdevicememory", "out_of_memory", "cudamalloc failed", "failed to allocate", "bad_alloc")

i18n.register({
    "sdcpp.engine_missing": {
        "en": "The program for images (stable-diffusion.cpp) is not installed. Install it on the Models page.",
        "de": "Das Programm für Bilder (stable-diffusion.cpp) ist nicht installiert. Installier es auf der Seite „Modelle“.",
    },
    "sdcpp.binary_missing_explicit": {
        "en": "stable-diffusion.cpp not found: {binary} (STUDIO_SDCPP_BIN).",
        "de": "stable-diffusion.cpp nicht gefunden: {binary} (STUDIO_SDCPP_BIN).",
    },
    "sdcpp.no_model": {
        "en": "No image model is installed yet. Add one on the Models page.",
        "de": "Es ist noch kein Bildmodell installiert. Füg eines auf der Seite „Modelle“ hinzu.",
    },
    "sdcpp.cannot_edit": {
        "en": "{model} cannot edit images by instruction. An image model that can (FLUX.2 klein or "
              "Qwen Image 2.1) can be added under Models.",
        "de": "{model} kann Bilder nicht per Anweisung bearbeiten. Ein Bildmodell, das es kann (FLUX.2 klein "
              "oder Qwen Image 2.1), lässt sich unter „Modelle“ hinzufügen.",
    },
    "sdcpp.cannot_inpaint": {
        "en": "{model} cannot change a single area of an image.",
        "de": "{model} kann keine einzelne Stelle eines Bildes ändern.",
    },
    "sdcpp.cannot_img2img": {
        "en": "{model} cannot start from an existing image.",
        "de": "{model} kann nicht von einem vorhandenen Bild ausgehen.",
    },
    "sdcpp.forbidden_option": {
        "en": "option {option} is not allowed",
        "de": "Option {option} ist nicht erlaubt",
    },
    "sdcpp.glibc": {
        "en": "This Linux version is too old for the program for images (stable-diffusion.cpp). It needs Ubuntu 24.04, Debian 13, Fedora 40 or newer.",
        "de": "Diese Linux-Version ist zu alt für das Programm für Bilder (stable-diffusion.cpp). Es braucht Ubuntu 24.04, Debian 13, Fedora 40 oder neuer.",
    },
    "sdcpp.library_missing": {
        "en": "The program for images (stable-diffusion.cpp) did not start, because a part of it is missing ({detail}). Install it again on the Models page. With an NVIDIA graphics card, also update its driver.",
        "de": "Das Programm für Bilder (stable-diffusion.cpp) ist nicht gestartet, weil ein Teil fehlt ({detail}). Installier es auf der Seite „Modelle“ neu. Hast du eine NVIDIA-Grafikkarte, aktualisier auch ihren Treiber.",
    },
    "sdcpp.no_gpu_driver": {
        "en": "The program for images (stable-diffusion.cpp) found no graphics driver it can use (Vulkan or CUDA). Install the current driver of your graphics card, or on the Models page the version for the processor.",
        "de": "Das Programm für Bilder (stable-diffusion.cpp) hat keinen Grafiktreiber gefunden, den es nutzen kann (Vulkan oder CUDA). Installier den aktuellen Treiber deiner Grafikkarte oder auf der Seite „Modelle“ die Fassung für den Prozessor.",
    },
    "sdcpp.out_of_memory": {
        "en": "There is not enough free graphics memory or RAM for this image model. Close other programs, or choose a smaller image model under Models.",
        "de": "Für dieses Bildmodell ist nicht genug Grafikspeicher oder Arbeitsspeicher frei. Schließ andere Programme oder wähl unter „Modelle“ ein kleineres Bildmodell.",
    },
    "sdcpp.install": {
        "en": "{name} is still missing for this. Install it on the Models page.",
        "de": "Dafür fehlt noch {name}. Installier es auf der Seite „Modelle“.",
    },
    "sdcpp.no_build": {
        "en": "The program for images (stable-diffusion.cpp) does not exist for this processor, so pictures and videos cannot be made on this computer.",
        "de": "Das Programm für Bilder (stable-diffusion.cpp) gibt es für diesen Prozessor nicht. Bilder und Videos lassen sich auf diesem Computer deshalb nicht erstellen.",
    },
    "sdcpp.system_old": {
        "en": "Pictures and videos need macOS 26 on a Mac with an Intel processor, and Windows 11 on a PC with an "
              "ARM processor. Update the system to create them on this computer.",
        "de": "Bilder und Videos brauchen auf einem Mac mit Intel-Prozessor macOS 26 und auf einem PC mit ARM-Prozessor "
              "Windows 11. Aktualisiere das System, um sie auf diesem Computer zu erstellen.",
    },
    "sdcpp.frames_missing": {
        "en": "The clip stopped too early: {got} of {wanted} pictures are there. Try a smaller size or fewer pictures.",
        "de": "Der Clip hat zu früh aufgehört: {got} von {wanted} Bildern sind da. Versuch es mit einer kleineren Größe oder weniger Bildern.",
    },
    "sdcpp.crashed_code": {
        "en": "The program for images stopped unexpectedly (code {code}). Try again with a smaller size.",
        "de": "Das Programm für Bilder hat unerwartet aufgehört (Code {code}). Versuch es noch einmal mit einer kleineren Größe.",
    },
})


# ---- Finding the program --------------------------------------------------------------
def _find_in(folder: Path) -> Path | None:
    from .model_download import find_binary

    for name in BINARY_NAMES:
        found = find_binary(folder, name)
        if found is not None:
            return found
    return None


def _build_number(name: str) -> int:
    m = re.match(r"master-(\d+)-", name)
    return int(m.group(1)) if m else -1


def current_build(sd_root: Path) -> str | None:
    """The build `<engine>/sd.cpp/current` names (symlink or text file), if it has sd-cli."""
    current = Path(sd_root) / CURRENT
    name = None
    try:
        if current.is_symlink():
            name = os.readlink(current)
        elif current.is_file():
            name = current.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    return name if _find_in(Path(sd_root) / name) else None


def find_sd_binary(engine_root: Path, explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """sd-cli: `explicit` (STUDIO_SDCPP_BIN, any suffix) > `<engine>/sd.cpp/current` > the newest build."""
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_file() else None
    root = Path(engine_root).expanduser() / SDCPP_DIR
    build = current_build(root)
    if build:
        return _find_in(root / build)
    try:
        folders = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != CURRENT]
    except OSError:
        return None

    def newest(p: Path) -> tuple[int, float]:
        try:
            return _build_number(p.name), p.stat().st_mtime
        except OSError:
            return _build_number(p.name), 0.0

    for folder in sorted(folders, key=newest, reverse=True):
        found = _find_in(folder)
        if found is not None:
            return found
    return None


def build_variant(binary: Path | None) -> str | None:
    """"cuda12" | "vulkan" | "cpu" from the backend libraries next to sd-cli; None without a program."""
    if binary is None:
        return None
    for folder in (Path(binary).parent, Path(binary).parent.parent):
        marked = installed_variant(folder)
        if marked in ("cuda12", "vulkan", "cpu"):
            return marked
    try:
        names = [p.name.lower() for p in Path(binary).parent.iterdir()]
    except OSError:
        return "cpu"
    if any("cuda" in n or "cublas" in n for n in names):
        return "cuda12"
    if any("vulkan" in n for n in names):
        return "vulkan"
    return "cpu"


def local_platform() -> str:
    """Platform key of this computer without probing the GPU (like models.local_platform)."""
    os_name = platform_support.os_name()
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64" if machine in ("x86_64", "amd64") else machine
    return f"{os_name}-{arch}"


def platform_problem() -> str | None:
    """Why no build runs on this computer, or None."""
    key = local_platform()
    if key not in SDCPP_PLATFORMS:
        return msg("sdcpp.no_build")
    if not hardware.image_build_runs(*key.split("-", 1), hardware.system_version()):
        return msg("sdcpp.system_old")
    return None


# ---- Status -----------------------------------------------------------------------------
@dataclass
class SdCppStatus(EngineStatus):
    """EngineStatus whose `blocking` knows this engine: program, then the image model.

    An upscaling job (`kind` "hochskalieren", or `upscale_only` while one runs) needs only
    the program (and the upscaler, checked separately), no image model.
    """

    upscale_only: bool = False

    def blocking(self, preset: str, kind: str | None = None) -> str | None:
        if self.problems.get("_engine"):
            return self.problems["_engine"]
        if self.upscale_only or kind == "hochskalieren":
            return None
        if self.problems.get("_model"):
            return msg("engine.not_ready_prefix") + self.problems["_model"]
        bad = [k for k in self.problems if not k.startswith("_")]
        if bad:
            return msg("engine.not_ready_prefix") + " ".join(self.problems[k] for k in bad)
        return None


# ---- Progress ----------------------------------------------------------------------------
@dataclass
class SdCppProgress(EngineProgress):
    """Progress from sd-cli's bars: "k/N" = k steps finished, so step k+1 begins now."""

    bar_total: int | None = None
    bar_done: int = 0
    # Only a bar with this many steps counts: a first picture is encoded in tiles, with bars of its own
    only: int | None = None

    def update(self, line: str, now: float) -> bool:
        self.lines += 1
        m = BAR_RE.search(line)
        if m:
            bar, done, total = m.group(1), int(m.group(2)), int(m.group(3))
            if "#" in bar or "MB/s" in line or "GB/s" in line:
                return False  # loading weights (bytes progress): still the loading phase
            if self.phase == PHASE_SAVING or total <= 0 or self.only not in (None, total):
                return False
            if self.bar_total is not None and (total != self.bar_total or done < self.bar_done):
                # A new bar (e.g. tiles before sampling): the step times start again
                self.sampling_started = None
                self.step_marks = {}
            self.bar_total, self.bar_done = total, done
            self.steps = total
            if done >= total:
                return self._enter_saving(now)
            return self._enter_step(done + 1, now)
        text = LOG_ORIGIN_RE.sub("", LOG_TAG_RE.sub("", line))
        m = SAVED_RE.search(text)
        if m:
            if m.group(2) == "success":
                self.wrote = m.group(1)
            self._enter_saving(now)
            return True
        lower = text.lower()
        if self.phase == PHASE_SAMPLING and ("decod" in lower or "sampling completed" in lower):
            return self._enter_saving(now)
        return False


# ---- Plan for one run -----------------------------------------------------------------------
@dataclass
class RunPlan:
    kind: str
    entry: Entry | None
    preset: dict[str, Any] | None
    steps: int
    canvas: Path | None = None
    references: tuple[Path, ...] = ()
    references_ignored: bool = False
    upscale_file: Path | None = None
    upscale_native: int = 0
    upscale_factor: int = 1
    output: Path | None = None
    downscale_to: tuple[int, int] | None = None


def plain_prompt(text: str) -> str:
    """`text` without LoRA tags. A typed tag would load any file by its path: only chosen styles count.

    Repeated, because taking out one tag can join the parts of another; a tag without its end goes
    too, because the tag of a chosen style that follows would close it.
    """
    while (rest := LORA_TAG_RE.sub("", text)) != text:
        text = rest
    return text


@dataclass(frozen=True)
class Shot:
    """One run of sd-cli for a workspace tool. Files are absolute paths; None leaves an option out."""

    entry: Entry
    output: Path
    width: int = 0
    height: int = 0
    prompt: str = ""
    negative: str | None = None
    seed: int = 42
    steps: int | None = None
    init: Path | None = None
    strength: float | None = None
    references: tuple[Path, ...] = ()
    control: Path | None = None
    control_strength: float = 1.0
    styles: tuple[tuple[Path, float], ...] = ()
    frames: int = 0
    # Upscaling: the native factor of the file
    upscale: int = 0


class SdCppEngine(ImageEngine):
    """`sd-cli` from stable-diffusion.cpp with the catalog's GGUF/safetensors models (offline)."""

    id = SDCPP_ID
    label = SDCPP_LABEL
    short_label = SDCPP_LABEL
    uses_negative_prompt = True
    offline_args_required = False
    progress_streams = ("stdout", "stderr")
    tail_streams = ("stderr", "stdout")

    def __init__(
        self,
        *,
        settings: Any,
        catalog: Catalog | None = None,
        hw: hardware.Hardware | None = None,
        binary: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        timeout_seconds: float | None = None,
    ) -> None:
        self.settings = settings
        self.engine_root = Path(settings.engine_root)
        self.models_dir = Path(settings.models_dir)
        self._explicit = str(binary) if binary is not None else (os.environ.get("STUDIO_SDCPP_BIN") or None)
        self._cat = catalog
        self._hw = hw
        found = find_sd_binary(self.engine_root, self._explicit)
        default = self.engine_root / SDCPP_DIR / CURRENT / platform_support.exe("sd-cli")
        super().__init__(binary=found or Path(self._explicit or default), work_dir=settings.work_dir,
                         timeout_seconds=DEFAULT_TIMEOUT_SECONDS, clock=clock)
        self._fixed_timeout = timeout_seconds
        self._found: Path | None = found
        self._state_cache: tuple[tuple[int, int], str | None] | None = None
        self._plans: dict[str, RunPlan] = {}
        self._run_kind: str | None = None
        self._planned_steps: int | None = None
        self._refresh_binary(found)
        self._register_guides()

    # ---- program, build, hardware -------------------------------------------------------------
    def _refresh_binary(self, found: Path | None) -> None:
        self._found = found
        if found is not None:
            self.binary = found
        self.version = self._version_of(found)
        self.timeout_seconds = self._time_limit()

    def _version_of(self, binary: Path | None) -> str | None:
        """The build folder's name (e.g. master-1257-9496c7b); "custom" for STUDIO_SDCPP_BIN elsewhere."""
        if binary is None:
            return None
        sd_root = (self.engine_root / SDCPP_DIR).resolve()
        for parent in Path(binary).resolve().parents:
            if parent.parent == sd_root:
                return parent.name
        return "custom"

    def variant(self) -> str | None:
        """Build of the installed program: "cuda12" | "vulkan" | "cpu" (None: no program)."""
        return build_variant(self._found)

    def _pace(self) -> str:
        """Which guide time of the catalog applies: "gpu" (a graphics card) or "cpu".

        Built-in graphics count as "cpu", although the Vulkan build runs on them: they compute in the
        normal RAM (`hardware.MIN_CARD_BYTES`). Without a program, the build this computer would get counts.
        If the graphics card could not be read (PowerShell too slow), the installed build decides.
        """
        hw = self._hardware(probe=False)
        variant = self.variant()
        if hw is None:  # not looked at yet: `Studio.start` does it
            return "cpu" if variant == "cpu" else "gpu"
        if (variant or catalog_mod.sdcpp_build(hw)["variant"]) in (None, "cpu"):
            return "cpu"
        if "gpu" in hw.unknown:
            return "gpu"
        return "gpu" if hardware.memory_budget(hw).kind == "discrete" else "cpu"

    def _time_limit(self) -> float:
        if self._fixed_timeout is not None:
            return self._fixed_timeout
        return CPU_TIMEOUT_SECONDS if self._pace() == "cpu" else DEFAULT_TIMEOUT_SECONDS

    def _hardware(self, probe: bool = True) -> hardware.Hardware | None:
        """Hardware for memory decisions. probe=False never runs the (slow) first detection."""
        if self._hw is not None:
            return self._hw
        cached = getattr(hardware, "_cache", None)
        if cached is not None or not probe:
            return cached
        return hardware.detect()

    # ---- catalog and models ------------------------------------------------------------------------
    @property
    def catalog(self) -> Catalog:
        if self._cat is None:
            from .hub import combined
            self._cat = combined(self.settings)
        return self._cat

    def set_catalog(self, value: Catalog) -> None:
        self._cat = value

    def _dirs(self):
        from .model_download import Dirs

        return Dirs(models_dir=self.models_dir, engine_root=self.engine_root,
                    engine_models_dir=getattr(self.settings, "engine_models_dir", None))

    def _installed(self, e: Entry) -> bool:
        from .model_download import install_state

        if e.id.startswith("hf-"):
            from .models import ModelState

            state = ModelState(self.settings.data_path(STATE_NAME))
            if not state.hub_ready(e, self._dirs(), self.settings):
                return False
        return install_state(e, self._dirs())[0] == "complete"

    def image_entries(self) -> list[Entry]:
        return [e for e in self.catalog.entries
                if e.backend == SDCPP_ID and e.role == "image" and e.sdcpp and e.sdcpp.get("presets")]

    def upscale_entries(self) -> list[Entry]:
        return [e for e in self.catalog.entries
                if e.backend == SDCPP_ID and e.role == "upscale" and e.sdcpp and e.sdcpp.get("upscalers")]

    def _chosen_image_id(self) -> str | None:
        """`active.image` of the model state file (read again only when the file changed).

        The cache key is mtime in ns plus size: two writes within one timestamp tick (coarse on
        Windows) must still be noticed."""
        try:
            path = self.settings.data_path(STATE_NAME)
            st = path.stat()
            mtime = (st.st_mtime_ns, st.st_size)
        except (OSError, AttributeError, KeyError):
            return None
        if self._state_cache is not None and self._state_cache[0] == mtime:
            return self._state_cache[1]
        chosen = None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            active = data.get("active") if isinstance(data, dict) else None
            value = active.get("image") if isinstance(active, dict) else None
            chosen = value if isinstance(value, str) else None
        except (OSError, ValueError):
            chosen = None
        self._state_cache = (mtime, chosen)
        return chosen

    def active_model(self) -> Entry | None:
        """The image model that renders: the chosen one if installed, else the first installed one."""
        entries = self.image_entries()
        chosen = self._chosen_image_id()
        if chosen:
            for e in entries:
                if e.id == chosen and self._installed(e):
                    return e
        for e in entries:
            if not e.id.startswith("hf-") and self._installed(e):
                return e
        return None

    def model_for(self, kind: str | None, references: int = 0) -> Entry | None:
        """The model that renders a run of this kind, with this many photos to go by.

        Changing a picture needs an ability not every model has, and so does a photo as a model for a new
        one. If the chosen model lacks it, the smallest installed one that has it does this one run; the
        chosen one stays the standard. Without any, the photos are left out (`references_ignored`).
        """
        active = self.active_model()
        need = CHANGE_NEEDS.get(kind or "", "img2img" if kind == "vorlage" and references else None)
        needs = {need} - {None}
        if active is None:
            return None
        for wanted in ([needs | {"references"}] if references else []) + [needs]:
            if all(self._caps(active)[n] for n in wanted):
                return active
            able = [e for e in self.image_entries() if not e.id.startswith("hf-")
                    and all(self._caps(e)[n] for n in wanted) and self._installed(e)]
            if able:
                return min(able, key=lambda e: self._files_bytes(e, "entwurf"))
        return active

    def change_model(self, kind: str, references: int = 0) -> dict[str, str] | None:
        active, entry = self.active_model(), self.model_for(kind, references)
        return None if active is None or entry is None or entry.id == active.id else {"id": entry.id, "name": entry.name}

    def _model_dir(self, e: Entry) -> Path:
        return self._dirs().install_dir(e)

    def _preset(self, e: Entry, preset: str) -> dict[str, Any]:
        presets = (e.sdcpp or {}).get("presets") or {}
        return presets.get(preset) or presets.get("entwurf") or next(iter(presets.values()))

    @staticmethod
    def _caps(e: Entry | None) -> dict[str, bool]:
        caps = ((e.sdcpp or {}).get("capabilities") or {}) if e is not None else {}
        return {k: bool(caps.get(k, False)) for k in catalog_mod.SDCPP_CAPABILITIES}

    def _component(self, e: Entry, key: str) -> Path | None:
        name = ((e.sdcpp or {}).get("components") or {}).get(key)
        return self._model_dir(e) / name if name else None

    def _preset_files(self, e: Entry, preset: str) -> list[Path]:
        p = self._preset(e, preset)
        files = [self._model_dir(e) / (p.get("diffusion_model") or p.get("model"))]
        for key in ("llm", "vae"):
            comp = self._component(e, key)
            if comp is not None:
                files.append(comp)
        return files

    def _files_bytes(self, e: Entry, preset: str) -> int:
        sizes = {f.path: f.size for f in e.files}
        return sum(sizes.get(p.name, 0) for p in self._preset_files(e, preset))

    def _upscaler(self, factor: int) -> tuple[Path, int] | None:
        """(file, native factor) for `factor`: the exact model, else x4 (2x = x4 + downscale)."""
        for want in (int(factor), 4):
            for e in self.upscale_entries():
                name = ((e.sdcpp or {}).get("upscalers") or {}).get(str(want))
                if name and self._installed(e):
                    return self._model_dir(e) / name, want
        return None

    # ---- guide values (timing) ----------------------------------------------------------------
    def _register_guides(self) -> None:
        try:
            entry = self.active_model() or next(
                (e for e in self.image_entries() if e.bundle == "core"), None) or next(iter(self.image_entries()), None)
        except Exception:  # noqa: BLE001 - guide values are secondary
            log.exception("sd.cpp guide values not read from the catalog")
            return
        if entry is None:
            return
        kind = self._pace()

        def guide(preset: str) -> float | None:
            value = (self._preset(entry, preset).get("guide_seconds") or {}).get(kind)
            return float(value) if isinstance(value, (int, float)) and value > 0 else None

        text = guide("entwurf")
        # A change another installed model does has its own measurements
        table = {change_kind(e.id): round(self.shot_seconds(e) * 1.2, 1) for e in self.image_entries()
                 if not e.id.startswith("hf-")}
        if text:
            table.update({"entwurf": text, change_kind(): round(text * 1.2, 1)})
        table.update({"hochskalieren-x2": 60.0, "hochskalieren-x4": 90.0} if kind == "cpu"
                     else {"hochskalieren-x2": 10.0, "hochskalieren-x4": 15.0})
        register_guides(SDCPP_ID, table, entry.id)

    # ---- check --------------------------------------------------------------------------------
    def check(self) -> EngineStatus:
        """Program and image model present? Cheap (a few stats; no subprocess, no hashing).

        The program is looked up again every time, so an install from the model manager
        works without a restart.
        """
        problems: dict[str, str] = {}
        found = find_sd_binary(self.engine_root, self._explicit)
        if found != self._found:
            self._refresh_binary(found)
        self._register_guides()  # the program, the model or what is known about the graphics card may have changed
        if found is None:
            problems["_engine"] = (msg("sdcpp.binary_missing_explicit", binary=self._explicit) if self._explicit
                                   else msg("sdcpp.engine_missing"))
        elif not platform_support.IS_WINDOWS and not os.access(found, os.X_OK):
            problems["_engine"] = msg("engine.binary_not_executable", label=SDCPP_LABEL, binary=found)
        missing: list[str] = []
        entry = self.active_model()
        if entry is None:
            problems["_model"] = msg("sdcpp.no_model")
        details = [problems[k] for k in ("_engine", "_model") if k in problems]
        ready = not problems
        detail = None if ready else msg("engine.not_ready_prefix") + " ".join(details)
        return SdCppStatus(ready=ready, detail=detail, models_missing=missing, problems=problems,
                           model=entry.id if entry else None, upscale_only=self._run_kind == "hochskalieren")

    # ---- what it can do -------------------------------------------------------------------------
    def capabilities(self, status: EngineStatus | None = None) -> dict[str, Any]:
        problem = None if self._explicit else platform_problem()
        supported = problem is None
        found = find_sd_binary(self.engine_root, self._explicit)
        entry = self.active_model()
        caps = self._caps(entry)
        st = status if status is not None else self.last_status
        if not supported:
            reason = "platform"
        elif found is None:
            reason = "engine_missing"
        elif entry is None:
            reason = "model_missing"
        elif st is not None and not st.ready:
            reason = "not_ready"
        else:
            reason = None
        return {
            "supported": supported,
            "available": supported and found is not None and entry is not None,
            "reason": reason,
            "detail": problem,
            "model": entry.id if entry else None,
            "model_name": entry.name if entry else None,
            **caps,
            "upscale": {str(f): found is not None and self.upscaler_problem(f) is None for f in (2, 4)},
        }

    def art_problem(self, art: str, references: int = 0) -> str | None:
        entry = self.model_for(art, references)
        if entry is None:
            return None  # the job waits until a model is installed (engine not ready)
        caps = self._caps(entry)
        if art == "bearbeiten" and not caps["edit"]:
            return msg("sdcpp.cannot_edit", model=entry.name)
        if art == "retusche" and not caps["inpaint"]:
            return msg("sdcpp.cannot_inpaint", model=entry.name)
        if art in ("verfeinern", "vorlage") and not caps["img2img"]:
            return msg("sdcpp.cannot_img2img", model=entry.name)
        return None

    def upscaler_problem(self, factor: int) -> str | None:
        if int(factor) not in (2, 4):
            return msg("engine.upscale_factor")
        if self._upscaler(int(factor)) is not None:
            return None
        names = [n for e in self.upscale_entries() for n in ((e.sdcpp or {}).get("upscalers") or {}).values()]
        return msg("engine.upscaler_missing", name=names[0] if names else "Real-ESRGAN")

    def memory_needed(self, preset: str, kind: str | None = None, references: int = 0,
                      probe: bool = False) -> int | None:
        """RAM a run needs: the weights × 1.1 + 1 GiB; less when they fit the GPU.

        `kind` "hochskalieren" counts only the upscaler; an edit (or references) adds the
        vision part. `probe=True` may run the first (slow) hardware detection: only off the
        event loop (jobs calls it in a thread).
        """
        if kind == "hochskalieren":
            sizes = [f.size for e in self.upscale_entries() if self._installed(e) for f in e.files]
            return max(sizes) + RUN_OVERHEAD_BYTES if sizes else None
        entry = self.model_for(kind, references)
        if entry is None:
            return None
        weights = self._files_bytes(entry, preset)
        if kind == "bearbeiten" or (references and self._caps(entry)["references"]):
            vision = self._component(entry, "llm_vision")
            if vision is not None:
                weights += {f.path: f.size for f in entry.files}.get(vision.name, 0)
        return self._ram_for(weights, COMPUTE_RESERVE_BYTES, probe)

    def _ram_for(self, weights: int, reserve: int, probe: bool) -> int:
        need = int(weights * 1.1) + RUN_OVERHEAD_BYTES
        hw = self._hardware(probe=probe)
        if hw is not None and self.variant() not in (None, "cpu"):
            budget = hardware.memory_budget(hw)
            if budget.kind == "discrete" and budget.gpu_bytes >= weights + reserve:
                return min(need, GPU_RUN_RAM_BYTES)
        return need

    def shot_memory(self, entry: Entry, extra: int = 0) -> int:
        """RAM one `Shot` with this entry needs; `extra`: bytes of styles. May probe the hardware (thread)."""
        weights = sum(f.size for f in entry.files) + extra
        return self._ram_for(weights, VIDEO_RESERVE_BYTES if entry.role == "video" else COMPUTE_RESERVE_BYTES, True)

    def shot_seconds(self, entry: Entry, factor: int = 0) -> float:
        """Guide time of one run from the catalog (an estimate, not measured on this computer)."""
        kind = self._pace()
        if factor:
            return 90.0 if kind == "cpu" else 15.0
        return float((self._preset(entry, "entwurf").get("guide_seconds") or {}).get(kind) or 60)

    def clip_seconds(self, entry: Entry, width: int, height: int, frames: int) -> float:
        """Guide time of a clip. The catalog's value is for 17 frames of 832 x 512."""
        return self.shot_seconds(entry) * frames / 17 * width * height / (832 * 512)

    def describe(self, preset: str, kind: str | None = None, references: int = 0) -> dict[str, Any]:
        entry = self.model_for(kind, references)
        if entry is None:
            return {"model": None, "model_name": None, "steps": int(PRESETS[preset]["steps"])}
        p = self._preset(entry, preset)
        return {"model": p.get("diffusion_model") or p.get("model"), "model_name": self._model_name(entry, p),
                "steps": int(p["steps"])}

    @staticmethod
    def _model_name(e: Entry, p: dict[str, Any]) -> str:
        file = str(p.get("diffusion_model") or p.get("model") or "").lower()
        if "turbo" in file and "turbo" not in e.name.lower():
            return f"{e.name} Turbo"
        return e.name

    def _render_preset(self, entry, preset, opts):
        settings = dict(self._preset(entry, preset))
        if "steps" in opts.tuning:
            settings["steps"] = opts.tuning["steps"]
        if "guidance" in opts.tuning:
            settings["cfg_scale"] = opts.tuning["guidance"]
        return settings

    def metadata(self, preset: str, options: RunOptions | None = None) -> dict[str, Any]:
        base = super().metadata(preset, options)
        opts = options or RunOptions()
        kind = self._kind(opts)
        base["variant"] = self.variant()
        if kind == "hochskalieren":
            up = self._upscaler(opts.upscale_factor)
            if up is not None:
                base["upscale_model"] = up[0].name
            return base
        refs = self._references(opts, kind)
        entry = self.model_for(kind, len(refs))
        if entry is None:
            return base
        p = self._render_preset(entry, preset, opts)
        method = p.get("sampling_method")
        out = {
            **base,
            "model": p.get("diffusion_model") or p.get("model"),
            "model_name": self._model_name(entry, p),
            "model_id": entry.id,
            "steps": int(p["steps"]),
            "cfg_scale": float(p["cfg_scale"]),
            "guidance_scale": float(p["cfg_scale"]),
            "sampling_method": method,
            "sampler": method,
        }
        if kind in ("verfeinern", "vorlage") and opts.strength is not None:
            out["strength"] = round(float(opts.strength), 2)
        if refs and not self._caps(entry)["references"]:
            out["references_ignored"] = True
        return out

    # ---- environment and offline guard ---------------------------------------------------------
    def environment(self) -> dict[str, str]:
        if platform_support.IS_WINDOWS:
            # Windows variable names are case-insensitive (os.environ has them upper-case)
            keep = {k.upper() for k in ENV_KEEP}
            env = {k: v for k, v in os.environ.items() if k.upper() in keep or k.upper().startswith("LC_")}
        else:
            env = {k: v for k, v in os.environ.items() if k in ENV_KEEP or k.startswith("LC_")}
        bin_dir = str(Path(self.binary).parent)
        if platform_support.IS_WINDOWS:
            # CUDA runtime and ggml backend DLLs sit next to sd-cli.exe: that folder first
            rest = os.environ.get("PATH") or os.environ.get("Path") or ""
            env["PATH"] = bin_dir + (os.pathsep + rest if rest else "")
        else:
            env["PATH"] = POSIX_PATH
            if platform_support.IS_LINUX:
                rest = os.environ.get("LD_LIBRARY_PATH")
                env["LD_LIBRARY_PATH"] = bin_dir + (os.pathsep + rest if rest else "")
        env["HF_HUB_OFFLINE"] = "1"
        return env

    def offline_problem(self, argv: list[str]) -> str | None:
        name = Path(argv[0]).name.lower() if argv else ""
        if name.startswith("sd-server"):
            return msg("sdcpp.forbidden_option", option="sd-server")
        args = argv[1:]
        for i, arg in enumerate(args):
            flag = arg.split("=", 1)[0]
            if flag.startswith(FORBIDDEN_PREFIXES):
                return msg("sdcpp.forbidden_option", option=flag)
            if flag in ("-M", "--mode"):
                value = arg.split("=", 1)[1] if "=" in arg else (args[i + 1] if i + 1 < len(args) else "")
                if value.strip().lower() in FORBIDDEN_MODES:
                    return msg("sdcpp.forbidden_option", option=f"{flag} {value}")
        return None

    def _extra_args(self) -> list[str]:
        raw = os.environ.get("STUDIO_SDCPP_ARGS", "").strip()
        if not raw:
            return []
        try:
            return shlex.split(raw, posix=not platform_support.IS_WINDOWS)
        except ValueError:
            log.warning("STUDIO_SDCPP_ARGS could not be read; ignored")
            return []

    @staticmethod
    def _device_flags() -> list[str]:
        """An Intel Mac: the processor only. The Mac build contains Metal, but upstream does not test it on
        the AMD and Intel graphics of these Macs (llama.cpp leaves Metal out of its Intel build)."""
        return ["--backend", "cpu"] if platform_support.IS_MACOS and not platform_support.apple_silicon() else []

    # ---- command --------------------------------------------------------------------------------
    @staticmethod
    def _kind(opts: RunOptions) -> str:
        if opts.kind:
            return opts.kind
        if opts.upscaler:
            return "hochskalieren"
        if opts.images and opts.strength is not None and opts.strength < 1:
            return "verfeinern"
        return "text"

    @staticmethod
    def _canvas(opts: RunOptions, kind: str) -> Path | None:
        if kind in ("verfeinern", "bearbeiten", "retusche", "hochskalieren", "vorlage") and opts.images:
            return Path(opts.images[0])
        return None

    def _references(self, opts: RunOptions, kind: str) -> list[Path]:
        images = [Path(p) for p in opts.images]
        return images[1:] if self._canvas(opts, kind) is not None else images

    def _memory_flags(self, weights: int, reserve: int = COMPUTE_RESERVE_BYTES,
                      tiling_below: int = VAE_TILING_BELOW_BYTES) -> list[str]:
        variant = self.variant()
        if variant in (None, "cpu"):
            return []  # CPU build: everything in RAM; sd.cpp picks the threads itself
        hw = self._hardware()
        if hw is None:
            return ["--offload-to-cpu"]
        budget = hardware.memory_budget(hw)
        flags: list[str] = []
        if hw.best_vram and not budget.unified:  # a card, or built-in graphics that name some memory as their own
            if budget.gpu_bytes < weights + reserve:
                flags.append("--offload-to-cpu")
            if hw.best_vram < tiling_below:
                flags.append("--vae-tiling")
        elif not budget.unified:
            # A GPU without known graphics memory (integrated, Vulkan): decode in tiles
            flags.append("--vae-tiling")
        return flags

    def plan(self, preset: str, width: int, height: int, options: RunOptions | None = None) -> RunPlan:
        opts = options or RunOptions()
        kind = self._kind(opts)
        canvas = self._canvas(opts, kind)
        if kind == "hochskalieren":
            up = self._upscaler(opts.upscale_factor)
            factor = int(opts.upscale_factor or 2)
            if up is None:
                raise EngineError(self.upscaler_problem(factor) or msg("engine.cannot_upscale"))
            file, native = up
            downscale = (width * factor, height * factor) if native != factor else None
            return RunPlan(kind=kind, entry=None, preset=None, steps=0, canvas=canvas, upscale_file=file,
                           upscale_native=native, upscale_factor=factor, downscale_to=downscale)
        refs = self._references(opts, kind)
        entry = self.model_for(kind, len(refs))
        if entry is None:
            raise EngineError(msg("sdcpp.no_model"))
        p = self._render_preset(entry, preset, opts)
        caps = self._caps(entry)
        steps = int(p["steps"])
        if kind in ("verfeinern", "vorlage") and opts.strength is not None:
            steps = max(1, int(steps * min(1.0, max(0.0, float(opts.strength)))))
        return RunPlan(kind=kind, entry=entry, preset=p, steps=steps, canvas=canvas,
                       references=tuple(refs) if caps["references"] else (),
                       references_ignored=bool(refs) and not caps["references"])

    def build_command(self, *, preset, width, height, seed, prompt_file, negative_prompt_file, output, options=None):
        opts = options or RunOptions()
        plan = self.plan(preset, width, height, opts)
        plan.output = Path(output)
        argv = [str(self.binary), *self._device_flags()]
        if plan.kind == "hochskalieren":
            if plan.canvas is None:
                raise EngineError(msg("engine.input_missing"))
            argv += ["-M", "upscale", "--upscale-model", str(plan.upscale_file), "-i", str(plan.canvas),
                     "--disable-image-metadata", "-o", str(output)]
        else:
            entry, p = plan.entry, plan.preset
            assert entry is not None and p is not None
            folder = self._model_dir(entry)
            if p.get("diffusion_model"):
                argv += ["--diffusion-model", str(folder / p["diffusion_model"])]
            else:
                argv += ["-m", str(folder / p["model"])]
            for key, flag in (("llm", "--llm"), ("vae", "--vae")):
                comp = self._component(entry, key)
                if comp is not None:
                    argv += [flag, str(comp)]
            vision = self._component(entry, "llm_vision")
            uses_vision = plan.kind == "bearbeiten" or bool(plan.references)
            if vision is not None and uses_vision:
                argv += ["--llm_vision", str(vision)]
            argv += ["--prompt-file", str(prompt_file)]
            if negative_prompt_file is not None:
                argv += ["--negative-prompt-file", str(negative_prompt_file)]
            argv += ["-W", str(int(width)), "-H", str(int(height)), "--seed", str(int(seed) & 0xFFFFFFFF),
                     "--steps", str(int(p["steps"])), "--cfg-scale", _num(p["cfg_scale"])]
            for key, flag in (("sampling_method", "--sampling-method"), ("scheduler", "--scheduler"),
                              ("sigmas", "--sigmas")):
                if p.get(key):
                    argv += [flag, str(p[key])]
            if plan.kind in ("verfeinern", "vorlage") and plan.canvas is not None:
                strength = 0.75 if opts.strength is None else float(opts.strength)
                argv += ["--init-img", str(plan.canvas), "--strength", f"{min(1.0, max(0.0, strength)):.2f}"]
            elif plan.kind == "retusche" and plan.canvas is not None:
                if opts.mask is None:
                    raise EngineError(msg("engine.input_missing"))
                argv += ["--init-img", str(plan.canvas), "--mask", str(opts.mask), "--strength", "1.00"]
            elif plan.kind == "bearbeiten" and plan.canvas is not None:
                argv += ["-r", str(plan.canvas)]
            for ref in plan.references:
                argv += ["-r", str(ref)]
            if plan.references_ignored:
                log.warning("%s cannot use reference images; %d ignored", entry.name,
                            len(self._references(opts, plan.kind)))
            argv += ["--disable-image-metadata", "-o", str(output)]
            argv += self._memory_flags(self._files_bytes(entry, preset))
        argv += self._extra_args()
        self._plans = {str(output): plan}
        self._planned_steps = plan.steps
        return argv

    def new_progress(self, preset: str, width: int, height: int, steps: int | None = None) -> EngineProgress:
        planned = self._planned_steps
        n = int(steps) if steps == 0 else int(planned if planned is not None else PRESETS[preset]["steps"])
        return SdCppProgress(steps=n, width=width, height=height, started=self.clock())

    def output_path(self, progress: EngineProgress, workdir: Path, output: Path) -> Path:
        if not Path(output).is_file():
            raise EngineError(msg("engine.no_image_written"), reason="empty")
        return output

    def error_message(self, code: int, tail: list[str]) -> str:
        text = "\n".join(tail)
        lower = text.lower()
        if "glibc_" in lower and "not found" in lower:
            return msg("sdcpp.glibc")
        if code in (STATUS_DLL_NOT_FOUND, STATUS_ENTRYPOINT_NOT_FOUND) or (
                "error while loading shared libraries" in lower):
            m = re.search(r"([\w.+-]+\.(?:so[\w.]*|dll))", text)
            return msg("sdcpp.library_missing", detail=m.group(1) if m else hex(code & 0xFFFFFFFF))
        if any(s in lower for s in OUT_OF_MEMORY):
            return msg("sdcpp.out_of_memory")
        if any(s in lower for s in ("no vulkan devices", "vkcreateinstance", "no cuda-capable device",
                                    "cuda driver version is insufficient", "ggml_vulkan: no devices")):
            return msg("sdcpp.no_gpu_driver")
        if code < 0 or code in (133, 134, 137, 139):
            name = signal_name(code)
            if name:
                return msg("engine.crashed", signal=name)
        if code > 0x7FFFFFFF or code < -0x7FFFFFFF:
            return msg("sdcpp.crashed_code", code=hex(code & 0xFFFFFFFF))
        errors = [LOG_ORIGIN_RE.sub("", LOG_TAG_RE.sub("", line)).strip() for line in tail if line.startswith("[E]")]
        errors = [e for e in errors if e]
        if errors:
            return msg("engine.error_code_detail", code=str(code), detail=errors[0][:300])
        return _error_message(code, tail)

    def error_reason(self, code: int, tail: list[str]) -> str:
        text = "\n".join(tail).lower()
        if any(s in text for s in OUT_OF_MEMORY):
            return "memory"
        started = code not in (STATUS_DLL_NOT_FOUND, STATUS_ENTRYPOINT_NOT_FOUND)
        if started and (code > 0x7FFFFFFF or code < -0x7FFFFFFF):
            return "crashed"
        return super().error_reason(code, tail)

    # ---- one run for a workspace tool -------------------------------------------------------------
    def verify_models(self, argv: list[str], options: RunOptions) -> None:
        from . import enterprise

        if not enterprise.managed():
            return
        try:
            for flag, value in zip(argv, argv[1:]):
                if flag in MODEL_FLAGS:
                    enterprise.verify_component(value)
        except PermissionError as exc:
            raise EngineError(str(exc)) from exc

    def shot_command(self, shot: Shot) -> list[str]:
        """Arguments for `shot`. Writes the prompt files next to its output, so no prompt is in argv."""
        entry, folder, work = shot.entry, self._model_dir(shot.entry), shot.output.parent
        argv = [str(self.binary), *self._device_flags()]
        if shot.upscale:
            name = entry.sdcpp["upscalers"][str(shot.upscale)]
            argv += ["-M", "upscale", "--upscale-model", str(folder / name), "-i", str(shot.init),
                     "--disable-image-metadata", "-o", str(shot.output), *self._extra_args()]
            self._planned_steps = 0
            return argv
        p = self._preset(entry, "entwurf")
        video = entry.sdcpp.get("video")
        if video:
            argv += ["-M", "vid_gen"]
        argv += (["--diffusion-model", str(folder / p["diffusion_model"])] if p.get("diffusion_model")
                 else ["-m", str(folder / p["model"])])
        for key, flag in (("llm", "--llm"), ("vae", "--vae"), ("t5xxl", "--t5xxl"), ("control_net", "--control-net")):
            comp = self._component(entry, key)
            if comp is not None and (key != "control_net" or shot.control is not None):
                argv += [flag, str(comp)]
        vision = self._component(entry, "llm_vision")
        if vision is not None and shot.references:
            argv += ["--llm_vision", str(vision)]
        prompt = plain_prompt(shot.prompt).strip()
        if shot.styles:
            # The names are `style-<sha256>` (creative.py), so they cannot break out of the tag
            prompt += "".join(f"<lora:{path.stem}:{_num(weight)}>" for path, weight in shot.styles)
            argv += ["--lora-model-dir", str(shot.styles[0][0].parent)]
        (work / "prompt.txt").write_text(prompt, encoding="utf-8")
        argv += ["--prompt-file", str(work / "prompt.txt")]
        if shot.negative:
            (work / "negativ.txt").write_text(plain_prompt(shot.negative), encoding="utf-8")
            argv += ["--negative-prompt-file", str(work / "negativ.txt")]
        steps = int(shot.steps or p["steps"])
        argv += ["-W", str(shot.width), "-H", str(shot.height), "--seed", str(int(shot.seed) & 0xFFFFFFFF),
                 "--steps", str(steps), "--cfg-scale", _num(p["cfg_scale"])]
        for key, flag in (("sampling_method", "--sampling-method"), ("scheduler", "--scheduler"),
                          ("sigmas", "--sigmas")):
            if p.get(key):
                argv += [flag, str(p[key])]
        if p.get("flow_shift"):
            argv += ["--flow-shift", _num(p["flow_shift"])]
        if video:
            argv += ["--video-frames", str(shot.frames), "--fps", str(video["fps"])]
        if shot.init is not None:
            argv += ["--init-img", str(shot.init)]
            if not video and shot.strength is not None:
                argv += ["--strength", f"{shot.strength:.2f}"]
                steps = max(1, int(steps * shot.strength))
        for ref in shot.references:
            argv += ["-r", str(ref)]
        if shot.control is not None:
            argv += ["--control-image", str(shot.control), "--control-strength", f"{shot.control_strength:.2f}"]
        # The frames of a clip: a pattern without a folder, because sd-cli reads every % of a path
        argv += ["--disable-image-metadata", "-o", FRAME_PATTERN if video else str(shot.output)]
        weights = sum(f.size for f in entry.files)
        argv += (self._memory_flags(weights, VIDEO_RESERVE_BYTES, VIDEO_TILING_BELOW_BYTES) if video
                 else self._memory_flags(weights))
        self._planned_steps = steps
        return argv + self._extra_args()

    async def shoot(self, shot: Shot, on_progress=None, cancel=None) -> float:
        """Run one `Shot` in the folder of its output. Returns the seconds; the picture is at `shot.output`."""
        if self.variant() not in (None, "cpu"):
            await asyncio.to_thread(self._hardware)  # the first detection is slow: never on the event loop
        argv = await asyncio.to_thread(self.shot_command, shot)
        await asyncio.to_thread(self.verify_models, argv, RunOptions())
        progress = self.new_progress("entwurf", shot.width, shot.height, 0 if shot.upscale else None)
        if shot.strength is None and not shot.upscale:
            progress.only = self._planned_steps
        if on_progress is not None:
            on_progress(progress)
        usual = self.timeout_seconds = self._time_limit()
        if shot.frames and self._fixed_timeout is None:
            guide = self.clip_seconds(shot.entry, shot.width, shot.height, shot.frames)
            self.timeout_seconds = max(VIDEO_TIMEOUT_SECONDS, 3 * guide)
        try:
            seconds, _ = await self._run(argv, shot.output.parent, shot.output, progress, on_progress, cancel)
        finally:
            self.timeout_seconds = usual
            self._planned_steps = None
        return seconds

    # ---- run ------------------------------------------------------------------------------------
    async def generate(self, *, preset, prompt, negative_prompt, width, height, seed, on_progress=None,
                       cancel=None, options=None):
        opts = options or RunOptions()
        kind = self._kind(opts)
        opts = replace(opts, kind=kind)
        # Checked when the job was created, but the active model may have changed since:
        # fail with the reason instead of rendering an image unrelated to the source
        problem = self.art_problem(kind, len(self._references(opts, kind)))
        if problem:
            raise EngineError(problem)
        if self.variant() not in (None, "cpu") and self._hw is None and getattr(hardware, "_cache", None) is None:
            await asyncio.to_thread(hardware.detect)  # first probe in a thread, never on the event loop
        if kind == "retusche" and opts.images:
            opts = await asyncio.to_thread(self._prepare_retouch, opts)
        self._run_kind = kind
        self._planned_steps = None
        self.timeout_seconds = self._time_limit()
        try:
            return await super().generate(preset=preset, prompt=plain_prompt(prompt),
                                          negative_prompt=negative_prompt and plain_prompt(negative_prompt),
                                          width=width, height=height, seed=seed, on_progress=on_progress,
                                          cancel=cancel, options=opts)
        finally:
            self._run_kind = None
            self._plans = {}

    def _prepare_retouch(self, opts: RunOptions) -> RunOptions:
        """Opaque canvas + mask (white = change) next to the job's canvas, from its alpha or mask."""
        from PIL import Image

        canvas = Path(opts.images[0])
        if not canvas.is_file():
            raise EngineError(msg("engine.input_missing"))
        with Image.open(canvas, formats=("PNG",)) as im:
            rgba = im.convert("RGBA")
        if opts.mask is not None and Path(opts.mask).is_file():
            with Image.open(opts.mask, formats=("PNG",)) as m:
                mask = m.convert("L")
            if mask.size != rgba.size:
                mask = mask.resize(rgba.size, Image.Resampling.NEAREST)
            mask = mask.point(lambda v: 255 if v >= 128 else 0)
        else:
            mask = rgba.getchannel("A").point(lambda v: 255 if v < 128 else 0)
        opaque = canvas.with_name("sdcpp-ausgang.png")
        mask_file = canvas.with_name("sdcpp-maske.png")
        rgba.convert("RGB").save(opaque, "PNG")
        mask.save(mask_file, "PNG")
        return replace(opts, images=[opaque, *opts.images[1:]], mask=mask_file)

    async def _run(self, argv, workdir, output, progress, on_progress, cancel):
        seconds, produced = await super()._run(argv, workdir, output, progress, on_progress, cancel)
        plan = self._plans.get(str(output))
        if plan is not None and plan.downscale_to is not None:
            target = Path(workdir) / "skaliert.png"
            await asyncio.to_thread(_downscale, produced, plan.downscale_to, target)
            produced = target
        return seconds, produced


def _num(value: Any) -> str:
    v = float(value)
    return str(int(v)) if v.is_integer() else f"{v:g}"


def _downscale(src: Path, size: tuple[int, int], dest: Path) -> None:
    """2x from an x4 upscaler: Lanczos to exactly the target size."""
    from PIL import Image

    with Image.open(src, formats=("PNG",)) as im:
        im.load()
        out = im.convert("RGB").resize(size, Image.Resampling.LANCZOS)
    out.save(dest, "PNG")
