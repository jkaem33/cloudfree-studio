"""The workspace's picture and video tools on Windows and Linux, with stable-diffusion.cpp.

creative.py and guided.py ask for the work; on a computer whose image engine is `SdCppEngine` the
functions here do it. sd-cli has no session: it loads the model, makes one picture or one clip and
ends. A film is therefore one run per frame, which costs the loading time for each of them. That is
why films are limited here (`FILM_FRAMES`) and why the person gets an estimate before the first frame.

- clips (Wan): `clip` encodes the numbered PNG frames of one run to an MP4
- styles (LoRA): `style_family` reads from the header of the file which base model it was made for
- `render`: guided pictures (ControlNet, SD 1.5), editing by instruction (FLUX.2 klein, Qwen Image)
  and enlarging, each for a picture, the first frame of a film or the whole film
"""
import asyncio
import hashlib
import io
import json
import logging
import re
import struct

import numpy as np
from fastapi import HTTPException
from PIL import Image

from . import engine, film, i18n, image_tools, platform_support
from .image_sdcpp import FRAME, SdCppEngine, Shot, platform_problem

log = logging.getLogger("studio.sdcpp")
# Longest film in frames: 240 are ten seconds at 24 frames, with a fast card about an hour
FILM_FRAMES = {"control": 240, "edit": 240, "upscale": 600}
CONTROLS = ("canny", "depth", "openpose")
# Entries that run only on a Mac, and what does the same work with stable-diffusion.cpp
SAME_WORK = {
    "sd15-controlnet-canny": "sd15-controlnet-canny-sdcpp",
    "sd15-controlnet-lineart": "sd15-controlnet-canny-sdcpp",
    "sd15-controlnet-depth": "sd15-controlnet-depth-sdcpp",
    "sd15-controlnet-openpose": "sd15-controlnet-openpose-sdcpp",
    "sd15-controlnet-tile": "flux.2-klein-4b-sdcpp",
    "sd15-controlnet-ip2p": "flux.2-klein-4b-sdcpp",
    "flux2-klein-4b-mlx": "flux.2-klein-4b-sdcpp",
    "flux2-klein-base-4b-mlx": "flux.2-klein-4b-sdcpp",
    "wan-2.2-ti2v-5b": "flux.2-klein-4b-sdcpp",
    "minimax-h3-ref2va": "flux.2-klein-4b-sdcpp",
    "seedvr2-3b": "realesrgan-sdcpp",
    "realesrgan": "realesrgan-sdcpp",
}
FAMILY_NAMES = {
    "sd15": "Stable Diffusion 1.5", "sdxl": "Stable Diffusion XL", "flux1": "FLUX.1", "flux2-klein-4b": "FLUX.2 klein 4B",
    "z-image": "Z-Image", "qwen-image": "Qwen Image", "qwen-image-2.1": "Qwen Image 2.1", "wan-2.1-1.3b": "Wan 2.1 1.3B",
    "wan-2.2-5b": "Wan 2.2 5B",
}

