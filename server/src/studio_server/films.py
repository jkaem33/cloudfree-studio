"""Finished films wait here until the window has confirmed that it received them.

Rendering a film takes minutes to hours, handing it over takes seconds. If the window crashes, is
closed or loses the connection just then, only the handover may be repeated, never the rendering.
"""
import logging
import re
import secrets
import shutil
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from . import i18n
from .storage import now_iso, read_json, write_json

log = logging.getLogger("studio.films")
ENDPOINT = "/api/workspace/films"
LIMIT = 3  # the oldest one goes: nobody may fill the disk without knowing
NOTE = "film.json"
_TOKEN = re.compile(r"[0-9a-f]{16}")
_TYPES = {"video/mp4": "mp4", "video/webm": "webm"}
_sending: set[str] = set()  # on the way to a window right now: not lost, so not in the list

i18n.register({
    "films.gone": {"en": "This film is not here any more.", "de": "Dieser Film ist nicht mehr da."},
})


def _root(settings) -> Path:
    return settings.data_path("films")


def _folder(settings, token: str) -> Path:
    root = _root(settings)
    folder = root / token
    if not _TOKEN.fullmatch(token) or root.is_symlink() or folder.is_symlink() or not folder.is_dir():
        raise HTTPException(404, i18n.msg("films.gone"))
    return folder


def waiting(settings) -> list[dict]:
    """Films that never arrived, newest first."""
    root, found = _root(settings), []
    if root.is_symlink() or not root.is_dir():
        return found
    for folder in root.iterdir():
        if not _TOKEN.fullmatch(folder.name) or folder.is_symlink() or folder.name in _sending:
            continue
        note = read_json(folder / NOTE, None)
        if not isinstance(note, dict) or note.get("media") not in _TYPES:
            continue
        film = folder / f"film.{_TYPES[note['media']]}"
        if film.is_file() and not film.is_symlink():
            found.append({**note, "id": folder.name, "size": film.stat().st_size})
    return sorted(found, key=lambda film: str(film.get("at")), reverse=True)


def shelve(settings, source, header, name) -> tuple[str, Path]:
    """Move a finished film here: (its id, where it is now)."""
    root = _root(settings)
    if root.is_symlink():
        raise OSError("The folder of the films is a link")
    for old in waiting(settings)[LIMIT-1:]:
        shutil.rmtree(root / old["id"], ignore_errors=True)
    token = secrets.token_hex(8)
    folder = root / token
    folder.mkdir(parents=True, mode=0o700)
    film = folder / f"film.{_TYPES[header['media']]}"
    try:
        write_json(folder / NOTE, {**header, "name": name, "at": now_iso()})
        if isinstance(source, Path):
            shutil.move(source, film)
        else:
            film.write_bytes(source)
    except OSError:
        if not isinstance(source, Path) or source.exists():
            shutil.rmtree(folder, ignore_errors=True)
        raise
    _sending.add(token)
    return token, film


def is_film(header) -> bool:
    return header.get("media") in _TYPES


def sent(token: str) -> None:
    """The handover ended, however it went. Only the window can say that it has the film."""
    _sending.discard(token)


def register(app, studio):
    settings = studio.settings

    @app.get(ENDPOINT)
    async def films():
        return {"films": await run_in_threadpool(waiting, settings)}

    @app.get(ENDPOINT + "/{token}")
    async def film(token: str):
        folder = _folder(settings, token)
        note = read_json(folder / NOTE, None)
        path = folder / f"film.{_TYPES.get((note or {}).get('media'), '')}"
        if not path.is_file() or path.is_symlink():
            raise HTTPException(404, i18n.msg("films.gone"))
        return FileResponse(path, media_type=note["media"], headers={"Cache-Control": "no-store"})

    @app.delete(ENDPOINT + "/{token}")
    async def remove(token: str):
        await run_in_threadpool(shutil.rmtree, _folder(settings, token))
        _sending.discard(token)
        return {"removed": True}
