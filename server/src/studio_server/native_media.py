"""Frame transforms with one verified native model instance for a whole job."""
import asyncio
import hashlib
import struct
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np
from fastapi import HTTPException
from PIL import Image

from . import engine, film, i18n, image_tools, lipsync, workers


def digest(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256")


def split_audio(path, length):
    if not length:
        return None
    if length % 2 or length >= path.stat().st_size:
        raise ValueError
    with path.open("rb+") as f:
        f.seek(-length, 2)
        pos = f.tell()
        audio = np.frombuffer(f.read(), "<i2")
        f.truncate(pos)
    if not audio.any():
        raise ValueError
    return audio


async def enlarge(proc, image, scale):
    proc.stdin.write(struct.pack("<II", *image.size))
    proc.stdin.write(image.tobytes())
    await proc.stdin.drain()
    size = image.width*scale, image.height*scale
    data = await proc.stdout.readexactly(size[0]*size[1]*3)
    return Image.frombytes("RGB", size, data)


async def render(studio, body, folder, cancel, report, entry):
    from .guided import Proof, between_frames, finish, gate
    manager = studio.models
    lip = entry.backend == "wav2lip"
    if (entry.retired or not entry.supports(manager.platform) or not manager.entry_verified(entry)
            or entry.license.get("requires_acceptance") and not manager.state.license_accepted(entry)):
        raise HTTPException(409, i18n.msg("guided.install"))
    faces = lipsync.detector(manager) if lip else None  # before the film is read: its model can be missing
    gate(studio, cancel)
    scale = 1 if lip else body.zoom
    follow = body.kind == "track"  # only the face detector, to see beforehand what will be found
    if (not lip and body.kind in ("faces", "track") or lip and body.kind == "image"
            or lip and body.kind != "faces" and not body.rights or body.pixels*scale > 4096
            or body.guides or body.prepared or body.audio_guide):
        raise ValueError
    component = entry.files[1 if scale == 4 else 0]
    path = manager.dirs.target(entry, component)
    if path.stat().st_size != component.size or (await asyncio.to_thread(digest, path)).hexdigest() != component.sha256:
        raise ValueError
    source = folder/"source"
    cache = None
    if body.resume:
        key = await asyncio.to_thread(digest, source)
        key.update((film.CACHE_VERSION+"tracker-v5:"+body.model_dump_json()+component.sha256).encode())
        root = studio.settings.data_dir/"render-cache-v1"
        cache = root/key.hexdigest()
        if root.is_symlink() or cache.is_symlink():
            raise ValueError
        cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    audio = await asyncio.to_thread(split_audio, source, body.pcm_bytes)
    output = folder/(f"studio.{body.container}" if body.kind == "video" else "studio.png")
    await studio.llm.unload(reason="bild")
    await studio._free_small_models()
    block = await asyncio.to_thread(studio.betrieb.memory_gate, "entwurf", 2*1024**3 if lip else 3*1024**3, False)
    if block:
        raise HTTPException(409, block[1])
    movie = None
    done = 0
    targets = [(t.at, t.point) for t in body.targets] or [(0, body.focus)]
    who = lipsync.Follow(targets) if lip else None
    proof = Proof()
    try:
        if body.kind == "image":
            pending = (await asyncio.to_thread(image_tools.read_photo, source, body.pixels, still=True), 0)
        elif body.kind in ("preview", "faces"):
            wanted = body.at if body.kind == "faces" else targets[0][0]
            image, _ = await asyncio.to_thread(film.frame_at, source, wanted, body.pixels)
            pending = image, wanted
        else:
            movie = await asyncio.to_thread(film.Movie, source, output if body.kind == "video" else folder/"preview.mp4",
                                            body.pixels, scale, audio, True)
            if movie.hdr and body.kind == "video":
                report(hdr=True)
            pending = await asyncio.to_thread(movie.next)
        if lip and body.kind not in ("faces", "track"):
            try:
                mel, session = await asyncio.to_thread(lipsync.load, path, source, audio)
                who.voiced = lambda at: lipsync.speech(mel, at) is not None
            except film.MediaError:
                raise
            except Exception as exc:
                raise HTTPException(422, i18n.msg("guided.lip")) from exc
        if lip:
            argv = faces
        else:
            argv = [sys.executable, "-IB", str(Path(__file__).with_name("resident_worker.py")),
                    str(path), component.sha256, str(scale)]
        async with workers.running(studio, entry.name, argv, folder) as proc:
            previous = result = None
            while pending:
                if done % 10 == 0:
                    await between_frames(studio, cancel, report)
                elif cancel.is_set():
                    raise engine.EngineCancelled()
                report(done, movie.total if movie else 1)
                frame, at = pending
                tracked = None

                async def find(frame=frame):
                    async with asyncio.timeout(45):
                        return await lipsync.detect(proc, frame)

                if body.kind == "faces":
                    report(faces=await find(), at=round(float(at), 3))
                    return None, 1, None
                if lip:
                    tracked = await who.step(frame, at, movie.period if movie else Fraction(1, 25), find)
                    report(tracking=who.view())
                    if who.hopeless:
                        raise HTTPException(422, i18n.msg("guided.face"))
                if follow:
                    done += 1
                    pending = await asyncio.to_thread(movie.next)
                    continue
                size = (frame.width*scale, frame.height*scale)
                saved = await asyncio.to_thread(film.cached_frame, cache, done, frame, size) if cache else None
                if saved is not None:
                    result = saved
                elif lip:
                    try:
                        result = (await asyncio.to_thread(lipsync.apply, frame, at, tracked, mel, session, body.strength)
                                  if tracked else frame)
                    except Exception as exc:
                        raise HTTPException(422, i18n.msg("guided.lip")) from exc
                elif frame != previous:
                    task = asyncio.create_task(enlarge(proc, frame, scale))
                    try:
                        async with asyncio.timeout(300):
                            while not task.done():
                                if cancel.is_set():
                                    raise engine.EngineCancelled()
                                await asyncio.wait({task}, timeout=.4)
                            result = task.result()
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                    await proof.check(result, frame)
                if body.kind != "video":
                    await asyncio.to_thread(result.save, output)
                    done = 1
                    break
                if cache and saved is None:
                    await asyncio.to_thread(film.checkpoint, cache, done, result)
                await asyncio.to_thread(movie.push, result, at)
                previous = frame
                done += 1
                pending = await asyncio.to_thread(movie.next)
        if not done or lip and not who.synced:
            key = "guided.media" if not lip else "guided.silent" if who.silent else "guided.face"
            raise HTTPException(422, i18n.msg(key))
        if body.kind == "video":
            await asyncio.to_thread(movie.finish)
    except (TimeoutError, BrokenPipeError, ConnectionResetError, asyncio.IncompleteReadError) as exc:
        raise HTTPException(422, i18n.msg("guided.native")) from exc
    finally:
        if movie:
            await asyncio.to_thread(movie.stack.close)
    if follow:
        return None, done, None
    finish(manager, output, cancel, [entry] if lip or proof.done else [])
    return output, done, cache