i18n.register({
    "guided.install_named": {
        "en": "{name} is not ready yet. Install it on the Models page, accept its license there and let Studio check its files.",
        "de": "{name} ist noch nicht bereit. Installier es auf der Seite „Modelle“, nimm dort seine Lizenz an und lass Studio die Dateien prüfen.",
    },
    "guided.one_control": {
        "en": "On this computer one guide at a time is possible. Remove the additional ones.",
        "de": "Auf diesem Computer ist nur eine Vorgabe auf einmal möglich. Entferne die zusätzlichen.",
    },
    "guided.fixed_control": {
        "en": "On this computer a guide always applies from the first to the last step. Set start, end and priority back.",
        "de": "Auf diesem Computer gilt eine Vorgabe immer vom ersten bis zum letzten Schritt. Setze Anfang, Ende und Priorität zurück.",
    },
    "guided.film_long": {
        "en": "This clip has {count} frames. On this computer every frame is a run of its own, so at most {limit} are "
              "possible here. Trim the clip or export it with fewer frames per second.",
        "de": "Dieser Clip hat {count} Bilder. Auf diesem Computer ist jedes Bild ein eigener Lauf, deshalb gehen hier "
              "höchstens {limit}. Kürze den Clip oder exportiere ihn mit weniger Bildern pro Sekunde.",
    },
    "guided.film_model": {
        "en": "{name} makes new clips on this computer, but cannot rework a video. Use FLUX.2 klein or ControlNet for that.",
        "de": "{name} macht auf diesem Computer neue Clips, kann aber kein Video umwandeln. Nimm dafür FLUX.2 klein oder ControlNet.",
    },
    "creative.style_file": {
        "en": "This is not a style file Studio can read. Choose a LoRA as a .safetensors file.",
        "de": "Diese Datei ist kein Stil, den Studio lesen kann. Wähle eine LoRA als .safetensors-Datei.",
    },
    "creative.style_unknown": {
        "en": "Studio does not recognize which image model this style was made for, so it cannot be used.",
        "de": "Studio erkennt nicht, für welches Bildmodell dieser Stil gemacht ist. Er lässt sich deshalb nicht verwenden.",
    },
    "creative.style_family": {
        "en": "The style “{style}” was made for {family}, but {model} is selected. Choose a matching image model under Models.",
        "de": "Der Stil „{style}“ ist für {family} gemacht, gewählt ist aber {model}. Wähle unter Modelle ein passendes Bildmodell.",
    },
})


def active(studio):
    """Does stable-diffusion.cpp make the pictures here?"""
    return isinstance(studio.engine, SdCppEngine)


def ready(manager, entry):
    return bool(entry and entry.backend == "sdcpp" and entry.sdcpp and not entry.retired
                and manager.entry_verified(entry)
                and (not entry.license.get("requires_acceptance") or manager.state.license_accepted(entry)))


def unavailable(studio, model):
    """Why this model cannot work here: the true reason, and what to install instead."""
    problem = platform_problem() if active(studio) and not studio.engine._explicit else None
    if problem:
        return problem
    cat = studio.models.cat
    entry = cat.get(model)
    if not entry or entry.backend != "sdcpp":
        entry = cat.get(SAME_WORK.get(model, ""))
    if not entry:
        return i18n.msg("guided.install")
    return i18n.msg("guided.install_named", name=entry.name)


def main_file(entry):
    """The diffusion model of an entry: its checksum identifies what renders."""
    preset = entry.sdcpp["presets"]["entwurf"]
    name = preset.get("diffusion_model") or preset.get("model")
    return next(part for part in entry.files if part.path == name)


# ---- clips ------------------------------------------------------------------------------------
def clip(folder, count, size, fps, output):
    """The frames of one run as an H.264 MP4, like the Mac's clips. Refuses missing, odd and empty frames."""
    import av
    paths = [folder/FRAME.format(i) for i in range(count)]
    there = sum(path.is_file() and not path.is_symlink() for path in paths)
    if there != count:
        raise engine.EngineError(i18n.msg("sdcpp.frames_missing", got=there, wanted=count), reason="empty")
    codec, settings = platform_support.h264_encoder()
    with av.open(str(output), mode="w", format="mp4", options={"movflags": "+faststart"}) as target:
        track = target.add_stream(codec, rate=fps)
        track.cctx.width, track.cctx.height = size
        track.cctx.pix_fmt = "yuv420p"
        # Which colours these are (BT.709, limited range); players guess otherwise
        track.cctx.color_primaries = track.cctx.color_trc = track.cctx.colorspace = track.cctx.color_range = 1
        track.cctx.bit_rate = 6_000_000
        track.cctx.options = settings
        for index, path in enumerate(paths):
            with Image.open(path, formats=("PNG",)) as stored:
                if stored.size != tuple(size):
                    raise ValueError
                image = stored.convert("RGB")
            if index == count//2:  # a clip may begin with a plain picture, unreadable weights stay plain
                engine.check_result(image)
            frame = film.video_frame(image)
            frame.pts = index
            target.mux(track.encode(frame))
        target.mux(track.encode())


