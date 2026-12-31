"""The model catalog: every model and engine Studio can download, with exact files.

`catalog.json` (next to this module) is the single source of truth for `setup.sh`
(through `model_setup.py`) and the in-app model manager (`models.py`). Each entry
pins its files: URL (a fixed revision or release), size in bytes and sha256. Files come
only from the hosts it lists. Community models a person adds from Hugging Face become entries
of the same shape (hub.py, ids `hf-…`), with revision, size and sha256 pinned as well.

Entry fields (schema 1):

- `id` (stable slug), `name`, `variant` (quantization, build: a plain string when it reads the
  same in every language, else {en, de}), `description` {en, de}
- `role`: one of `ROLES`; `roles`: every use (e.g. ["helper", "chat"] for the small MLX model)
- `format`: one of `FORMATS`; `backend`: one of `BACKENDS`.
  `sdcpp` = a set of stable-diffusion.cpp components (GGUF and safetensors mixed) in one folder.
- `root`: "models" or "engine"; `path`: folder below it. `models` + `drawthings` means
  the image engine's model folder (`Settings.engine_models_dir`).
- `files`: [{path, url, size, sha256, executable?, unpack?: "tar.gz" | "zip"}]. Files
  with `unpack` are archives: downloaded to `<root>/.downloads/`, verified, unpacked
  into `<root>/<path>/`.
- `license`: {id, name, url, requires_acceptance, restricted?, more?}. With `requires_acceptance`
  the person must accept it in the app (or setup asks) before the download starts. `restricted`:
  it limits what the model may be used for (the app warns). `more`: [{name, url}] when parts of
  the entry have a license of their own.
- `min_ram_gb`, `recommended_ram_gb`, optional `memory_bytes` (what is in memory at
  once while it runs; default: the sum of the file sizes)
- `platforms`: e.g. ["macos-arm64", "linux-x64"] (`platform_key`)
- `bundle`: core | extra | optional (`required` = bundle is core)
- `requires`: ["engine:drawthings"] / ["engine:llamacpp"] / ["engine:sdcpp"]; engine entries
  `provides` it and carry `engine`: {kind, version | build, variant, asset_suffix}
- `sdcpp` (stable-diffusion.cpp entries only: image, control, video, upscale): which file plays
  which part and how the model runs:
  {components: {llm, vae, llm_vision, t5xxl, control_net}, presets: {entwurf: {diffusion_model |
  model, steps, cfg_scale, sampling_method, scheduler, sigmas, flow_shift, guide_seconds: {gpu,
  cpu}}}, capabilities: {img2img, edit, inpaint, references}, upscalers: {"2" | "4": file},
  video: {fps, text_only}, family, note}. `video` belongs to the role "video" (and only there),
  `components.control_net` to the role "control". `family`: one of `SDCPP_FAMILIES`, the base model
  a style (LoRA) must have been trained for.
  Every file named there must be one of the entry's `files`. Accessor: `Entry.sdcpp`.
- `vram_bytes` (optional, sdcpp models): graphics memory one run needs with
  `--offload-to-cpu` (the largest component plus compute buffers); `entry_fit` uses it for
  the GPU and `memory_bytes` for RAM
- `vision`: can look at images; `source`: {repo, revision} for Hugging Face models
- `retired` (optional, bool): no longer used by Studio. Never recommended, offered or
  downloaded (`select` reports its id in `retired`); the model manager lists it only while
  it is on disk, so the person can move it to the Trash. Example: the MLX embedding model
  `qwen3-embedding-0.6b-mlx` (knowledge runs on llama.cpp since `mlx-embeddings` is GPL-3.0).

This module is pure (no FastAPI, no network) so `setup.sh` can use it before the
server ever ran.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

from . import hardware
from .config import ENGINE_MODELS_SUBDIR

CATALOG_FILE = Path(__file__).with_name("catalog.json")
SCHEMA = 1

ROLES = ("singing", "control", "music", "tts", "diarization", "video", "asr", "lora", "chat", "image", "helper", "dictation", "embedding", "upscale", "vision", "engine")
FORMATS = ("onnx", "mlx", "gguf", "drawthings", "sdcpp", "binary")
BACKENDS = ("acestep", "wav2lip", "diffsinger", "sherpa", "mlx", "llamacpp", "drawthings", "sdcpp", "vision")
BUNDLES = ("core", "extra", "optional")
ROOTS = ("models", "engine")
UNPACK = ("tar.gz", "zip")
PLATFORMS = ("macos-arm64", "macos-x64", "linux-x64", "linux-arm64", "windows-x64", "windows-arm64")
EXTRA_ROLES = ("helper", "dictation", "embedding", "upscale")
# Fit levels that count as "runs" for recommendations, best first
GOOD_FITS = ("good", "tight", "partial", "cpu")

_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class CatalogError(ValueError):
    """The catalog file is broken (a bug in the repo, never user input)."""


def _safe_rel(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value or value.startswith(("/", "\\")) or "\\" in value:
        raise CatalogError(f"{what}: unsafe path {value!r}")
    parts = value.split("/")
    if any(p in ("", ".", "..") for p in parts) or ":" in value:
        raise CatalogError(f"{what}: unsafe path {value!r}")
    return value


def host_allowed(host: str | None, hosts: Iterable[str], redirect_hosts: Iterable[str] = ()) -> bool:
    """Exact match with `hosts`; `redirect_hosts` entries starting with "." match subdomains."""
    if not host:
        return False
    host = host.lower().rstrip(".")
    if host in {h.lower() for h in hosts}:
        return True
    for pattern in redirect_hosts:
        p = pattern.lower()
        if p.startswith("."):
            if host.endswith(p) or host == p[1:]:
                return True
        elif host == p:
            return True
    return False


@dataclass(frozen=True)
class CatalogFile:
    path: str
    url: str
    size: int
    sha256: str
    executable: bool = False
    unpack: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"path": self.path, "url": self.url, "size": self.size, "sha256": self.sha256}
        if self.executable:
            out["executable"] = True
        if self.unpack:
            out["unpack"] = self.unpack
        return out


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    variant: str
    role: str
    roles: tuple[str, ...]
    format: str
    backend: str
    root: str
    path: str
    bundle: str
    files: tuple[CatalogFile, ...]
    license: dict[str, Any]
    platforms: tuple[str, ...]
    min_ram_gb: float
    recommended_ram_gb: float
    description: dict[str, str]
    requires: tuple[str, ...] = ()
    provides: str | None = None
    engine: dict[str, Any] | None = None
    vision: bool = False
    memory_bytes: int | None = None
    source: dict[str, Any] | None = None
    retired: bool = False
    variants: dict[str, str] = field(default_factory=dict, compare=False)
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def required(self) -> bool:
        return self.bundle == "core"

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def runtime_bytes(self) -> int:
        return self.memory_bytes if self.memory_bytes is not None else self.size

    def guide_seconds(self, pace: str) -> float | None:
        """Guide time of one picture or clip with a graphics card ("gpu") or without one ("cpu")."""
        preset = ((self.sdcpp or {}).get("presets") or {}).get("entwurf") or {}
        return (preset.get("guide_seconds") or {}).get(pace)

    @property
    def is_engine(self) -> bool:
        return self.role == "engine"

    @property
    def is_archive(self) -> bool:
        return any(f.unpack for f in self.files)

    def supports(self, platform: str) -> bool:
        return platform in self.platforms

    def offered(self, platform: str) -> bool:
        """Can be recommended and downloaded here (supported and not retired)."""
        return not self.retired and self.supports(platform)

    @property
    def sdcpp(self) -> dict[str, Any] | None:
        """The `sdcpp` block (stable-diffusion.cpp components, presets, capabilities), if any."""
        value = self.raw.get("sdcpp")
        return value if isinstance(value, dict) else None

    @property
    def vram_bytes(self) -> int | None:
        value = self.raw.get("vram_bytes")
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None

    def describe(self, lang: str) -> str:
        return self.description.get(lang) or self.description.get("en") or ""

    def variant_text(self, lang: str) -> str:
        """The variant in the UI language (`variant` itself is the English or neutral form)."""
        return self.variants.get(lang) or self.variant

    # ---- where it lives ---------------------------------------------------------
    def root_dir(self, models_dir: Path, engine_root: Path) -> Path:
        return Path(engine_root) if self.root == "engine" else Path(models_dir)

    def install_dir(self, models_dir: Path, engine_root: Path, engine_models_dir: Path | None = None) -> Path:
        if self.root == "models" and self.path == ENGINE_MODELS_SUBDIR and engine_models_dir is not None:
            return Path(engine_models_dir)
        return self.root_dir(models_dir, engine_root) / self.path

    def download_target(self, f: CatalogFile, models_dir: Path, engine_root: Path,
                        engine_models_dir: Path | None = None) -> Path:
        """Where a file lands: archives in `<root>/.downloads/`, the rest in the install folder."""
        if f.unpack:
            return self.root_dir(models_dir, engine_root) / ".downloads" / f.path
        return self.install_dir(models_dir, engine_root, engine_models_dir) / f.path


@dataclass(frozen=True)
class Catalog:
    schema: int
    updated: str
    hosts: tuple[str, ...]
    redirect_hosts: tuple[str, ...]
    entries: tuple[Entry, ...]
    mlx_processors: dict[str, dict[str, str]] = field(default_factory=dict)

    def get(self, entry_id: str) -> Entry | None:
        for e in self.entries:
            if e.id == entry_id:
                return e
        return None

    def ids(self) -> list[str]:
        return [e.id for e in self.entries]

    def url_allowed(self, url: str, *, redirect: bool = False) -> bool:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.username or parts.password:
            return False
        if parts.port not in (None, 443):
            return False
        return host_allowed(parts.hostname, self.hosts, self.redirect_hosts if redirect else ())

    def providers(self, capability: str, platform: str) -> list[Entry]:
        return [e for e in self.entries if e.provides == capability and e.offered(platform)]

    def sharing_folder(self, entry: Entry) -> list[Entry]:
        """Other entries whose files sit in the same folder (image models and upscalers).

        Engine builds for other platforms share a folder name but never a computer: not counted.
        """
        return [e for e in self.entries if e.id != entry.id and e.root == entry.root and e.path == entry.path
                and not (e.is_archive and entry.is_archive)]


def _entry(raw: dict[str, Any], hosts: tuple[str, ...]) -> Entry:
    if not isinstance(raw, dict):
        raise CatalogError("entry is not an object")
    eid = raw.get("id")
    if not isinstance(eid, str) or not _ID.match(eid):
        raise CatalogError(f"bad id {eid!r}")

    def need(key: str, kind: type) -> Any:
        value = raw.get(key)
        if not isinstance(value, kind):
            raise CatalogError(f"{eid}: field {key!r} missing or wrong type")
        return value

    role = need("role", str)
    roles = tuple(raw.get("roles") or [role])
    if role not in ROLES or any(r not in ROLES for r in roles) or role not in roles:
        raise CatalogError(f"{eid}: bad role")
    fmt, backend, root, bundle = need("format", str), need("backend", str), need("root", str), need("bundle", str)
    if fmt not in FORMATS or backend not in BACKENDS or root not in ROOTS or bundle not in BUNDLES:
        raise CatalogError(f"{eid}: bad format/backend/root/bundle")
    path = _safe_rel(need("path", str), f"{eid}.path")
    files: list[CatalogFile] = []
    seen: set[str] = set()
    for f in need("files", list):
        if not isinstance(f, dict):
            raise CatalogError(f"{eid}: file is not an object")
        fpath = _safe_rel(f.get("path"), f"{eid}.files")
        if fpath in seen:
            raise CatalogError(f"{eid}: duplicate file {fpath}")
        seen.add(fpath)
        url = f.get("url")
        parts = urlsplit(url) if isinstance(url, str) else None
        if parts is None or parts.scheme != "https" or not host_allowed(parts.hostname, hosts):
            raise CatalogError(f"{eid}: URL not on a catalog host: {url!r}")
        size, sha = f.get("size"), f.get("sha256")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise CatalogError(f"{eid}: bad size for {fpath}")
        if not isinstance(sha, str) or not _SHA.match(sha):
            raise CatalogError(f"{eid}: bad sha256 for {fpath}")
        unpack = f.get("unpack")
        if unpack is not None and unpack not in UNPACK:
            raise CatalogError(f"{eid}: bad unpack for {fpath}")
        files.append(CatalogFile(fpath, url, size, sha, bool(f.get("executable")), unpack))
    if not files:
        raise CatalogError(f"{eid}: no files")
    lic = need("license", dict)
    if not all(isinstance(lic.get(k), str) for k in ("id", "name", "url")) or not isinstance(lic.get("requires_acceptance"), bool):
        raise CatalogError(f"{eid}: bad license")
    more = lic.get("more", [])
    if not isinstance(more, list) or not all(isinstance(m, dict) and isinstance(m.get("name"), str)
                                             and str(m.get("url")).startswith("https://") for m in more):
        raise CatalogError(f"{eid}: bad license")
    platforms = tuple(need("platforms", list))
    if not platforms or any(p not in PLATFORMS for p in platforms):
        raise CatalogError(f"{eid}: bad platforms")
    desc = need("description", dict)
    if not isinstance(desc.get("en"), str) or not isinstance(desc.get("de"), str):
        raise CatalogError(f"{eid}: description needs en and de")
    raw_variant = raw.get("variant") or ""
    if isinstance(raw_variant, dict):
        if not isinstance(raw_variant.get("en"), str) or not isinstance(raw_variant.get("de"), str):
            raise CatalogError(f"{eid}: variant needs en and de")
        variants = {"en": raw_variant["en"], "de": raw_variant["de"]}
    elif isinstance(raw_variant, str):
        variants = {}
    else:
        raise CatalogError(f"{eid}: bad variant")
    memory = raw.get("memory_bytes")
    if memory is not None and (not isinstance(memory, int) or memory <= 0):
        raise CatalogError(f"{eid}: bad memory_bytes")
    vram = raw.get("vram_bytes")
    if vram is not None and (not isinstance(vram, int) or isinstance(vram, bool) or vram <= 0):
        raise CatalogError(f"{eid}: bad vram_bytes")
    if raw.get("sdcpp") is not None:
        _check_sdcpp(eid, raw["sdcpp"], seen, raw.get("role"))
    retired = raw.get("retired", False)
    if not isinstance(retired, bool):
        raise CatalogError(f"{eid}: bad retired")
    return Entry(
        id=eid,
        name=need("name", str),
        variant=variants["en"] if variants else raw_variant,
        variants=variants,
        role=role,
        roles=roles,
        format=fmt,
        backend=backend,
        root=root,
        path=path,
        bundle=bundle,
        files=tuple(files),
        license=dict(lic),
        platforms=platforms,
        min_ram_gb=float(raw.get("min_ram_gb") or 0),
        recommended_ram_gb=float(raw.get("recommended_ram_gb") or 0),
        description={"en": desc["en"], "de": desc["de"]},
        requires=tuple(raw.get("requires") or ()),
        provides=raw.get("provides"),
        engine=dict(raw["engine"]) if isinstance(raw.get("engine"), dict) else None,
        vision=bool(raw.get("vision")),
        memory_bytes=memory,
        source=dict(raw["source"]) if isinstance(raw.get("source"), dict) else None,
        retired=retired,
        raw=raw,
    )


SDCPP_PRESETS = ("entwurf",)
SDCPP_CAPABILITIES = ("img2img", "edit", "inpaint", "references")
SDCPP_COMPONENTS = ("llm", "vae", "llm_vision", "t5xxl", "control_net")
# Base models a style (LoRA) can belong to; sdcpp_session.style_family reads the same names from its file
SDCPP_FAMILIES = ("sd15", "sdxl", "flux1", "flux2-klein-4b", "z-image", "qwen-image", "qwen-image-2.1",
                  "wan-2.1-1.3b", "wan-2.2-5b")


def _check_sdcpp(eid: str, block: Any, files: set[str], role: Any = "image") -> None:
    """Validate an entry's `sdcpp` block: every file it names belongs to the entry."""
    if not isinstance(block, dict):
        raise CatalogError(f"{eid}: sdcpp is not an object")

    def known(value: Any, what: str, optional: bool = False) -> None:
        if value is None and optional:
            return
        if not isinstance(value, str) or value not in files:
            raise CatalogError(f"{eid}: sdcpp {what} names no file of the entry: {value!r}")

    comps = block.get("components") or {}
    if not isinstance(comps, dict):
        raise CatalogError(f"{eid}: sdcpp components is not an object")
    if any(key not in SDCPP_COMPONENTS for key in comps):
        raise CatalogError(f"{eid}: sdcpp components must be one of {', '.join(SDCPP_COMPONENTS)}")
    for key in SDCPP_COMPONENTS:
        known(comps.get(key), f"components.{key}", optional=True)
    presets = block.get("presets") or {}
    if not isinstance(presets, dict) or any(k not in SDCPP_PRESETS for k in presets):
        raise CatalogError(f"{eid}: sdcpp presets must be entwurf")
    for name, p in presets.items():
        if not isinstance(p, dict):
            raise CatalogError(f"{eid}: sdcpp preset {name} is not an object")
        # A diffusion model with separate parts (--diffusion-model) or one checkpoint (-m)
        if p.get("model") is not None and p.get("diffusion_model") is None:
            known(p.get("model"), f"presets.{name}.model")
        else:
            known(p.get("diffusion_model"), f"presets.{name}.diffusion_model")
        steps = p.get("steps")
        if not isinstance(steps, int) or isinstance(steps, bool) or not 1 <= steps <= 200:
            raise CatalogError(f"{eid}: sdcpp preset {name}: bad steps")
        cfg = p.get("cfg_scale")
        if isinstance(cfg, bool) or not isinstance(cfg, (int, float)) or not 0 < cfg <= 30:
            raise CatalogError(f"{eid}: sdcpp preset {name}: bad cfg_scale")
        for key in ("sampling_method", "scheduler", "sigmas"):
            value = p.get(key)
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.,+-]{1,200}", value)):
                raise CatalogError(f"{eid}: sdcpp preset {name}: bad {key}")
        shift = p.get("flow_shift")
        if shift is not None and (isinstance(shift, bool) or not isinstance(shift, (int, float)) or not 0 < shift <= 30):
            raise CatalogError(f"{eid}: sdcpp preset {name}: bad flow_shift")
        guide = p.get("guide_seconds") or {}
        if not isinstance(guide, dict) or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0 for v in guide.values()):
            raise CatalogError(f"{eid}: sdcpp preset {name}: bad guide_seconds")
    caps = block.get("capabilities") or {}
    if not isinstance(caps, dict) or any(k not in SDCPP_CAPABILITIES or not isinstance(v, bool) for k, v in caps.items()):
        raise CatalogError(f"{eid}: sdcpp capabilities must be booleans")
    ups = block.get("upscalers") or {}
    if not isinstance(ups, dict) or any(k not in ("2", "4") for k in ups):
        raise CatalogError(f"{eid}: sdcpp upscalers must be keyed by 2 or 4")
    for factor, name in ups.items():
        known(name, f"upscalers.{factor}")
    family = block.get("family")
    if family is not None and family not in SDCPP_FAMILIES:
        raise CatalogError(f"{eid}: unknown sdcpp family {family!r}")
    video = block.get("video")
    if (role == "video") != (video is not None):
        raise CatalogError(f"{eid}: sdcpp video belongs to the role video")
    if video is not None:
        fps = video.get("fps") if isinstance(video, dict) else None
        if (not isinstance(fps, int) or isinstance(fps, bool) or not 1 <= fps <= 60
                or not isinstance(video.get("text_only"), bool) or not comps.get("t5xxl") or not comps.get("vae")
                or not presets):
            raise CatalogError(f"{eid}: sdcpp video needs fps, text_only, a preset, components.t5xxl and components.vae")
    if (role == "control") != bool(comps.get("control_net")) or role == "control" and not presets:
        raise CatalogError(f"{eid}: sdcpp components.control_net belongs to the role control, with a preset")


