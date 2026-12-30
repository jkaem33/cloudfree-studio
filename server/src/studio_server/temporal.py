"""Segmented local reference-to-video generation with source timestamps and audio."""
import asyncio
import json
import math
import wave
from fractions import Fraction

import numpy as np
from PIL import Image

from . import engine, film, platform_support, wan_clips

FPS = 24
WINDOW = 39


def reference_audio(path):
    import av
    with path.open("rb") as stream, av.open(stream, format=film.media_type(path), options=film.SAFE) as source:
        origin = Fraction(source.start_time or 0, av.time_base)
        samples = np.zeros((film.MAX_SECONDS+3)*16000, dtype="<i2")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        if not source.streams.audio:
            raise film.MediaError(film.i18n.msg("film.no_sound"))
        for packet in source.demux(source.streams.audio[0]):
            for raw in packet.decode():
                film.check_sound(raw)
                for frame in resampler.resample(raw):
                    if frame.pts is None:
                        raise ValueError
                    i = round((frame.pts*frame.time_base-origin)*16000)
                    if i < -16000 or i+frame.samples > len(samples):
                        raise ValueError
                    if i+frame.samples <= 0:
                        continue
                    samples[max(i, 0):i+frame.samples] = frame.to_ndarray().reshape(-1)[max(-i, 0):]
        if not samples.any():
            raise ValueError
        return samples


def write_input(folder, frames, count, audio):
    import av
    image, start = frames[0]
    if audio is not None:
        image.save(folder/"portrait.png")
        at = round(start*16000)
        with wave.open(str(folder/"reference.wav"), "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", ""))
            file.writeframes(audio[at:at+math.ceil(count*16000/FPS)].tobytes())
        return ["--image", str(folder/"portrait.png"), "--audio", str(folder/"reference.wav")]
    path = folder/"reference.mp4"
    with av.open(str(path), mode="w") as video:
        codec, settings = platform_support.h264_encoder()
        track = video.add_stream(codec, rate=FPS)
        track.cctx.options = settings
        track.cctx.width, track.cctx.height = image.size
        track.cctx.pix_fmt = "yuv420p"
        track.cctx.colorspace = track.cctx.color_primaries = track.cctx.color_trc = track.cctx.color_range = 1
        track.cctx.bit_rate = 10_000_000
        index = 0
        for j in range(count):
            at = start+Fraction(j, FPS)
            while index+1 < len(frames) and frames[index+1][1] <= at:
                index += 1
            frame = film.video_frame(frames[index][0])
            frame.pts = j
            video.mux(track.encode(frame))
        video.mux(track.encode())
    return ["--video", str(path)]


def read_output(path, count, size):
    import av
    if path.is_symlink() or path.stat().st_size > 250_000_000:
        raise ValueError
    with path.open("rb") as stream, av.open(stream, format=film.media_type(path)) as clip:
        frames = []
        for image in clip.decode(video=0):
            if (image.width, image.height) != size or len(frames) >= count:
                raise ValueError
            frames.append(film.picture(image, engine=True))
        if len(frames) != count:
            raise ValueError
        return frames


def wan_anchor(folder, first, previous, stability, order):
    # Wan TI2V accepts a picture, not an input movie. Carry over generated
    # detail only where motion matching supports the previous prediction.
    anchor = first
    if previous and stability:
        match = film.motion(previous[0], first, previous[1])
        anchor = film.blend(first, match, .55*stability)
    wan_clips.start_picture(anchor, order.crossed).save(folder/"anchor.png")
    return ["--image", str(folder/"anchor.png"), "--strength", "0.75"]