# ---- styles -------------------------------------------------------------------------------------
def tensor_shapes(path):
    """Names and shapes of a safetensors file, from its header alone."""
    size = path.stat().st_size
    with path.open("rb") as stream:
        head = stream.read(8)
        length = struct.unpack("<Q", head)[0] if len(head) == 8 else 0
        if not 2 <= length <= min(size-8, 32*1024**2):
            raise ValueError
        header = json.loads(stream.read(length))
    if not isinstance(header, dict):
        raise ValueError
    shapes = {}
    for name, tensor in header.items():
        if name == "__metadata__":
            continue
        begin, end = tensor["data_offsets"]
        if not 0 <= begin <= end <= size-length-8:
            raise ValueError
        shapes[name] = tuple(int(n) for n in tensor["shape"])
    return shapes


def style_family(path):
    """The base model a LoRA was trained for (catalog.SDCPP_FAMILIES), or None if it is unclear.

    Trainers name the same layer differently (kohya `lora_unet_…_lora_down.weight`, Diffusers
    `transformer.….lora_A.weight`), so the names are compared with `_` for every separator, and the
    widths of the layers decide between models that share their names.
    """
    shapes = tensor_shapes(path)
    down, up = {}, {}  # layer -> width it reads / width it writes
    for name, shape in shapes.items():
        found = re.fullmatch(r"(.+?)[._](?:lora[._])?(lora_down|lora_up|lora_A|lora_B|down|up)(?:\.default)?(?:\.weight)?", name)
        if not found or len(shape) not in (2, 4):
            continue
        layer = re.sub(r"[./]", "_", found[1])
        if found[2] in ("lora_down", "lora_A", "down"):
            down[layer] = shape[1]
        else:
            up[layer] = shape[0]
    if not down:
        raise ValueError

    def width(pattern, table=down):
        return next((size for layer, size in table.items() if re.search(pattern, layer)), None)

    def has(pattern):
        return any(re.search(pattern, layer) for layer in down)

    # FLUX.1 and FLUX.2 share the names of the original layout; FLUX.2 has a gated, wider MLP
    if has(r"(double|single)_blocks_\d|single_transformer_blocks_\d"):
        if has(r"to_qkv_mlp_proj|ff(_context)?_linear_(in|out)|(double|single)_stream_modulation"):
            second = True
        elif has(r"single_transformer_blocks_\d+_(proj_mlp|norm_linear|attn_to_[qkv]$)|(img|txt)_mod_lin|modulation_lin"):
            second = False
        else:
            ratios = [(width(r"single_blocks_\d+_linear1$", up), width(r"single_blocks_\d+_linear1$"), 9, 7),
                      (width(r"double_blocks_\d+_(img|txt)_mlp_0$", up), width(r"double_blocks_\d+_(img|txt)_mlp_0$"), 6, 4)]
            second = next((True if wide == inner*new else False if wide == inner*old else None
                           for wide, inner, new, old in ratios if wide and inner), None)
        inner = width(r"to_qkv_mlp_proj$|linear1$|_mlp_0$|attn_to_q$|attn_qkv$|linear_in$")
        if second:
            return "flux2-klein-4b" if inner == 3072 else None
        return "flux1" if second is False else None
    if not has(r"(input|down|mid|middle|up|output)_blocks?_"):
        if has(r"transformer_blocks_\d+_img_mlp_(gate_up|gate_layer|out)$") or width(r"transformer_blocks_\d+_attn_to_q$") == 4096:
            return "qwen-image-2.1"
        # FLUX.1 names the attention of its 19 double blocks like Qwen Image does with its 60
        if has(r"transformer_blocks_\d+_(txt_mlp|img_mod_1|img_mlp_net)|transformer_blocks_[2-5]\d_attn_"):
            return "qwen-image"
    if has(r"(^|_)layers_\d+_(attention|feed_forward|adaLN_modulation)"):
        return "z-image" if width(r"attention_(to_q|to_k|to_v|qkv)$") == 3840 else None
    if has(r"(^|_)blocks_\d+_(self_attn|cross_attn)_[qkvo]"):
        return {1536: "wan-2.1-1.3b", 3072: "wan-2.2-5b"}.get(width(r"blocks_\d+_(self_attn|cross_attn)_q$"))
    # The U-Nets: the width of the text that the cross-attention reads tells them apart
    if has(r"(input|down|mid|middle|up|output)_blocks?_"):
        if has(r"^lora_te2_|text_encoder_2_"):
            return "sdxl"
        return {768: "sd15", 2048: "sdxl"}.get(width(r"attn2_to_[kv]$"))
    return None


