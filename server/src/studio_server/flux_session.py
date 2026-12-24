"""Bound the lifetime of a resident FLUX.2 session to one approved transformation."""
import asyncio
import json
from pathlib import Path
import sys

from fastapi import HTTPException
from PIL import Image

from . import engine, film, i18n, workers
from .native_media import digest


async def render(studio, body, folder, cancel, report, entry):
    from .guided import Proof, between_frames, finish, gate, load_image
    manager = studio.models
    if (entry.retired or entry.backend != "mlx" or not entry.supports(manager.platform)
            or not manager.entry_verified(entry) or not manager.state.license_accepted(entry)):
        raise HTTPException(409, i18n.msg("guided.install"))
    if body.pixels > 1024 or body.guides or body.prepared or body.audio_guide or body.pcm_bytes:
        raise ValueError
    gate(studio, cancel)
    source = folder/"source"
    movie = body.kind == "video"
    output = folder/(f"studio.{body.container}" if movie else "studio.png")
    if movie:
        film.media_type(source)
    else:
        guide, box = await asyncio.to_thread(film.first_frame if body.kind == "preview" else load_image,
                                        source, body.pixels)
    files = {f.path: f.sha256 for f in entry.files}
    spec = dict(root=str(manager.dirs.install_dir(entry).absolute()), files=files, prompt=body.prompt,
                seed=body.seed, variant=entry.id.removesuffix("-mlx"))
    cache = None
    if body.resume:
        key = await asyncio.to_thread(digest, source)
        key.update((film.CACHE_VERSION+body.model_dump_json()+json.dumps(files, sort_keys=True)).encode())
        root = studio.settings.data_dir/"render-cache-v1"
        cache = root/key.hexdigest()
        if root.is_symlink() or cache.is_symlink():
            raise ValueError
        cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    await studio.llm.unload(reason="bild")
    await studio._free_small_models()
    block = await asyncio.to_thread(studio.betrieb.memory_gate, "entwurf", entry.memory_bytes, False)
    if block:
        raise HTTPException(409, block[1])
    gate(studio, cancel)
    proof = Proof()
    argv = [sys.executable, "-IB", str(Path(__file__).with_name("flux_worker.py"))]
    try:
        async with workers.running(studio, entry.name, argv, folder, cwd=folder) as worker:

            async def paint(image):
                await between_frames(studio, cancel, report)
                await asyncio.to_thread(image.save, folder/"guide.png")
                worker.stdin.write(b"edit\n")
                await worker.stdin.drain()
                reply = asyncio.create_task(worker.stdout.readline())
                try:
                    async with asyncio.timeout(1800):
                        while not reply.done():
                            if cancel.is_set():
                                raise engine.EngineCancelled()
                            await asyncio.wait({reply}, timeout=.4)
                        if reply.result() != b"ok\n":
                            raise HTTPException(422, i18n.msg("guided.native"))
                finally:
                    reply.cancel()
                    await asyncio.gather(reply, return_exceptions=True)
                path = folder/"result.png"
                if path.is_symlink() or path.stat().st_size > 32*1024**2:
                    raise ValueError
                with Image.open(path, formats=("PNG",)) as result:
                    if image.size != result.size:
                        raise ValueError
                    painted = result.convert("RGB")
                path.unlink()
                await proof.check(painted, image)
                return Image.blend(image, painted, body.strength)

            worker.stdin.write(json.dumps(spec).encode()+b"\n")
            if movie:
                count = await film.transform(source, output, body.pixels, body.stability, paint, report, cancel, cache)
            else:
                report(0, 1)
                edited = await paint(guide)
                await asyncio.to_thread(edited.crop(box).save, output)
                count = 1
    except (TimeoutError, BrokenPipeError, ConnectionResetError) as exc:
        raise HTTPException(422, i18n.msg("guided.native")) from exc
    finish(manager, output, cancel, [entry] if proof.done else [])
    return output, count, cache