def parse(data: Any) -> Catalog:
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise CatalogError(f"catalog schema must be {SCHEMA}")
    hosts = tuple(h for h in data.get("hosts") or [] if isinstance(h, str))
    redirect_hosts = tuple(h for h in data.get("redirect_hosts") or [] if isinstance(h, str))
    if not hosts:
        raise CatalogError("catalog has no hosts")
    entries = tuple(_entry(raw, hosts) for raw in data.get("models") or [])
    ids = [e.id for e in entries]
    if len(ids) != len(set(ids)):
        raise CatalogError("duplicate ids")
    provided = {e.provides for e in entries if e.provides}
    for e in entries:
        for req in e.requires:
            if req not in provided:
                raise CatalogError(f"{e.id}: nothing provides {req}")
        if e.is_engine and not e.provides:
            raise CatalogError(f"{e.id}: engine without provides")
    # Two entries in one folder must not claim the same file
    owners: dict[tuple[str, str, str], str] = {}
    for e in entries:
        for f in e.files:
            key = (e.root, e.path, f.path)
            if key in owners:
                raise CatalogError(f"{e.id}: file {f.path} also belongs to {owners[key]}")
            owners[key] = e.id
    processors = {}
    for family, profile in data.get("mlx_processors", {}).items():
        files = profile.get("files", {})
        if (not {"tokenizer_config.json", "tokenizer.json"} <= files.keys()
                or not {"preprocessor_config.json", "processor_config.json"} & files.keys()
                or not all(isinstance(digest, str) and _SHA.fullmatch(digest) for digest in files.values())):
            raise CatalogError(f"{family}: invalid processor fingerprints")
        processors[family] = files
    return Catalog(
        mlx_processors=processors,
        schema=SCHEMA,
        updated=str(data.get("updated") or ""),
        hosts=hosts,
        redirect_hosts=redirect_hosts,
        entries=entries,
    )


