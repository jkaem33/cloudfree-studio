"""Routen des Pakets „Wissen“: Ordner für das Wissen, Leerlauf-Arbeit, Bilder im Chat besprechen.

- `GET /api/wissen`: Ordner, Stand des Index, Dateien mit Fehlern, Schnellwahl.
- `GET /api/wissen/durchsuchen?pfad=`: Unterordner für die Auswahl (nur Namen).
- `POST /api/wissen/ordner` `{pfad}`: Ordner freigeben (nur im Benutzerordner).
- `DELETE /api/wissen/ordner/{id}`: Freigabe zurücknehmen; sein Index verschwindet.
- `POST /api/wissen/neu-indizieren`: Ordner gleich neu durchsehen (im Leerlauf).
- `POST /api/wissen/suche` `{frage}`: Probe-Suche (zeigt, was Qwen bekäme).
- `DELETE /api/images/{id}/beschreibung`: Beschreibung verwerfen; sie wird neu geschrieben.
- `POST /api/images/{id}/besprechen` `{kritik}`: Galerie-Bild als Chat-Bild; mit `kritik`
  dazu die Frage für den Kreislauf mit Bildkritik.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .chatbilder import public as public_chat_image
from .wissen import public_passage

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio


class FolderIn(BaseModel):
    pfad: str = Field(min_length=1, max_length=4096)


class ProbeIn(BaseModel):
    frage: str = Field(min_length=1, max_length=2000)


class DiscussIn(BaseModel):
    kritik: bool = False


def critique_question(meta: dict[str, Any]) -> str:
    """Auftrag an Qwen3.6 für die Bildkritik: Schrift, Prompt-Treue, Bildfehler, besserer Prompt."""
    sheet = meta.get("sheet") or "dieses Bild"
    prompt = " ".join(str(meta.get("prompt_scene") or meta.get("prompt_raw") or meta.get("prompt") or "").split())
    lines = [f"Prüf das Bild {sheet} gegen seinen Prompt: „{prompt}“"]
    if meta.get("anweisung"):
        lines.append(f"Es ist eine Bearbeitung mit der Anweisung „{meta['anweisung']}“.")
    lines += [
        "",
        "1. Schrift: Steht geschriebener Text im Bild genau so da, wie der Prompt es verlangt? Nenn jeden Fehler buchstabengenau.",
        "2. Prompt-Treue: Was aus dem Prompt fehlt, sieht anders aus oder kam ungefragt dazu?",
        "3. Bildfehler: Hände, Gesichter, Perspektive, Licht.",
        "",
        "Schlag danach einen verbesserten englischen Prompt für Qwen Image vor, als Codeblock mit der Sprache prompt. "
        "Ändere nur, was die gefundenen Fehler behebt.",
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

    @app.delete("/api/wissen/ordner/{folder_id}", status_code=204)
    async def wissen_remove_folder(folder_id: str):
        if len(folder_id) > 20 or not await asyncio.to_thread(wissen.remove_folder, folder_id):
            raise HTTPException(404, "Diesen Ordner gibt es nicht (mehr).")
        studio.publish_status()
        return Response(status_code=204)

    @app.post("/api/wissen/neu-indizieren", status_code=202)
    async def wissen_rescan():
        wissen.wake(rescan=True)
        return {"ok": True}

    @app.post("/api/wissen/suche")
    async def wissen_probe(body: ProbeIn):
        hits = await wissen.search(body.frage)
        return {"treffer": [public_passage(h) for h in hits]}

    # ---- Bildbeschreibungen ------------------------------------------------------------------
    @app.delete("/api/images/{image_id}/beschreibung")
    async def forget_description(image_id: str):
        """Beschreibung verwerfen: Studio schreibt im nächsten Leerlauf eine neue."""
        if studio.images.get(image_id) is None:
            raise HTTPException(404, "Bild nicht gefunden.")
        image = await asyncio.to_thread(studio.images.annotate, image_id, beschreibung=None)
        if image is None:
            raise HTTPException(404, "Bild nicht gefunden.")
        studio.describer.failures.pop(image_id, None)
        studio.describer.wake()
        studio.bus.publish("image_changed", image)
        studio.publish_status()
        return image

    # ---- Bild im Chat besprechen, Bildkritik ---------------------------------------------------
    @app.post("/api/images/{image_id}/besprechen", status_code=201)
    async def discuss_image(image_id: str, body: DiscussIn | None = None):
        """Galerie-Bild als Chat-Bild (bereinigte Kopie, 1024 px). Mit `kritik` auch die Frage dazu."""
        if not studio.llm.vision:
            raise HTTPException(409, "Qwen kann hier keine Bilder ansehen: Der Bild-Teil des Modells oder mlx-vlm fehlt.")
        image = studio.images.get(image_id)
        path = studio.images.media_path(image["file"]) if image is not None and image.get("file") else None
        if image is None or path is None or not path.is_file():
            raise HTTPException(404, "Bild nicht gefunden.")
        data = await asyncio.to_thread(path.read_bytes)
        name = f"{image.get('sheet') or 'Bild'}.png"
        meta = await asyncio.to_thread(studio.chat_images.save, data, name, "galerie")
        kritik = bool(body and body.kritik)
        return {
            "bild": public_chat_image(meta),
            "frage": critique_question(image) if kritik else None,
            "sheet": image.get("sheet"),
        }
