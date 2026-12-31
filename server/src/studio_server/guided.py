"""Local image and movie transformation. One staged, verified model bundle per request."""
import asyncio
import hashlib
import io
import json
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image, ImageFilter, ImageOps
from pydantic import BaseModel, Field, model_validator

from . import creative, engine, enterprise, film, i18n, image_tools, sdcpp_session, wan_clips
from .security import PATH_BODY_LIMITS
from .workbench import Holder

log = logging.getLogger("studio.guided")
ENDPOINT = "/api/workspace/transform"
LIMIT = 250_000_000
if not any(prefix == ENDPOINT for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((ENDPOINT, LIMIT + 16388))

i18n.register({
    "guided.lip": {
        "en": "The lips could not be matched to the voice. Use a clip in which the face looks straight at the camera, and a recording with clear speech. If it still fails, check the Wav2Lip model under Models.",
        "de": "Die Lippen ließen sich nicht an die Stimme anpassen. Nimm einen Clip, in dem das Gesicht direkt in die Kamera schaut, und eine Aufnahme mit klarer Sprache. Klappt es dann immer noch nicht, prüf das Modell Wav2Lip unter „Modelle“.",
    },
    "guided.face": {
        "en": "No face at the chosen position within the first second. Move the crosshair into the face, or choose a time at which the face is visible.",
        "de": "An der gewählten Stelle war in der ersten Sekunde kein Gesicht zu finden. Schieb das Fadenkreuz in das Gesicht oder wähle einen Zeitpunkt, an dem es zu sehen ist.",
    },
    "guided.silent": {
        "en": "There is no speech while the chosen face is visible. Check the voice track and the time of the face.",
        "de": "Solange das gewählte Gesicht zu sehen ist, ist keine Sprache zu hören. Prüfe die Sprachspur und den Zeitpunkt des Gesichts.",
    },
    "guided.native": {
        "en": "The program that works on the pictures stopped unexpectedly. Try again with a smaller size. If it happens again, check the files of the model under Models.",
        "de": "Das Programm, das die Bilder bearbeitet, hat unerwartet aufgehört. Versuch es noch einmal mit einer kleineren Größe. Passiert es wieder, prüf unter „Modelle“ die Dateien des Modells.",
    },
    "guided.h3_ram": {
        "en": "MiniMax H3 needs 64 GB of free memory, and there is less at the moment. FLUX.2 Klein or ControlNet change the video picture by picture and need far less.",
        "de": "MiniMax H3 braucht 64 GB freien Arbeitsspeicher, und so viel ist gerade nicht frei. FLUX.2 Klein oder ControlNet ändern das Video Bild für Bild und brauchen viel weniger.",
    },
    "guided.media": {
        "en": "Studio cannot work with this file and these settings. Use a picture (PNG, JPEG or WebP) or a video (MP4, MOV or WebM) with up to 250 MB and ten minutes, or put the settings back.",
        "de": "Mit dieser Datei und diesen Einstellungen kommt Studio nicht zurecht. Nimm ein Bild (PNG, JPEG oder WebP) oder ein Video (MP4, MOV oder WebM) mit höchstens 250 MB und zehn Minuten, oder setz die Einstellungen zurück.",
    },
    "guided.pose": {
        "en": "No person detected in this clip. Choose a clip in which a person is clearly visible.",
        "de": "In diesem Clip wurde keine Person erkannt. Nimm einen Clip, in dem eine Person gut zu sehen ist.",
    },
    "guided.battery": {
        "en": "Paused to save the battery. The film goes on as soon as the computer has power again.",
        "de": "Pausiert, um den Akku zu schonen. Der Film geht weiter, sobald der Computer wieder Strom hat.",
    },
    "guided.install": {
        "en": "The model for this is not ready yet. Install it on the Models page, accept its license there and let Studio check its files.",
        "de": "Das Modell dafür ist noch nicht bereit. Installier es auf der Seite „Modelle“, nimm dort seine Lizenz an und lass Studio seine Dateien prüfen.",
    },
})


# Models whose `strength` mixes the finished result over the original: less than all of it shows both
WHOLE_RESULT = {"wav2lip-96", "wan-2.2-ti2v-5b", "minimax-h3-ref2va"}
# Wan was trained for larger pictures: at 512 px a real clip came out with a dot pattern
WAN_EDGES = (832, 512)
CONTROL_IDS = {"sd15-controlnet-"+name for name in ("canny", "tile", "ip2p", "depth", "lineart", "openpose")}


class Guide(BaseModel, extra="forbid"):
    model: str = Field(max_length=90)
    weight: float = Field(gt=0, le=2)
    start: float = Field(default=0, ge=0, lt=1)
    end: float = Field(default=1, gt=0, le=1)


class Target(BaseModel, extra="forbid"):
    """A face from this time on. Every one needs its own confirmation of the person's rights."""
    at: float = Field(ge=0, le=film.MAX_SECONDS)
    point: tuple[float, float]
    rights: Literal[True]


class Transform(BaseModel, extra="forbid"):
    model: str = Field(max_length=90)
    # faces: boxes in the frame at `at`. track: where the chosen faces are found, without changing them
    kind: Literal["image", "video", "preview", "faces", "track"]
    container: Literal["mp4", "webm"] = "mp4"
    prompt: str = Field(min_length=1, max_length=3000)
    seed: int = Field(default=42, ge=0, le=4294967295)
    pixels: Literal[512, 768, 832, 1024, 1536, 2048] = 512
    weight: float = Field(default=1, gt=0, le=2)
    start: float = Field(default=0, ge=0, lt=1)
    end: float = Field(default=1, gt=0, le=1)
    importance: Literal["balanced", "prompt", "control"] = "balanced"
    strength: float = Field(default=.6, ge=.1, le=1.)
    stability: float = Field(default=.65, ge=0, le=1)
    steps: int = Field(default=20, ge=5, le=50)
    consent: Literal[True]
    guides: list[Guide] = Field(default_factory=list, max_length=3)
    prepared: bool = False
    resume: bool = False
    gallery: bool = False
    audio_guide: bool = False
    zoom: Literal[2, 4] = 2
    pcm_bytes: int = Field(default=0, ge=0, le=19200000)
    focus: tuple[float, float] = (.5, .5)
    rights: bool = False
    targets: list[Target] = Field(default_factory=list, max_length=32)
    at: float = Field(default=0, ge=0, le=film.MAX_SECONDS)

    @model_validator(mode="after")
    def check(self):
        if any(not 0 <= v <= 1 for point in (self.focus, *(t.point for t in self.targets)) for v in point) or self.pcm_bytes and self.model != "wav2lip-96":
            raise ValueError
        if "strength" not in self.model_fields_set and self.model in WHOLE_RESULT:
            self.strength = 1.
        times = [t.at for t in self.targets]
        if any(a >= b for a, b in zip(times, times[1:])) or (times or self.kind in ("faces", "track")) and self.model != "wav2lip-96":
            raise ValueError
        if times:
            self.rights = True  # confirmed one by one
        if not self.prompt.strip() or self.end <= self.start:
            raise ValueError
        ids = [self.model, *(g.model for g in self.guides)]
        if (len(set(ids)) != len(ids) or any(g.start >= g.end for g in self.guides)
                or self.resume and self.kind != "video" or self.gallery and self.kind != "image"):
            raise ValueError
        return self


async def upload(request, path):
    # A bounded, length-prefixed UTF-8 header avoids putting prompts into URLs and access logs.
    head = bytearray()
    size = None
    with path.open("xb") as target:
        async for part in request.stream():
            if size is None:
                n = min(len(part), 4-len(head))
                head.extend(part[:n])
                part = part[n:]
                if len(head) < 4:
                    continue
                size = int.from_bytes(head, "little")
                if not 0 < size <= 16384:
                    raise ValueError
                head.clear()
            if len(head) < size:
                n = min(len(part), size-len(head))
                head.extend(part[:n])
                part = part[n:]
            if target.tell()+len(part) > LIMIT:
                raise ValueError
            if part:
                await asyncio.to_thread(target.write, part)
        if not size or len(head) != size or not target.tell():
            raise ValueError
    return Transform.model_validate_json(head)


def mode(entry):
    return (entry.raw.get("architecture") or entry.id).rsplit("-", 1)[-1]


def configure(stage, entries):
    # The CLI supplies the canvas but has no custom-hint flag. The tile input
    # adapter at scale 1 sends RGB [0,1] unchanged to the original network.
    overrides = []
    for entry in entries:
        kind = mode(entry)
        if kind in ("lineart", "openpose"):
            alias = f"studio_{kind}.ckpt"
            (stage/entry.files[-1].path).rename(stage/alias)
            overrides.append(dict(name=alias, file=alias, version="v1", type="controlnet",
                                  global_average_pooling=False, modifier="tile"))
    if overrides:
        (stage/"custom_controlnet.json").write_text(json.dumps(overrides), encoding="utf-8")


def preprocess(image, kind, prepared):
    if kind == "openpose" and not prepared:
        from .workflows import vision
        stream = io.BytesIO()
        image.save(stream, "PNG")
        with Image.open(io.BytesIO(vision(stream.getvalue(), "pose").body)) as pose:
            return pose.convert("RGB")
    if kind == "lineart":
        mono = image.convert("L")
        if prepared:
            return ImageOps.invert(mono).convert("RGB")
        smooth = mono.filter(ImageFilter.GaussianBlur(2))
        from PIL import ImageChops
        return ImageChops.subtract(smooth, mono, scale=.18).convert("RGB")
    return image


def arguments(binary, stage, folder, model, body, size, extras=()):
    control = model.role == "control"
    argv = [str(binary), "generate", "--local", "--offline", "--no-download-missing",
            "--models-dir", str(stage), "--model", model.files[0].path,
            "--prompt-file", str(folder/"prompt.txt"), "--image", str(folder/"guide.png"),
            "--seed", str(body.seed), "--width", str(size[0]), "--height", str(size[1]),
            "--strength", str(body.strength), "--steps", str(body.steps if control else 4),
            "--cfg", "7" if control else "1", "-o", str(folder/"result.png")]
    restore = model.raw.get("workspace_profile") == "seedvr2-3b"
    if restore:
        argv[argv.index("--steps")+1] = "1"
    if restore or control and mode(model) in ("lineart", "openpose"):
        # The canvas is the drawn map here, not the picture: anything below full strength would keep the map
        argv[argv.index("--strength")+1] = "1"
    if control:
        controls = []
        for bundle, spec in zip([model, *extras], [body, *body.guides], strict=True):
            kind = mode(bundle)
            aliased = kind in ("lineart", "openpose")
            controls.append(dict(file=f"studio_{kind}.ckpt" if aliased else bundle.files[-1].path,
                                 weight=spec.weight, guidanceStart=spec.start, guidanceEnd=spec.end,
                                 controlImportance=body.importance, inputOverride="tile" if aliased else kind,
                                 noPrompt=False, globalAveragePooling=False, downSamplingRate=1, targetBlocks=[]))
        argv.extend(["--config-json", json.dumps({"controls": controls})])
    return argv


def load_image(path, pixels):
    """Picture on the engine canvas, and its rectangle there."""
    # Larger than needed: `prepare` then scales once, to the exact shape
    image = image_tools.read_photo(path, 4*pixels, still=True)
    size = film.resolution(image, pixels)
    return film.prepare(image, size), film.content(image.size, size)


def gate(studio, cancel):
    """May a transformation start? Only asked before it runs: a pause lets the running job finish."""
    if cancel.is_set():
        raise HTTPException(499)
    if studio.jobs.user_paused or studio.update_locked():
        raise HTTPException(409, i18n.msg("creative.busy"))
    block = studio.betrieb.queue_gate()
    if block:
        raise HTTPException(409, block[1])


async def between_frames(studio, cancel, report):
    """Before each engine run: stop on cancel, hold on a low battery or a full disk until it can go on."""
    held = None
    while not cancel.is_set():
        full = None if studio.betrieb.paused else await asyncio.to_thread(studio.betrieb.disk_check_now)
        if not studio.betrieb.paused and not full:
            break
        reason = full[1] if full else i18n.msg("guided.battery")
        if reason != held:
            report(paused=reason)
        held = reason
        try:
            await asyncio.wait_for(cancel.wait(), 2)
        except TimeoutError:
            pass
    if held:
        report(paused=None)
    if cancel.is_set():
        raise HTTPException(499)


class Proof:
    """Unreadable weights give black or gray noise with exit code 0. One good picture proves the model."""

    def __init__(self):
        self.done = False

    async def check(self, result, source):
        if self.done:
            return
        await asyncio.to_thread(engine.check_result, result, source)
        self.done = await asyncio.to_thread(engine.result_problem, result) is None


def nothing(*_, **__):
    """Progress of a request without a stream."""


async def run(studio, body, folder, cancel, report):
    backend = studio.engine
    manager = studio.models
    entry = manager.cat.get(body.model)
    if sdcpp_session.active(studio) and body.model != "wav2lip-96":
        return await sdcpp_session.render(studio, body, folder, cancel, report)
    if entry and entry.id in ("flux2-klein-4b-mlx", "flux2-klein-base-4b-mlx"):
        from .flux_session import render
        return await render(studio, body, folder, cancel, report, entry)
    if entry and entry.id in ("realesrgan", "wav2lip-96"):
        from .native_media import render
        return await render(studio, body, folder, cancel, report, entry)
    temporal = entry and entry.role == "video" and entry.raw.get("workspace_profile") == "minimax-h3-ref2va"
    wan = entry and entry.role == "video" and (entry.id == "wan-2.2-ti2v-5b"
                                               or entry.raw.get("workspace_profile") == "wan22-ti2v")
    if (body.audio_guide and not temporal or (wan or temporal) and body.kind == "image"
            or (body.pixels not in WAN_EDGES if wan else body.pixels == 832)):
        raise ValueError
    if (not isinstance(backend, engine.DrawThingsEngine) or not entry or entry.retired or entry.backend != "drawthings"
            or not (entry.role == "control" and entry.raw.get("architecture") in CONTROL_IDS
                    or temporal or wan or (entry.role == "image" and entry.raw.get("workspace_profile") in ("seedvr2-3b", "flux2-klein-4b")))
            or not manager.entry_verified(entry) or not manager.state.license_accepted(entry)):
        raise HTTPException(409, i18n.msg("guided.install"))
    if body.pixels > 1024 and entry.raw.get("workspace_profile") != "seedvr2-3b":
        raise ValueError
    extras = [manager.cat.get(g.model) for g in body.guides]
    if any(not e or e.retired or e.role != "control" or e.backend != "drawthings"
           or e.raw.get("architecture") not in CONTROL_IDS or not manager.entry_verified(e)
           or not manager.state.license_accepted(e) for e in extras):
        raise HTTPException(409, i18n.msg("guided.install"))
    kinds = {mode(e) for e in [entry, *extras]}
    if (extras and (entry.role != "control" or kinds & {"openpose", "lineart"} or len(kinds) != len(extras)+1)
            or body.prepared and mode(entry) not in ("openpose", "lineart")):
        raise ValueError
    gate(studio, cancel)
    problem = (await asyncio.to_thread(backend.check)).problems.get("_engine")
    if problem:
        raise HTTPException(409, problem)
    source = folder/"source"
    movie = body.kind == "video"
    if temporal:
        if manager.hw.ram_bytes <= entry.memory_bytes:
            raise HTTPException(409, i18n.msg("guided.h3_ram"))
        await studio.llm.unload(reason="bild")
        await studio._free_small_models()
        block = await asyncio.to_thread(studio.betrieb.memory_gate, "entwurf", entry.memory_bytes, False)
        if block or (studio.betrieb.memory.get("available") or 0) < entry.memory_bytes:
            raise HTTPException(409, i18n.msg("guided.h3_ram"))
    if movie or temporal or wan:
        film.media_type(source)
    elif body.kind == "preview":
        guide, box = await asyncio.to_thread(film.first_frame, source, body.pixels)
    else:
        guide, box = await asyncio.to_thread(load_image, source, body.pixels)
    root = manager.dirs.install_dir(entry)
    if root.is_symlink():
        raise ValueError
    (folder/"prompt.txt").write_text(body.prompt, encoding="utf-8")
    main = entry.files[0]
    pin = creative.Checkpoint(name=entry.id, kind="image", file=main.path, sha256=main.sha256,
                              license=entry.license["name"])
    stage = await asyncio.to_thread(creative.stage_models, root, folder, pin, entry,
                                    [(manager.dirs.install_dir(e), e) for e in extras], cancel)
    configure(stage, [entry, *extras])
    gate(studio, cancel)
    if not temporal:
        await studio.llm.unload(reason="bild")
        await studio._free_small_models()
    block = await asyncio.to_thread(studio.betrieb.memory_gate, "entwurf", entry.memory_bytes + sum(e.memory_bytes - 5*1024**3 for e in extras), False)
    if block:
        raise HTTPException(409, block[1])
    output = folder/(f"studio.{body.container}" if movie else "studio.png")
    result = folder/"result.png"

    proof = Proof()
    pose = None
    unposed = 0

    async def paint(argv, target, size):
        await between_frames(studio, cancel, report)
        try:
            await backend._run(argv, folder, target, backend.new_progress("entwurf", *size), None, cancel)
        finally:
            studio.betrieb.engine_finished()

    async def render(image):
        nonlocal pose, unposed
        try:
            guide = await asyncio.to_thread(preprocess, image, mode(entry), body.prepared)
        except HTTPException as exc:
            # The person can leave the picture for a moment: keep the last pose, or the frame as it is
            if not movie or exc.detail != i18n.msg("workspace.subject"):
                raise
            unposed += 1
            report(unposed=unposed)
            if pose is None:
                return image
            guide = pose
        else:
            pose = guide
        await asyncio.to_thread(guide.save, folder/"guide.png")
        await paint(arguments(backend.binary, stage, folder, entry, body, image.size, extras), result, image.size)
        if result.is_symlink() or result.stat().st_size > 32*1024**2:
            raise ValueError
        with Image.open(result, formats=("PNG",)) as painted:
            if painted.size != image.size:
                raise ValueError
            frame = painted.convert("RGB")
            frame.info.clear()
        result.unlink()
        await proof.check(frame, image)
        return frame

    if movie or temporal or wan:
        cache = None
        if body.resume:
            with source.open("rb") as stream:
                digest = await asyncio.to_thread(hashlib.file_digest, stream, "sha256")
            digest.update((film.CACHE_VERSION+body.model_dump_json()).encode())
            for e in [entry, *extras]:
                for part in e.files:
                    digest.update(part.sha256.encode())
            root = studio.settings.data_dir/"render-cache-v1"
            cache = root/digest.hexdigest()
            if root.is_symlink() or cache.is_symlink():
                raise ValueError
            cache.mkdir(parents=True, mode=0o700, exist_ok=True)
        if temporal or wan:
            from .temporal import transform
            order = wan_clips.Order(studio.settings.data_dir, backend.binary) if wan else None
            completed = await transform(source, output, body, stage, entry, backend, report, cancel, paint, cache, order)
            proof.done = True  # checked segment by segment
        else:
            resumed = bool(cache) and (cache/"0.png").is_file()
            completed = await film.transform(source, output, body.pixels, body.stability, render, report, cancel, cache)
            if unposed and pose is None and not resumed:
                raise HTTPException(422, i18n.msg("guided.pose"))
    else:
        cache = None
        edited = await render(guide)
        await asyncio.to_thread(edited.crop(box).save, output)
        completed = 1
    finish(manager, output, cancel, [entry, *extras] if proof.done else [])
    return output, completed, cache


def finish(manager, output, cancel, proven):
    """The result is there; a queue pause no longer matters. The saved frames stay until it was delivered."""
    if not output.is_file() or output.stat().st_size < 32:
        raise ValueError
    if cancel.is_set():
        raise HTTPException(499)
    for entry in proven:
        if manager.entry_verified(entry):
            manager.record_probe(entry, "passed")


async def checked(studio, body, folder, cancel, report):
    """Run it: (result file, frames, folder of the saved frames). Every error becomes a text for the person."""
    from av.error import FFmpegError
    try:
        return await run(studio, body, folder, cancel, report)
    except HTTPException:
        raise
    except (engine.EngineCancelled, InterruptedError) as exc:
        raise HTTPException(499) from exc
    except engine.EngineError as exc:
        log.warning("Transformation with %s failed: %s", body.model, engine.log_reason(exc))
        raise HTTPException(409, str(exc)) from exc
    except (image_tools.BildwerkError, film.MediaError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, OSError, Image.DecompressionBombError, IndexError, EOFError, OverflowError, FFmpegError) as exc:
        log.warning("Transformation with %s failed: %s", body.model, engine.log_reason(exc))
        raise HTTPException(422, i18n.msg("guided.media")) from exc
    except Exception as exc:
        log.exception("Transformation with %s failed unexpectedly", body.model)
        raise HTTPException(422, i18n.msg("guided.native")) from exc


def notes(status):
    """What the person should know about a finished film: frames without a person, lip sync gaps, faces, HDR."""
    return {key: status[key] for key in ("unposed", "tracking", "faces", "at", "hdr") if status.get(key) is not None}


class Download(FileResponse):
    async def __call__(self, scope, receive, send):
        delivered = False

        async def watched(message):
            # The server drops what it sends to a closed connection without an error. Ask it before the
            # last part; after that it always reports the connection as closed.
            nonlocal delivered
            if message["type"] == "http.response.body" and not message.get("more_body"):
                await send({**message, "more_body": True})
                message = {"type": "http.response.body", "body": b""}
                delivered = not await Request(scope, receive).is_disconnected()
            await send(message)

        try:
            await super().__call__(scope, receive, watched)
        finally:
            self.release(delivered)


def register(app, studio):
    @app.delete(ENDPOINT + "/cache")
    async def clear_cache():
        await studio.assistant.preload_ended()
        if not studio.workbench.try_acquire(Holder("bild", "Studio")):
            raise HTTPException(409, i18n.msg("creative.busy"))
        try:
            root = studio.settings.data_dir/"render-cache-v1"
            if root.is_dir() and not root.is_symlink():
                await asyncio.to_thread(shutil.rmtree, root)
            return {"cleared": True}
        finally:
            studio.workbench.release()

    @app.get(ENDPOINT + "/cache")
    async def saved_frames():
        """Frames of interrupted jobs, so that nobody has to guess what is still on the disk."""
        root = studio.settings.data_path("render_cache")

        def measure():
            if root.is_symlink() or not root.is_dir():
                return {"jobs": 0, "bytes": 0, "oldest": None}
            jobs = [folder for folder in root.iterdir() if folder.is_dir() and not folder.is_symlink()]
            files = [file.stat() for folder in jobs for file in folder.iterdir() if not file.is_symlink()]
            return {"jobs": len(jobs), "bytes": sum(f.st_size for f in files),
                    "oldest": min((f.st_mtime for f in files), default=None)}
        return {**await asyncio.to_thread(measure), "folder": str(root)}

    @app.post(ENDPOINT)
    async def start(request: Request):
        await studio.assistant.preload_ended()
        if not studio.workbench.try_acquire(Holder("bild", "ControlNet / FLUX.2")):
            raise HTTPException(409, i18n.msg("creative.busy"))
        temp, watch, streaming = None, None, False
        try:
            studio.settings.work_dir.mkdir(exist_ok=True, parents=True)
            temp = tempfile.TemporaryDirectory(prefix="eingabe-", dir=studio.settings.work_dir)
            folder = Path(temp.name)
            body = await upload(request, folder/"source")
            studio.workbench.holder.clip = body.kind == "video"
            studio.publish_status()
            entry = studio.models.cat.get(body.model)
            tools = {"video" if body.kind == "video" else "image"}
            if entry is not None and entry.role == "video":
                tools.add("video")  # a preview is one picture, but the video model makes it
            if not all(map(enterprise.tool_allowed, tools)):
                raise HTTPException(403, i18n.msg(enterprise.denied()))
            media = f"video/{body.container}" if body.kind == "video" else "image/png"
            report = creative.Progress(studio, body.model)
            saved = None

            async def store(path, body):
                entry = studio.models.cat.get(body.model)
                with Image.open(path) as image:
                    width, height = image.size
                copy = folder/"gallery.png"
                await asyncio.to_thread(shutil.copyfile, path, copy)
                meta = dict(prompt="" if entry.role == "upscale" else body.prompt, seed=body.seed, width=width,
                            height=height, strength=body.strength, model=entry.files[0].path, model_name=entry.name,
                            engine=entry.backend, preset="entwurf", art="werkzeug")
                return (await creative.keep(studio, copy, meta))[0]

            async def work(cancel, report):
                nonlocal saved
                path, count, saved = await checked(studio, body, folder, cancel, report)
                header = {"frames": count, **notes(report.status)}
                if body.gallery:
                    header["sheet"] = await store(path, body)
                return ({**header, "media": media}, path) if path else (header, b"")

            def release(delivered, work=temp):
                # A broken connection must not cost the film: with its frames it is there again in no time
                if delivered and saved:
                    shutil.rmtree(saved, ignore_errors=True)
                work.cleanup()
                report.close()
                studio.workbench.release()

            if request.headers.get("accept") == creative.STREAM:
                streaming = True
                return creative.JobStream(request, report, work, release, studio.settings)
            cancel = asyncio.Event()
            report(0, 0)
            watch = asyncio.create_task(creative.monitor(request, cancel))
            try:
                header, path = await work(cancel, report)
            finally:
                report.close()
            headers = {"Cache-Control": "no-store", "X-Studio-Frames": str(header["frames"])}
            if "media" not in header:
                return JSONResponse(header, headers=headers)
            if "sheet" in header:
                headers["X-Studio-Sheet"] = header["sheet"]
            if "tracking" in header:
                headers["X-Studio-Tracking"] = json.dumps(header["tracking"], separators=(",", ":"))
            response = Download(path, media_type=media, headers=headers)
            response.release, streaming = release, True
            return response
        except (ValueError, OSError) as exc:
            raise HTTPException(422, i18n.msg("guided.media")) from exc
        finally:
            if watch:
                watch.cancel()
                await asyncio.gather(watch, return_exceptions=True)
            if not streaming:
                if temp:
                    temp.cleanup()
                studio.workbench.release()
