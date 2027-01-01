"""Pictures with a chosen model, clips and styles: Draw Things on a Mac, stable-diffusion.cpp elsewhere."""
import asyncio
import base64
import hashlib
import io
import json
import logging
import shutil
import struct
import tempfile
import time
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Query, Request, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from . import engine, enterprise, films, i18n, image_tools, model_download, platform_support, sdcpp_session, wan_clips
from .image_sdcpp import FRAME, VIDEO_TIMEOUT_SECONDS, WAN_NEGATIVE, SdCppEngine, Shot
from .storage import load_or_set_aside, write_json
from .security import PATH_BODY_LIMITS
from .workbench import Holder

log = logging.getLogger("studio.creative")
ADAPTER = "/api/workspace/adapter"
if not any(prefix == ADAPTER for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((ADAPTER, 1024**3))
PICTURE = "/api/workspace/picture"
if not any(prefix == PICTURE for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((PICTURE, 200 * 1024**2))
STREAM = "application/x-studio-render"
ENDPOINT = "/api/workspace/render"
if not any(prefix == ENDPOINT for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((ENDPOINT, 12 * 1024**2))

i18n.register({
    "creative.space": {
        "en": "There is not enough room on the drive with the models for a temporary copy of this model. Free up some space and try again.",
        "de": "Auf dem Laufwerk mit den Modellen ist zu wenig Platz für eine vorübergehende Kopie dieses Modells. Schaff etwas Platz und versuch es noch einmal.",
    },
    "creative.invalid": {
        "en": "That did not work with this selection. Look on the Models page whether the chosen model is still there and complete, then try again.",
        "de": "Mit dieser Auswahl hat es nicht geklappt. Sieh auf der Seite „Modelle“ nach, ob das gewählte Modell noch da und vollständig ist, und versuch es dann noch einmal.",
    },
    "creative.prompt_long": {
        "en": "This model reads at most 3,000 characters. With the project style your text has {count}.",
        "de": "Dieses Modell liest höchstens 3.000 Zeichen. Mit dem Projektstil sind es {count}.",
    },
    "creative.setting": {
        "en": "This model has fixed settings. Quality, steps, how closely it follows the description, references and input pictures cannot be changed here.",
        "de": "Dieses Modell hat feste Einstellungen. Qualität, Schritte, wie genau es der Beschreibung folgt, Vorbilder und Eingabebilder lassen sich hier nicht ändern.",
    },
    "creative.picture": {
        "en": "This picture could not be saved. Use a PNG with at most 64 megapixels.",
        "de": "Dieses Bild ließ sich nicht speichern. Nimm ein PNG mit höchstens 64 Megapixeln.",
    },
    "creative.busy": {
        "en": "Studio is busy or paused. Try again as soon as nothing else is waiting.",
        "de": "Studio ist beschäftigt oder pausiert. Versuch es noch einmal, sobald nichts anderes mehr wartet.",
    },
    "creative.clip_memory": {
        "en": "There is not enough memory for this clip. Close other programs, or choose a smaller format or the shortest length.",
        "de": "Der Speicher reicht für diesen Clip nicht. Schließe andere Programme oder nimm ein kleineres Format oder die kürzeste Länge.",
    },
    "creative.clip_crashed": {
        "en": "The video program stopped unexpectedly. Try again. If it happens again, a smaller format can help.",
        "de": "Das Videoprogramm ist unerwartet abgebrochen. Versuch es noch einmal. Passiert es wieder, hilft vielleicht ein kleineres Format.",
    },
    "creative.clip_empty": {
        "en": "The video program finished without a complete clip. Check the free space and try again.",
        "de": "Das Videoprogramm ist fertig geworden, aber der Clip ist nicht vollständig. Prüf den freien Speicherplatz und versuch es noch einmal.",
    },
    "creative.failed": {
        "en": "This could not be made. Look on the Models page whether the model and all its files are there, then try again.",
        "de": "Das ließ sich nicht erstellen. Sieh auf der Seite „Modelle“ nach, ob das Modell und alle seine Dateien da sind, und versuch es dann noch einmal.",
    },
})


class Checkpoint(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,60}$")
    kind: Literal["video", "lora", "image"]
    file: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,128}\.(ckpt|gguf|safetensors)$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    license: str = Field(min_length=1, max_length=240)


class Adapter(Checkpoint):
    """A style the person added. `family` (stable-diffusion.cpp): the base model it was made for."""
    family: str | None = None


class VideoCheckpoint(Checkpoint):
    label: str
    text_only: bool


class ImageCheckpoint(Checkpoint):
    profile: str
    label: str
    edit: bool
    steps: int


IMAGE_STEPS = {"flux1-schnell": 4, "z-image-turbo": 8, "flux2-klein-4b": 4}


VIDEO_SIZES = {"640x384": (640, 384), "384x640": (384, 640), "512x512": (512, 512),
               "832x512": (832, 512), "512x832": (512, 832)}


class Style(BaseModel):
    name: str = Field(max_length=61)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    license: str = Field(min_length=1, max_length=240)
    weight: float = Field(ge=0, le=1)


class Render(BaseModel):
    styles: list[Style] = Field(default_factory=list, max_length=3)
    name: str = Field(max_length=61)
    prompt: str = Field(min_length=1, max_length=3000)
    seed: int = Field(default=42, ge=0, le=4294967295)
    width: int = Field(default=1024, ge=512, le=2048, multiple_of=64)
    height: int = Field(default=1024, ge=512, le=2048, multiple_of=64)
    detail: int = Field(default=0, ge=0, le=100, strict=True)
    denoise: int = Field(default=0, ge=0, le=100, strict=True)
    gallery: bool = Field(default=False, strict=True)
    video_size: Literal["640x384", "384x640", "512x512", "832x512", "512x832"] = "832x512"
    frames: Literal[17, 33, 49] = 17
    strength: float = Field(ge=0.1, le=0.9, default=0.65)
    weight: float = Field(ge=0, le=1, default=0.7)
    references: list[str] = Field(default_factory=list, max_length=3)
    image: str | None = Field(default=None, max_length=11000000)
    consent: Literal[True]
    license: str = Field(min_length=1, max_length=240)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def checkpoints(folder):
    if enterprise.managed():
        return []  # rows written by hand are not in the approved catalog
    manifest = folder / "studio-creative.json"
    if not manifest.exists():
        return []
    if manifest.is_symlink() or manifest.stat().st_size > 65536:
        raise ValueError
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or len(entries) > 40:
        raise ValueError
    result = []
    for row in entries:
        # Written by hand: a wrong row (for example a file that is gone) hides only itself
        try:
            item = Checkpoint.model_validate(row)
            if item.kind == "image" or item.name == "wan-2.1-t2v-1.3b" or not item.file.endswith(".ckpt"):  # Catalog only.
                raise ValueError("only from the catalog")
            path = folder / item.file
            if not path.is_file() or path.is_symlink() or any(other.name == item.name for other in result):
                raise ValueError("no usable file, or a second row of this name")
            if item.kind == "video" and item.file not in ("wan_v2.2_5b_ti2v_q8p.ckpt", "wan_v2.2_5b_ti2v_f16.ckpt"):
                raise ValueError("not a video model Studio knows")
        except (ValueError, OSError) as exc:
            log.warning("Skipped a row of %s: %s", manifest.name, str(exc)[:300])
            continue
        result.append(item)
    return result


def own_adapters(storage):
    """The LoRA files the person added. A damaged row or file hides nothing else."""
    if not storage.exists():
        return []
    try:
        saved = json.loads(storage.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        log.warning("%s could not be read: %s", storage.name, exc)
        return []
    result = []
    for row in saved if isinstance(saved, list) else []:
        try:
            result.append(Adapter.model_validate(row))
        except ValueError as exc:
            log.warning("Skipped a row of %s: %s", storage.name, str(exc)[:300])
    return result


def only_text(item):
    return item.name == "wan-2.1-t2v-1.3b" or getattr(item, "text_only", False)


def stage_models(root, folder, item, entry, extra=(), cancel=None):
    # Draw Things can split a checkpoint into a SQLite header and a
    # -tensordata file on first use. Never let it mutate a catalog file.
    stage = folder / (item.kind + "-models")
    stage.mkdir(mode=0o700)
    files = {item.file: item.sha256}
    if entry:
        files.update({part.path: part.sha256 for part in entry.files[1:]})
    sources = [root / name for name in files]
    for base, bundle in extra:
        if base.is_symlink():
            raise ValueError
        for part in bundle.files:
            if part.path in files:
                if files[part.path] != part.sha256:
                    raise ValueError
                continue
            files[part.path] = part.sha256
            sources.append(base / part.path)
    if any(path.is_symlink() or not path.is_file() for path in sources):
        raise ValueError
    left = sum(path.stat().st_size for path in sources)

    def room(needed):
        # Drive space for the conversion of the encoder, and for the bytes that have to be copied
        if shutil.disk_usage(stage).free < needed + 8 * 1024**3:
            raise HTTPException(409, i18n.msg("creative.space"))

    room(0)
    for source in sources:
        if cancel and cancel.is_set():
            raise engine.EngineCancelled()
        target = stage / source.name
        if not platform_support.clone_file(source, target):
            room(left)
            shutil.copyfile(source, target)
        left -= source.stat().st_size
        with target.open("rb") as stream:
            # Avoid filling the file cache immediately before the memory gate.
            platform_support.read_past_cache(stream)
            if hashlib.file_digest(stream, "sha256").hexdigest() != files[source.name]:
                raise ValueError
    if entry and getattr(entry, "raw", {}).get("draw_spec"):
        write_json(stage/"custom.json", [entry.raw["draw_spec"]])
    return stage


def command(backend, item, body, folder, entry=None, model_root=None, styles=(), cancel=None, crossed=True):
    path = (model_root or backend.models_dir) / item.file
    if item.license != body.license or item.sha256 != body.sha256 or not body.prompt.strip() or path.is_symlink():
        raise ValueError
    if body.references and (item.kind != "image" or not entry
                            or entry.raw.get("workspace_profile") != "flux2-klein-4b"
                            or sum(map(len, body.references)) + len(body.image or "") > 11000000):
        raise ValueError
    prompt = folder / "prompt.txt"
    prompt.write_text(body.prompt, encoding="utf-8")
    if item.kind == "image":
        profile = entry.raw.get("workspace_profile") if entry else None
        if (profile not in IMAGE_STEPS or entry.id != item.name or not model_root
                or body.width * body.height > 1536 * 1024 or model_root.is_symlink()):
            raise ValueError
        if body.image is not None:
            if profile != "flux2-klein-4b":
                raise ValueError
            raw = base64.b64decode(body.image, validate=True)
            data, _, _ = image_tools.normalize_photo(raw, max_side=2048)
            source = folder / "source.png"
            source.write_bytes(data)
            image_tools.fit_cover(source, body.width, body.height, folder / "canvas.png")
        refs = []
        for i, encoded in enumerate(body.references):
            raw = base64.b64decode(encoded, validate=True)
            data, _, _ = image_tools.normalize_photo(raw, max_side=1536)
            source = folder / f"original-{i}.png"
            source.write_bytes(data)
            ref = folder / f"ref-{i}.png"
            image_tools.reference_crop(source, body.width, body.height, ref)
            refs.extend(["--image", str(ref)])
        models = stage_models(model_root, folder, item, entry, cancel=cancel)
        output = folder / "image.png"
        argv = [str(backend.binary), "generate", "--local", "--offline", "--no-download-missing",
                "--models-dir", str(models), "--model", item.file, "--prompt-file", str(prompt),
                "--seed", str(body.seed), "--width", str(body.width), "--height", str(body.height),
                "--steps", str(IMAGE_STEPS[profile]), "--cfg", "1", "-o", str(output)]
        if profile == "z-image-turbo":
            argv.extend(["--config-json", json.dumps({"sampler": engine.SAMPLER_DDIM_TRAILING})])
        if body.image is not None:
            argv.extend(["--image", str(folder / "canvas.png"), "--strength", str(body.strength)])
        argv.extend(refs)
    elif item.kind == "video":
        width, height = VIDEO_SIZES[body.video_size]
        text_only = only_text(item)
        if text_only and (body.image is not None or not model_root or not entry):
            raise ValueError
        models = stage_models(model_root or backend.models_dir, folder, item, entry, cancel=cancel)
        output = folder / "clip.mp4"
        argv = [str(backend.binary), "generate", "--local", "--offline", "--no-download-missing",
                "--models-dir", str(models), "--model", item.file, "--prompt-file", str(prompt),
                "--seed", str(body.seed), "--frames", str(body.frames), "--width", str(width), "--height", str(height),
                "--steps", "30" if text_only else "26", "--cfg", "5", "--config-json",
                json.dumps({"shift": 5, "resolutionDependentShift": False, "sampler": engine.SAMPLER_DDIM_TRAILING,
                            **(wan_clips.HOLD_COLOURS if body.image else {})}),
                "--video-format", "h264", "-o", str(output)]
        if body.image:
            start = image_tools.read_photo(base64.b64decode(body.image, validate=True), 2048, still=True)
            start = ImageOps.fit(wan_clips.straight(start), (width, height))
            start.save(folder / "picture.png")
            wan_clips.start_picture(start, crossed).save(folder / "start.png")
            # Full denoising generates from noise and ignores the Wan canvas.
            argv.extend(["--image", str(folder / "start.png"), "--strength", str(body.strength)])
    else:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != item.sha256:
                raise ValueError
        if body.image or engine._model_problem(path, None):
            raise ValueError
        output = folder / "style.png"
        argv = engine.build_argv(binary=backend.binary, models_dir=backend.models_dir, preset=engine.DEFAULT_PRESET,
                                 width=1024, height=1024, seed=body.seed, prompt_file=prompt,
                                 negative_prompt_file=None, output=output)
        at = argv.index("--config-json") + 1
        config = json.loads(argv[at])
        config["loras"] = [{"file": item.file, "weight": body.weight, "version": "qwen_image_2.1"}]
        for style, pin in styles:
            extra = backend.models_dir / style.file
            if (extra.is_symlink() or engine._model_problem(extra, None)
                    or style.file in {row["file"] for row in config["loras"]}):
                raise ValueError
            with extra.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != pin.sha256:
                    raise ValueError
            config["loras"].append({"file": style.file, "weight": pin.weight, "version": "qwen_image_2.1"})
        argv[at] = json.dumps(config)
    return argv, output


def style_file(backend, digest):
    """Where an own style is stored: a file of its engine, named after its checksum."""
    if isinstance(backend, SdCppEngine):
        return backend.models_dir / "sdcpp" / "styles" / f"style-{digest}.safetensors"
    return backend.models_dir / f"style-{digest}.ckpt"


def sdcpp_options(studio):
    """`options` on Windows and Linux: the installed stable-diffusion.cpp models and the own styles."""
    items = []
    for entry in studio.models.cat.entries:
        if entry.role not in ("image", "video") or not sdcpp_session.ready(studio.models, entry):
            continue
        main = sdcpp_session.main_file(entry)
        shared = dict(name=entry.id, file=main.path, sha256=main.sha256, license=entry.license["name"],
                      label=" · ".join(filter(None, (entry.name, entry.variant))))
        try:
            if entry.role == "video":
                items.append(VideoCheckpoint(kind="video", text_only=entry.sdcpp["video"]["text_only"], **shared))
            else:
                items.append(ImageCheckpoint(kind="image", profile="sdcpp", steps=entry.sdcpp["presets"]["entwurf"]["steps"],
                                             edit=bool((entry.sdcpp.get("capabilities") or {}).get("edit")), **shared))
        except ValueError as exc:  # an unusual file name of a community model hides only itself
            log.warning("%s cannot be offered: %s", entry.id, type(exc).__name__)
    for item in own_adapters(studio.settings.data_dir / "local-adapters.json"):
        path = style_file(studio.engine, item.sha256)
        if item.kind == "lora" and item.file == path.name and path.is_file():
            items.append(item)
    return items


def sdcpp_shot(backend, item, body, folder, entry, styles=()):
    """`command` for stable-diffusion.cpp: the run as a `Shot`, with its pictures written to `folder`."""
    if item.license != body.license or item.sha256 != body.sha256 or not body.prompt.strip():
        raise ValueError
    caps = entry.sdcpp.get("capabilities") or {}
    if item.kind == "video":
        size = VIDEO_SIZES[body.video_size]
        if body.references or item.text_only and body.image is not None:
            raise ValueError
        start = None
        if body.image is not None:
            start = folder / "start.png"
            picture = image_tools.read_photo(base64.b64decode(body.image, validate=True), 2048, still=True)
            ImageOps.fit(picture, size).save(start)
        return Shot(entry=entry, output=folder / FRAME.format(0), width=size[0], height=size[1], prompt=body.prompt,
                    negative=WAN_NEGATIVE, seed=body.seed, init=start, frames=body.frames)
    if item.kind == "lora":
        if body.image is not None or body.references:
            raise ValueError
        chosen = [(item, body.weight), *((style, pin.weight) for style, pin in styles)]
        if len({style.sha256 for style, _ in chosen}) != len(chosen):
            raise ValueError
        files = []
        for style, weight in chosen:
            path = style_file(backend, style.sha256)
            if path.is_symlink():
                raise ValueError
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != style.sha256:
                    raise ValueError
            sdcpp_session.check_style(style.name, sdcpp_session.style_family(path), entry)
            files.append((path, weight))
        return Shot(entry=entry, output=folder / "image.png", width=1024, height=1024, prompt=body.prompt,
                    seed=body.seed, styles=tuple(files))
    if (body.width * body.height > 1536 * 1024 or (body.image is not None or body.references) and not caps.get("edit")
            or body.references and not caps.get("references")
            or sum(map(len, body.references)) + len(body.image or "") > 11000000):
        raise ValueError
    canvas, refs = None, []
    for i, encoded in enumerate([*([body.image] if body.image is not None else []), *body.references]):
        first = body.image is not None and i == 0
        data, _, _ = image_tools.normalize_photo(base64.b64decode(encoded, validate=True), max_side=2048 if first else 1536)
        source = folder / f"original-{i}.png"
        source.write_bytes(data)
        if first:
            canvas = folder / "canvas.png"
            image_tools.fit_cover(source, body.width, body.height, canvas)
        else:
            refs.append(folder / f"ref-{i}.png")
            image_tools.reference_crop(source, body.width, body.height, refs[-1])
    return Shot(entry=entry, output=folder / "image.png", width=body.width, height=body.height, prompt=body.prompt,
                seed=body.seed, init=canvas, strength=body.strength if canvas else None, references=tuple(refs))


async def monitor(request, event):
    while not event.is_set():
        if await request.is_disconnected():
            event.set()
            return
        await asyncio.sleep(.5)


class Later(HTTPException):
    """Not now, for a reason that passes: a window shows it, the queue of the video area tries again.
    `soon`: only another job is in front of it. `memory`: too little memory, which may never pass."""

    def __init__(self, detail, soon=False, memory=False):
        super().__init__(409, detail)
        self.soon, self.memory = soon, memory


class Failed(HTTPException):
    """The engine could not make it. `why`: `EngineError.reason`, for the place that can offer a way out."""

    def __init__(self, detail, why=""):
        super().__init__(409, detail)
        self.why = why


def could_fit(studio, needed):
    """Is there any point in unloading the models for a render that needs more memory than is free right now?

    Reckoned with half as much again as a model is said to hold, so only a clear no counts."""
    free = studio.betrieb.memory.get("available")
    chat = studio.models.cat.get(studio.llm.guest_id or studio.models.active_chat or "")
    if free is None or needed is None or studio.llm.parked or studio.llm.loaded and chat is None:
        return True
    small = [s for s in (studio.helper, studio.diktat, studio.seher, studio.einbettung) if s.loaded]
    held = sum(map(studio._memory_need, small)) + (chat.runtime_bytes if studio.llm.loaded else 0)
    return free + held * 1.5 >= needed


class Progress:
    """How far a workspace job is. /api/status shows it as `media_job`, a streamed answer sends it."""

    def __init__(self, studio, name):
        self.studio = studio
        self.status = {"done": 0, "total": 0}
        self.job = {"name": name, **self.status}

    def __call__(self, done=None, total=None, **more):
        self.status.update(more if done is None else dict(more, done=done, total=total))
        self.job.update(done=self.status["done"], total=self.status["total"])
        self.studio.media_job = self.job
        if self not in self.studio.media_reports:
            self.studio.media_reports.append(self)

    def close(self):
        others = self.studio.media_reports
        if self in others:
            others.remove(self)
        if self.studio.media_job is self.job:
            self.studio.media_job = others[-1].job if others else None


class JobStream(Response):
    """Keep a long job alive. One JSON line per update, then a line about the result and its exact bytes."""

    def __init__(self, request, report, work, close=None, settings=None):
        super().__init__(media_type=STREAM, headers={"Cache-Control": "no-store"})
        del self.headers["content-length"]
        self.request, self.report, self.work, self.close = request, report, work, close
        self.settings = settings  # where a finished film waits until the window has it

    async def __call__(self, scope, receive, send):
        cancel = asyncio.Event()
        delivered, kept = False, None
        self.report(0, 0)  # quitting asks from here on, also while the model files are prepared
        watch = asyncio.create_task(monitor(self.request, cancel))
        task = asyncio.create_task(self.work(cancel, self.report))

        async def line(data):
            await send({"type": "http.response.body", "body": (json.dumps(data)+"\n").encode(), "more_body": True})

        try:
            await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
            while not task.done():
                await line(self.report.status)
                await asyncio.wait({task}, timeout=2)
            try:
                header, source = task.result()
            except HTTPException as error:
                await line({"error": error.detail})
            except Exception:  # the 200 is out already: the person must still get a reason
                log.exception("%s failed unexpectedly", self.report.job["name"])
                await line({"error": i18n.msg("creative.failed")})
            else:
                if self.settings and films.is_film(header):
                    try:
                        kept, source = await asyncio.to_thread(
                            films.shelve, self.settings, source, header, self.report.job["name"])
                        header = {**header, "kept": kept}
                    except OSError as exc:  # it is still where it was made
                        log.warning("A finished film could not be kept: %s", type(exc).__name__)
                size = source.stat().st_size if isinstance(source, Path) else len(source)
                await line({**header, "size": size})
                with source.open("rb") if isinstance(source, Path) else io.BytesIO(source) as stream:
                    while not cancel.is_set() and (chunk := await asyncio.to_thread(stream.read, 524288)):
                        await send({"type": "http.response.body", "body": chunk, "more_body": True})
                # The server drops what it sends to a closed connection without an error: ask it
                delivered = not cancel.is_set() and not await self.request.is_disconnected()
            await send({"type": "http.response.body", "body": b""})
        finally:
            cancel.set()
            watch.cancel()
            await asyncio.gather(task, watch, return_exceptions=True)
            self.report.close()
            if kept:
                films.sent(kept)
            if self.close:
                self.close(delivered)


# What a picture keeps of the one it was edited from in the image editor
EDITED_KEEPS = ("prompt", "prompt_raw", "prompt_scene", "anweisung", "figuren", "vorlage", "projekt_id")


async def keep(studio, path, meta):
    """Put a finished PNG with its settings into the gallery: (sheet, the bytes with the settings)."""
    sheet = studio.jobs.reserve_sheet()

    def label():
        data = image_tools.strip_png_metadata(path.read_bytes())
        data = image_tools.add_png_text(data, image_tools.metadata_items({**meta, "sheet": sheet}))
        path.write_bytes(data)
        return data
    data = await asyncio.to_thread(label)
    record = studio.images.adopt(path, meta, sheet)
    studio.bus.publish("image", studio.images.decorate(record))
    return sheet, data


class QueueModel(BaseModel):
    name: str = Field(max_length=61)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    license: str = Field(min_length=1, max_length=240)
    consent: Literal[True]


def queue_entry(studio, token):
    item = QueueModel.model_validate(token)
    manager = studio.models
    entry = manager.cat.get(item.name)
    if isinstance(studio.engine, SdCppEngine):
        if (not sdcpp_session.ready(manager, entry) or entry.role != "image" or entry.license["name"] != item.license
                or sdcpp_session.main_file(entry).sha256 != item.sha256):
            raise ValueError
        return entry
    if (not platform_support.IS_MACOS or not isinstance(studio.engine, engine.DrawThingsEngine)
            or not entry or entry.retired or entry.backend != "drawthings" or entry.role != "image"
            or entry.raw.get("workspace_profile") not in IMAGE_STEPS or entry.files[0].sha256 != item.sha256
            or entry.license["name"] != item.license or not manager.entry_verified(entry)
            or not manager.state.license_accepted(entry)):
        raise ValueError
    return entry


def queue_metadata(studio, token):
    entry = queue_entry(studio, token)
    if entry.backend == "sdcpp":
        return sdcpp_metadata(studio.engine, entry)
    return dict(model=entry.files[0].path, model_name=" · ".join(filter(None, (entry.name, entry.variant))),
                engine="drawthings", engine_label="Draw Things", engine_version=studio.engine.version,
                steps=IMAGE_STEPS[entry.raw["workspace_profile"]], guidance_scale=1)


def sdcpp_metadata(backend, entry):
    preset = entry.sdcpp["presets"]["entwurf"]
    return dict(model=sdcpp_session.main_file(entry).path, model_id=entry.id, engine=backend.id, engine_label=backend.label,
                model_name=" · ".join(filter(None, (entry.name, entry.variant))), engine_version=backend.version,
                variant=backend.variant(), steps=preset["steps"], guidance_scale=preset["cfg_scale"])


async def queued(studio, job, progress_callback, cancel):
    backend = studio.engine
    folder = None
    ok = False
    started = time.monotonic()
    try:
        token = job["native"]
        entry = queue_entry(studio, token)
        body = Render(**token, **{k: job[k] for k in ("seed", "prompt", "width", "height")})
        item = Checkpoint(name=entry.id, kind="image", file=entry.files[0].path,
                          sha256=body.sha256, license=body.license)
        backend.work_dir.mkdir(exist_ok=True, parents=True)
        folder = Path(tempfile.mkdtemp(prefix="lauf-", dir=backend.work_dir))
        if entry.backend == "sdcpp":
            shot = await asyncio.to_thread(sdcpp_shot, backend, item, body, folder, entry)
            prepared = time.monotonic() - started
            seconds, produced = await backend.shoot(shot, progress_callback, cancel), shot.output
        else:
            root = studio.models.dirs.install_dir(entry)
            argv, output = await asyncio.to_thread(command, backend, item, body, folder, entry, root, (), cancel)
            # Copying and checking the model is part of what the person waits for
            prepared = time.monotonic() - started
            if cancel.is_set():
                raise engine.EngineCancelled()
            queue_entry(studio, token)
            progress = backend.new_progress(engine.DEFAULT_PRESET, body.width, body.height, job["steps"])
            progress_callback(progress)
            seconds, produced = await backend._run(argv, folder, output, progress, progress_callback, cancel)
        if produced.is_symlink() or produced.stat().st_size > 128 * 1024**2:
            raise ValueError
        final = folder / "bild.png"
        await asyncio.to_thread(engine._finalize_png, produced, final, body.width, body.height)
        ok = True
        return engine.EngineResult(path=final, seconds=seconds + prepared, workdir=folder)
    except HTTPException as exc:
        raise engine.EngineError(exc.detail) from exc
    except image_tools.BildwerkError as exc:
        raise engine.EngineError(str(exc)) from exc
    except (ValueError, KeyError, OSError) as exc:
        log.warning("Render with %s failed: %s", (job["native"] or {}).get("name"), type(exc).__name__)
        raise engine.EngineError(i18n.msg("creative.invalid")) from exc
    finally:
        if not ok and folder:
            await asyncio.to_thread(shutil.rmtree, folder, True)


def register(app, studio):
    studio.jobs.native_studio = studio
    backend = studio.engine
    sdcpp = isinstance(backend, SdCppEngine)

    @app.post(ADAPTER)
    async def upload(request: Request, name: str, license: str, sha256: str, consent: bool = False):
        if (not consent or not (sdcpp or platform_support.IS_MACOS and isinstance(backend, engine.DrawThingsEngine))
                or not license.strip() or not request.headers.get("content-length")):
            raise HTTPException(422, i18n.msg("creative.invalid"))
        try:
            target = style_file(backend, sha256)
            item = Adapter(name=name, file=target.name, kind="lora", license=license, sha256=sha256)
            root = target.parent
            if studio.settings.models_missing:
                raise HTTPException(409, i18n.msg("models.drive_missing", path=studio.settings.models_dir))
            root.mkdir(exist_ok=True, parents=True)
            with tempfile.TemporaryDirectory(dir=root) as work:
                source = Path(work) / "upload"
                digest = hashlib.sha256()
                with source.open("xb") as stream:
                    async for chunk in request.stream():
                        if stream.tell() + len(chunk) > 1024**3:
                            raise ValueError
                        digest.update(chunk)
                        await asyncio.to_thread(stream.write, chunk)
                if digest.hexdigest() != item.sha256 or not sdcpp and engine._model_problem(source, None):
                    raise ValueError
                if sdcpp:
                    try:
                        item.family = await asyncio.to_thread(sdcpp_session.style_family, source)
                    except (ValueError, KeyError, TypeError, struct.error) as exc:
                        raise HTTPException(422, i18n.msg("creative.style_file")) from exc
                    if item.family is None:
                        raise HTTPException(422, i18n.msg("creative.style_unknown"))
                if any(c.name == item.name for c in await options()):
                    raise ValueError
                storage = studio.settings.data_dir / "local-adapters.json"
                load_or_set_aside(storage, lambda data: isinstance(data, list), studio.settings.broken_dir)
                saved = own_adapters(storage)
                there = target.exists()
                if there and any(row.sha256 == item.sha256 for row in saved):
                    raise ValueError
                # A file without a row is left over from an interrupted import: the checked upload takes its
                # place. A row without its file is a leftover too.
                rows = [row.model_dump(exclude_none=True) for row in saved if row.sha256 != item.sha256]
                source.replace(target)
                try:
                    write_json(storage, [*rows, item.model_dump(exclude_none=True)], mode=0o600)
                except Exception:
                    if not there:
                        target.unlink()
                    raise
            return item.model_dump(exclude_none=True)
        except (ValueError, OSError, TypeError) as exc:
            raise HTTPException(422, i18n.msg("creative.invalid")) from exc

    @app.delete(ADAPTER + "/{digest}")
    async def remove(digest: str):
        await studio.assistant.preload_ended()
        if not (sdcpp or isinstance(backend, engine.DrawThingsEngine)) or studio.workbench.holder:
            raise HTTPException(409, i18n.msg("creative.busy"))
        storage = studio.settings.data_dir / "local-adapters.json"
        saved = own_adapters(storage)
        item = next((row for row in saved if row.sha256 == digest), None)
        if not item or item.file != style_file(backend, digest).name:
            raise HTTPException(404, i18n.msg("creative.invalid"))
        model_download.move_to_trash(style_file(backend, digest))
        write_json(storage, [row.model_dump(exclude_none=True) for row in saved if row.sha256 != digest], mode=0o600)
        return {"removed": True}

    @app.get(ENDPOINT)
    async def options():
        if sdcpp:
            offered = await asyncio.to_thread(sdcpp_options, studio)
            return [item for item in offered if enterprise.tool_allowed("adapters" if item.kind == "lora" else item.kind)]
        if not platform_support.IS_MACOS or not isinstance(backend, engine.DrawThingsEngine):
            return []
        try:
            try:
                items = await asyncio.to_thread(checkpoints, backend.models_dir)
            except (ValueError, OSError) as exc:
                log.warning("studio-creative.json could not be read: %s", str(exc)[:300])
                items = []
            manager = studio.models
            for item in own_adapters(studio.settings.data_dir / "local-adapters.json"):
                if item.kind == "lora" and item.file == f"style-{item.sha256}.ckpt" and (backend.models_dir / item.file).is_file():
                    items.append(Checkpoint(**item.model_dump(exclude={"family"})))
            for e in manager.cat.entries:
                if e.role != "lora" or not manager.entry_verified(e) or not manager.state.license_accepted(e):
                    continue
                primary = e.files[0]
                items.append(Checkpoint(name=e.id, kind="lora", file=primary.path, sha256=primary.sha256,
                                        license=e.license["name"]))
            entry = manager.cat.get("wan-2.2-ti2v-5b")
            if entry and manager.entry_verified(entry) and manager.state.license_accepted(entry):
                primary = entry.files[0]
                items = [item for item in items if item.file != primary.path]
                items.insert(0, Checkpoint(name="Wan-2.2-TI2V-5B-Q8P", kind="video", file=primary.path,
                                           sha256=primary.sha256, license=entry.license["name"]))
            video = manager.cat.get("wan-2.1-t2v-1.3b")
            if video and manager.entry_verified(video) and manager.state.license_accepted(video):
                primary = video.files[0]
                items = [item for item in items if item.name != video.id]
                items.append(Checkpoint(name=video.id, kind="video", file=primary.path,
                                        sha256=primary.sha256, license=video.license["name"]))
            for image in reversed(manager.cat.entries):
                profile = image.raw.get("workspace_profile")
                if (image.role == "video" and profile != "minimax-h3-ref2va" and image.id.startswith("hf-dt-") and not image.retired
                        and manager.entry_verified(image) and manager.state.license_accepted(image)):
                    primary = image.files[0]
                    items = [item for item in items if item.name != image.id]
                    items.append(VideoCheckpoint(name=image.id, kind="video", file=primary.path,
                                                 sha256=primary.sha256, license=image.license["name"],
                                                 label=image.name + " · " + primary.path, text_only=profile == "wan21-t2v"))
                    continue
                if (profile not in IMAGE_STEPS or image.role != "image" or image.backend != "drawthings"
                        or not manager.entry_verified(image) or not manager.state.license_accepted(image)):
                    continue
                primary = image.files[0]
                items = [item for item in items if item.name != image.id]
                items.insert(0, ImageCheckpoint(profile=profile, name=image.id, kind="image", file=primary.path,
                                                sha256=primary.sha256, license=image.license["name"],
                                                label=" · ".join(filter(None, (image.name, image.variant))),
                                                edit=profile == "flux2-klein-4b", steps=IMAGE_STEPS[profile]))
            return [item for item in items if enterprise.tool_allowed("adapters" if item.kind == "lora" else item.kind)]
        except (ValueError, OSError) as exc:
            raise HTTPException(422, i18n.msg("creative.invalid")) from exc

    @app.post(PICTURE)
    async def picture(request: Request, source_image_id: str | None = Query(default=None, max_length=128)):
        """A picture from the image editor (PNG) goes into the gallery, with what is known about its source."""
        if not enterprise.tool_allowed("image"):
            raise HTTPException(403, i18n.msg(enterprise.denied()))
        studio.settings.work_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="eingabe-", dir=studio.settings.work_dir) as work:
            path = Path(work) / "picture.png"
            with path.open("xb") as target:
                async for chunk in request.stream():
                    await asyncio.to_thread(target.write, chunk)

            def size():
                with Image.open(path, formats=("PNG",)) as image:
                    if image.width * image.height > 64_000_000 or getattr(image, "is_animated", False):
                        raise ValueError
                    image.load()
                    return image.size
            try:
                width, height = await asyncio.to_thread(size)
                source = studio.images.get(source_image_id) if source_image_id else None
                known = {k: source[k] for k in EDITED_KEEPS if source.get(k) is not None} if source else {}
                sheet, _ = await keep(studio, path, dict({"prompt": ""} | known, width=width, height=height,
                                                         preset=engine.DEFAULT_PRESET, art="werkzeug", engine="editor",
                                                         engine_label="Studio", **({"source_image_id": source["id"]} if source else {})))
                return {"sheet": sheet}
            except (ValueError, OSError, SyntaxError, Image.DecompressionBombError, image_tools.BildwerkError) as exc:
                raise HTTPException(422, i18n.msg("creative.picture")) from exc

    @app.post(ENDPOINT)
    async def render(body: Render, request: Request):
        if request.headers.get("accept") != STREAM:
            cancel, report = asyncio.Event(), Progress(studio, body.name)
            report(0, 0)
            watch = asyncio.create_task(monitor(request, cancel))
            try:
                return await produce(body, cancel, report)
            finally:
                report.close()
                watch.cancel()
                await asyncio.gather(watch, return_exceptions=True)

        async def work(cancel, report):
            result = await produce(body, cancel, report)
            return {"frames": body.frames if result.media_type == "video/mp4" else 1, "media": result.media_type,
                    "seconds": result.headers["X-Render-Seconds"],
                    "sheet": result.headers.get("X-Studio-Sheet")}, result.body
        return JobStream(request, Progress(studio, body.name), work, settings=studio.settings)

    async def produce(body, cancel, report):
        available = await options()
        item = next((x for x in available if x.name == body.name), None)
        styles = []
        for pin in body.styles:
            style = next((x for x in available if x.name == pin.name and x.kind == "lora"
                          and x.sha256 == pin.sha256 and x.license == pin.license), None)
            if not style or not item or item.kind != "lora":
                raise HTTPException(422, i18n.msg("creative.invalid"))
            styles.append((style, pin))
        if (not item or (body.detail or body.denoise) and item.kind != "image"
                or body.gallery and item.kind == "video"):
            raise HTTPException(422, i18n.msg("creative.invalid"))
        await studio.assistant.preload_ended()
        if not studio.workbench.try_acquire(Holder("bild", item.name, clip=item.kind == "video")):
            raise Later(i18n.msg("creative.busy"), soon=True)
        try:
            status = await asyncio.to_thread(backend.check)
            problem = status.problems.get("_engine")
            if item.kind != "image" and not isinstance(item, VideoCheckpoint) and item.name != "wan-2.1-t2v-1.3b":
                problem = problem or status.problems.get("_dir")
            if item.kind == "lora":
                problem = problem or status.blocking(engine.DEFAULT_PRESET)
            if problem:
                raise HTTPException(409, problem)
            studio.settings.work_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="eingabe-", dir=studio.settings.work_dir) as work:
                entry = studio.models.cat.get("wan-2.2-ti2v-5b") if item.kind == "video" else None
                root = None
                if sdcpp:
                    entry = backend.active_model() if item.kind == "lora" else studio.models.cat.get(item.name)
                elif item.kind == "image" or item.name == "wan-2.1-t2v-1.3b" or isinstance(item, VideoCheckpoint):
                    entry = studio.models.cat.get(item.name)
                    root = studio.models.dirs.install_dir(entry)
                # Avoid cloning and hashing several GB for a paused or blocked render.
                if studio.jobs.user_paused or studio.update_locked() or cancel.is_set():
                    raise Later(i18n.msg("creative.busy"))
                gate = studio.betrieb.queue_gate()
                if gate:
                    raise Later(gate[1])
                ops = studio.betrieb
                if sdcpp:
                    needed = await asyncio.to_thread(backend.shot_memory, entry)
                else:
                    needed = (getattr(entry, "memory_bytes", None) or 16 * 1024**3) if item.kind in ("video", "image") else None
                # A render that cannot fit in any case leaves the chat model where it is, and copies and checks nothing
                gate = await asyncio.to_thread(ops.memory_gate, engine.DEFAULT_PRESET, needed, False)
                if gate and not could_fit(studio, needed):
                    raise Later(gate[1], memory=True)
                # Draw Things makes clips with Wan 2.1, which knows only text, and with Wan 2.2: that one exchanges pixels
                order = (wan_clips.Order(studio.settings.data_dir, backend.binary)
                         if item.kind == "video" and not sdcpp and not only_text(item) else None)
                if sdcpp:
                    shot = await asyncio.to_thread(sdcpp_shot, backend, item, body, Path(work), entry, styles)
                    output = shot.output
                else:
                    argv, output = await asyncio.to_thread(command, backend, item, body, Path(work), entry, root, styles,
                                                           cancel, order is None or order.crossed)
                if studio.jobs.user_paused or studio.update_locked() or cancel.is_set():
                    raise Later(i18n.msg("creative.busy"))
                gate = await asyncio.to_thread(ops.disk_check_now) or ops.queue_gate()
                if gate:
                    raise Later(gate[1])
                await studio.llm.unload(reason="bild")
                await studio._free_small_models()
                if sdcpp:
                    needed = await asyncio.to_thread(backend.shot_memory, entry, sum(p.stat().st_size for p, _ in shot.styles))
                gate = await asyncio.to_thread(ops.memory_gate, engine.DEFAULT_PRESET, needed, False)
                if gate:
                    raise Later(gate[1], memory=True)
                dims = {"video": VIDEO_SIZES[body.video_size], "image": (body.width, body.height)}.get(item.kind, (1024, 1024))
                steps = {"video": 30 if only_text(item) else 26,
                         "image": getattr(item, "steps", None)}.get(item.kind)

                def step(p):
                    report(max(0, (p.step or 0) - 1), p.steps, phase=p.phase)

                try:
                    if sdcpp:
                        seconds = (await asyncio.to_thread(backend.clip_seconds, entry, *dims, body.frames)
                                   if item.kind == "video" else await asyncio.to_thread(backend.shot_seconds, entry))
                        report(estimate=round(seconds))
                        elapsed = await backend.shoot(shot, step, cancel)
                    else:
                        if item.kind == "lora":  # the image model below the style; `command` checked the others
                            await asyncio.to_thread(backend.verify_models, argv, engine.RunOptions())
                        progress = backend.new_progress(engine.DEFAULT_PRESET, *dims, steps)
                        usual = backend.timeout_seconds
                        try:
                            if item.kind == "video":  # half an hour is a limit for pictures: a part of a clip can take longer
                                backend.timeout_seconds = VIDEO_TIMEOUT_SECONDS
                            elapsed, _ = await backend._run(argv, Path(work), output, progress, step, cancel)
                        finally:
                            backend.timeout_seconds = usual
                finally:
                    ops.engine_finished()
                if output.is_symlink() or not 16 < output.stat().st_size <= 128 * 1024**2:
                    raise ValueError
                video = item.kind == "video"
                if sdcpp and video:
                    output = Path(work) / "clip.mp4"
                    await asyncio.to_thread(sdcpp_session.clip, Path(work), body.frames, dims, entry.sdcpp["video"]["fps"], output)
                right = False
                if order:
                    output, right = await asyncio.to_thread(wan_clips.mend, output, Path(work) / "mended.mp4", order,
                                                            Path(work) / "picture.png" if body.image else None)
                if not video:
                    checked = Path(work) / "checked.png"
                    await asyncio.to_thread(engine._finalize_png, output, checked, *dims)
                    output = checked
                data = await asyncio.to_thread(output.read_bytes)
                if video and data[4:8] != b"ftyp":
                    raise ValueError
                headers = {"Cache-Control": "no-store", "X-Render-Seconds": f"{elapsed:.2f}",
                           **({wan_clips.RIGHT: "1"} if right else {})}
                if isinstance(item, ImageCheckpoint):
                    finish = {"detail": body.detail, "denoise": body.denoise}
                    if any(finish.values()):
                        await asyncio.to_thread(image_tools.finish_details, output, finish)
                        data = await asyncio.to_thread(output.read_bytes)
                    data = await asyncio.to_thread(image_tools.strip_png_metadata, data)
                    if body.gallery:
                        made = sdcpp_metadata(backend, entry) if sdcpp else dict(
                            engine="drawthings", engine_label="Draw Things", engine_version=backend.version,
                            model=item.file, model_name=item.label, steps=item.steps, guidance_scale=1)
                        meta = dict(made, prompt=body.prompt, seed=body.seed, width=body.width, height=body.height,
                                    seconds=round(elapsed, 2), preset=engine.DEFAULT_PRESET, art="text")
                        if body.references:
                            meta["referenzen"] = len(body.references)
                        if any(finish.values()):
                            meta["tuning"] = finish
                        if body.image:
                            meta.update(strength=body.strength, vorlage={"rolle": "ausgang", "staerke": body.strength})
                        headers["X-Studio-Sheet"], data = await keep(studio, output, meta)
                elif item.kind == "lora" and body.gallery:
                    # An own kind: variants of it would leave out the style
                    meta = dict(backend.metadata(engine.DEFAULT_PRESET), prompt=body.prompt, seed=body.seed, width=1024, height=1024,
                                styles=[dict(name=item.name, weight=body.weight),
                                        *(dict(name=style.name, weight=pin.weight) for style, pin in styles)],
                                seconds=round(elapsed, 2), preset=engine.DEFAULT_PRESET, art="werkzeug")
                    headers["X-Studio-Sheet"], data = await keep(studio, output, meta)
                if entry and getattr(entry, "id", None) and entry.files[0].sha256 == item.sha256:
                    studio.models.record_probe(entry, "passed")
                return Response(data, media_type="video/mp4" if video else "image/png", headers=headers)
        except image_tools.BildwerkError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (ValueError, OSError, Image.DecompressionBombError) as exc:
            log.warning("Render with %s failed: %s", item.name, type(exc).__name__)
            raise HTTPException(422, i18n.msg("creative.invalid")) from exc
        except engine.EngineCancelled as exc:
            raise HTTPException(499) from exc
        except engine.EngineError as exc:
            log.warning("Render with %s failed: %s", item.name, engine.log_reason(exc))
            text = i18n.msg(f"creative.clip_{exc.reason}") if exc.reason and item.kind == "video" else str(exc)
            raise Failed(text or i18n.msg("creative.failed"), exc.reason) from exc
        finally:
            studio.workbench.release()

    # The video area makes its clips through the same door (videos.py)
    studio.render_options, studio.render_media = options, produce