_cache: dict[str, Catalog] = {}


def load(path: Path | None = None, all_entries: bool = False) -> Catalog:
    """The catalog (cached per path). Raises CatalogError if it is broken.

    An Enterprise policy can hide entries; `all_entries` shows them, only to name what is missing.
    """
    p = Path(path or CATALOG_FILE)
    key = str(p.resolve())
    if key not in _cache:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CatalogError(f"catalog not readable: {exc}") from exc
        _cache[key] = parse(data)
    from . import enterprise
    cat = _cache[key]
    allowed = enterprise.policy().get("models")
    if allowed is not None and not all_entries:
        from dataclasses import replace
        return replace(cat,entries=tuple(e for e in cat.entries if e.id in allowed))
    return cat


# ---- hardware ----------------------------------------------------------------------
def platform_key(hw: hardware.Hardware) -> str:
    """"macos-arm64", "linux-x64", "windows-x64", ... (the catalog's `platforms`)."""
    return f"{hw.os}-{hw.arch}"


def entry_fit(entry: Entry, hw: hardware.Hardware) -> dict[str, Any] | None:
    """hardware.model_fit for models; None for engines. Unsupported platform -> "unsupported"."""
    if entry.is_engine:
        return None if entry.supports(platform_key(hw)) else {"fit": "unsupported", "reason": "platform", "needed_bytes": 0}
    if not entry.supports(platform_key(hw)):
        reason = "mlx_needs_apple_silicon" if entry.format == "mlx" else "platform"
        return {"fit": "unsupported", "reason": reason, "needed_bytes": hardware.needed_bytes(entry.runtime_bytes)}
    if entry.backend == "sdcpp":
        if sdcpp_build(hw)["platform"] is None:
            return {"fit": "unsupported", "reason": "platform", "needed_bytes": hardware.needed_bytes(entry.runtime_bytes)}
        return sdcpp_fit(entry, hw)
    if entry.backend in ON_PROCESSOR:
        return processor_fit(entry, hw)
    fit = hardware.model_fit(entry.runtime_bytes, hw, "mlx" if entry.format == "mlx" else "gguf")
    if fit["fit"] == "cpu" and entry.role == "embedding":
        return processor_fit(entry, hw)  # small, and it reads while the computer has nothing else to do
    if fit["fit"] == "cpu" and entry.size <= SMALL_ON_PROCESSOR:
        return {**fit, "reason": "cpu_small"}
    return fit


