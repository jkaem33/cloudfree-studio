"""The video area: clips from a text or a first picture, films from pictures, and the list of all videos.

A video is ordered, not waited for: the order is written down, waits for its turn and goes on while the person
is somewhere else or has closed the window. Two queues run side by side, because they do not get in each
other's way: clips need the image engine and all of the memory (`creative.produce`), films from pictures and
films cut in the timeline only the processor (`picture_film.make`, `cut_film.make`).

Long clips are made in parts of about two seconds, each from the last frame of the one before: a video model
needs the memory for all frames of a run at once, and two seconds are what the smallest computer it runs on
can hold. A finished part is kept (.0.part, .1.part, …) until the clip is done, so a clip that was stopped, or
that Studio was quit over, goes on after its last finished part.

Every video is a few files with one name in `media/videos`: the note (.json), the film, a small picture of it,
and what it was made from (of a cut film only until it is finished: the clips are large). Deleted ones wait in the
folder `trash` below it until the person empties that.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import logging
import re
import secrets
import shutil
import statistics
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from . import creative, cut_film, enterprise, film, i18n, image_tools, picture_film, platform_support, wan_clips
from .engine import EngineCancelled
from .i18n import msg
from .image_sdcpp import SdCppEngine
from .images import TRASH_NOTICE, parse_time
from .security import PATH_BODY_LIMITS
from .storage import file_time, filled, fitting, mend, name_damaged, now_iso, read_json, replace, write_json

log = logging.getLogger("studio.videos")
ENDPOINT = "/api/videos"
PICTURE_BYTES, MUSIC_BYTES, FILM_BYTES = 40 * 1024**2, 200 * 1024**2, 1024**3
CLIP_BYTES, DRAWN_BYTES, HEAD_BYTES = 250_000_000, 16 * 1024**2, 4 * 1024**2  # of a film to cut: one source, one caption, the rest
CUT_BYTES = cut_film.MAX_CLIPS * CLIP_BYTES + 1024**3
for _path, _bytes in ((ENDPOINT + "/picture", PICTURE_BYTES), (ENDPOINT + "/music", MUSIC_BYTES), (ENDPOINT + "/file", FILM_BYTES),
                      (ENDPOINT + "/cut", CUT_BYTES)):
    if not any(prefix == _path for prefix, _ in PATH_BODY_LIMITS):
        PATH_BODY_LIMITS.append((_path, _bytes))

WAITING, RUNNING, DONE, FAILED, STOPPED = "waiting", "running", "done", "failed", "stopped"
WORKING = (WAITING, RUNNING)
TITLE = 120  # characters of a name
NAME = 48  # of one that Studio gives: two lines under a picture (web/src/lib/videoDraft.ts)
_NUMBERS = ("width", "height", "duration", "parts", "frames", "length", "seed", "strength", "seconds", "each", "tried", "expected")
_NOTE = {
    **dict.fromkeys(("kind", "state", "title", "prompt", "created_at", "started_at", "finished_at", "deleted_at", "noticed_at", "kept_at", "model", "model_name",
                     "size", "suffix", "error", "why", "note", "follows", "joins"), str),
    **dict.fromkeys(_NUMBERS, (int, float)), "images": [str], "times": [(int, float)], "recipe": {},
}
_ID = re.compile(r"[0-9a-f]{16}")
_PICTURE = re.compile(r"upload:([0-9a-f]{16})|own:([0-9a-f]{16}):(\d{1,3})")
_FILMS = {".mp4": "video/mp4", ".webm": "video/webm"}
# Wanted seconds -> (parts, frames of a part). A model that takes a first picture goes on from its own last frame.
LENGTHS = {1: (1, 33), 2: (1, 49), 4: (2, 49), 6: (3, 49), 10: (5, 49)}
TEXT_LENGTHS = {1: (1, 17), 2: (1, 33), 3: (1, 49)}  # 16 frames a second
START_SIDE = 1600  # twice what a clip needs; a frame of a 4K film is too large for a request to the engine
STALE = timedelta(days=2)  # an older order does not start by itself any more
RETRY = (3, 10, 20, 40, 60)
FINISH = 4  # so many steps does it take to make the pictures of a part after its last step (measured: 45 s of 210)
REFUSALS = 6  # so often too little memory (about two minutes): the order ends, the next one gets its turn

VIDEO_PROMPT_SYSTEM = (
    "You turn a short idea for a video (often written in German) into one English prompt for the "
    "text-to-video model Wan 2.2. The clip is a single shot of a few seconds without cuts and without sound. "
    "Say what is in the picture, then what moves and how, then how the camera moves (for example a slow push in, "
    "a pan to the left, a static shot), then the light and the mood. One clear movement is enough. Write natural, "
    "flowing English sentences, about 50 to 90 words. Output only the prompt itself: no preface, no title, "
    "no explanation, no surrounding quotes."
)

i18n.register({
    "videos.gone": {"en": "This video is not here any more.", "de": "Dieses Video ist nicht mehr da."},
    "videos.no_model": {"en": "There is no video model yet. Get one on the Models page.",
                        "de": "Es ist noch kein Videomodell da. Lade eines auf der Seite „Modelle“."},
    "videos.no_start": {"en": "This model only understands text. Choose another one to begin with a picture.",
                        "de": "Dieses Modell versteht nur Text. Nimm ein anderes, um mit einem Bild anzufangen."},
    "videos.length": {"en": "This model cannot make a video of this length.", "de": "Dieses Modell kann keine Videos in dieser Länge machen."},
    "videos.picture_gone": {"en": "A picture for this video is not here any more.", "de": "Ein Bild für dieses Video ist nicht mehr da."},
    "videos.few_pictures": {"en": "Choose at least one picture.", "de": "Wähle mindestens ein Bild."},
    "videos.too_long": {"en": "A film can be at most 10 minutes long. Take fewer pictures or show each one shorter.",
                        "de": "Ein Film kann höchstens 10 Minuten lang sein. Nimm weniger Bilder oder zeig jedes kürzer."},
    "videos.music": {"en": "Studio cannot read this song. Use an MP3, M4A, WAV or OGG file.",
                     "de": "Diese Musik kann Studio nicht lesen. Nimm eine Datei in MP3, M4A, WAV oder OGG."},
    "videos.running": {"en": "This video is just being made. Stop it first.", "de": "Dieses Video entsteht gerade. Halte es zuerst an."},
    "videos.turn": {"en": "Waits until the current picture or answer is finished.",
                    "de": "Wartet, bis das laufende Bild oder die laufende Antwort fertig ist."},
    "videos.paused": {"en": "Waits: the queue for images is paused.", "de": "Wartet: Die Warteschlange für Bilder ist angehalten."},
    "videos.failed": {"en": "The video could not be made. Try again, or look under Settings, Check Studio.",
                      "de": "Das Video ließ sich nicht machen. Versuch es noch einmal oder sieh unter Einstellungen bei „Studio prüfen“ nach."},
    "videos.interrupted": {"en": "Studio ended while this video was being made.", "de": "Studio wurde beendet, während dieses Video entstand."},
    "videos.shorter": {"en": "Only {done} of {total} parts are finished: {reason}", "de": "Nur {done} von {total} Teilen sind fertig: {reason}"},
    "videos.taken": {"en": "This video is already being made in another order.", "de": "Dieses Video entsteht schon in einem anderen Auftrag."},
    "videos.goes_on": {"en": "{done} of {total} parts are finished. “Try again” goes on from there.",
                       "de": "{done} von {total} Teilen sind fertig. „Noch einmal versuchen“ macht dort weiter."},
    "videos.disk": {"en": "The video could not be saved. Check the free space.", "de": "Das Video ließ sich nicht speichern. Prüf den freien Speicherplatz."},
    "videos.in_use": {"en": "The video could not be moved. If it is still open somewhere, close it and try again.",
                      "de": "Das Video ließ sich nicht verschieben. Falls es noch irgendwo offen ist, schließ es und versuch es noch einmal."},
    "videos.from_pictures": {"en": "Film from pictures", "de": "Film aus Bildern"},
    "videos.cut": {"en": "My film", "de": "Mein Film"},
    "videos.cut_gone": {"en": "The clips of this film are not here any more. Make it again in the timeline.",
                        "de": "Die Clips dieses Films sind nicht mehr da. Mach ihn im Schnitt noch einmal."},
    "videos.cut_broken": {"en": "The film could not be ordered. Try it once more.",
                          "de": "Der Film ließ sich nicht in Auftrag geben. Versuch es noch einmal."},
    "videos.joined": {"en": "{title} · in one piece", "de": "{title} · am Stück"},
    "videos.alone": {"en": "The video this one goes on from is not here any more.",
                     "de": "Das Video, das hier weitergeht, ist nicht mehr da."},
    "videos.idea_failed": {"en": "The idea could not be worked out. Try again.", "de": "Die Idee ließ sich nicht ausarbeiten. Versuch es noch einmal."},
    "videos.idea_empty": {"en": "Write a few words first.", "de": "Schreib zuerst ein paar Wörter."},
})


class ClipIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=3000)
    title: str = Field(default="", max_length=200)  # what the person called it or wrote first; without it the words of the prompt count
    model: str | None = Field(default=None, max_length=61)
    size: Literal["832x512", "512x832", "512x512", "640x384", "384x640"] = "832x512"
    length: int = Field(default=2, ge=1, le=10)
    seed: int | None = Field(default=None, ge=0, le=4294967295)
    strength: float = Field(default=0.65, ge=0.1, le=0.9)
    # The first picture: uploaded (its token), a picture of the gallery, the last frame of a video, or what another video began with
    picture: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    image_id: str | None = Field(default=None, max_length=200)
    from_video: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    start_of: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")


class FilmIn(BaseModel):
    # ids of the gallery, "upload:<token>", or "own:<video>:<number>" for an uploaded picture of an earlier film
    images: list[str] = Field(min_length=1, max_length=picture_film.MAX_PICTURES)
    size: Literal["1920x1080", "1080x1920", "1080x1080"] = "1920x1080"
    seconds: float = Field(default=4, ge=1.5, le=30)
    motion: bool = True
    fade: bool = True
    title: str = Field(default="", max_length=TITLE)
    music: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    music_of: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")  # the song of an earlier film


class CutIn(BaseModel):
    """What stands before the files of a film to cut: the clips, then the drawn captions, each with its number of bytes."""
    title: str = Field(default="", max_length=200)
    sources: list[int] = Field(min_length=1, max_length=cut_film.MAX_CLIPS)
    drawn: list[int] = Field(default=[], max_length=cut_film.MAX_CAPTIONS)
    cut: cut_film.Cut


class VideoPatch(BaseModel):
    title: str | None = Field(default=None, max_length=TITLE)
    favorite: bool | None = None


class IdeaIn(BaseModel):
    text: str = Field(max_length=3000)


class Stopped(Exception):
    pass


Pace = tuple[float | None, float | None]


def _stored(note: Path) -> dict[str, Any] | None:
    """The note of a video, or None if it is damaged."""
    return _sound(note.stem, read_json(note))


def _sound(video_id: str, data: Any) -> dict[str, Any] | None:
    """What a note may hold. A restored backup can bring any other kind of value."""
    row = fitting(data, _NOTE)
    if not _ID.fullmatch(video_id) or row is None or row.get("state") not in (WAITING, RUNNING, DONE, FAILED, STOPPED) \
            or row.get("kind") != "file" and (row.get("kind") not in ("clip", "film") or not re.fullmatch(r"\d{2,4}x\d{2,4}", row.get("size") or "")):
        return None
    for key in _NUMBERS:
        if not 0 <= (row.get(key) or 0) <= 2**32:
            del row[key]
    if "images" in row:  # its own pictures have a number, any other name is one of the gallery
        row["images"] = [i for i in row["images"] or () if not i.startswith("own:") or re.fullmatch(r"own:\.\d{1,3}\.picture", i)]
    if row["kind"] == "clip":
        row.update(parts=row.get("parts") or 1, frames=row.get("frames") or 49)
    return filled(row, {"title": "", "prompt": "", "created_at": ""})


def _whole(row: dict[str, Any]) -> bool:
    """A finished video with all that was ordered: one that ended early has a note that says so. Where the place for it is
    missing, the file was damaged and nobody knows."""
    return row["state"] == DONE and row.get("note", "") is None


def first_words(text: str, most: int = NAME) -> str:
    """A title from the description: its first few words."""
    line = " ".join(text.split())
    if len(line) <= most:
        return line.rstrip(".,;: ")
    return line[:most].rsplit(" ", 1)[0].rstrip(".,;: ") + " …"


def joined_name(title: str) -> str:
    """What a clip and the ones it goes on from are called as one film. One that was joined before keeps its name."""
    if title.endswith(tuple(msg("videos.joined", lang, title="") for lang in i18n.SUPPORTED)):
        return title
    # what tells one part from the other stays, the name in front of it gets shorter
    name, parts = re.fullmatch(r"(.*?)((?: · [^·]{1,14})*)", title, re.S).groups()
    return msg("videos.joined", title=first_words(name, NAME - len(parts + msg("videos.joined", title="")) - 1) + parts)


class Body:
    """The body of a request, piece by piece: a head, then files of known sizes."""

    def __init__(self, request: Request) -> None:
        self.stream, self.left = request.stream(), b""

    async def read(self, most: int) -> bytes:
        while not self.left:
            piece = await anext(self.stream, None)
            if piece is None:
                raise ValueError("the body ended early")
            self.left = piece
        piece, self.left = self.left[:most], self.left[most:]
        return piece

    async def exactly(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            data += await self.read(size - len(data))
        return data

    async def save(self, path: Path, size: int) -> None:
        with path.open("xb") as file:
            while size:
                piece = await self.read(size)
                await asyncio.to_thread(file.write, piece)
                size -= len(piece)


class Report(creative.Progress):
    """Passes the progress of a part on to the order it belongs to."""

    def __init__(self, videos: Videos, row: dict[str, Any], part: int, weights: list[float]) -> None:
        super().__init__(videos.studio, row["title"])
        self.videos, self.row, self.part, self.weights = videos, row, part, weights

    def __call__(self, done=None, total=None, **more):
        super().__call__(done, total, **more)
        if "estimate" in more:
            self.row["expected"] = more["estimate"] * len(self.weights)
        if done is not None and total:
            self.row.pop("hold", None)  # not before: a new try can end in the same reason at once
            share = sum(self.weights[:self.part]) + self.weights[self.part] * min(1, done / (total + FINISH))
            self.videos.progress(self.row, share / sum(self.weights))


class Videos:
    def __init__(self, studio: Any) -> None:
        self.studio = studio
        self.settings = studio.settings
        self.root: Path = self.settings.media_path("videos")
        self.trash = self.root / "trash"
        self.rows: dict[str, dict[str, Any]] = {}
        self.wake = {"clip": asyncio.Event(), "film": asyncio.Event()}
        self.cancel: dict[str, asyncio.Event] = {}
        self.told: dict[str, float] = {}
        self.looked = 0
        self.load()

    # ---- what is stored ---------------------------------------------------------------------------
    def load(self) -> None:
        if self.root.is_symlink() or not self.root.is_dir():
            return
        # The main folder last: a video that a backup brought back while it was in the trash is there again
        for folder in (self.trash, self.root):
            for note in folder.glob("*.json") if folder.is_dir() and not folder.is_symlink() else ():
                row = _stored(note) or self._mended(note)
                if row is None:
                    name_damaged(log, note)
                    continue
                row["id"] = note.stem
                row["deleted_at"] = (row.get("deleted_at") or now_iso()) if folder == self.trash else None  # where it lies counts
                if row.get("state") == DONE and not self.film(row):
                    row.update(state=FAILED, error=msg("videos.gone"))
                elif row.get("state") in WORKING:
                    self._after_restart(row)
                self.rows[note.stem] = row
        self._tidy()

    def _mended(self, note: Path) -> dict[str, Any] | None:
        """A damaged note must not hide the film beside it: what cannot be read of it is missing from then on. Without a film
        it was an order; its note stays as it is, with a copy among the damaged files."""
        movie = next((path for suffix in _FILMS if (path := note.with_suffix(suffix)).is_file()), None)

        def whole(part: Any) -> dict[str, Any] | None:
            if movie is None:
                return None
            row = {"kind": "file", "title": "Video", "created_at": file_time(movie), **(part if isinstance(part, dict) else {}),
                   "state": DONE, "suffix": movie.suffix}
            if not row.get("duration"):
                with contextlib.suppress(film.MediaError, ValueError, OSError):
                    row.update(picture_film.facts(movie))
            return row if _sound(note.stem, row) else {**row, "kind": "file"}

        try:
            return _sound(note.stem, mend(note, lambda part: _sound(note.stem, part) is not None, self.settings.broken_dir, whole))
        except OSError:
            return None

    def _tidy(self) -> None:
        """Pictures and songs that were sent more than a day ago: an order has its own copy. And the parts of whole clips."""
        for left in self.root.glob("*.upload"):
            with contextlib.suppress(OSError):
                if time.time() - left.stat().st_mtime > 86400:
                    left.unlink()
        for ident in {left.name.partition(".")[0] for left in self.root.glob("*.part")}:
            if (row := self.rows.get(ident)) and row["kind"] == "clip" and _whole(row):
                self._drop_parts(row)

    def _after_restart(self, row: dict[str, Any]) -> None:
        """What was waiting goes on. What brought Studio down twice does not, and neither does an old order."""
        tried = int(row.get("tried") or 0)
        try:
            old = datetime.now().astimezone() - datetime.fromisoformat(str(row["created_at"])) > STALE
        except (KeyError, ValueError, TypeError):
            old = True
        if old or row["state"] == RUNNING and tried >= 2:
            row.update(state=STOPPED, error=msg("videos.interrupted"))
        else:
            row["state"] = WAITING
        row.update(percent=None, started_at=None)

    def folder(self, row: dict[str, Any]) -> Path:
        return self.trash if row.get("deleted_at") else self.root

    def path(self, row: dict[str, Any], suffix: str) -> Path:
        return self.folder(row) / (row["id"] + suffix)

    def film(self, row: dict[str, Any]) -> Path | None:
        suffix = row.get("suffix")
        path = self.path(row, suffix) if suffix in _FILMS else None
        return path if path and path.is_file() and not path.is_symlink() else None

    def finished(self) -> list[tuple[dict[str, Any], Path]]:
        """The videos a person can watch, each with its film."""
        rows = [dict(row) for row in self.rows.values() if row.get("state") == DONE and not row.get("deleted_at")]
        return [(row, path) for row in rows if (path := self.film(row))]

    def save(self, row: dict[str, Any], tell: bool = True) -> None:
        self.folder(row).mkdir(parents=True, exist_ok=True)
        stored = {k: v for k, v in row.items() if k not in ("id", "percent", "percent_at", "hold", "part", "refused")}
        write_json(self.path(row, ".json"), stored)
        if tell:
            self.tell(row)

    def tell(self, row: dict[str, Any]) -> None:
        self.studio.bus.publish("video", self.view(row))

    def progress(self, row: dict[str, Any], share: float) -> None:
        percent = max(row.get("percent") or 0, min(99, int(share * 100)))  # a slower part never takes back what was shown
        if percent != row.get("percent"):
            row["percent_at"] = now_iso()
        elif time.monotonic() - self.told.get(row["id"], 0) < 5:
            return
        row["percent"], self.told[row["id"]] = percent, time.monotonic()
        self.tell(row)

    def view(self, row: dict[str, Any]) -> dict[str, Any]:
        path = self.film(row)
        base = f"{ENDPOINT}/{row['id']}"
        poster = path is not None and self.path(row, ".jpg").is_file()
        entry = self.studio.models.cat.get(row.get("model") or "")
        parts = len(self._parts(row)) if row["state"] not in WORKING else 0
        goes_on = msg("videos.goes_on", done=parts, total=row["parts"]) if parts and row["state"] != DONE else None
        # An answer and an event can overtake each other on their way: the page keeps the later look at a video
        self.looked = max(self.looked + 1, time.time_ns() // 1000)
        return {
            "id": row["id"], "rev": self.looked, "state": row["state"], "kind": row["kind"], "title": row.get("title") or "", "prompt": row.get("prompt") or "",
            "created_at": row.get("created_at"), "started_at": row.get("started_at"), "finished_at": row.get("finished_at"),
            "model": row.get("model"), "model_name": row.get("model_name"), "size": row.get("size") or "",
            "width": row.get("width") or 0, "height": row.get("height") or 0, "duration": row.get("duration") or 0,
            "parts": row.get("parts") or 1, "seed": row.get("seed"), "seconds": row.get("seconds"),
            "strength": None if entry and entry.backend == "sdcpp" else row.get("strength"),  # it had no effect there
            "percent": row.get("percent"), "percent_at": row.get("percent_at") if row.get("percent") is not None else None,
            "expected": self.expected(row), "hold": row.get("hold"),
            "stopping": row["state"] == RUNNING and row["id"] in self.cancel and self.cancel[row["id"]].is_set(),
            "cut": bool(row.get("cut")), "follows": row.get("follows"), "joins": row.get("joins"),
            "error": " ".join(filter(None, (row.get("error"), goes_on))) or None, "why": row.get("why"), "note": row.get("note"),
            "unfinished": bool(parts) and row["state"] == DONE, "favorite": bool(row.get("favorite")), "deleted_at": row.get("deleted_at"),
            "url": base + "/file" if path else None, "poster": base + "/poster" if poster else None,
            "type": _FILMS.get(row.get("suffix") or "") if path else None, "start": bool(row.get("start")),
            "pictures": len(row.get("images") or ()), "length": row.get("length"), "bytes": path.stat().st_size if path else None,
            "start_url": base + "/start" if row.get("start") else None,
            "film": self.recipe(row, base) if row["kind"] == "film" and row["state"] not in WORKING else None,
        }

    def recipe(self, row: dict[str, Any], base: str) -> dict[str, Any]:
        """What a film was made from, to change it and make it again. Pictures that are gone are left out."""
        images = []
        for image in row.get("images") or ():
            if image.startswith("own:"):
                number = image.split(".")[1]
                images.append({"id": f"own:{row['id']}:{number}", "url": f"{base}/picture/{number}"})
            elif meta := self.studio.images.get(image):
                images.append({"id": image, "url": meta.get("thumb_url") or meta.get("url")})
        return {"images": images, "seconds": row.get("each"), "motion": bool(row.get("motion")), "fade": bool(row.get("fade")), "music": bool(row.get("music"))}

    def part(self, video_id: str, suffix: str) -> Path:
        """A picture or the song a video was made from."""
        path = self.path(self.get(video_id), suffix)
        if not path.is_file() or path.is_symlink():
            raise HTTPException(404, msg("videos.picture_gone"))
        return path

    def expected(self, row: dict[str, Any]) -> int | None:
        """How long it takes: what the videos made here before took, or else what the engine says."""
        if row["state"] not in WORKING:
            return None
        if row["kind"] == "clip":
            measured = clip_seconds(self.pace(row.get("model"), row.get("strength")), row["parts"], row.get("frames", 49), bool(row.get("start")),
                                    row.get("strength"))
            measured = measured and measured * area(row)
        else:
            done = sorted((r for r in self.rows.values() if r["state"] == DONE and r["kind"] == row["kind"] and bool(r.get("cut")) == bool(row.get("cut"))
                           and r.get("seconds") and r.get("duration")),
                          key=lambda r: str(r.get("finished_at")))
            measured = statistics.median(r["seconds"] / r["duration"] for r in done[-5:]) * (row.get("duration") or 0) if done else None
        return round(measured or row.get("expected") or 0) or None

    def pace(self, model: str | None, strength: float | None) -> Pace:
        """What a part of a clip took here lately, in seconds for each pixel and frame: one from the words alone, and one that
        begins with a picture. With Draw Things such a part begins half finished (`strength`) and says nothing about the other kind."""
        words: list[float] = []
        picture: list[float] = []
        for row in sorted((r for r in self.rows.values() if r["state"] == DONE and r["kind"] == "clip" and r.get("model") == model),
                          key=lambda r: str(r.get("finished_at"))):
            times = row.get("times")
            if not times:  # from 4.0.1 and earlier: only the sum is known
                if not row.get("seconds") or row.get("note") or row.get("parts", 1) > 1 and strength is not None and not row.get("start"):
                    continue
                times = [row["seconds"] / max(1, row.get("parts", 1))]
            for part, seconds in enumerate(times):
                (picture if part or row.get("start") or strength is None else words).append(seconds / (area(row) * row.get("frames", 49)))
        both = statistics.median(picture[-5:]) if picture else None
        return (statistics.median(words[-5:]) if words else both if strength is None else None), both

    def get(self, video_id: str) -> dict[str, Any]:
        row = self.rows.get(video_id)
        if row is None:
            raise HTTPException(404, msg("videos.gone"))
        return row

    def working(self) -> bool:
        return any(r["state"] == RUNNING for r in self.rows.values())

    def _cut_off(self) -> list[dict[str, Any]]:
        """What would be cut off now: a clip, also between two of its parts, and a film. A clip that waits there has kept them."""
        return [r for r in self.rows.values() if r["state"] == RUNNING and not r.get("hold")]

    def job(self) -> dict[str, Any] | None:
        row = next(iter(self._cut_off()), None)
        return row and {"name": row.get("title") or "", "done": row.get("percent") or 0, "total": 100}

    def unfinished(self) -> list[tuple[str, int, int]]:
        """The same for the question before Studio closes: title, finished parts, all parts."""
        return [(row.get("title") or "", len(self._parts(row)), row.get("parts") or 1) for row in self._cut_off()]

    # ---- orders -----------------------------------------------------------------------------------
    async def models(self) -> list[dict[str, Any]]:
        """The video models that can start now, the best known first."""
        found = []
        if not enterprise.tool_allowed("video"):
            return found
        for item in await self.studio.render_options():
            if item.kind != "video":
                continue
            manager = self.studio.models
            entry = manager.cat.get("wan-2.2-ti2v-5b" if item.name == "Wan-2.2-TI2V-5B-Q8P" else item.name)
            if not entry:
                continue  # a row written by hand asks for its license with every clip: that is the workspace
            text_only = bool(getattr(item, "text_only", False)) or item.name == "wan-2.1-t2v-1.3b"
            # Draw Things takes the first picture as a template for all frames, not as the first of them
            template = not text_only and entry.backend == "drawthings"
            found.append({"id": item.name, "name": entry.name, "text_only": text_only, "template": template,
                          "lengths": list(TEXT_LENGTHS if text_only else LENGTHS), "item": item, "variant": entry.variant})
        for model in found:  # two builds of one model
            if model["variant"] and sum(m["name"] == model["name"] for m in found) > 1:
                model["label"] = f"{model['name']} · {model['variant']}"
        for model in found:
            model["name"] = model.pop("label", model["name"])
            del model["variant"]
        return sorted(found, key=lambda m: m["text_only"])

    def paces(self, model: dict[str, Any]) -> dict[str, dict[int, float]]:
        """How long each length takes with this model, in seconds for each pixel of the format. Without a clip to go by: left out."""
        strength = .65 if model["template"] else None
        pace, lengths = self.pace(model["id"], strength), TEXT_LENGTHS if model["text_only"] else LENGTHS
        return {kind: {length: seconds for length, (parts, frames) in lengths.items()
                       if (seconds := clip_seconds(pace, parts, frames, kind == "picture", strength))} for kind in ("words", "picture")}

    def guide(self) -> dict[str, dict[int, float]]:
        """The same from the catalog, for each video model and before its first clip: rough, nobody measured it on this computer.
        Draw Things gives no such times."""
        backend = self.studio.engine
        if not isinstance(backend, SdCppEngine):
            return {}
        return {e.id: {length: parts * backend.clip_seconds(e, 1, 1, frames)
                       for length, (parts, frames) in (TEXT_LENGTHS if e.sdcpp["video"]["text_only"] else LENGTHS).items()}
                for e in self.studio.models.cat.entries if e.role == "video" and e.backend == "sdcpp" and not e.retired}

    def upload(self, token: str) -> Path:
        path = self.root / f"{token}.upload"
        if not path.is_file() or path.is_symlink():
            raise HTTPException(404, msg("videos.picture_gone"))
        return path

    def gallery(self, image_id: str) -> Path:
        meta = self.studio.images.get(image_id)
        path = self.studio.images.media_path(meta["file"]) if meta else None
        if not path or not path.is_file():
            raise HTTPException(404, msg("videos.picture_gone"))
        return path

    def _new(self, kind: str, title: str, **more: Any) -> dict[str, Any]:
        row = {"id": secrets.token_hex(8), "kind": kind, "state": WAITING, "title": title, "created_at": now_iso(), "favorite": False, **more}
        self.root.mkdir(parents=True, exist_ok=True)
        return row

    async def order_clip(self, body: ClipIn) -> dict[str, Any]:
        models = await self.models()
        model = next((m for m in models if m["id"] == body.model), None) if body.model else next(iter(models), None)
        if model is None:
            raise HTTPException(409, msg("videos.no_model"))
        if not body.prompt.strip():
            raise HTTPException(422, msg("videos.idea_empty"))
        begins = body.picture or body.image_id or body.from_video or body.start_of
        if begins and model["text_only"]:
            raise HTTPException(422, msg("videos.no_start"))
        if body.length not in model["lengths"]:
            raise HTTPException(422, msg("videos.length"))
        parts, frames = (TEXT_LENGTHS if model["text_only"] else LENGTHS)[body.length]
        row = self._new("clip", first_words(body.title, TITLE) or first_words(body.prompt), prompt=body.prompt.strip(), model=model["id"], model_name=model["name"],
                        size=body.size, length=body.length, parts=parts, frames=frames,
                        strength=body.strength if model["template"] else None,
                        seed=body.seed if body.seed is not None else secrets.randbelow(2**32 - 100))

        if body.from_video:
            row["follows"] = body.from_video

        def begin() -> None:
            earlier = self.get(body.from_video) if body.from_video else None
            source = (self.upload(body.picture) if body.picture else self.gallery(body.image_id) if body.image_id
                      else self.part(body.start_of or "", ".start.png") if earlier is None else self.film(earlier))
            if source is None:
                raise HTTPException(404, msg("videos.gone"))
            if earlier is None:
                image = image_tools.read_photo(source, 2048)
            elif self._crossed(earlier):
                image = wan_clips.last_frame(source)
            else:
                image = picture_film.last_frame(source, engine=earlier["kind"] == "clip")
            image.thumbnail((START_SIDE, START_SIDE))
            image.save(self.path(row, ".start.png"))
        if begins:
            await asyncio.to_thread(self._readable, begin)
            row["start"] = True
        return self._add(row)

    def _crossed(self, row: dict[str, Any]) -> bool:
        """A clip of Draw Things from before `wan_clips`: its pixels are still exchanged on the disk."""
        entry = self.studio.models.cat.get(row.get("model") or "")
        return row["kind"] == "clip" and not row.get("pixels_right") and (
            row.get("model") == "Wan-2.2-TI2V-5B-Q8P" or bool(entry) and entry.raw.get("workspace_profile") == "wan22-ti2v")

    def _readable(self, task: Any) -> Any:
        try:
            return task()
        except (image_tools.BildwerkError, film.MediaError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            log.warning("A video could not be prepared: %s", type(exc).__name__)
            raise HTTPException(507, msg("videos.disk")) from exc

    async def order_film(self, body: FilmIn) -> dict[str, Any]:
        if not body.images:
            raise HTTPException(422, msg("videos.few_pictures"))
        duration = picture_film.length(len(body.images), body.seconds, body.fade)
        if duration > film.MAX_SECONDS:
            raise HTTPException(422, msg("videos.too_long"))
        row = self._new("film", body.title.strip() or msg("videos.from_pictures"), size=body.size, each=body.seconds, motion=body.motion,
                        fade=body.fade, images=[], duration=round(duration, 1))

        def collect() -> None:
            uploads = {}
            for image in body.images:
                if image.startswith(("upload:", "own:")):
                    if image not in uploads:
                        known = _PICTURE.fullmatch(image)
                        if not known:
                            raise HTTPException(404, msg("videos.picture_gone"))
                        source = self.upload(known[1]) if known[1] else self.part(known[2], f".{known[3]}.picture")
                        uploads[image] = f".{len(uploads)}.picture"
                        shutil.copyfile(source, self.path(row, uploads[image]))
                    row["images"].append("own:" + uploads[image])
                else:
                    self.gallery(image)
                    row["images"].append(image)
            if body.music or body.music_of:
                shutil.copyfile(self.upload(body.music) if body.music else self.part(body.music_of or "", ".music"), self.path(row, ".music"))
                row["music"] = True
        try:
            await asyncio.to_thread(self._readable, collect)
        except HTTPException:
            self._sweep(row)
            raise
        return self._add(row)

    async def order_cut(self, request: Request) -> dict[str, Any]:
        """A film of the timeline: how it is cut, then its clips and drawn captions as they are."""
        body, row = Body(request), None
        try:
            size = int.from_bytes(await body.exactly(4), "little")
            if not 0 < size <= HEAD_BYTES:
                raise ValueError("no head")
            order = CutIn.model_validate(json.loads(await body.exactly(size)))
            files = [(f".{n}.source", bytes_, CLIP_BYTES) for n, bytes_ in enumerate(order.sources)]
            files += [(f".{n}.caption", bytes_, DRAWN_BYTES) for n, bytes_ in enumerate(order.drawn)]
            if any(not 0 < bytes_ <= most for _, bytes_, most in files) or len(order.drawn) != len(order.cut.captions) \
                    or any(edit.source >= len(order.sources) for edit in order.cut.edits):
                raise ValueError("files are missing")
            row = self._cut(order.title, order.cut)
            for suffix, bytes_, _ in files:
                await body.save(self.path(row, suffix), bytes_)
            return self._add(row)
        except BaseException as exc:
            if row:
                self._sweep(row)
            if isinstance(exc, ValueError):  # also a head that is no JSON or asks for too much
                log.warning("A film to cut was refused: %s", type(exc).__name__)
                raise HTTPException(422, msg("videos.cut_broken")) from exc
            if isinstance(exc, OSError):
                raise HTTPException(507, msg("videos.disk")) from exc
            raise

    def _cut(self, title: str, cut: cut_film.Cut) -> dict[str, Any]:
        return self._new("film", title.strip()[:TITLE] or msg("videos.cut"), size=f"{cut.width}x{cut.height}", cut=True,
                         duration=round(cut.duration, 1), recipe=cut.model_dump())

    async def join(self, video_id: str) -> dict[str, Any]:
        """A clip and the ones it goes on from, as one film."""
        chain = [self.get(video_id)]
        while (before := self.rows.get(chain[0].get("follows") or "")) and before not in chain and len(chain) < cut_film.MAX_CLIPS \
                and before["state"] == DONE and not before.get("deleted_at") and self.film(before):
            chain.insert(0, before)
        sources = [self.film(row) for row in chain]
        if len(chain) < 2 or None in sources:
            raise HTTPException(409, msg("videos.alone"))
        edits, at = [], 0.
        for number, (row, source) in enumerate(zip(chain, sources, strict=True)):
            # the first picture is the last one of the clip before, seen already
            start = await asyncio.to_thread(picture_film.step, source) if number else 0.
            length = max(row.get("duration") or 0, start + .05)
            edits.append(cut_film.Edit(source=number, video=True, start=start, end=length, at=at))
            at += length - start
        if at > film.MAX_SECONDS:
            raise HTTPException(422, msg("videos.too_long"))
        width, height = ((chain[0].get(side) or 512) // 2 * 2 for side in ("width", "height"))
        joined = self._cut(joined_name(chain[0]["title"]), cut_film.Cut(width=width, height=height, duration=at, edits=edits))
        joined["joins"] = video_id

        def collect() -> None:
            for number, source in enumerate(sources):
                shutil.copyfile(source, self.path(joined, f".{number}.source"))
        try:
            await asyncio.to_thread(self._readable, collect)
        except HTTPException:
            self._sweep(joined)
            raise
        return self._add(joined)

    def _add(self, row: dict[str, Any]) -> dict[str, Any]:
        try:
            self.save(row, tell=False)
        except OSError as exc:
            self._sweep(row)
            raise HTTPException(507, msg("videos.disk")) from exc
        self.rows[row["id"]] = row
        self.tell(row)
        self.wake[row["kind"]].set()
        return self.view(row)

    def _sweep(self, row: dict[str, Any]) -> None:
        """An order that did not come about leaves nothing behind."""
        for path in self.root.glob(row["id"] + ".*"):
            path.unlink(missing_ok=True)

    async def again(self, video_id: str, finish: bool = False) -> dict[str, Any]:
        """The same once more, a clip with another chance (seed). An order that failed or was stopped gives up its place and its
        finished parts. So does a clip that ended early, if the person wants the missing ones (`finish`); its film stays."""
        old = self.get(video_id)
        if old["kind"] == "file" or old["state"] in WORKING or old.get("deleted_at"):
            raise HTTPException(409, msg("videos.running"))
        if old["kind"] == "clip" and not any(m["id"] == old.get("model") for m in await self.models()):
            raise HTTPException(409, msg("videos.no_model"))
        if old.get("cut"):  # its clips can be gigabytes: the same order gets another turn, not a copy of it
            if old["state"] == DONE:
                raise HTTPException(409, msg("videos.cut_gone"))
            old.update(state=WAITING, error=None, why=None, hold=None, tried=0, created_at=now_iso())
            self.save(old)
            self.wake["film"].set()
            return self.view(old)
        kept = ("prompt", "model", "model_name", "size", "length", "parts", "frames", "strength", "start", "each", "motion", "fade", "images", "music", "follows")
        goes_on = old["state"] != DONE or finish
        if goes_on:
            kept += ("times", "pixels_right")
        row = self._new(old["kind"], old["title"], **{k: old[k] for k in kept if k in old})
        if old["kind"] == "clip":
            row["seed"] = old["seed"] if goes_on and old.get("seed") is not None else secrets.randbelow(2**32 - 100)
        else:
            row["duration"] = old.get("duration")

        def copy() -> None:
            for path in self.folder(old).glob(old["id"] + ".*"):
                suffix = path.name.removeprefix(old["id"])
                if suffix == ".start.png" or suffix.endswith((".picture", ".music")):
                    shutil.copyfile(path, self.path(row, suffix))
        try:
            await asyncio.to_thread(self._readable, copy)
        except HTTPException:
            self._sweep(row)
            raise
        # the same order from another window may have come first: its parts are gone, and they are made there
        if self.rows.get(video_id) is not old or finish and not self._parts(old):
            self._sweep(row)
            raise HTTPException(409, msg("videos.taken"))
        view = self._add(row)
        if goes_on:  # moved, not copied: that needs no space. Without a part the clip begins there
            with contextlib.suppress(OSError):
                for number, part in enumerate(self._parts(old)):
                    replace(part, self.path(row, f".{number}.part"))
        if old["state"] in (FAILED, STOPPED):
            self._sweep(old)
            self._forget(old)
        elif finish:
            self.tell(old)  # every window: nothing is missing here any more
        return view

    def _forget(self, row: dict[str, Any]) -> None:
        self.rows.pop(row["id"], None)
        self.studio.bus.publish("video", {"id": row["id"], "gone": True})

    def stop(self, video_id: str) -> dict[str, Any]:
        row = self.get(video_id)
        if row["state"] == WAITING:
            row.update(state=STOPPED, hold=None)
            self.save(row)
        elif row["state"] == RUNNING and video_id in self.cancel:
            self.cancel[video_id].set()
            self.tell(row)
        return self.view(row)

    def change(self, video_id: str, body: VideoPatch) -> dict[str, Any]:
        row = self.get(video_id)
        if body.title is not None and body.title.strip():
            row["title"] = body.title.strip()
        if body.favorite is not None:
            row["favorite"] = body.favorite
        self.save(row)
        return self.view(row)

    def _carry(self, row: dict[str, Any], source: Path, target: Path) -> None:
        """All files of a video into another folder, or none: Windows does not let go of a file that is open."""
        moved: list[Path] = []
        try:
            target.mkdir(parents=True, exist_ok=True)
            # the note last: until then a restart finds the video where it was
            for path in sorted(source.glob(row["id"] + ".*"), key=lambda p: p.suffix == ".json"):
                replace(path, target / path.name)
                moved.append(path)
        except OSError as exc:
            for path in moved:
                with contextlib.suppress(OSError):
                    replace(target / path.name, path)
            raise HTTPException(409, msg("videos.in_use")) from exc

    def _move(self, row: dict[str, Any], deleted_at: str | None) -> None:
        self._carry(row, self.folder(row), self.trash if deleted_at else self.root)
        row["deleted_at"] = deleted_at
        try:
            self.save(row, tell=False)
        except OSError:  # a full disk is no reason to keep a video; `load` goes by the folder
            log.exception("The note of a video could not be written")

    def remove(self, video_id: str, forever: bool) -> None:
        row = self.get(video_id)
        if row["state"] == RUNNING:
            raise HTTPException(409, msg("videos.running"))
        if not forever:
            if row["state"] == WAITING:
                row["state"] = STOPPED
            self._move(row, now_iso())
            self.studio.bus.publish("video", {"id": video_id, "gone": True})
            return
        # Out of Studio, into the Trash of the computer: all files of the video in one folder with its name
        name = re.sub(r"[^\w -]+", "", row.get("title") or "").strip()[:60] or "Video"
        # Beside the videos and not in a temporary folder: without a Trash on this drive it stays here, in `.trash`
        bundle, home = self.root / f"{name} {video_id[:4]}", self.folder(row)
        try:
            self._carry(row, home, bundle)
            try:
                platform_support.move_to_trash(bundle)
            except OSError as exc:
                self._carry(row, bundle, home)
                raise HTTPException(409, msg("videos.in_use")) from exc
        finally:
            with contextlib.suppress(OSError):  # it is gone, or empty again
                bundle.rmdir()
        self._forget(row)

    def restore(self, video_id: str) -> dict[str, Any]:
        row = self.get(video_id)
        if row.get("deleted_at"):
            row.pop("kept_at", None)
            row.pop("noticed_at", None)
            self._move(row, None)
            self.tell(row)
        return self.view(row)

    # ---- the deadline of the trash: like the one for pictures (images.py), a day after a notice ---------
    def _deadline(self, row: dict[str, Any], days: int) -> tuple[datetime, datetime | None] | None:
        """(when it may go, when the notice came); None if nobody knows how long it has been in the trash."""
        since = parse_time(row.get("deleted_at"))
        if since is None:
            return None
        since = max(since, parse_time(row.get("kept_at")) or since)
        noticed = parse_time(row.get("noticed_at"))
        if noticed is not None and noticed < since:
            noticed = None
        return max(since + timedelta(days=days), noticed + TRASH_NOTICE if noticed else since), noticed

    def expire(self, days: int | None, now: datetime | None = None, at_once: bool = False) -> tuple[int, int]:
        """Moves what is overdue to the Trash of the computer: only what was announced a day ago, or `at_once` right after
        the person confirmed the deadline. Returns (newly announced, removed)."""
        current, announced, removed = now or datetime.now().astimezone(), 0, 0
        for row in [r for r in self.rows.values() if days and r.get("deleted_at")]:
            deadline = self._deadline(row, days)
            try:
                if deadline is None or deadline[0] - TRASH_NOTICE > current:
                    if row.pop("noticed_at", None):
                        self.save(row, tell=False)
                elif deadline[0] <= current and (at_once or deadline[1]):
                    self.remove(row["id"], True)
                    removed += 1
                elif deadline[1] is None:
                    row["noticed_at"] = current.isoformat()
                    self.save(row, tell=False)
                    announced += 1
            except (HTTPException, OSError) as exc:
                log.warning("A video could not leave the trash by itself: %s", type(exc).__name__)
        return announced, removed

    def due(self, days: int | None) -> list[datetime]:
        """When the announced ones go."""
        found = [d for r in self.rows.values() if days and r.get("deleted_at") and (d := self._deadline(r, days))]
        return [at for at, noticed in found if noticed]

    def keep_deleted(self) -> int:
        """The announced ones stay: their deadline starts over."""
        rows = [r for r in self.rows.values() if r.get("deleted_at") and r.pop("noticed_at", None)]
        for row in rows:
            row["kept_at"] = now_iso()
            self.save(row, tell=False)
        return len(rows)

    async def receive(self, request: Request, target: Path) -> None:
        self._tidy()
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as file:
                async for chunk in request.stream():
                    await asyncio.to_thread(file.write, chunk)
        except OSError as exc:
            target.unlink(missing_ok=True)
            raise HTTPException(507, msg("videos.disk")) from exc
        except BaseException:
            target.unlink(missing_ok=True)
            raise

    async def keep(self, request: Request, title: str) -> dict[str, Any]:
        """A film the person cut or changed in the workspace."""
        row = self._new("file", first_words(title, 64) or msg("videos.cut"), state=DONE, finished_at=now_iso())
        raw = self.root / f"{row['id']}.upload"
        await self.receive(request, raw)
        try:
            with raw.open("rb") as file:
                head = file.read(12)
            row["suffix"] = ".mp4" if head[4:8] == b"ftyp" else ".webm"
            row.update(await asyncio.to_thread(picture_film.facts, raw))
            raw.replace(self.path(row, row["suffix"]))
            await asyncio.to_thread(self.picture, row)
        except film.MediaError as exc:
            self._sweep(row)
            raise HTTPException(422, str(exc)) from exc
        except (ValueError, OSError) as exc:
            self._sweep(row)
            raise HTTPException(422, i18n.msg("film.container")) from exc
        return self._add_done(row)

    def _add_done(self, row: dict[str, Any]) -> dict[str, Any]:
        self.rows[row["id"]] = row
        self.save(row)
        return self.view(row)

    @staticmethod
    def _facts(row: dict[str, Any], path: Path) -> dict[str, Any]:
        try:
            return picture_film.facts(path)
        except ValueError as exc:  # a player may still like it; hours of work must not end here
            log.warning("A new video could not be measured: %s", type(exc).__name__)
            width, height = (int(n) for n in str(row["size"]).split("x"))
            return {"width": width, "height": height, "duration": row.get("duration") or row.get("length") or 0}

    def picture(self, row: dict[str, Any]) -> None:
        """The small picture for the list. Without it the list shows the video itself."""
        try:
            picture_film.poster(self.path(row, row["suffix"]), self.path(row, ".jpg"), row.get("duration") or 0)
        except (ValueError, OSError) as exc:
            log.warning("No small picture for a video: %s", type(exc).__name__)

    # ---- work -------------------------------------------------------------------------------------
    def next(self, kind: str) -> dict[str, Any] | None:
        waiting = [r for r in self.rows.values() if r["kind"] == kind and r["state"] == WAITING and not r.get("deleted_at")]
        return min(waiting, key=lambda r: str(r["created_at"]), default=None)

    async def run_clips(self) -> None:
        await self._work("clip", self.make_clip)

    async def run_films(self) -> None:
        await self._work("film", self.make_film)

    async def _work(self, kind: str, make: Any) -> None:
        for row in self.rows.values():  # after a crash of this task nobody works on them any more
            if row["kind"] == kind and row["state"] == RUNNING:
                self._after_restart(row)
        tries = 0
        while True:
            self.wake[kind].clear()
            row = self.next(kind)
            if row is None:
                await self.wake[kind].wait()
                continue
            if kind == "clip" and (self.studio.workbench.holder is not None or self.studio.workbench.waiting):
                # An answer or a picture is in front of it
                if row.get("hold") != msg("videos.turn"):
                    row["hold"] = msg("videos.turn")
                    self.tell(row)
                await self._pause(kind, RETRY[0])
                continue
            cancel = self.cancel[row["id"]] = asyncio.Event()
            started = time.monotonic()
            row.update(state=RUNNING, percent=None, error=None, why=None, hold=None, started_at=now_iso(), tried=int(row.get("tried") or 0) + 1)
            try:
                self.save(row)
            except OSError:  # a full disk: it waits until there is space again
                log.exception("The note of a video could not be written")
                self.cancel.pop(row["id"], None)
                row.update(state=WAITING, started_at=None, tried=row["tried"] - 1, hold=msg("videos.disk"))
                self.tell(row)
                await self._pause(kind, RETRY[-1])
                continue
            try:
                await self._attempt(row, make, cancel, started)
                tries = 0
            except creative.Later as exc:
                # Not a failure: the order waits, with the reason
                row.update(state=STOPPED if cancel.is_set() else WAITING, started_at=None, percent=None, tried=max(0, row["tried"] - 1),
                           hold=None if cancel.is_set() else self._reason(exc))
                self._note(row)
                await self._pause(kind, RETRY[0] if exc.soon or cancel.is_set() else RETRY[min(tries, len(RETRY) - 1)])
                tries += 1
            finally:
                self.cancel.pop(row["id"], None)
                self.told.pop(row["id"], None)

    def _reason(self, exc: creative.Later) -> str:
        if exc.soon:
            return msg("videos.turn")
        return msg("videos.paused") if self.studio.jobs.user_paused else str(exc.detail)

    async def _pause(self, kind: str, seconds: float) -> None:
        """Until something new was ordered, at most `seconds`."""
        try:
            await asyncio.wait_for(self.wake[kind].wait(), seconds)
        except asyncio.TimeoutError:
            pass

    async def _attempt(self, row: dict[str, Any], make: Any, cancel: asyncio.Event, started: float) -> None:
        try:
            with tempfile.TemporaryDirectory(prefix="video-", dir=self._work_dir()) as work:
                made, note = await make(row, cancel, Path(work))
                row.update(await asyncio.to_thread(self._facts, row, made))
                row["suffix"] = ".mp4"
                await asyncio.to_thread(shutil.move, made, self.path(row, ".mp4"))
            await asyncio.to_thread(self.picture, row)
            # of a clip only the work counts, not the hours it may have waited between two parts
            row.update(state=DONE, percent=None, hold=None, note=note, finished_at=now_iso(),
                       seconds=round(sum(row.get("times") or (time.monotonic() - started,)), 1))
            row.pop("expected", None)
            row.pop("recipe", None)
            if not note:  # one that ended early keeps them: the person may still want the rest
                self._drop_parts(row)
        except (Stopped, EngineCancelled, picture_film.Cancelled):
            row.update(state=STOPPED, percent=None, hold=None, error=None)
        except creative.Later:
            raise
        except asyncio.CancelledError:  # Studio ends: the order stays and goes on after the start
            row.update(state=WAITING, started_at=None, percent=None, tried=max(0, row["tried"] - 1))
            with contextlib.suppress(OSError):  # the note on the disk still says that it is being made: that goes on too
                self.save(row, tell=False)
            raise
        except HTTPException as exc:
            row.update(state=STOPPED if exc.status_code == 499 else FAILED, percent=None, hold=None,
                       error=None if exc.status_code == 499 else str(exc.detail), why=getattr(exc, "why", None) or None)
        except Exception as exc:  # noqa: BLE001 - one broken order must not end the queue
            log.exception("A video could not be made (%s)", row["kind"])
            row.update(state=FAILED, percent=None, hold=None,
                       error=msg("videos.disk") if isinstance(exc, OSError) else msg("videos.failed"))
        self._note(row)

    def _note(self, row: dict[str, Any]) -> None:
        """`save`, where a full disk must not end the queue."""
        try:
            self.save(row)
        except OSError:
            log.exception("The note of a video could not be written")
            self.tell(row)

    def _work_dir(self) -> Path:
        self.settings.work_dir.mkdir(parents=True, exist_ok=True)
        return self.settings.work_dir

    def _parts(self, row: dict[str, Any]) -> list[Path]:
        """The finished parts of a clip, without a gap. What was not written down with its time does not count, and neither does
        what lies beside a whole one: 4.0.1 makes a clip that waited here from the start and leaves them there."""
        found: list[Path] = []
        if row["kind"] != "clip" or _whole(row):
            return found
        while len(found) < min(len(row.get("times") or ()), row["parts"]) and self.path(row, f".{len(found)}.part").is_file():
            found.append(self.path(row, f".{len(found)}.part"))
        return found

    def _drop_parts(self, row: dict[str, Any]) -> None:
        """What was only needed on the way: the parts of a clip, the clips of a cut film."""
        for kind in ("part", "source", "caption"):
            for path in self.folder(row).glob(f"{row['id']}.*.{kind}"):
                with contextlib.suppress(OSError):
                    path.unlink()

    async def make_clip(self, row: dict[str, Any], cancel: asyncio.Event, work: Path) -> tuple[Path, str | None]:
        model = next((m["item"] for m in await self.models() if m["id"] == row["model"]), None)
        if model is None:
            raise HTTPException(409, msg("videos.no_model"))
        start = self.path(row, ".start.png") if row.get("start") else None
        if start and not start.is_file():
            raise HTTPException(404, msg("videos.picture_gone"))
        clips, note = self._parts(row), None
        while clips and not (after := await asyncio.to_thread(self._last_frame, clips[-1], work / "start.png")):
            clips.pop()  # a part nobody can read
        row["times"] = (row.get("times") or [])[:len(clips)]
        if clips:
            start = after
            self._shift(row, -sum(row["times"]))  # the time left is reckoned from the work, not from the last start
        elif start:
            start = await asyncio.to_thread(self._readable, lambda source=start: self._small(source, work / "start.png"))
        for part in range(len(clips), row["parts"]):
            body = creative.Render(
                name=model.name, sha256=model.sha256, license=model.license, consent=True, prompt=row["prompt"],
                seed=(row["seed"] + part) % 2**32, video_size=row["size"], frames=row["frames"], strength=row.get("strength") or .65,
                image=base64.b64encode(start.read_bytes()).decode() if start else None)
            clip = work / f"{part}.mp4"
            try:
                answer, began = await self._turn(row, body, cancel, part, self._weights(row))
                await asyncio.to_thread(clip.write_bytes, answer.body)
                if part + 1 < row["parts"]:
                    start = await asyncio.to_thread(self._last_frame, clip, work / "start.png")
                    if start is None:
                        raise HTTPException(422, msg("videos.failed"))
                kept = self.path(row, f".{part}.part")
                await asyncio.to_thread(shutil.copyfile, clip, kept)
            except (HTTPException, OSError) as exc:
                if cancel.is_set():
                    raise Stopped from exc
                if not clips:
                    raise
                # What is there already took long enough to make: keep it
                note = msg("videos.shorter", done=len(clips), total=row["parts"],
                           reason=msg("videos.disk") if isinstance(exc, OSError) else str(exc.detail))
                break
            clips.append(kept)
            row["times"].append(round(time.monotonic() - began, 1))
            row["pixels_right"] = wan_clips.RIGHT in answer.headers and (part == 0 or bool(row.get("pixels_right")))
            row["tried"] = 1  # it gets on: what brought Studio down before was not this
            self.save(row, tell=False)
            if cancel.is_set() and len(clips) < row["parts"]:
                raise Stopped
        film_path = work / "film.mp4"
        if len(clips) == 1:
            await asyncio.to_thread(shutil.copyfile, clips[0], film_path)
        else:
            await asyncio.to_thread(picture_film.join, clips, film_path)
        return film_path, note

    @staticmethod
    def _small(source: Path, target: Path) -> Path:
        """An order from 4.0.1 or earlier may still have a larger start picture."""
        image_tools.read_photo(source, START_SIDE).save(target)
        return target

    @staticmethod
    def _last_frame(clip: Path, target: Path) -> Path | None:
        try:
            picture_film.last_frame(clip, engine=True).save(target)
            return target
        except ValueError as exc:
            log.warning("A part of a clip cannot be read: %s", type(exc).__name__)
            return None

    @staticmethod
    def _shift(row: dict[str, Any], seconds: float) -> None:
        """Moves the start of the work, and when the last percent was reached: the page reckons the time left from them."""
        for key in ("started_at", "percent_at"):
            with contextlib.suppress(ValueError, TypeError):
                moment = datetime.fromisoformat(str(row.get(key))) + timedelta(seconds=seconds)
                row[key] = moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def _weights(self, row: dict[str, Any]) -> list[float]:
        """How much of the work each part is. After one from the words alone, the others are shorter with Draw Things."""
        strength = row.get("strength")
        if strength is None or row.get("start"):
            return [1.0] * row["parts"]
        first, *later = row.get("times") or (0,)
        if first and later:  # what this clip took so far says the most
            return [1.0] + [sum(later) / len(later) / first] * (row["parts"] - 1)
        words, picture = self.pace(row.get("model"), strength)
        return [1.0] + [picture / words if words and picture else strength] * (row["parts"] - 1)

    async def _turn(self, row: dict[str, Any], body: creative.Render, cancel: asyncio.Event, part: int, weights: list[float]) -> tuple[Any, float]:
        """One part, and when its work began. Between two parts others may go first; then this one waits here instead of starting over."""
        while True:
            report = Report(self, row, part, weights)
            report(0, 0)
            began = time.monotonic()
            try:
                answer = await self.studio.render_media(body, cancel, report)
                row.pop("refused", None)
                row.pop("hold", None)
                return answer, began
            except creative.Later as exc:
                if exc.memory:
                    row["refused"] = row.get("refused", 0) + 1
                    if row["refused"] >= REFUSALS:
                        raise creative.Failed(exc.detail, "memory") from exc
                if part == 0 or cancel.is_set():
                    raise
                pause = RETRY[0] if exc.soon else RETRY[2]
                row["hold"] = self._reason(exc)
                self.tell(row)
            finally:
                report.close()
            try:
                await asyncio.wait_for(cancel.wait(), pause)
                raise Stopped
            except asyncio.TimeoutError:
                self._shift(row, time.monotonic() - began)

    async def make_film(self, row: dict[str, Any], cancel: asyncio.Event, work: Path) -> tuple[Path, str | None]:
        if row.get("cut"):
            return await self.make_cut(row, cancel, work / "film.mp4")
        pictures = [self.path(row, image.removeprefix("own:")) if image.startswith("own:") else self.gallery(image) for image in row["images"]]
        if not all(path.is_file() for path in pictures):
            raise HTTPException(404, msg("videos.picture_gone"))
        output = work / "film.mp4"
        try:
            await self._write(row, cancel, picture_film.make, pictures, output, size=picture_film.SIZES[row["size"]], seconds=row["each"],
                              motion=bool(row.get("motion")), fade=bool(row.get("fade")), music=self.path(row, ".music") if row.get("music") else None)
        except image_tools.BildwerkError as exc:
            raise HTTPException(422, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, msg("videos.music") if row.get("music") else msg("videos.failed")) from exc
        return output, None

    async def make_cut(self, row: dict[str, Any], cancel: asyncio.Event, output: Path) -> tuple[Path, str | None]:
        try:
            cut = cut_film.Cut.model_validate(row.get("recipe"))
        except ValueError as exc:
            raise HTTPException(422, msg("videos.cut_gone")) from exc
        sources = [self.path(row, f".{n}.source") for n in range(max(edit.source for edit in cut.edits) + 1)]
        captions = [self.path(row, f".{n}.caption") for n in range(len(cut.captions))]
        if not all(path.is_file() for path in (*sources, *captions)):
            raise HTTPException(404, msg("videos.cut_gone"))
        try:
            await self._write(row, cancel, cut_film.make, cut, sources, captions, output)
        except film.MediaError as exc:
            raise HTTPException(422, str(exc)) from exc
        return output, None

    async def _write(self, row: dict[str, Any], cancel: asyncio.Event, make: Any, *what: Any, **how: Any) -> None:
        """A film in a thread, with its progress."""
        self.tell(row)
        loop = asyncio.get_running_loop()

        def progress(done: int, total: int) -> None:
            loop.call_soon_threadsafe(self.progress, row, done / total)
        task = asyncio.create_task(asyncio.to_thread(make, *what, **how, cancelled=cancel.is_set, progress=progress))
        try:
            with self.studio.keep_awake.hold("bild"):  # up to an hour on a slow computer
                await asyncio.shield(task)
        except asyncio.CancelledError:  # Studio ends: the thread has to let go of the folder first
            cancel.set()
            await asyncio.gather(task, return_exceptions=True)
            raise


def area(row: dict[str, Any]) -> int:
    width, height = (int(n) for n in str(row["size"]).split("x"))
    return width * height


def clip_seconds(pace: Pace, parts: int, frames: int, start: bool, strength: float | None) -> float | None:
    """Seconds for each pixel of a clip in this many parts. No promise instead of a wrong one."""
    words, picture = pace
    first = picture if start else words
    if first is None:
        return None
    later = picture if picture is not None else first * (strength or 1)
    return frames * (first + (parts - 1) * later)


def register(app: Any, studio: Any) -> Videos:
    videos = Videos(studio)

    def allowed() -> None:
        if not enterprise.tool_allowed("video"):
            raise HTTPException(403, msg(enterprise.denied()))

    @app.get(ENDPOINT)
    async def list_videos(trash: bool = False):
        def rows() -> list[dict[str, Any]]:
            found = [videos.view(r) for r in videos.rows.values() if bool(r.get("deleted_at")) == trash]
            return sorted(found, key=lambda r: str(r["deleted_at"] if trash else r["created_at"]), reverse=True)
        if trash:
            return {"videos": rows()}
        blocked = None if enterprise.tool_allowed("video") else msg(enterprise.denied())
        try:
            models = [{**{k: v for k, v in m.items() if k != "item"}, "pace": videos.paces(m)} for m in await videos.models()]
        except HTTPException as exc:
            models, blocked = [], str(exc.detail)
        # the rows last: a video that gets done while the models are looked up would come back as unfinished
        return {"videos": rows(), "models": models, "guide": videos.guide(), "blocked": blocked, "trash": sum(1 for r in videos.rows.values() if r.get("deleted_at"))}

    @app.post(ENDPOINT, status_code=201)
    async def new_clip(body: ClipIn):
        allowed()
        return await videos.order_clip(body)

    @app.post(ENDPOINT + "/film", status_code=201)
    async def new_film(body: FilmIn):
        allowed()
        return await videos.order_film(body)

    @app.post(ENDPOINT + "/cut", status_code=201)
    async def new_cut(request: Request):  # cutting needs no model and is no tool a policy can switch off
        return await videos.order_cut(request)

    @app.post(ENDPOINT + "/picture", status_code=201)
    async def picture(request: Request):
        allowed()
        token = secrets.token_hex(8)
        target = videos.root / f"{token}.upload"
        await videos.receive(request, target)

        def check() -> dict[str, int]:
            photo = image_tools.read_photo(target, 4096)
            photo.save(target, "PNG" if max(photo.size) <= 1600 else "JPEG", quality=94)
            return {"width": photo.width, "height": photo.height}
        try:
            return {"picture": token, **await asyncio.to_thread(videos._readable, check)}
        except HTTPException:
            target.unlink(missing_ok=True)
            raise

    @app.post(ENDPOINT + "/music", status_code=201)
    async def music(request: Request):
        allowed()
        token = secrets.token_hex(8)
        target = videos.root / f"{token}.upload"
        await videos.receive(request, target)

        def seconds() -> float:
            import av
            with film.sound(target) as source:
                return round((source.duration or 0) / av.time_base, 1)
        try:
            return {"music": token, "seconds": await asyncio.to_thread(seconds)}
        except (ValueError, OSError) as exc:
            target.unlink(missing_ok=True)
            raise HTTPException(422, msg("videos.music")) from exc

    @app.post(ENDPOINT + "/file", status_code=201)
    async def file(request: Request, title: str = ""):
        allowed()
        return await videos.keep(request, title)

    @app.post(ENDPOINT + "/idea")
    async def idea(body: IdeaIn, request: Request):
        allowed()
        text = body.text.strip()
        if not text:
            raise HTTPException(422, msg("videos.idea_empty"))
        run = studio.assistant.start_prompt_helper(text, system=VIDEO_PROMPT_SYSTEM)
        cancel = asyncio.Event()
        watch = asyncio.create_task(creative.monitor(request, cancel))
        watch.add_done_callback(lambda _: run.request_stop() if cancel.is_set() else None)
        try:
            async for _, event, data in run.follow():
                if event == "done" and str(data.get("prompt") or "").strip():
                    return {"prompt": data["prompt"][:3000]}
                if event == "error":
                    raise HTTPException(409, str(data.get("detail") or msg("videos.idea_failed")))
        finally:
            watch.cancel()
        raise HTTPException(409, msg("videos.idea_failed"))

    @app.get(ENDPOINT + "/{video_id}/file")
    async def film_file(video_id: str, download: bool = False):
        row = videos.get(video_id)
        path = videos.film(row)
        if path is None:
            raise HTTPException(404, msg("videos.gone"))
        name = re.sub(r"[^\w .-]+", "", row.get("title") or "").strip(" .")[:80] or "Video"
        return FileResponse(path, media_type=_FILMS[path.suffix], headers={"Cache-Control": "private, no-cache"},
                            **({"filename": name + path.suffix} if download else {}))

    @app.get(ENDPOINT + "/{video_id}/poster")
    async def film_poster(video_id: str):
        path = videos.path(videos.get(video_id), ".jpg")
        if not path.is_file() or path.is_symlink():
            raise HTTPException(404, msg("videos.gone"))
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})

    @app.get(ENDPOINT + "/{video_id}/last")
    async def film_last(video_id: str):
        """The picture a video ends with: what "Continue this video" goes on from."""
        row = videos.get(video_id)
        path = videos.film(row)
        if path is None:
            raise HTTPException(404, msg("videos.gone"))

        def last() -> bytes:
            image, _ = film.frame_at(path, max(0, (row.get("duration") or 0) - .02), 640)
            data = io.BytesIO()
            image.convert("RGB").save(data, "JPEG", quality=84)
            return data.getvalue()
        try:
            return Response(await asyncio.to_thread(last), media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})
        except (ValueError, OSError) as exc:
            raise HTTPException(422, msg("videos.gone")) from exc

    @app.get(ENDPOINT + "/{video_id}/start")
    async def film_start(video_id: str):
        return FileResponse(videos.part(video_id, ".start.png"), media_type="image/png", headers={"Cache-Control": "private, no-cache"})

    @app.get(ENDPOINT + "/{video_id}/picture/{number}")
    async def film_picture(video_id: str, number: int):
        path = videos.part(video_id, f".{number}.picture")
        return FileResponse(path, media_type="image/png" if path.read_bytes()[:4] == b"\x89PNG" else "image/jpeg", headers={"Cache-Control": "private, no-cache"})

    @app.post(ENDPOINT + "/{video_id}/again", status_code=201)
    async def again(video_id: str, finish: bool = False):
        if not videos.get(video_id).get("cut"):
            allowed()
        return await videos.again(video_id, finish)

    @app.post(ENDPOINT + "/{video_id}/join", status_code=201)
    async def join(video_id: str):
        return await videos.join(video_id)

    @app.post(ENDPOINT + "/{video_id}/stop")
    async def stop(video_id: str):
        return videos.stop(video_id)

    @app.post(ENDPOINT + "/{video_id}/restore")
    async def restore(video_id: str):
        return videos.restore(video_id)

    @app.patch(ENDPOINT + "/{video_id}")
    async def change(video_id: str, body: VideoPatch):
        return videos.change(video_id, body)

    @app.delete(ENDPOINT + "/{video_id}")
    async def remove(video_id: str, forever: bool = False):
        videos.remove(video_id, forever)
        return {"removed": True}

    return videos
