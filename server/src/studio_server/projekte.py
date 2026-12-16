"""Projekte: Chats, Bilder und ein Bildstil gebündelt; der Kontext geht automatisch an Qwen.

Ein Projekt hat einen Namen, einen Kontext (was Qwen über das Projekt wissen soll, Deutsch)
und optional einen Bildstil (englisch, wird an jeden Bild-Prompt des Projekts angehängt).

- **Zuordnung** steht am Chat (`projekt_id` in der Chat-Datei) und am Bild (`projekt_id` in
  seiner .json); Aufträge tragen sie als Herkunft (`jobs.ORIGIN_KEYS`) und geben sie an ihr
  Bild weiter. Ein Final, eine Bearbeitung oder ein hochskaliertes Bild erbt das Projekt
  seines Ausgangsbildes.
- **Kontext an Qwen**: `ChatContext.build` hängt Kontext und Stil eines Projekt-Chats an die
  Systemnachricht (`context_text`). Der Schlüssel des Prompt-Caches ändert sich mit.
  Der Prompt-Helper bekommt Kontext und Stil des Projekts, aus dem du ihn startest.
- **Stil an Bilder**: `with_style` hängt den Stil an Text-, Foto- und Verfeinern-Aufträge,
  wenn er noch nicht im Prompt steht. `prompt_raw` behält den Prompt, wie du ihn getippt hast.
- **Löschen** entfernt nur das Projekt (es wandert nach `daten/projekte-papierkorb.json`).
  Chats und Bilder bleiben und gehören dann zu keinem Projekt mehr.

Ablage: `daten/projekte.json` (0600).

API: `GET /api/projekte` · `POST /api/projekte` {name, kontext?, stil?} · `GET/PATCH/DELETE
/api/projekte/{id}` · `POST /api/projekte/zuordnen` {projekt_id|null, chat_ids?, image_ids?}.
"""

from __future__ import annotations

import asyncio
import re
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .storage import now_iso, read_json, write_json

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio

ID_RE = re.compile(r"^p-[0-9a-f]{10}$")
NAME_MAX = 60
KONTEXT_MAX = 4000
STIL_MAX = 300
MAX_PROJEKTE = 100
MAX_ZUORDNEN = 500
# Zuordnen in Häppchen auf der Event-Loop (siehe Projekte.assign)
ASSIGN_CHUNK = 25
# Aufträge, an deren Prompt der Projektstil gehört (Bearbeiten/Retusche sind Anweisungen)
STYLE_ARTS = ("text", "vorlage", "verfeinern")