async def transform(source, output, body, stage, entry, backend, report, cancel, paint, cache, order=None):
    """`paint(args, result, size)` runs the engine once, `cancel` ends the film between two frames.
    `order` (wan_clips.Order) comes with Wan 2.2."""
    folder = source.parent
    wan = order is not None
    audio = await asyncio.to_thread(reference_audio, source) if body.audio_guide else None
    prompt = ("Animate <Picture 1> in sync with the reference speech. " if body.audio_guide
              else "Restyle <Video 1> and preserve its motion. ") + body.prompt
    window = 17 if wan else WINDOW
    (folder/"prompt.txt").write_text(body.prompt if wan else prompt, encoding="utf-8")
    preview = body.kind == "preview"
    movie = await asyncio.to_thread(film.Movie, source, folder/"preview.mp4" if preview else output, body.pixels)
    movie.frames = wan_clips.put_right(movie.frames)
    previous = None
    done = 0
    # One picture stands for the whole window (Wan, voice-guided H3): never across a cut
    single = wan or body.audio_guide
    cuts = film.Cuts(parts=single)
    if movie.hdr:
        report(hdr=True)

    async def advance():
        """Next frame, and whether a new shot starts with it."""
        item = await asyncio.to_thread(movie.next)
        return item, bool(item) and cuts.add(item[0])

    try:
        pending, cut = await advance()
        while pending:
            report(done, movie.total)
            start = pending[1]
            batch = []
            while pending and pending[1]-start < Fraction(window, FPS) and len(batch) < 100:
                if cut and batch:
                    break  # the engine would melt both shots into each other
                if cut and not batch:
                    previous = None  # nothing of the old shot may shine through
                batch.append(pending)
                pending, cut = await advance()
            last = (batch[-1][1]-start)*FPS
            count = 17 if wan else min(WINDOW, max(5, 5+17*math.ceil((last-4)/17)))
            painted = []
            if cache:
                for i, (frame, _) in enumerate(batch):
                    saved = await asyncio.to_thread(film.cached_frame, cache, done+i, frame)
                    if saved is None:
                        break
                    painted.append(saved)
            if len(painted) != len(batch):
                if wan:
                    inputs = await asyncio.to_thread(wan_anchor, folder, batch[0][0], previous, body.stability, order)
                else:
                    inputs = await asyncio.to_thread(write_input, folder, batch, count, audio)
                result = folder/"segment.mp4"
                w, h = movie.size
                args = [str(backend.binary), "generate", "--local", "--offline", "--no-download-missing",
                        "--models-dir", str(stage), "--model", entry.files[0].path,
                        "--prompt-file", str(folder/"prompt.txt"), "--seed", str(body.seed),
                        "--width", str(w), "--height", str(h), "--frames", str(count),
                        "--steps", str(body.steps), "--cfg", "5" if wan else "1", "--config-json",
                        json.dumps({"shift": 5, "resolutionDependentShift": False, "sampler": engine.SAMPLER_DDIM_TRAILING,
                                    **wan_clips.HOLD_COLOURS} if wan else {"shift": 12, "sampler": engine.SAMPLER_DDIM_TRAILING}),
                        *inputs, "--video-format", "h264", "-o", str(result)]
                await paint(args, result, movie.size)
                generated = await asyncio.to_thread(read_output, result, count, movie.size)
                if wan:
                    generated = await asyncio.to_thread(wan_clips.pictures, generated, order)
                probes = [generated[i] for i in (0, count//2, -1)]
                if all([await asyncio.to_thread(engine.result_problem, image) for image in probes]):
                    await asyncio.to_thread(engine.check_result, probes[1], batch[len(batch)//2][0])
                result.unlink()
                painted = [generated[min(count-1, round((at-start)*FPS))] for _, at in batch]
            for i, ((original, at), transformed) in enumerate(zip(batch, painted, strict=True)):
                if cancel.is_set():
                    raise InterruptedError
                # Bridge the first quarter second of each segment. Keep unblended
                # generated frames in the cache so a resume applies this exactly once.
                image = transformed
                distance = float(at-start)*FPS
                if previous and body.stability and (wan or done > i and distance < 6):
                    match = await asyncio.to_thread(film.motion, previous[0], original, previous[1])
                    continuity = .22 + .48*max(0., 1-distance/6) if wan else 1-distance/6
                    image = film.blend(image, match, continuity*body.stability)
                previous = (original, image)
                image = Image.blend(original, image, body.strength)
                if preview:
                    await asyncio.to_thread(image.crop(movie.box).save, output)
                    return 1
                if cache:
                    await asyncio.to_thread(film.checkpoint, cache, done, transformed)
                await asyncio.to_thread(movie.push, image, at)
                done += 1
        await asyncio.to_thread(movie.finish)
        return done
    finally:
        await asyncio.to_thread(movie.stack.close)