def check_style(name, family, entry):
    """Refuse a style that was trained for another base model: sd-cli would only leave it out with a warning."""
    wanted = entry.sdcpp.get("family")
    if family != wanted or not wanted:
        raise HTTPException(422, i18n.msg("creative.style_family", style=name, model=entry.name,
                                          family=FAMILY_NAMES.get(family, "?")))


# ---- guides ---------------------------------------------------------------------------------------
def canny(image, low=100, high=200):
    """White outlines on black (Canny: Sobel, thin to the ridge, keep weak edges that touch strong ones)."""
    gray = np.asarray(image.convert("L"), dtype=np.int32)
    pad = np.pad(gray, 1, mode="edge")
    gx = (pad[:-2, 2:]+2*pad[1:-1, 2:]+pad[2:, 2:])-(pad[:-2, :-2]+2*pad[1:-1, :-2]+pad[2:, :-2])
    gy = (pad[2:, :-2]+2*pad[2:, 1:-1]+pad[2:, 2:])-(pad[:-2, :-2]+2*pad[:-2, 1:-1]+pad[:-2, 2:])
    size = np.abs(gx)+np.abs(gy)
    around = np.pad(size, 1)
    middle = around[1:-1, 1:-1]
    angle = (np.degrees(np.arctan2(gy, gx))+180) % 180
    ridge = np.zeros(size.shape, bool)
    for near, before, after in (((angle < 22.5) | (angle >= 157.5), around[1:-1, :-2], around[1:-1, 2:]),
                                ((angle >= 22.5) & (angle < 67.5), around[:-2, :-2], around[2:, 2:]),
                                ((angle >= 67.5) & (angle < 112.5), around[:-2, 1:-1], around[2:, 1:-1]),
                                ((angle >= 112.5) & (angle < 157.5), around[:-2, 2:], around[2:, :-2])):
        ridge |= near & (middle > before) & (middle >= after)
    weak = ridge & (size > low)
    edges = weak & (size > high)
    while True:
        grown = np.pad(edges, 1)
        touched = weak & (grown[:-2, :-2] | grown[:-2, 1:-1] | grown[:-2, 2:] | grown[1:-1, :-2] | grown[1:-1, 1:-1]
                          | grown[1:-1, 2:] | grown[2:, :-2] | grown[2:, 1:-1] | grown[2:, 2:])
        if (touched == edges).all():
            return Image.fromarray(edges.astype(np.uint8)*255).convert("RGB")
        edges = touched


def control_map(image, kind, prepared, manager, cancel=None):
    """What ControlNet follows: outlines, a depth map or a stick figure. A prepared one is taken as it is."""
    if prepared:
        return image.convert("RGB")
    if kind == "canny":
        return canny(image)
    from .workflows import vision
    stream = io.BytesIO()
    image.save(stream, "PNG")
    answer = vision(stream.getvalue(), "pose" if kind == "openpose" else kind, manager, cancel)
    with Image.open(io.BytesIO(answer.body), formats=("PNG",)) as drawn:
        guide = drawn.convert("RGB")
    return guide if guide.size == image.size else guide.resize(image.size, Image.Resampling.BILINEAR)


