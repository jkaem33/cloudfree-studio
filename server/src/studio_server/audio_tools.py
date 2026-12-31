"""Local audio jobs. Never forward a user-provided path to a native model loader."""
import asyncio
import hashlib
import json
import logging
import re
import shutil
import sys
import tempfile
from collections import OrderedDict
from pathlib import Path
from typing import Annotated, Literal

from .workbench import Holder

from fastapi import HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from . import enterprise, i18n, workers
from .creative import Progress
from .dictation import read_wav, windows_text
from .security import PATH_BODY_LIMITS
from .storage import replace

log = logging.getLogger("studio.audio")
PREFIX = "/api/workspace/audio/"
if not any(prefix == PREFIX for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((PREFIX, 60_000_000))
i18n.register({
    "audio.install": {
        "en": "The model for this is not ready yet. Install it on the Models page, accept its license there and let Studio check its files.",
        "de": "Das Modell dafür ist noch nicht bereit. Installier es auf der Seite „Modelle“, nimm dort seine Lizenz an und lass Studio seine Dateien prüfen.",
    },
    "audio.syllables": {
        "en": "The words do not fit the melody. Write one syllable for every note that sounds, or a single one that is repeated. With Hinase Toki, write Japanese in Latin letters, such as sa or kyo. Very high and very low notes do not work either.",
        "de": "Der Text passt nicht zur Melodie. Schreib zu jeder Note, die klingt, eine Silbe, oder eine einzige, die sich wiederholt. Bei Hinase Toki schreibst du Japanisch in lateinischen Buchstaben, zum Beispiel sa oder kyo. Auch sehr hohe und sehr tiefe Noten gehen nicht.",
    },
    "audio.syllable": {
        "en": "“{word}” cannot be sung with this voice. Write one syllable per note in romaji, such as sa, kyo or n. Use - only to hold the syllable right before it, not at the start or after a rest.",
        "de": "„{word}“ kann diese Stimme nicht singen. Schreib je Note eine Silbe in Romaji, zum Beispiel sa, kyo oder n. Mit - hältst du nur die Silbe direkt davor, nicht am Anfang oder nach einer Pause.",
    },
    "audio.word": {
        "en": "“{word}” cannot be sung. Write numbers as words, with one word or syllable per note. Use - only to hold the word right before it, not at the start or after a rest.",
        "de": "„{word}“ lässt sich nicht singen. Schreib Zahlen als Wörter, je Note ein Wort oder eine Silbe. Mit - hältst du nur das Wort direkt davor, nicht am Anfang oder nach einer Pause.",
    },
    "audio.time": {
        "en": "This took longer than the time limit and was stopped. Try a shorter text or recording.",
        "de": "Das hat länger gedauert als erlaubt und wurde beendet. Versuch es mit einem kürzeren Text oder einer kürzeren Aufnahme.",
    },
    "audio.crashed": {
        "en": "The audio model stopped unexpectedly. Check it under Models, then try again. The diagnostics name the reason.",
        "de": "Das Audiomodell hat unerwartet aufgehört. Prüf es unter Modelle und versuch es noch einmal. Die Diagnose nennt den Grund.",
    },
    "audio.failed": {
        "en": "That did not work. Try again with a shorter text or a shorter recording. If it happens again, check the model on the Models page.",
        "de": "Das hat nicht geklappt. Versuch es noch einmal mit einem kürzeren Text oder einer kürzeren Aufnahme. Passiert es wieder, prüf das Modell auf der Seite „Modelle“.",
    },
})


class Speech(BaseModel):
    voice: str = Field(pattern=r"^(hf-)?piper-[a-z0-9-]{1,60}$")
    text: str = Field(min_length=1, max_length=4000)
    speed: float = Field(ge=.6, le=1.6, default=1)


class Song(BaseModel):
    model: str = Field(max_length=90)
    tempo: int = Field(ge=50, le=200, strict=True)
    notes: list[Annotated[int, Field(ge=0, le=108, strict=True)]] = Field(min_length=1, max_length=512)
    ticks: list[Annotated[int, Field(ge=12, le=384, strict=True)]] | None = Field(default=None, max_length=512)
    swing: bool = False
    lyrics: str = Field(min_length=1, max_length=4096)
    seed: int = Field(default=42, ge=0, le=2147483647)
    breath: float = Field(default=-30, ge=-60, le=-10)
    vibrato: float = Field(default=.6, ge=0, le=1)
    steps: Literal[10, 20, 40] = 20
    consent: Literal[True]


class Composition(BaseModel, extra="forbid"):
    model: Literal["ace-step-1.5-turbo"]
    mode: Literal["solo", "song", "instrumental"]
    caption: str = Field(min_length=1, max_length=600)
    lyrics: str = Field(default="", max_length=4096)
    language: Literal["de", "en"]
    seconds: Literal[6, 12, 24, 48, 96]
    bpm: int = Field(ge=40, le=220)
    seed: int = Field(ge=0, le=2147483647)
    consent: Literal[True]


class Voices:
    """The last voices, unpacked: a second text starts without unpacking the archive again.

    They last as long as the server; the folders start with "eingabe-", so the next start removes them
    after a crash (engine.clean_work_dir). The digests stay in memory: a file that was changed on the
    disk is never read by the worker, the voice is unpacked from its checked archive instead.
    """
    KEEP = 2

    def __init__(self, work_dir):
        self.work_dir = work_dir
        self.known: OrderedDict[str, tuple[Path, dict[str, str], tuple]] = OrderedDict()

    @staticmethod
    def _stamp(archive):
        info = archive.stat()
        return info.st_size, info.st_mtime_ns, info.st_ino

    @staticmethod
    def _digests(folder):
        found = {}
        for path in sorted(folder.rglob("*")):
            if path.is_symlink():
                raise ValueError
            if path.is_file():
                with path.open("rb") as source:
                    found[path.relative_to(folder).as_posix()] = hashlib.file_digest(source, "sha256").hexdigest()
        return found

    def find(self, archive):
        """The folder of this voice, or None when it has to be unpacked."""
        self.sweep()
        folder, digests, stamp = self.known.get(str(archive), (None, None, None))
        if folder is None:
            return None
        try:
            if stamp == self._stamp(archive) and digests == self._digests(folder):
                self.known.move_to_end(str(archive))
                return folder
        except (OSError, ValueError):
            pass
        self.drop(str(archive))
        return None

    def keep(self, archive, folder):
        """Take over what a finished job unpacked."""
        if not (folder/"voice").is_dir():
            return
        self.drop(str(archive))
        target = Path(tempfile.mkdtemp(prefix="eingabe-stimme-", dir=self.work_dir))
        try:
            replace(folder/"voice", target/"voice")
            self.known[str(archive)] = (target/"voice", self._digests(target/"voice"), self._stamp(archive))
        except (OSError, ValueError):
            shutil.rmtree(target, ignore_errors=True)
        while len(self.known) > self.KEEP:
            self.drop(next(iter(self.known)))

    def drop(self, name):
        if name in self.known:
            shutil.rmtree(self.known.pop(name)[0].parent, ignore_errors=True)

    def sweep(self):
        """Voices whose archive is gone."""
        for name in [name for name in self.known if not Path(name).is_file()]:
            self.drop(name)

    def clear(self):
        for name in list(self.known):
            self.drop(name)


async def execute(request, action, files, data, count=0):
    studio = request.app.state.studio
    voices = getattr(studio, "voices", None) if action == "tts" else None
    ready = voices and await asyncio.to_thread(voices.find, files[0])
    if ready:
        data = json.dumps(json.loads(data) | {"unpacked": str(ready)}).encode()
    script = {"singing": "singer.py", "acestep": "song_worker.py"}.get(action, "audio_worker.py")
    here = Path(__file__)
    argv = [sys.executable, "-IB", str(here.with_name("worker_host.py")), str(here.with_name(script)),
            action, str(count), *map(str, files)]
    studio.settings.work_dir.mkdir(exist_ok=True, parents=True)
    limit = 3600 if action == "acestep" else 600
    # The worker unpacks its voice here. It goes with the job, however the worker ends.
    with tempfile.TemporaryDirectory(prefix="eingabe-", dir=studio.settings.work_dir) as folder:
        name = f"Audio worker {action} ({files[0].parent.name})"
        async with workers.running(studio, name, argv, Path(folder), heat=action == "acestep", cwd=folder) as proc:
            task = asyncio.create_task(proc.communicate(data))
            try:
                async with asyncio.timeout(limit):
                    while not task.done():
                        await asyncio.wait({task}, timeout=.4)
                        if not task.done() and await request.is_disconnected():
                            raise HTTPException(499)
            except TimeoutError as exc:
                log.warning("%s was stopped after %s seconds", name, limit)
                raise HTTPException(422, i18n.msg("audio.time")) from exc
            finally:
                if not task.done() and proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                await asyncio.gather(task, return_exceptions=True)
            result, _ = task.result()
            if proc.returncode:
                raise HTTPException(422, i18n.msg("audio.crashed"))
            if not result:
                raise ValueError
            if voices and not ready:
                await asyncio.to_thread(voices.keep, files[0], Path(folder))
            return result


def verify_files(files):
    """Enterprise: read the files again right before the worker gets them (`entry_verified` compares size and time)."""
    for path in files:
        enterprise.verify_component(path)


def clean_old_voices(manager):
    """Voices that builds before 3.0 unpacked into the model folder and left there when stopped."""
    for entry in manager.cat.entries:
        if entry.role != "tts" or entry.backend != "sherpa":
            continue
        try:
            for folder in manager.dirs.target(entry, entry.files[0]).parent.iterdir():
                if (re.fullmatch(r"tmp[a-z0-9_]{8}", folder.name) and folder.is_dir() and not folder.is_symlink()
                        and any(folder.rglob("tokens.txt"))):
                    shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            continue  # not installed, or the drive is not connected


def check_words(words, notes):
    """Lyrics for a spoken voice that is made to sing: one word per note, "-" holds the one before it."""
    if not any(notes) or len(words) not in (1, sum(map(bool, notes))):
        raise ValueError
    rest = True
    queue = iter(words if len(words) > 1 else words*len(notes))
    for note in notes:
        if note:
            word = next(queue)
            if word == "-" and rest or word != "-" and (len(word) > 40 or not any(ch.isalpha() for ch in word)):
                raise HTTPException(422, i18n.msg("audio.word", word=word[:40]))
        rest = not note


def register(app, studio):
    lock = asyncio.Lock()
    studio.voices = Voices(studio.settings.work_dir)

    async def turn(request):
        """Wait until no other audio job runs, but not for somebody who has left."""
        while True:
            try:
                return await asyncio.wait_for(lock.acquire(), .5)
            except TimeoutError:
                if await request.is_disconnected():
                    raise HTTPException(499) from None

    async def run(request, eid, data, count=0):
        await turn(request)
        report = Progress(studio, eid)
        try:
            if studio.update_locked():
                raise HTTPException(409, i18n.msg("creative.busy"))
            manager = studio.models
            entry = manager.cat.get(eid)
            if not entry or not manager.entry_verified(entry) or not manager.state.license_accepted(entry):
                raise HTTPException(409, i18n.msg("audio.install"))
            files = [manager.dirs.target(entry, part) for part in entry.files]
            if any(path.is_symlink() for path in files):
                raise HTTPException(409, i18n.msg("audio.install"))
            gate = await asyncio.to_thread(studio.betrieb.memory_gate, "entwurf", entry.memory_bytes, False)
            if gate:
                raise HTTPException(409, gate[1])
            report(0, 0)
            try:
                with manager.using(entry):  # its files cannot go to the Trash meanwhile
                    try:
                        await asyncio.to_thread(verify_files, files)
                    except PermissionError as exc:
                        raise HTTPException(409, str(exc)) from exc
                    result = await execute(request, "acestep" if entry.backend == "acestep" else entry.role, files, data, count)
                if entry.role == "music":
                    if not result.startswith(b"PK\x03\x04"):
                        raise ValueError
                    manager.record_probe(entry, "passed")
                    return Response(result, media_type="application/zip", headers={"Cache-Control": "no-store"})
                if entry.role in ("tts", "singing"):
                    if result[:4] != b"RIFF" or result[8:12] != b"WAVE":
                        raise ValueError
                    manager.record_probe(entry, "passed")
                    return Response(result, media_type="audio/wav", headers={"Cache-Control": "no-store"})
                parsed = json.loads(result)
                if entry.role == "asr":
                    parsed = {"text": await asyncio.to_thread(windows_text, parsed["parts"], data)}
                manager.record_probe(entry, "passed")
                return parsed
            except (ValueError, KeyError, OSError) as exc:
                log.warning("Audio job with %s failed: %s", eid, type(exc).__name__)
                raise HTTPException(422, i18n.msg("audio.failed")) from exc
        finally:
            report.close()
            lock.release()

    @app.post(PREFIX + "compose")
    async def compose(request: Request, body: Composition):
        entry = studio.models.cat.get(body.model)
        if (not entry or entry.retired or entry.backend != "acestep" or not entry.supports(studio.models.platform)
                or not studio.models.entry_verified(entry) or not studio.models.state.license_accepted(entry)):
            raise HTTPException(409, i18n.msg("audio.install"))
        if not body.caption.strip() or bool(body.lyrics.strip()) == (body.mode == "instrumental"):
            raise HTTPException(422, i18n.msg("audio.failed"))
        await studio.assistant.preload_ended()
        # Never hold the workbench only to wait for another audio job
        if (lock.locked() or studio.jobs.user_paused or studio.update_locked() or studio.betrieb.queue_gate()
                or not studio.workbench.try_acquire(Holder("text", entry.name))):
            raise HTTPException(409, i18n.msg("creative.busy"))
        try:
            await studio.llm.unload(reason="bild")
            await studio._free_small_models()
            payload = dict(body.model_dump(), digests=[p.sha256 for p in entry.files])
            return await run(request, entry.id, json.dumps(payload).encode())
        finally:
            studio.workbench.release()

    @app.post(PREFIX + "sing")
    async def sing(request: Request, body: Song):
        from .singer import Unsingable, score
        entry = studio.models.cat.get(body.model)
        hybrid = entry and entry.role == "tts" and entry.backend == "sherpa"
        if not entry or entry.retired or not (hybrid or entry.role == "singing" and entry.backend == "diffsinger"):
            raise HTTPException(422, i18n.msg("audio.install"))
        payload = body.model_dump()
        try:
            if any(n and n < 12 for n in body.notes):
                raise ValueError
            if body.ticks is not None and (len(body.ticks) != len(body.notes) or body.swing
                    or sum(body.ticks) > 512*48 or (not hybrid and min(body.ticks) < 24)):
                raise ValueError
            if hybrid:
                check_words(body.lyrics.split(), body.notes)
            else:
                score(payload)
        except Unsingable as exc:
            raise HTTPException(422, i18n.msg("audio.syllable", word=str(exc)[:40])) from exc
        except ValueError as exc:
            raise HTTPException(422, i18n.msg("audio.syllables")) from exc
        payload["digests"] = [part.sha256 for part in entry.files]
        await studio.assistant.preload_ended()
        # Never hold the workbench only to wait for another audio job
        if (lock.locked() or studio.jobs.user_paused or studio.update_locked() or studio.betrieb.queue_gate()
                or not studio.workbench.try_acquire(Holder("text", entry.name))):
            raise HTTPException(409, i18n.msg("creative.busy"))
        try:
            return await run(request, entry.id, json.dumps(payload).encode())
        finally:
            studio.workbench.release()

    @app.post(PREFIX + "music")
    async def music(request: Request, model: str = Query("spleeter-2stems", max_length=100)):
        entry = studio.models.cat.get(model)
        if not entry or entry.role != "music" or entry.backend != "sherpa":
            raise HTTPException(422, i18n.msg("audio.install"))
        data = await request.body()
        if not 44100 * 4 <= len(data) <= 300 * 44100 * 4 or len(data) % 4:
            raise HTTPException(422, i18n.msg("audio.failed"))
        return await run(request, model, data)

    @app.post(PREFIX + "tts")
    async def speech(request: Request, body: Speech):
        voice = studio.models.cat.get(body.voice)
        if not voice or voice.role != "tts" or voice.backend != "sherpa" or not body.text.strip():
            raise HTTPException(422, i18n.msg("audio.failed"))
        return await run(request, body.voice, body.model_dump_json().encode())

    @app.post(PREFIX + "transcribe")
    async def transcribe(request: Request, model: str = Query("whisper-tiny-onnx", max_length=100)):
        pcm, _ = read_wav(await request.body())
        entry = studio.models.cat.get(model)
        if not entry or entry.role != "asr" or entry.backend != "sherpa":
            raise HTTPException(422, i18n.msg("audio.install"))
        return await run(request, model, pcm)

    @app.post(PREFIX + "speakers")
    async def speakers(request: Request, count: int = Query(default=0, ge=0, le=12)):
        pcm, _ = read_wav(await request.body(), max_seconds=1800)
        return await run(request, "speaker-turns", pcm, count)
