"""Unfinished work of the image editor: its layers survive a quit, a crash and a reload.

`data/layers/<name>/project.json` and one PNG per picture in it. `name` is the id of the gallery
picture the layers lie on, or `workspace` for the editor in the workspace. The page writes a picture
once and the small project after every change (web/src/lib/layerDrafts.ts), and it checks everything
again when it opens the project, as with a file. It also says which version it started from (`base`):
if another window has saved something else since, that is put aside first, so neither is lost.

A new picture in the workspace puts the one before aside too: `data/layers/earlier-<time>-<x>.zip` with
the same files. One file each, because older versions clear away every folder here they do not know.
"""
import hashlib
import io
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import HTTPException, Path as PathParam, Request
from fastapi.responses import FileResponse, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import i18n
from .security import PATH_BODY_LIMITS
from .storage import parse_json, read_json, replace, write_json

ENDPOINT = "/api/workspace/layers"
EARLIER = "/api/workspace/earlier-layers"
WORKSPACE = "workspace"
PROJECT = "project.json"
PREVIEW = "preview.jpg"
LAYERS = 12  # as in layerProject.ts
PICTURE_BYTES = 100 * 1024 * 1024  # 18 megapixels that do not compress at all, and some room
UNSAVED_SECONDS = 24 * 3600
_PICTURE = r"^[0-9a-f]{32}$"
_EARLIER = r"^earlier-(\d{8}-\d{6})-[0-9a-f]{4}$"
Name = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,120}$")]
Picture = Annotated[str, PathParam(pattern=_PICTURE)]
Before = Annotated[str, PathParam(pattern=_EARLIER)]
if not any(prefix == ENDPOINT for prefix, _ in PATH_BODY_LIMITS):
    PATH_BODY_LIMITS.append((ENDPOINT, PICTURE_BYTES))