# These programs compute on the processor on every computer: without a graphics card they are not slower.
ON_PROCESSOR = ("vision", "sherpa", "diffsinger", "wav2lip")
# Chat models up to this size answer at a usable pace without a graphics card (docs/HARDWARE.md, "Speed classes")
SMALL_ON_PROCESSOR = 4_000_000_000


def processor_fit(entry: Entry, hw: hardware.Hardware) -> dict[str, Any]:
    """Fit of a model that runs on the processor anyway. For one that looks at pictures `memory_bytes` is the
    measured peak, so nothing is added."""
    need = entry.runtime_bytes if entry.backend == "vision" else hardware.needed_bytes(entry.runtime_bytes)
    if hw.ram_bytes <= 0:
        return {"needed_bytes": need, "fit": "unknown", "reason": "ram_unknown"}
    if need <= hw.ram_bytes * hardware.RAM_SHARE_CPU:
        return {"needed_bytes": need, "fit": "good", "reason": "fits_unified"}
    if need <= hw.ram_bytes * hardware.TIGHT_SHARE:
        return {"needed_bytes": need, "fit": "tight", "reason": "close_other_apps"}
    return {"needed_bytes": need, "fit": "too_large", "reason": "not_enough_memory"}


def sdcpp_fit(entry: Entry, hw: hardware.Hardware) -> dict[str, Any]:
    """Fit of a stable-diffusion.cpp model.

    sd-cli runs with `--offload-to-cpu` when the weights do not fit the graphics memory:
    then they wait in RAM and only the running component moves to the GPU. So the GPU
    needs `vram_bytes` (largest component + compute buffers) and the RAM `memory_bytes`.
    Without a fitting GPU (or a CPU build) the plain RAM rule applies ("cpu": slow).
    Reason codes are the ones of hardware.model_fit (the UI translates them).
    """
    total = hardware.needed_bytes(entry.runtime_bytes)
    out: dict[str, Any] = {"needed_bytes": total}
    if hw.ram_bytes <= 0:
        return {**out, "fit": "unknown", "reason": "ram_unknown"}
    budget = hardware.memory_budget(hw)
    gpu_build = sdcpp_build(hw).get("variant") not in (None, "cpu")
    if budget.unified or not budget.gpu_bytes or not gpu_build:
        # CPU build (or no graphics memory to plan with): everything in RAM, slow
        if total <= hw.ram_bytes * hardware.RAM_SHARE_CPU:
            return {**out, "fit": "cpu", "reason": "cpu_only"}
        return {**out, "fit": "too_large", "reason": "not_enough_memory"}
    vram_need = hardware.needed_bytes(entry.vram_bytes) if entry.vram_bytes else total
    if total <= budget.gpu_bytes:
        return {**out, "fit": "good", "reason": "fits_vram"}
    if vram_need <= budget.gpu_bytes:
        if total <= hw.ram_bytes * hardware.RAM_SHARE_CPU:
            return {**out, "fit": "good", "reason": "fits_vram"}
        if total <= hw.ram_bytes * hardware.TIGHT_SHARE:
            return {**out, "fit": "tight", "reason": "close_other_apps"}
    return hardware.model_fit(entry.runtime_bytes, hw, "gguf")


