"""Routes of the "knowledge" package: folders for the knowledge, idle work, discussing images in the chat.

- `GET /api/wissen`: folders, state of the index, files with errors, shortcuts.
- `GET /api/wissen/durchsuchen?pfad=`: subfolders for the picker (names only).
- `POST /api/wissen/ordner` `{pfad}`: share a folder (inside the home folder or on another drive of this computer).
- `POST /api/wissen/ordner/{id}/ort` `{pfad}`: where a shared folder is now that was moved or renamed.
- `DELETE /api/wissen/ordner/{id}`: take the share back; its index disappears.
- `POST /api/wissen/neu-indizieren`: scan the folders again and read what is new, now (not only when idle).
- `POST /api/wissen/suche` `{frage}`: test search (shows what Qwen would get).
- `DELETE /api/images/{id}/beschreibung`: discard a description; it is written again.
- `POST /api/images/{id}/besprechen` `{kritik}`: gallery image as a chat image; with
  `kritik` also the question for the image critique loop (in the UI language).
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, Field

from . import i18n
from .chat_images import public as public_chat_image
from .i18n import msg
from .knowledge import public_passage

i18n.register({
    "wissen_api.folder_gone": {"en": "This folder does not exist (any more).", "de": "Diesen Ordner gibt es nicht (mehr)."},
    "wissen_api.image_not_found": {"en": "Image not found.", "de": "Bild nicht gefunden."},
    "wissen_api.no_vision": {
        "en": "The chat model cannot look at images here: its image part is missing.",
        "de": "Das Chatmodell kann hier keine Bilder ansehen: Sein Bild-Teil fehlt.",
    },
    "wissen_api.image_name": {"en": "Image", "de": "Bild"},
    # Image critique: the question the person sends to Qwen (visible in the chat)
    "wissen_api.critique.this_image": {"en": "this image", "de": "dieses Bild"},
    "wissen_api.critique.check": {
        "en": "Check whether the image {sheet} matches its description: “{prompt}”",
        "de": "Prüf, ob das Bild {sheet} zu seiner Beschreibung passt: „{prompt}“",
    },
    "wissen_api.critique.edit": {
        "en": "It is an edit with the instruction “{instruction}”.",
        "de": "Es ist eine Bearbeitung mit der Anweisung „{instruction}“.",
    },
    "wissen_api.critique.text": {
        "en": "1. Text: Does written text in the image appear exactly as the description asks? Name every error letter by letter.",
        "de": "1. Schrift: Steht geschriebener Text im Bild genau so da, wie die Beschreibung es verlangt? Nenn jeden Fehler buchstabengenau.",
    },
    "wissen_api.critique.fidelity": {
        "en": "2. Match: What from the description is missing, looks different or was added without being asked?",
        "de": "2. Übereinstimmung: Was aus der Beschreibung fehlt, sieht anders aus oder kam ungefragt dazu?",
    },
    "wissen_api.critique.flaws": {
        "en": "3. Image flaws: hands, faces, perspective, light.",
        "de": "3. Bildfehler: Hände, Gesichter, Perspektive, Licht.",
    },
    "wissen_api.critique.better_prompt": {
        "en": "Then suggest a better English description for Qwen Image, as a code block with the language prompt. Change only what fixes the errors found.",
        "de": "Schlag danach eine bessere englische Beschreibung für Qwen Image vor, als Codeblock mit der Sprache prompt. Ändere nur, was die gefundenen Fehler behebt.",
    },
})

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio


class FolderIn(BaseModel):
    pfad: str = Field(min_length=1, max_length=4096)


class ProbeIn(BaseModel):
    folder: str | None = Field(default=None, max_length=100)
    folders: list[str] | None = Field(default=None, min_length=1, max_length=20)
    frage: str = Field(min_length=1, max_length=2000)


class DiscussIn(BaseModel):
    kritik: bool = False


def critique_question(meta: dict[str, Any]) -> str:
    """Request to Qwen3.6 for the image critique (UI language): text, prompt fidelity, flaws, better prompt."""
    sheet = str(meta.get("sheet") or msg("wissen_api.critique.this_image"))
    prompt = " ".join(str(meta.get("prompt_scene") or meta.get("prompt_raw") or meta.get("prompt") or "").split())
    lines = [msg("wissen_api.critique.check", sheet=sheet, prompt=prompt)]
    if meta.get("anweisung"):
        lines.append(msg("wissen_api.critique.edit", instruction=str(meta["anweisung"])))
    lines += [
        "",
        msg("wissen_api.critique.text"),
        msg("wissen_api.critique.fidelity"),
        msg("wissen_api.critique.flaws"),
        "",
        msg("wissen_api.critique.better_prompt"),
    ]
    return "\n".join(lines)


def register(app: FastAPI, studio: "Studio") -> None:
    wissen = studio.wissen

    @app.get("/api/wissen")
    async def wissen_overview():
        def collect() -> dict[str, Any]:
            return {
                "ordner": wissen.folders_view(),
                "fehler": wissen.errors_view(),
                "scans": wissen.scans_view(),
                "schnellwahl": wissen.folders.shortcuts(),
            }

        data = await asyncio.to_thread(collect)
        return {**data, "status": wissen.view()}

    @app.get("/api/wissen/durchsuchen")
    async def wissen_browse(pfad: str | None = Query(default=None, max_length=4096)):
        return await asyncio.to_thread(wissen.folders.browse, pfad)

    @app.post("/api/wissen/ordner", status_code=201)
    async def wissen_add_folder(body: FolderIn):
        item = await asyncio.to_thread(wissen.add_folder, body.pfad)
        studio.publish_status()
        return item

    @app.post("/api/wissen/ordner/{folder_id}/ort")
    async def wissen_move_folder(folder_id: str, body: FolderIn):
        item = await asyncio.to_thread(wissen.move_folder, folder_id, body.pfad)
        if item is None:
            raise HTTPException(404, msg("wissen_api.folder_gone"))
        studio.publish_status()
        return item

    @app.delete("/api/wissen/ordner/{folder_id}", status_code=204)
    async def wissen_remove_folder(folder_id: str):
        if len(folder_id) > 20 or not await asyncio.to_thread(wissen.remove_folder, folder_id):
            raise HTTPException(404, msg("wissen_api.folder_gone"))
        studio.publish_status()
        return Response(status_code=204)

    @app.post("/api/wissen/neu-indizieren", status_code=202)
    async def wissen_rescan():
        wissen.wake(rescan=True, retry=True, asked=True)
        studio.publish_status()
        return {"ok": True}

    @app.post("/api/wissen/suche")
    async def wissen_probe(body: ProbeIn):
        hits = await wissen.search(body.frage, folder=body.folders or body.folder)
        return {"treffer": [public_passage(h) for h in hits]}

    # ---- Image descriptions ------------------------------------------------------------------
    @app.delete("/api/images/{image_id}/beschreibung")
    async def forget_description(image_id: str):
        """Discard a description: Studio writes a new one at the next idle time."""
        if studio.images.get(image_id) is None:
            raise HTTPException(404, msg("wissen_api.image_not_found"))
        image = await asyncio.to_thread(studio.images.annotate, image_id, beschreibung=None)
        if image is None:
            raise HTTPException(404, msg("wissen_api.image_not_found"))
        studio.describer.failures.pop(image_id, None)
        studio.describer.wake()
        studio.bus.publish("image_changed", image)
        studio.publish_status()
        return image

    # ---- Discuss an image in the chat, image critique ------------------------------------------
    @app.post("/api/images/{image_id}/besprechen", status_code=201)
    async def discuss_image(image_id: str, body: DiscussIn | None = None):
        """Gallery image as a chat image (cleaned copy, 1024 px). With `kritik` also the question."""
        if not studio.llm.vision:
            raise HTTPException(409, msg("wissen_api.no_vision"))
        image = studio.images.get(image_id)
        path = studio.images.media_path(image["file"]) if image is not None and image.get("file") else None
        if image is None or path is None or not path.is_file():
            raise HTTPException(404, msg("wissen_api.image_not_found"))
        data = await asyncio.to_thread(path.read_bytes)
        name = f"{image.get('sheet') or msg('wissen_api.image_name')}.png"
        meta = await asyncio.to_thread(studio.chat_images.save, data, name, "galerie")
        kritik = bool(body and body.kritik)
        return {
            "bild": public_chat_image(meta),
            "frage": critique_question(image) if kritik else None,
            "sheet": image.get("sheet"),
        }