i18n.register({
    "layers.gone": {"en": "These layers are not saved here.", "de": "Diese Ebenen sind hier nicht gespeichert."},
    "layers.no_png": {"en": "This is not a PNG picture.", "de": "Das ist kein PNG-Bild."},
    "layers.incomplete": {"en": "A picture of these layers is missing.", "de": "Ein Bild dieser Ebenen fehlt."},
    "layers.damaged": {"en": "This earlier picture is damaged and cannot be opened.", "de": "Dieses frühere Bild ist beschädigt und lässt sich nicht öffnen."},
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


def _preview(folder, data) -> bytes | None:
    """The lowest layer, small: it is the photo somebody began with."""
    try:
        png = Project.model_validate(data).layers[0].png
        with Image.open(folder / f"{png}.png") as image:
            small = ImageOps.contain(image.convert("RGBA"), (256, 256))
        ground = Image.new("RGB", small.size, "white")
        ground.paste(small, mask=small.getchannel("A"))
        out = io.BytesIO()
        ground.save(out, "JPEG", quality=85)
        return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _tag(folder) -> str:
    """Short name of the saved version, to notice that it changed. Empty: there is none."""
    try:
        return hashlib.sha256((folder / PROJECT).read_bytes()).hexdigest()[:16]
    except FileNotFoundError:
        return ""


def _copy_aside(root, name: str) -> bool:
    """What is saved under this name also becomes an earlier picture. False: there is nothing."""
    folder = root / name
    data = read_json(folder / PROJECT)
    if not isinstance(data, dict):
        return False
    pictures = sorted(folder.glob("*.png"))
    try:  # another window may just have sent its own
        used = {layer.png for layer in Project.model_validate(data).layers}
        pictures = [path for path in pictures if path.stem in used]
    except ValueError:
        pass
    changed = datetime.fromtimestamp((folder / PROJECT).stat().st_mtime, timezone.utc)
    earlier_name = f"earlier-{changed:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
    part = root / f".{earlier_name}.tmp"
    try:
        with zipfile.ZipFile(part, "w") as box:  # stored as they are: a PNG does not get smaller
            for path in (folder / PROJECT, *pictures):
                box.write(path, path.name)
            if preview := _preview(folder, data):
                box.writestr(PREVIEW, preview)
        part.chmod(0o600)
        replace(part, root / f"{earlier_name}.zip")
    finally:
        part.unlink(missing_ok=True)
    return True


def put_aside(root) -> bool:
    """The picture in the workspace becomes an earlier one and makes room. False: there is none."""
    kept = _copy_aside(root, WORKSPACE)
    if kept:
        shutil.rmtree(root / WORKSPACE)
    return kept


def bring_back(root, name: str) -> None:
    """An earlier picture goes into the workspace, the one there is put aside."""
    with zipfile.ZipFile(root / f"{name}.zip") as box:
        data = parse_json(box.read(PROJECT))
        wanted = {f"{layer.png}.png" for layer in Project.model_validate(data).layers}
        if box.testzip() or not wanted <= set(box.namelist()):
            raise zipfile.BadZipFile
        put_aside(root)
        folder = root / WORKSPACE
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        for file in wanted:
            with box.open(file) as source, open(folder / file, "wb", opener=lambda path, flags: os.open(path, flags, 0o600)) as target:
                shutil.copyfileobj(source, target)
        write_json(folder / PROJECT, data, mode=0o600)  # last: without it the pictures count as nothing
    (root / f"{name}.zip").unlink()


def earlier(root) -> list[dict[str, Any]]:
    """What was put aside, the newest first."""
    found = []
    for path in root.glob("earlier-*.zip"):
        match = re.fullmatch(_EARLIER, path.stem)
        try:
            with zipfile.ZipFile(path) as box:
                data = parse_json(box.read(PROJECT))
            if match:
                found.append({"id": path.stem, "at": datetime.strptime(match[1], "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc).isoformat(),
                              "name": str(data["layers"][0].get("name", "")), "layers": len(data["layers"]),
                              "width": data["width"], "height": data["height"]})
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, zipfile.BadZipFile):
            continue  # damaged: it stays on the disk, but there is nothing to open
    return sorted(found, key=lambda entry: entry["id"], reverse=True)


def register(app, settings):
    root = settings.data_path("layers")
    lock = threading.Lock()

    def existing(name: str, file: str):
        path = root / name / file
        if path.is_symlink() or not path.is_file():
            raise HTTPException(404, i18n.msg("layers.gone"))
        return path

    def put_away(name: str):
        path = root / f"{name}.zip"
        if path.is_symlink() or not path.is_file():
            raise HTTPException(404, i18n.msg("layers.gone"))
        return path

    @app.get(EARLIER)
    def listing_earlier():
        return {"earlier": earlier(root)}

    @app.post(EARLIER)
    def aside():
        with lock:
            return {"kept": put_aside(root)}

    @app.get(EARLIER + "/{name}")
    def preview_earlier(name: Before):
        try:
            with zipfile.ZipFile(put_away(name)) as box:
                return Response(box.read(PREVIEW), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        except (KeyError, OSError, zipfile.BadZipFile):
            raise HTTPException(404, i18n.msg("layers.gone")) from None

    @app.post(EARLIER + "/{name}")
    def go_on(name: Before):
        with lock:
            put_away(name)
            try:
                bring_back(root, name)
            except (KeyError, ValueError, zipfile.BadZipFile):
                raise HTTPException(422, i18n.msg("layers.damaged")) from None
        return {"opened": True}

    @app.delete(EARLIER + "/{name}")
    def remove_earlier(name: Before):
        with lock:
            put_away(name).unlink()
        return {"removed": True}

    @app.get(ENDPOINT)
    def listing():
        return {"names": names(settings)}

    @app.get(ENDPOINT + "/{name}")
    def project(name: Name, response: Response) -> Any:
        with lock:
            data = read_json(existing(name, PROJECT))
            response.headers["ETag"] = _tag(root / name)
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
    def save(name: Name, body: Project, response: Response, base: str | None = None):
        """`base`: the ETag of the version the page started from, empty if there was none."""
        used = {layer.png for layer in body.layers}
        with lock:
            folder = root / name
            if not all((folder / f"{picture}.png").is_file() for picture in used):
                raise HTTPException(409, i18n.msg("layers.incomplete"))
            aside = base is not None and _tag(folder) not in ("", base) and _copy_aside(root, name)
            write_json(folder / PROJECT, body.model_dump(), mode=0o600)
            # Only now the pictures of the version before can go
            for path in folder.glob("*.png"):
                if path.stem not in used:
                    path.unlink(missing_ok=True)
            response.headers["ETag"] = _tag(folder)
        return {"saved": True, "aside": aside}

    @app.delete(ENDPOINT + "/{name}")
    def remove(name: Name, base: str | None = None):
        with lock:
            if base is not None and _tag(root / name) not in ("", base):
                return {"removed": False}  # another window has saved something else here
            if (root / name).is_dir() and not (root / name).is_symlink():
                shutil.rmtree(root / name)
        return {"removed": True}