# ---- stable-diffusion.cpp builds -----------------------------------------------------------
# The Windows CUDA build of sd.cpp is made with CUDA 12.8 (needs an NVIDIA driver >= 572).
SDCPP_CUDA_MIN_DRIVER = 572


def _nvidia_driver_major(hw: hardware.Hardware) -> int:
    return max((hardware._driver_major(g.driver) or 0 for g in hw.nvidia), default=0)


def sdcpp_build(hw: hardware.Hardware) -> dict[str, Any]:
    """The stable-diffusion.cpp release build for this machine (like hardware.llama_build).

    Windows x64: NVIDIA with driver >= 572 -> "cuda12" (CUDA 12.8); any NVIDIA/AMD/Intel GPU ->
    "vulkan"; else "cpu". Linux x64: a GPU and a Vulkan loader -> "vulkan" (sd.cpp publishes
    no Linux CUDA build, so NVIDIA uses Vulkan too); else "cpu". Windows 11 on arm64 -> the x64
    "cpu" build, which Windows translates. Mac with an Intel processor and macOS 26 -> "cpu": the
    Mac build holds both processors, and `image_sdcpp` keeps it off Metal. Linux arm64 -> "cpu", the
    one build Studio makes itself (.github/workflows/engine-linux-arm64.yml). Everything else (Apple
    silicon: Draw Things) -> {"platform": None, "reason": "platform"}.
    """
    plat = platform_key(hw)
    gpu = bool(hw.nvidia) or any(g.vendor in ("nvidia", "amd", "intel") for g in hw.gpus)
    if plat == "windows-x64":
        if hw.nvidia and _nvidia_driver_major(hw) >= SDCPP_CUDA_MIN_DRIVER:
            return {"platform": plat, "variant": "cuda12", "asset_suffix": "bin-win-cuda12-x64.zip"}
        if gpu:
            return {"platform": plat, "variant": "vulkan", "asset_suffix": "bin-win-vulkan-x64.zip"}
        return {"platform": plat, "variant": "cpu", "asset_suffix": "bin-win-cpu-x64.zip"}
    if plat == "windows-arm64" and hardware.image_build_runs(hw.os, hw.arch, hw.os_version):
        return {"platform": plat, "variant": "cpu", "asset_suffix": "bin-win-cpu-x64.zip"}
    if plat == "macos-x64" and hardware.image_build_runs(hw.os, hw.arch, hw.os_version):
        return {"platform": plat, "variant": "cpu", "asset_suffix": "bin-Darwin-macOS-26.7.3-arm64.zip"}
    if plat == "linux-arm64":
        return {"platform": plat, "variant": "cpu", "asset_suffix": "bin-Linux-Ubuntu-24.04-aarch64.zip"}
    if plat == "linux-x64":
        if gpu and hw.vulkan:
            return {"platform": plat, "variant": "vulkan", "asset_suffix": "bin-Linux-Ubuntu-24.04-x86_64-vulkan.zip"}
        return {"platform": plat, "variant": "cpu", "asset_suffix": "bin-Linux-Ubuntu-24.04-x86_64.zip"}
    return {"platform": None, "variant": None, "asset_suffix": None, "reason": "platform"}