class ProjektError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _line(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _block(text: Any, limit: int) -> str:
    """Mehrzeiliger Text: Zeilen behalten, Ränder und Leerzeilen-Stapel kürzen."""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    raw = re.sub(r"\n{3,}", "\n\n", raw)
    return raw[:limit]


def with_style(prompt: str, stil: str | None) -> str:
    """Bildstil des Projekts anhängen, wenn er noch nicht im Prompt steht."""
    prompt = str(prompt or "").strip()
    stil = str(stil or "").strip()
    if not stil or stil.casefold() in prompt.casefold():
        return prompt
    return f"{prompt.rstrip('. ')}. {stil}"


def context_text(projekt: dict[str, Any] | None) -> str:
    """Abschnitt für Qwens Systemnachricht (leer, wenn das Projekt nichts mitgibt)."""
    if not projekt:
        return ""
    kontext = str(projekt.get("kontext") or "").strip()
    stil = str(projekt.get("stil") or "").strip()
    if not kontext and not stil:
        return f"Dieser Chat gehört zum Projekt „{projekt.get('name')}“."
    parts = [f"Dieser Chat gehört zum Projekt „{projekt.get('name')}“. Was du darüber wissen sollst:"]
    if kontext:
        parts.append(kontext)
    if stil:
        parts.append(f"Bildstil des Projekts (für Bild-Prompts, englisch): {stil}")
    return "\n".join(parts)


def helper_context(projekt: dict[str, Any] | None) -> str:
    """Zusatz für den Prompt-Helper: Kontext und Stil des Projekts, kurz."""
    if not projekt:
        return ""
    lines = [f"Projekt „{projekt.get('name')}“."]
    if projekt.get("kontext"):
        lines.append("Hintergrund: " + _line(projekt["kontext"], 800))
    if projekt.get("stil"):
        lines.append("Bildstil des Projekts (in den Prompt einarbeiten): " + str(projekt["stil"]))
    return "\n".join(lines)


class ProjektStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.trash_path = path.with_name(path.stem + "-papierkorb.json")

    def list(self) -> list[dict[str, Any]]:
        raw = read_json(self.path, [])
        if not isinstance(raw, list):
            return []
        items = [p for p in raw if isinstance(p, dict) and ID_RE.match(str(p.get("id") or ""))]
        items.sort(key=lambda p: str(p.get("name") or "").casefold())
        return items

    def _write(self, items: list[dict[str, Any]]) -> None:
        write_json(self.path, items, mode=0o600)

    def get(self, projekt_id: str | None) -> dict[str, Any] | None:
        if not isinstance(projekt_id, str) or not ID_RE.match(projekt_id):
            return None
        return next((p for p in self.list() if p["id"] == projekt_id), None)

    def style(self, projekt_id: str | None) -> str | None:
        p = self.get(projekt_id)
        return (str(p.get("stil") or "").strip() or None) if p else None

    @staticmethod
    def check(data: dict[str, Any], partial: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "name" in data or not partial:
            name = _line(data.get("name"), NAME_MAX + 1)
            if not name:
                raise ProjektError(422, "Gib dem Projekt einen Namen.")
            if len(name) > NAME_MAX:
                raise ProjektError(422, f"Der Name ist zu lang (höchstens {NAME_MAX} Zeichen).")
            out["name"] = name
        if "kontext" in data or not partial:
            kontext = _block(data.get("kontext"), KONTEXT_MAX + 1)
            if len(kontext) > KONTEXT_MAX:
                raise ProjektError(422, f"Der Kontext ist zu lang (höchstens {KONTEXT_MAX} Zeichen).")
            out["kontext"] = kontext
        if "stil" in data or not partial:
            stil = _line(data.get("stil"), STIL_MAX + 1)
            if len(stil) > STIL_MAX:
                raise ProjektError(422, f"Der Bildstil ist zu lang (höchstens {STIL_MAX} Zeichen).")
            out["stil"] = stil
        return out

    def _name_taken(self, items: list[dict[str, Any]], name: str, skip: str | None = None) -> bool:
        key = name.casefold()
        return any(p["id"] != skip and str(p.get("name") or "").casefold() == key for p in items)

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = self.check(data)
        items = self.list()
        if len(items) >= MAX_PROJEKTE:
            raise ProjektError(409, f"Höchstens {MAX_PROJEKTE} Projekte. Lösch ein altes.")
        if self._name_taken(items, fields["name"]):
            raise ProjektError(409, f"Ein Projekt „{fields['name']}“ gibt es schon.")
        now = now_iso()
        projekt = {"id": "p-" + secrets.token_hex(5), **fields, "created_at": now, "updated_at": now}
        items.append(projekt)
        self._write(items)
        return projekt

    def update(self, projekt_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
        fields = self.check(data, partial=True)
        items = self.list()
        projekt = next((p for p in items if p["id"] == projekt_id), None)
        if projekt is None:
            return None
        if "name" in fields and self._name_taken(items, fields["name"], skip=projekt_id):
            raise ProjektError(409, f"Ein Projekt „{fields['name']}“ gibt es schon.")
        projekt.update(fields)
        projekt["updated_at"] = now_iso()
        self._write(items)
        return projekt

    def delete(self, projekt_id: str) -> bool:
        items = self.list()
        projekt = next((p for p in items if p["id"] == projekt_id), None)
        if projekt is None:
            return False
        trash = read_json(self.trash_path, [])
        if not isinstance(trash, list):
            trash = []
        trash.append({**projekt, "deleted_at": now_iso()})
        write_json(self.trash_path, trash[-200:], mode=0o600)
        self._write([p for p in items if p["id"] != projekt_id])
        return True


# ---- API --------------------------------------------------------------------------
class ProjektIn(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX + 20)
    kontext: str = Field(default="", max_length=KONTEXT_MAX + 200)
    stil: str = Field(default="", max_length=STIL_MAX + 50)


class ProjektPatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX + 20)
    kontext: str | None = Field(default=None, max_length=KONTEXT_MAX + 200)
    stil: str | None = Field(default=None, max_length=STIL_MAX + 50)


class ZuordnenIn(BaseModel):
    # null: aus dem Projekt nehmen
    projekt_id: str | None = Field(default=None, max_length=20)
    chat_ids: list[str] = Field(default_factory=list, max_length=MAX_ZUORDNEN)
    image_ids: list[str] = Field(default_factory=list, max_length=MAX_ZUORDNEN)


class Projekte:
    def __init__(self, studio: "Studio") -> None:
        self.studio = studio
        self.store = ProjektStore(studio.settings.daten_dir / "projekte.json")
        # Qwen bekommt den Kontext des Projekts eines Chats; Bild-Aufträge den Stil
        studio.context.project_for = self.for_chat
        studio.jobs.project_style = self.store.style

    def for_chat(self, chat: dict[str, Any] | None) -> dict[str, Any] | None:
        return self.store.get((chat or {}).get("projekt_id"))

    def check_id(self, projekt_id: str | None) -> str | None:
        """None bleibt None; eine unbekannte Id ist ein Fehler (422)."""
        if not projekt_id:
            return None
        if self.store.get(projekt_id) is None:
            raise ProjektError(422, "Dieses Projekt gibt es nicht (mehr).")
        return projekt_id

    def counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for chat in self.studio.chats.list():
            pid = chat.get("projekt_id")
            if pid:
                out.setdefault(pid, {"chats": 0, "bilder": 0})["chats"] += 1
        for pid, n in self.studio.images.project_counts().items():
            out.setdefault(pid, {"chats": 0, "bilder": 0})["bilder"] = n
        return out

    def view(self, projekt: dict[str, Any], counts: dict[str, dict[str, int]] | None = None) -> dict[str, Any]:
        c = (counts if counts is not None else self.counts()).get(projekt["id"], {})
        return {**projekt, "chats": int(c.get("chats") or 0), "bilder": int(c.get("bilder") or 0)}

    async def assign(self, projekt_id: str | None, chat_ids: list[str], image_ids: list[str]) -> dict[str, Any]:
        """Chats und Bilder einem Projekt zuordnen (None: aus dem Projekt nehmen).

        Läuft auf der Event-Loop, nicht in einem Thread: Chat-Dateien schreibt auch eine
        laufende Antwort (update_message), und ChatStore.patch liest und schreibt die ganze
        Datei. In kleinen Häppchen, damit Antworten und Events dazwischen weiterlaufen."""
        chats_done = []
        for n, chat_id in enumerate(dict.fromkeys(chat_ids)):
            if n and n % ASSIGN_CHUNK == 0:
                await asyncio.sleep(0)
            if self.studio.chats.get(chat_id) is None:
                continue
            if self.studio.chats.patch(chat_id, {"projekt_id": projekt_id}) is not None:
                chats_done.append(chat_id)
        images: list[dict[str, Any]] = []
        ids = list(dict.fromkeys(image_ids))
        for i in range(0, len(ids), ASSIGN_CHUNK):
            if i:
                await asyncio.sleep(0)
            images.extend(self.studio.images.set_project(ids[i:i + ASSIGN_CHUNK], projekt_id))
        return {"chats": chats_done, "images": images}


def register(app: FastAPI, studio: "Studio") -> None:
    projekte: Projekte = studio.projekte

    @app.exception_handler(ProjektError)
    async def projekt_error(_request, exc: ProjektError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    def get_or_404(projekt_id: str) -> dict[str, Any]:
        projekt = projekte.store.get(projekt_id)
        if projekt is None:
            raise HTTPException(404, "Dieses Projekt gibt es nicht (mehr).")
        return projekt

    def changed(projekt_id: str) -> None:
        studio.bus.publish("projekt", {"id": projekt_id})

    @app.get("/api/projekte")
    async def list_projekte():
        counts = await asyncio.to_thread(projekte.counts)
        return {"projekte": [projekte.view(p, counts) for p in projekte.store.list()]}

    @app.post("/api/projekte", status_code=201)
    async def create_projekt(body: ProjektIn):
        projekt = projekte.store.create(body.model_dump())
        changed(projekt["id"])
        return projekte.view(projekt, {})

    @app.post("/api/projekte/zuordnen")
    async def assign_projekt(body: ZuordnenIn):
        pid = projekte.check_id(body.projekt_id)
        if not body.chat_ids and not body.image_ids:
            raise HTTPException(422, "Nichts zum Zuordnen.")
        result = await projekte.assign(pid, body.chat_ids, body.image_ids)
        if not result["chats"] and not result["images"]:
            raise HTTPException(404, "Keinen dieser Chats und keines dieser Bilder gibt es (noch).")
        for image in result["images"]:
            studio.bus.publish("image_changed", image)
        for chat_id in result["chats"]:
            studio.bus.publish("chat", {"id": chat_id, "projekt_id": pid})
        changed(pid or "")
        return {"projekt_id": pid, "chats": result["chats"], "images": [i["id"] for i in result["images"]]}

    @app.get("/api/projekte/{projekt_id}")
    async def get_projekt(projekt_id: str):
        projekt = get_or_404(projekt_id)
        counts = await asyncio.to_thread(projekte.counts)
        return projekte.view(projekt, counts)

    @app.patch("/api/projekte/{projekt_id}")
    async def patch_projekt(projekt_id: str, body: ProjektPatchIn):
        get_or_404(projekt_id)
        data = {k: getattr(body, k) for k in body.model_fields_set if getattr(body, k) is not None}
        if not data:
            raise HTTPException(422, "Nichts zu ändern.")
        projekt = projekte.store.update(projekt_id, data)
        if projekt is None:
            raise HTTPException(404, "Dieses Projekt gibt es nicht (mehr).")
        changed(projekt_id)
        counts = await asyncio.to_thread(projekte.counts)
        return projekte.view(projekt, counts)

    @app.delete("/api/projekte/{projekt_id}", status_code=204)
    async def delete_projekt(projekt_id: str):
        get_or_404(projekt_id)
        projekte.store.delete(projekt_id)
        changed(projekt_id)
        return Response(status_code=204)