# ---- guided pictures and films -------------------------------------------------------------------
def work_of(entry):
    if entry.role == "control":
        return "control"
    if entry.role == "upscale":
        return "upscale"
    return "edit" if entry.role == "image" and (entry.sdcpp.get("capabilities") or {}).get("edit") else None


def saved_frames(studio, source, body, entry):
    """The folder with the frames of an interrupted film of exactly this kind."""
    key = hashlib.sha256()
    with source.open("rb") as stream:
        while part := stream.read(1 << 20):
            key.update(part)
    key.update(("sdcpp:"+film.CACHE_VERSION+body.model_dump_json()+"".join(p.sha256 for p in entry.files)).encode())
    root = studio.settings.data_dir/"render-cache-v1"
    cache = root/key.hexdigest()
    if root.is_symlink() or cache.is_symlink():
        raise ValueError
    cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    return cache


async def render(studio, body, folder, cancel, report):
    """`guided.run` with stable-diffusion.cpp: (result file, frames, folder of the saved frames)."""
    from .guided import Proof, between_frames, finish, gate, load_image, mode
    backend, manager = studio.engine, studio.models
    entry = manager.cat.get(body.model)
    if entry and entry.backend == "sdcpp" and entry.role == "video":
        raise HTTPException(422, i18n.msg("guided.film_model", name=entry.name))
    if not ready(manager, entry) or not work_of(entry):
        raise HTTPException(409, unavailable(studio, body.model))
    work = work_of(entry)
    if body.guides:
        raise HTTPException(422, i18n.msg("guided.one_control"))
    if work == "control" and (body.start, body.end, body.importance) != (0, 1, "balanced"):
        raise HTTPException(422, i18n.msg("guided.fixed_control"))
    zoom = body.zoom if work == "upscale" else 1
    if (body.kind not in ("image", "video", "preview") or body.audio_guide or body.pcm_bytes
            or body.prepared and work != "control" or work == "control" and mode(entry) not in CONTROLS
            or (body.pixels*zoom > 4096 if work == "upscale" else body.pixels > 1024 or body.pixels == 832)):
        raise ValueError
    gate(studio, cancel)
    problem = (await asyncio.to_thread(backend.check)).problems.get("_engine")
    if problem:
        raise HTTPException(409, problem)
    source = folder/"source"
    movie = body.kind == "video"
    output = folder/(f"studio.{body.container}" if movie else "studio.png")
    each = await asyncio.to_thread(backend.shot_seconds, entry, zoom if work == "upscale" else 0)
    cache = box = guide = None
    if movie:
        count, _ = await asyncio.to_thread(film.scan, source)
        if count > FILM_FRAMES[work]:
            raise HTTPException(422, i18n.msg("guided.film_long", count=count, limit=FILM_FRAMES[work]))
        report(0, count, estimate=round(each*count))
        if body.resume:
            cache = await asyncio.to_thread(saved_frames, studio, source, body, entry)
    elif work == "upscale":
        guide = (await asyncio.to_thread(image_tools.read_photo, source, body.pixels, still=True) if body.kind == "image"
                 else (await asyncio.to_thread(film.frame_at, source, 0, body.pixels))[0])
        guide = image_tools.flat_rgb(guide)
    else:
        guide, box = await asyncio.to_thread(film.first_frame if body.kind == "preview" else load_image,
                                             source, body.pixels)
    if not movie:
        report(0, 1, estimate=round(each))
    await studio.llm.unload(reason="bild")
    await studio._free_small_models()
    block = await asyncio.to_thread(lambda: studio.betrieb.memory_gate("entwurf", backend.shot_memory(entry), False))
    if block:
        raise HTTPException(409, block[1])
    gate(studio, cancel)
    native = 0
    if work == "upscale":
        factors = entry.sdcpp["upscalers"]
        native = zoom if str(zoom) in factors else 4
        if str(native) not in factors:
            raise HTTPException(409, unavailable(studio, body.model))
    proof = Proof()
    pose, unposed = None, 0
    canvas, control, result = folder/"canvas.png", folder/"control.png", folder/"result.png"

    async def run(image, **options):
        await between_frames(studio, cancel, report)
        if options.get("init") or options.get("references"):
            await asyncio.to_thread(image.save, canvas)
        shot = Shot(entry=entry, output=result, width=image.width, height=image.height, prompt=body.prompt,
                    seed=body.seed, **options)
        try:
            await backend.shoot(shot, None, cancel)
        finally:
            studio.betrieb.engine_finished()
        if result.is_symlink() or result.stat().st_size > 128*1024**2:
            raise ValueError
        with Image.open(result, formats=("PNG",)) as painted:
            if painted.size != (image.width*max(1, native), image.height*max(1, native)):
                raise ValueError
            frame = painted.convert("RGB")
        result.unlink()
        return frame

    async def paint(image):
        """One picture or frame: `image` is on the engine's canvas."""
        nonlocal pose, unposed
        if work == "upscale":
            large = await run(image, init=canvas, upscale=native)
            size = image.width*zoom, image.height*zoom
            if large.size != size:
                large = await asyncio.to_thread(large.resize, size, Image.Resampling.LANCZOS)
            await proof.check(large, image)
            return large
        if work == "edit":
            painted = await run(image, references=(canvas,))
            await proof.check(painted, image)
            return Image.blend(image, painted, body.strength)
        kind = mode(entry)
        try:
            guide = await asyncio.to_thread(control_map, image, kind, body.prepared, manager, cancel)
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
        await asyncio.to_thread(guide.save, control)
        # A drawn guide or a pose replaces the picture; otherwise the picture is where the run starts
        start = {} if body.prepared or kind == "openpose" or body.strength >= 1 else dict(init=canvas, strength=body.strength)
        painted = await run(image, control=control, control_strength=body.weight, steps=body.steps, **start)
        await proof.check(painted, image)
        return painted

    if not movie:
        edited = await paint(guide)
        await asyncio.to_thread((edited.crop(box) if box else edited).save, output)
        done = 1
    elif work == "upscale":
        done = await enlarge_film(source, output, body, zoom, paint, report, cancel, cache)
    else:
        resumed = bool(cache) and (cache/"0.png").is_file()
        done = await film.transform(source, output, body.pixels, body.stability, paint, report, cancel, cache)
        if unposed and pose is None and not resumed:
            raise HTTPException(422, i18n.msg("guided.pose"))
    finish(manager, output, cancel, [entry] if proof.done else [])
    return output, done, cache


async def enlarge_film(source, output, body, zoom, enlarge, report, cancel, cache):
    """Every frame by itself: enlarging invents nothing that has to be carried from frame to frame."""
    movie = await asyncio.to_thread(film.Movie, source, output, body.pixels, zoom, None, True)
    done, previous, large = 0, None, None
    try:
        if movie.hdr:
            report(hdr=True)
        while item := await asyncio.to_thread(movie.next):
            if cancel.is_set():
                raise engine.EngineCancelled()
            frame, at = item
            report(done, movie.total)
            size = frame.width*zoom, frame.height*zoom
            saved = await asyncio.to_thread(film.cached_frame, cache, done, frame, size) if cache else None
            if saved is not None:
                large = saved
            elif frame != previous:
                large = await enlarge(frame)
            if cache and saved is None:
                await asyncio.to_thread(film.checkpoint, cache, done, large)
            await asyncio.to_thread(movie.push, large, at)
            previous, done = frame, done+1
        await asyncio.to_thread(movie.finish)
        return done
    finally:
        await asyncio.to_thread(movie.stack.close)