def engine_for(cat: Catalog, capability: str, hw: hardware.Hardware) -> Entry | None:
    """The engine entry that provides `capability` here (llama.cpp: the build for this GPU)."""
    candidates = cat.providers(capability, platform_key(hw))
    if not candidates:
        return None
    if capability in ("engine:llamacpp", "engine:sdcpp"):
        build = hardware.llama_build(hw) if capability == "engine:llamacpp" else sdcpp_build(hw)
        if build["platform"] is None:
            return None  # an entry for this computer, but its system is too old for the build
        for e in candidates:
            if (e.engine or {}).get("asset_suffix") == build.get("asset_suffix"):
                return e
        for e in candidates:
            if (e.engine or {}).get("variant") == "cpu":
                return e
    return candidates[0]


def _pick_chat(cat: Catalog, hw: hardware.Hardware, minimal: bool) -> Entry | None:
    plat = platform_key(hw)
    preferred = hardware.recommended_backend(hw)
    options = [e for e in cat.entries if "chat" in e.roles and e.offered(plat) and not e.id.startswith("hf-")]
    # A GGUF model needs a llama.cpp build for this platform
    options = [e for e in options if all(engine_for(cat, r, hw) for r in e.requires)]
    fits = {e.id: (entry_fit(e, hw) or {}).get("fit") for e in options}

    def choose(pool: list[Entry]) -> Entry | None:
        runs = [e for e in pool if fits[e.id] in GOOD_FITS]
        if not runs:
            return None
        if minimal:
            return min(runs, key=lambda e: e.runtime_bytes)
        for level in ("good", "tight", "partial"):
            level_pool = [e for e in runs if fits[e.id] == level]
            if level_pool:
                return max(level_pool, key=lambda e: e.runtime_bytes)
        return min(runs, key=lambda e: e.runtime_bytes)  # CPU only: the smallest is the least slow

    return choose([e for e in options if e.backend == preferred]) or choose(options)


