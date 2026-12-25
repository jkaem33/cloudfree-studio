"""Unfinished work of the image editor: its layers survive a quit, a crash and a reload.

`data/layers/<name>/project.json` and one PNG per picture in it. `name` is the id of the gallery
picture the layers lie on, or `workspace` for the editor in the workspace. The page writes a picture
once and the small project after every change (web/src/lib/layerDrafts.ts), and it checks everything
again when it opens the project, as with a file.
"""
import shutil
import threading
import time
from typing import Annotated, Any

from fastapi import HTTPException, Path as PathParam, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import i18n
from .security import PATH_BODY_LIMITS
from .storage import read_json, replace, write_json

ENDPOINT = "/api/workspace/layers"
WORKSPACE = "workspace"
PROJECT = "project.json"
LAYERS = 12  # as in layerProject.ts
PICTURE_BYTES = 100 * 1024 * 1024  # 18 megapixels that do not compress at all, and some room
UNSAVED_SECONDS = 24 * 3600
_PICTURE = r"^[0-9a-f]{32}$"
Name = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,120}$")]
Picture = Annotated[str, PathParam(pattern=_PICTURE)]
if not any(prefix == ENDPOINT for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((ENDPOINT, PICTURE_BYTES))

i18n.register({
    "layers.gone": {"en": "These layers are not saved here.", "de": "Diese Ebenen sind hier nicht gespeichert."},
    "layers.no_png": {"en": "This is not a PNG picture.", "de": "Das ist kein PNG-Bild."},
    "layers.incomplete": {"en": "A picture of these layers is missing.", "de": "Ein Bild dieser Ebenen fehlt."},
})


class Layer(BaseModel, extra="allow"):
    png: str = Field(pattern=_PICTURE)


class Project(BaseModel, extra="allow"):
    layers: list[Layer] = Field(min_length=1, max_length=LAYERS)


def names(settings) -> list[str]:
    root = settings.data_path("layers")
    return sorted(path.parent.name for path in root.glob(f"*/{PROJECT}")) if root.is_dir() else []


def _abandoned(folder) -> bool:
    """Pictures without a project: the page was closed before it saved one. A page still at it is quick."""
    try:
        return (folder.is_dir() and not folder.is_symlink() and not (folder / PROJECT).exists()
                and time.time() - folder.stat().st_mtime > UNSAVED_SECONDS)
    except OSError:
        return False


def prune(settings, exists) -> int:
    """Layers of pictures that are gone for good. Those of a picture in the Trash wait with it."""
    root = settings.data_path("layers")
    gone = [name for name in names(settings) if name != WORKSPACE and not exists(name)]
    gone += [folder.name for folder in (root.iterdir() if root.is_dir() else ()) if _abandoned(folder)]
    for name in gone:
        shutil.rmtree(root / name, ignore_errors=True)
    return len(gone)


def register(app, settings):
    root = settings.data_path("layers")
    lock = threading.Lock()

    def existing(name: str, file: str):
        path = root / name / file
        if path.is_symlink() or not path.is_file():
            raise HTTPException(404, i18n.msg("layers.gone"))
        return path

    @app.get(ENDPOINT)
    def listing():
        return {"names": names(settings)}

    @app.get(ENDPOINT + "/{name}")
    def project(name: Name) -> Any:
        data = read_json(existing(name, PROJECT))
        if not isinstance(data, dict):
            raise HTTPException(404, i18n.msg("layers.gone"))
        return data

    @app.get(ENDPOINT + "/{name}/{picture}")
    def picture(name: Name, picture: Picture):
        return FileResponse(existing(name, picture + ".png"), media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.put(ENDPOINT + "/{name}/{picture}")
    async def add(name: Name, picture: Picture, request: Request):
        data = await request.body()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(422, i18n.msg("layers.no_png"))

        def write():
            with lock:
                folder = root / name
                folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                part = folder / f".{picture}.tmp"
                part.write_bytes(data)
                part.chmod(0o600)
                replace(part, folder / f"{picture}.png")
        await run_in_threadpool(write)
        return {"saved": True}

    @app.put(ENDPOINT + "/{name}")
    def save(name: Name, body: Project):
        used = {layer.png for layer in body.layers}
        with lock:
            folder = root / name
            if not all((folder / f"{picture}.png").is_file() for picture in used):
                raise HTTPException(409, i18n.msg("layers.incomplete"))
            write_json(folder / PROJECT, body.model_dump(), mode=0o600)
            # Only now the pictures of the version before can go
            for path in folder.glob("*.png"):
                if path.stem not in used:
                    path.unlink(missing_ok=True)
        return {"saved": True}

    @app.delete(ENDPOINT + "/{name}")
    def remove(name: Name):
        with lock:
            if (root / name).is_dir() and not (root / name).is_symlink():
                shutil.rmtree(root / name)
        return {"removed": True}