def _pick_images(cat: Catalog, hw: hardware.Hardware) -> list[Entry]:
    """At most one image model per image backend, in catalog order.

    Per backend the largest one that fits "good", else the largest "tight". Outside Draw
    Things, models whose license needs acceptance and `optional` ones are never picked on
    their own (the person adds them in the model manager).
    """
    plat = platform_key(hw)
    by_backend: dict[str, list[tuple[Entry, str]]] = {}
    for e in cat.entries:
        if e.role != "image" or not e.offered(plat) or not all(engine_for(cat, r, hw) for r in e.requires):
            continue
        if e.raw.get("workspace_profile"):
            continue
        if e.backend != "drawthings" and (e.license.get("requires_acceptance") or e.bundle == "optional"):
            continue
        fit = (entry_fit(e, hw) or {}).get("fit")
        if fit in ("good", "tight"):
            by_backend.setdefault(e.backend, []).append((e, fit))
    picked: list[Entry] = []
    for options in by_backend.values():
        for level in ("good", "tight"):
            pool = [e for e, fit in options if fit == level]
            if pool:
                picked.append(max(pool, key=lambda e: e.runtime_bytes))
                break
    return [e for e in cat.entries if e in picked]


@dataclass
class Selection:
    preset: str
    entries: list[Entry]
    chat: str | None = None
    image: str | None = None
    extras: list[str] = field(default_factory=list)
    engines: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    retired: list[str] = field(default_factory=list)

    @property
    def ids(self) -> list[str]:
        return [e.id for e in self.entries]

    @property
    def size(self) -> int:
        return sum(e.size for e in self.entries)


def _with_engines(cat: Catalog, chosen: list[Entry], hw: hardware.Hardware) -> tuple[list[Entry], list[str]]:
    engines: list[Entry] = []
    for e in chosen:
        for req in e.requires:
            eng = engine_for(cat, req, hw)
            if eng is not None and eng not in engines and eng not in chosen:
                engines.append(eng)
    return engines + chosen, [e.id for e in engines]


def recommend(cat: Catalog, hw: hardware.Hardware, preset: str = "recommended", extras: bool = True) -> Selection:
    """What to install on this computer.

    - "recommended": the best chat model that fits (preferring the fastest backend here:
      MLX on Apple silicon, llama.cpp elsewhere), the image model if it fits and this
      platform has an image engine, and (with `extras`) helper, dictation, knowledge and
      upscaling where they run (without the bundle "optional": a second model for the same
      task is the person's choice). Plus the engines these need.
    - "minimal": the smallest chat model that runs here, and its engine. Nothing else.
    - "none": nothing (runtime only; models later in the app).
    """
    if preset == "none":
        return Selection(preset=preset, entries=[])
    if preset not in ("recommended", "minimal"):
        raise ValueError(f"unknown preset {preset!r}")
    plat = platform_key(hw)
    chosen: list[Entry] = []
    chat = _pick_chat(cat, hw, minimal=preset == "minimal")
    if chat is not None:
        chosen.append(chat)
    image_id = None
    extra_ids: list[str] = []
    if preset == "recommended":
        for e in _pick_images(cat, hw):
            chosen.append(e)
            image_id = image_id or e.id
        if extras:
            for e in cat.entries:
                if e.id.startswith("hf-") or e.role not in EXTRA_ROLES or e in chosen or not e.offered(plat):
                    continue
                if e.bundle == "optional":
                    continue
                if e.role == "upscale" and image_id is None:
                    continue
                if not all(engine_for(cat, r, hw) for r in e.requires):
                    continue
                if (entry_fit(e, hw) or {}).get("fit") in GOOD_FITS:
                    chosen.append(e)
                    extra_ids.append(e.id)
    entries, engines = _with_engines(cat, chosen, hw)
    return Selection(preset=preset, entries=entries, chat=chat.id if chat else None, image=image_id,
                     extras=extra_ids, engines=engines)


def select(cat: Catalog, hw: hardware.Hardware, spec: str, extras: bool = True) -> Selection:
    """`setup.sh --models`: "recommended" | "minimal" | "none" | "all" | "id,id,...".

    Explicit ids pull in the engines they need. Ids for another platform are reported in
    `unsupported`, unknown ids in `unknown`, retired ones in `retired` (setup.sh stops on all three).
    """
    spec = (spec or "recommended").strip()
    if spec in ("recommended", "minimal", "none"):
        return recommend(cat, hw, spec, extras=extras)
    plat = platform_key(hw)
    if spec == "all":
        chosen = [e for e in cat.entries if e.offered(plat) and not e.is_engine
                  and (extras or e.role not in EXTRA_ROLES)]
        entries, engines = _with_engines(cat, chosen, hw)
        return Selection(preset="all", entries=entries, engines=engines)
    chosen, unknown, unsupported, retired = [], [], [], []
    for raw in spec.replace(" ", ",").split(","):
        if not raw:
            continue
        e = cat.get(raw)
        if e is None:
            unknown.append(raw)
        elif e.retired:
            retired.append(raw)
        elif not e.supports(plat) or (entry_fit(e, hw) or {}).get("fit") == "unsupported":
            unsupported.append(raw)
        elif e not in chosen:
            chosen.append(e)
    entries, engines = _with_engines(cat, chosen, hw)
    return Selection(preset="ids", entries=entries, engines=engines, unknown=unknown, unsupported=unsupported,
                     retired=retired)
