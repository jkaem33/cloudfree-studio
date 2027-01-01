"""Big ideas: images straight from the chat, and storyboards.

Images in the chat (tool "bild_erzeugen", see chat_tool.py):
- `Gross.image_tool()` gives Qwen the tool while the setting "bilder_im_chat" is on
  (default). Known characters are listed in the description.
- `Gross.order_chat_image()` creates an image from it.
  If foreign text is in the context (documents, knowledge), calls only become proposals:
  `POST /api/chats/{id}/auftraege` {message_id, index, aktion: bestellen|verwerfen|erneut}.
  The job carries `chat_id`; the answer in the chat carries `auftraege` (job cards).
- For the render Qwen is unloaded as for every image job (memory rule). Qwen is loaded
  again only when you continue writing in the chat; the history then shows the result.

Storyboard (storyboard.py):
- `GET /api/storyboards` · `POST /api/storyboards` {geschichte, anzahl, format, stil?, titel?,
  seed_modus?} creates one and lets Qwen plan · `GET /api/storyboards/{id}` ·
  `GET /api/storyboards/{id}/stream?after=` (SSE of the planning) · `POST …/stop` ·
  `POST …/planen` (plan again, optionally with a changed story) · `PATCH …` (title,
  format, style, seed, shot list) · `POST …/rendern` {shot_ids?, neuer_seed?} (all missing
  or the named shots as drafts) · `DELETE …` (to the Trash).
"""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt
from sse_starlette import EventSourceResponse

from . import chat_tool, enterprise, i18n
from .engine import SIZES
from .jobs import ACTIVE_STATES, CANCELLED, DONE, FAILED as JOB_FAILED, TERMINAL_STATES, WAITING, JobError
from .storyboard import (
    FAILED,
    MAX_SHOTS,
    PLAN_MAX_TOKENS,
    PLANNING,
    READY,
    STORY_MAX,
    StoryboardError,
    StoryboardStore,
    parse_plan,
    plan_messages,
    shot_prompt,
)

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio

log = logging.getLogger("studio.big_ideas")

SSE_PING_SECONDS = 15
SSE_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
i18n.register({
    "gross.interrupted_plan": {
        "en": "Cloudfree Studio was stopped while planning. Plan again.",
        "de": "Cloudfree Studio wurde während des Planens beendet. Plan neu.",
    },
    "gross.proposal_actions": {
        "en": "Allowed are “bestellen” (order), “verwerfen” (discard) and “erneut” (again).",
        "de": "Erlaubt sind „bestellen“, „verwerfen“ und „erneut“.",
    },
    "gross.chat_not_found": {"en": "Chat not found.", "de": "Chat nicht gefunden."},
    "gross.proposal_gone": {"en": "This proposal does not exist (anymore).", "de": "Diesen Vorschlag gibt es nicht (mehr)."},
    "gross.proposal_decided": {
        "en": "This image has already been ordered or discarded.",
        "de": "Dieses Bild ist schon bestellt oder verworfen.",
    },
    "gross.not_failed": {
        "en": "This image has neither failed nor been cancelled.",
        "de": "Dieses Bild ist weder fehlgeschlagen noch abgebrochen.",
    },
    "gross.still_planning": {
        "en": "This storyboard is still being planned.",
        "de": "Dieses Storyboard wird noch geplant.",
    },
    "gross.no_shots": {
        "en": "There are no scenes yet that could become images.",
        "de": "Es gibt noch keine Szenen, aus denen Bilder werden könnten.",
    },
    "gross.shot_gone": {"en": "This scene does not exist (anymore).", "de": "Diese Szene gibt es nicht (mehr)."},
    "gross.storyboard_not_found": {
        "en": "This storyboard does not exist (anymore).",
        "de": "Dieses Storyboard gibt es nicht (mehr).",
    },
    "gross.not_planning": {
        "en": "This storyboard is not being planned right now.",
        "de": "Dieses Storyboard wird gerade nicht geplant.",
    },
    "gross.already_planning": {
        "en": "This storyboard is already being planned.",
        "de": "Dieses Storyboard wird schon geplant.",
    },
})

# German text, kept for old imports; recover() uses the catalog
INTERRUPTED_PLAN = i18n.msg("gross.interrupted_plan", "de")
# Storyboard errors that are fixed catalog texts: view() shows them in the current language.
STORED_ERROR_KEYS = (
    "gross.interrupted_plan",
    "storyboard.no_list",
    "storyboard.no_shots",
    "assistant.storyboard_stopped",
    "assistant.storyboard_aborted",
)


class StoryboardIn(BaseModel):
    geschichte: str = Field(min_length=1, max_length=STORY_MAX + 500)
    anzahl: StrictInt | None = None
    format: str | None = Field(default=None, max_length=20)
    stil: str | None = Field(default=None, max_length=600)
    titel: str | None = Field(default=None, max_length=200)
    seed_modus: str | None = Field(default=None, max_length=10)


class ReplanIn(BaseModel):
    geschichte: str | None = Field(default=None, max_length=STORY_MAX + 500)
    anzahl: StrictInt | None = None
    format: str | None = Field(default=None, max_length=20)
    stil: str | None = Field(default=None, max_length=600)


class ShotIn(BaseModel):
    id: str | None = Field(default=None, max_length=20)
    titel: str = Field(default="", max_length=200)
    beschreibung: str = Field(default="", max_length=1000)
    prompt: str = Field(min_length=1, max_length=4000)


class StoryboardPatchIn(BaseModel):
    titel: str | None = Field(default=None, max_length=200)
    format: str | None = Field(default=None, max_length=20)
    stil: str | None = Field(default=None, max_length=600)
    seed_modus: str | None = Field(default=None, max_length=10)
    shots: list[ShotIn] | None = Field(default=None, max_length=MAX_SHOTS)


class AuftragAktionIn(BaseModel):
    message_id: str = Field(min_length=1, max_length=40)
    index: StrictInt = Field(ge=0, lt=chat_tool.MAX_CALLS)
    aktion: str = Field(max_length=20)


class RenderIn(BaseModel):
    shot_ids: list[str] | None = Field(default=None, max_length=MAX_SHOTS)
    neuer_seed: StrictBool = False


class Gross:
    def __init__(self, studio: "Studio") -> None:
        self.studio = studio
        self.storyboards = StoryboardStore(studio.settings.data_path("storyboards"))
        studio.assistant.image_tool = self.image_tool
        studio.assistant.order_image = self.order_chat_image
        studio.jobs.watchers.append(self.on_job)
        studio.chats.refresh = self.refresh_orders
        studio.context.no_image_model = self.no_image_model
        self.recover()

    # ---- Images in the chat -----------------------------------------------
    def image_tool(self) -> dict[str, Any] | None:
        ready = not self.no_image_model()
        if not self.studio.einstellungen.get("bilder_im_chat") or (ready and self.studio.jobs.engine_status.blocking("entwurf")):
            return None  # while the engine cannot run, the base instruction offers a prompt to copy (chat_context.py)
        try:
            names = [str(f["name"]) for f in self.studio.figuren.list()][:20]
        except OSError:
            names = []
        jobs = self.studio.jobs
        model = jobs.engine.describe("entwurf").get("model_name") if ready and hasattr(jobs.engine, "describe") else None
        return chat_tool.tool_spec(names, model, jobs.expected_seconds("entwurf", *SIZES[chat_tool.DEFAULT_FORMAT]), ready)

    def no_image_model(self) -> bool:
        engine = self.studio.jobs.engine
        return hasattr(engine, "capabilities") and engine.capabilities().get("reason") in ("model_missing", "engine_missing")

    def order_chat_image(self, chat_id: str, call: dict[str, Any]) -> dict[str, Any]:
        """One draft from the chat. A JobError (e.g. too many characters) becomes an error card. Without an image
        model nothing is queued: the card keeps the picture until there is one."""
        if self.no_image_model():
            return chat_tool.proposal(call, grund=chat_tool.NO_MODEL)
        fmt = call.get("format") or chat_tool.DEFAULT_FORMAT
        width, height = SIZES[fmt]
        base = {"job_id": None, "sheet": None, "prompt": call["prompt"], "format": fmt,
                "width": width, "height": height, "image_id": None, "error": None}
        try:
            chat = self.studio.chats.get(chat_id) or {}
            projekt = chat.get("projekt_id") if self.studio.projekte.store.get(chat.get("projekt_id")) else None
            job = self.studio.jobs.create(prompt=call["prompt"], preset="entwurf", width=width, height=height,
                                          origin={"chat_id": chat_id, **({"projekt_id": projekt} if projekt else {})})
        except JobError as exc:
            return {**base, "state": "fehler", "error": exc.detail}
        return {**base, "job_id": job["id"], "sheet": job["sheet"], "seed": job["seed"], "state": job["state"]}

    def decide_proposal(self, chat_id: str, message_id: str, index: int, aktion: str) -> dict[str, Any]:
        """Order or discard a proposed draft (card in the state "vorschlag", proposal), or make a failed or
        cancelled one again: the same card then shows the new picture."""
        if aktion not in ("bestellen", "verwerfen", "erneut"):
            raise HTTPException(422, i18n.msg("gross.proposal_actions"))
        chat = self.studio.chats.get(chat_id)
        if chat is None:
            raise HTTPException(404, i18n.msg("gross.chat_not_found"))
        msg = next((m for m in chat.get("messages") or [] if m.get("id") == message_id and m.get("role") == "assistant"), None)
        auftraege = msg.get("auftraege") if msg else None
        if not isinstance(auftraege, list) or index >= len(auftraege) or not isinstance(auftraege[index], dict):
            raise HTTPException(404, i18n.msg("gross.proposal_gone"))
        current = auftraege[index]
        failed = current.get("state") in (None, JOB_FAILED, CANCELLED)
        if aktion == "erneut" and not failed:
            raise HTTPException(409, i18n.msg("gross.not_failed"))
        if aktion != "erneut" and current.get("state") != chat_tool.PROPOSED:
            raise HTTPException(409, i18n.msg("gross.proposal_decided"))
        if aktion == "verwerfen":
            new = {**current, "state": chat_tool.DISCARDED}
        elif aktion == "erneut" and self.studio.jobs.get(current.get("job_id")):
            again = self.studio.jobs.retry(current["job_id"])
            new = {**current, **_card(again), "seed": again["seed"]}
        else:
            new = self.order_chat_image(chat_id, {"prompt": current.get("prompt") or "", "format": current.get("format")})
        out = [*auftraege]
        out[index] = new
        self.studio.chats.update_message(chat_id, message_id, {"auftraege": out})
        return new

    def refresh_orders(self, chat: dict[str, Any]) -> None:
        """Bring waiting image cards up to date whenever a chat is read.

        `on_job` writes only to the chat that ordered the image; a branch made meanwhile holds
        a copy of the card. The page, the exports and the model all read chats this way. A failed or cancelled
        card follows the picture that "Try again" or "Undo" made of it, wherever that was pressed.
        """
        for message in chat.get("messages") or []:
            for order in message.get("auftraege") or [] if isinstance(message, dict) else []:
                if not isinstance(order, dict) or not order.get("job_id") or order.get("state") == DONE:
                    continue
                job = self.studio.jobs.latest(order["job_id"])
                if job is not None:
                    order.update(_card(job))
                elif order.get("state") not in TERMINAL_STATES:  # the job list was cleaned up: the gallery still knows the image
                    image = next((m for m in self.studio.images.all() if m.get("job_id") == order["job_id"]), None)
                    if image:
                        order.update(state=DONE, image_id=image["id"], error=None)

    def on_job(self, job: dict[str, Any]) -> None:
        """Record the final state of a job in the chat card or storyboard shot."""
        if job.get("retry_of") and job.get("storyboard_id"):
            self._take_over(job)
        if job.get("state") not in TERMINAL_STATES:
            return
        if job.get("chat_id"):
            self._update_chat(str(job["chat_id"]), job)
        if job.get("storyboard_id"):
            self._update_storyboard(str(job["storyboard_id"]), job)

    def _update_chat(self, chat_id: str, job: dict[str, Any]) -> None:
        chat = self.studio.chats.get(chat_id)
        if chat is None:
            return
        for msg in chat.get("messages") or []:
            auftraege = msg.get("auftraege") if msg.get("role") == "assistant" else None
            if not isinstance(auftraege, list) or not msg.get("id"):
                continue
            if any(isinstance(a, dict) and a.get("job_id") == job["id"] for a in auftraege):
                # `get` has brought the card up to date (refresh_orders): keep that on disk
                self.studio.chats.update_message(chat_id, msg["id"], {"auftraege": auftraege})
                return

    def _take_over(self, job: dict[str, Any]) -> None:
        """A failed scene made again in the gallery is the same scene."""
        sb = self.storyboards.get(str(job["storyboard_id"]))
        shot = self.storyboards.find_shot(sb, job["retry_of"]) if sb is not None else None
        if shot is not None:
            shot.update(**_card(job), seed=job["seed"])
            self.storyboards.save(sb)

    def _update_storyboard(self, sb_id: str, job: dict[str, Any]) -> None:
        sb = self.storyboards.get(sb_id)
        if sb is None:
            return
        shot = self.storyboards.find_shot(sb, job["id"])
        if shot is None or shot.get("state") == job["state"]:
            return
        shot.update(state=job["state"], image_id=job.get("image_id"), error=job.get("error"), sheet=job.get("sheet"))
        self.storyboards.save(sb)

    # ---- Storyboard ------------------------------------------------------
    def recover(self) -> None:
        """At start: a storyboard that was still being planned at shutdown is no longer "plant"."""
        for sb in self.storyboards.list():
            if sb.get("state") == PLANNING:
                if sb.get("shots"):
                    self.storyboards.update(sb["id"], {"state": READY, "error": i18n.msg("gross.interrupted_plan")})
                else:
                    self.storyboards.update(sb["id"], {"state": FAILED, "error": i18n.msg("gross.interrupted_plan")})

    def view(self, sb: dict[str, Any]) -> dict[str, Any]:
        jobs = self.studio.jobs
        images = self.studio.images
        shots = []
        for i, shot in enumerate(sb.get("shots") or []):
            out = dict(shot)
            out["nummer"] = i + 1
            job = jobs.get(shot["job_id"]) if shot.get("job_id") else None
            if job is not None:
                out["state"] = job["state"]
                out["sheet"] = job.get("sheet")
                out["image_id"] = job.get("image_id") or shot.get("image_id")
                out["error"] = job.get("error")
            image = images.get(out["image_id"]) if out.get("image_id") else None
            out["image"] = images.decorate(image) if image else None
            drawn = (image.get("prompt_raw") or image.get("prompt")) if image else None
            out["veraltet"] = bool(drawn) and str(drawn).split() != shot_prompt(sb, shot).split()
            if out.get("image_id") and image is None and out.get("state") == "fertig":
                out["state"] = "weg"  # image is in the Trash or was deleted
            shots.append(out)
        view = {k: v for k, v in sb.items() if k != "shots"}
        # the error is stored in the language it was made in; show it in the current one
        view["error"] = i18n.retranslate(sb.get("error"), STORED_ERROR_KEYS)
        view["shots"] = shots
        view["planning"] = sb["id"] in self.studio.assistant.storyboard_runs
        view["group"] = group_id(sb)
        view["width"], view["height"] = SIZES.get(str(sb.get("format")), SIZES["breit"])
        return view

    def summary(self, sb: dict[str, Any]) -> dict[str, Any]:
        view = self.view(sb)
        cover = next((s["image"] for s in view["shots"] if s.get("image")), None)
        return {
            "id": sb["id"],
            "titel": sb.get("titel") or "Storyboard",
            "state": sb.get("state"),
            "format": sb.get("format"),
            "shots": len(view["shots"]),
            "fertig": sum(1 for s in view["shots"] if s.get("image")),
            "laufend": sum(1 for s in view["shots"] if s.get("state") in (WAITING, *ACTIVE_STATES)),
            "cover": cover.get("thumb_url") if cover else None,
            "planning": view["planning"],
            "updated_at": sb.get("updated_at"),
        }

    def start_planning(self, sb: dict[str, Any]) -> None:
        sb_id = sb["id"]
        store = self.storyboards

        def on_done(answer: str, stats: dict[str, Any]) -> dict[str, Any]:
            try:
                titel, shots = parse_plan(answer, str(sb.get("geschichte") or ""))
            except ValueError as exc:
                current = store.get(sb_id) or sb
                state = READY if current.get("shots") else FAILED
                updated = store.update(sb_id, {"state": state, "error": str(exc)})
                return {"storyboard": self.view(updated) if updated else None}
            current = store.get(sb_id) or sb
            # New plan: images of the old shots stay in the gallery, but not in the contact sheet
            old_images = [str(s["image_id"]) for s in current.get("shots") or [] if s.get("image_id")]
            old_images += [str(j["image_id"]) for s in current.get("shots") or []
                           if s.get("job_id") and (j := self.studio.jobs.get(s["job_id"])) and j.get("image_id")]
            if old_images:
                self.studio.images.drop_group(sorted(set(old_images)))
            changes: dict[str, Any] = {"state": READY, "error": None, "shots": shots}
            if titel and not current.get("titel_eigen"):
                changes["titel"] = titel
            updated = store.update(sb_id, changes)
            self.studio.bus.publish("storyboard", self.summary(updated) if updated else {"id": sb_id})
            return {"storyboard": self.view(updated) if updated else None}

        def on_fail(reason: str) -> None:
            current = store.get(sb_id)
            if current is None:
                return
            store.update(sb_id, {"state": READY if current.get("shots") else FAILED, "error": reason})
            self.studio.bus.publish("storyboard", {"id": sb_id})

        self.studio.assistant.start_storyboard(sb_id, plan_messages(sb), on_done, on_fail, PLAN_MAX_TOKENS)

    def render(self, sb: dict[str, Any], shot_ids: list[str] | None, new_seed: bool) -> dict[str, Any]:
        if sb.get("state") == PLANNING:
            raise StoryboardError(409, i18n.msg("gross.still_planning"))
        shots = sb.get("shots") or []
        if not shots:
            raise StoryboardError(409, i18n.msg("gross.no_shots"))
        jobs = self.studio.jobs
        width, height = SIZES.get(str(sb.get("format")), SIZES["breit"])
        if shot_ids is not None:
            wanted = set(shot_ids)
            unknown = wanted - {s["id"] for s in shots}
            if unknown:
                raise StoryboardError(404, i18n.msg("gross.shot_gone"))
            todo = [s for s in shots if s["id"] in wanted]
        else:
            # "Render all": whatever has no image yet and is not rendering right now
            todo = []
            for s in shots:
                job = jobs.get(s["job_id"]) if s.get("job_id") else None
                if job is not None and job["state"] in (WAITING, *ACTIVE_STATES):
                    continue
                image_id = (job.get("image_id") if job is not None else None) or s.get("image_id")
                if image_id and self.studio.images.get(image_id):
                    continue  # one in the Trash counts as missing, as on the page
                todo.append(s)
        started = 0
        for shot in todo:
            job = jobs.get(shot["job_id"]) if shot.get("job_id") else None
            if job is not None and job["state"] in (WAITING, *ACTIVE_STATES):
                continue  # rendering already
            index = shots.index(shot)
            if new_seed or sb.get("seed_modus") == "zufall":
                # explicit random seed: beats the fixed seed of an @character
                seed = secrets.randbelow(2**32)
            else:
                seed = int(sb.get("seed") or 0)
            old_image = (job.get("image_id") if job is not None else None) or shot.get("image_id")
            try:
                made = jobs.create(
                    prompt=shot_prompt(sb, shot), preset="entwurf", width=width, height=height, seed=seed,
                    group={"id": group_id(sb), "index": index + 1, "size": len(shots)},
                    origin={"storyboard_id": sb["id"], "shot_id": shot["id"]},
                )
            except JobError as exc:
                shot.update(job_id=None, image_id=None, sheet=None, state="fehler", error=exc.detail)
                continue
            if old_image:
                # the old image stays in the gallery, but no longer as shot n in the contact sheet
                self.studio.images.drop_group([str(old_image)])
            shot.update(job_id=made["id"], image_id=None, sheet=made["sheet"], state=made["state"], error=None,
                        seed=made["seed"])
            started += 1
        sb["gerendert_at"] = sb.get("gerendert_at") or (None if not started else _now())
        return {"storyboard": self.storyboards.save(sb), "gestartet": started}


def _card(job: dict[str, Any]) -> dict[str, Any]:
    """What a card in a chat or a scene remembers of its job."""
    return {"job_id": job["id"], "sheet": job.get("sheet"), "state": job["state"], "image_id": job.get("image_id"),
            "error": job.get("error")}


def group_id(sb: dict[str, Any]) -> str:
    """A storyboard is a group in the gallery (contact sheet: `gruppe=`), shot n = n/N."""
    return "g-" + str(sb["id"]).removeprefix("sb-")


def _now() -> str:
    from .storage import now_iso

    return now_iso()


def register(app: FastAPI, studio: "Studio") -> None:
    gross: Gross = studio.gross

    @app.exception_handler(StoryboardError)
    async def storyboard_error(_request, exc: StoryboardError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    def get_or_404(sb_id: str) -> dict[str, Any]:
        sb = gross.storyboards.get(sb_id)
        if sb is None:
            raise HTTPException(404, i18n.msg("gross.storyboard_not_found"))
        return sb

    @app.post("/api/chats/{chat_id}/auftraege")
    async def decide_chat_proposal(chat_id: str, body: AuftragAktionIn):
        """A proposed draft from the chat: order or discard it."""
        if body.aktion != "verwerfen" and not enterprise.tool_allowed("chat_image"):
            raise HTTPException(403, i18n.msg(enterprise.denied()))
        return {"auftrag": gross.decide_proposal(chat_id, body.message_id, body.index, body.aktion)}

    @app.get("/api/storyboards")
    async def list_storyboards():
        return {"storyboards": [gross.summary(sb) for sb in gross.storyboards.list()]}

    @app.post("/api/storyboards", status_code=201)
    async def create_storyboard(body: StoryboardIn):
        data = body.model_dump(exclude_none=True)
        sb = gross.storyboards.create(data)
        if data.get("titel"):
            sb = gross.storyboards.update(sb["id"], {"titel_eigen": True}) or sb
        gross.start_planning(sb)
        return gross.view(sb)

    @app.get("/api/storyboards/{sb_id}")
    async def get_storyboard(sb_id: str):
        return gross.view(get_or_404(sb_id))

    @app.get("/api/storyboards/{sb_id}/stream")
    async def storyboard_stream(sb_id: str, after: int = Query(default=0, ge=0)):
        get_or_404(sb_id)
        run = studio.assistant.storyboard_runs.get(sb_id)
        if run is None:
            raise HTTPException(404, i18n.msg("gross.not_planning"))
        return EventSourceResponse(
            studio.assistant.stream(run, stop_on_disconnect=False, after=after),
            ping=SSE_PING_SECONDS,
            headers=SSE_HEADERS,
        )

    @app.post("/api/storyboards/{sb_id}/stop")
    async def stop_storyboard(sb_id: str):
        get_or_404(sb_id)
        if not studio.assistant.stop_storyboard(sb_id):
            raise HTTPException(409, i18n.msg("gross.not_planning"))
        return gross.view(get_or_404(sb_id))

    @app.post("/api/storyboards/{sb_id}/planen")
    async def replan_storyboard(sb_id: str, body: ReplanIn):
        sb = get_or_404(sb_id)
        if sb_id in studio.assistant.storyboard_runs or sb.get("state") == PLANNING:
            raise HTTPException(409, i18n.msg("gross.already_planning"))
        fields = gross.storyboards.check_input(body.model_dump(exclude_none=True), partial=True)
        sb = gross.storyboards.update(sb_id, {**fields, "state": PLANNING, "error": None}) or sb
        try:
            gross.start_planning(sb)
        except Exception:
            gross.storyboards.update(sb_id, {"state": READY if sb.get("shots") else FAILED})
            raise
        return gross.view(sb)

    @app.patch("/api/storyboards/{sb_id}")
    async def patch_storyboard(sb_id: str, body: StoryboardPatchIn):
        get_or_404(sb_id)
        data: dict[str, Any] = {k: getattr(body, k) for k in body.model_fields_set}
        if "shots" in data and data["shots"] is not None:
            data["shots"] = [s.model_dump() for s in body.shots or []]
        sb = gross.storyboards.edit(sb_id, data)
        if sb is None:
            raise HTTPException(404, i18n.msg("gross.storyboard_not_found"))
        if "titel" in data:
            sb = gross.storyboards.update(sb_id, {"titel_eigen": True}) or sb
        return gross.view(sb)

    @app.post("/api/storyboards/{sb_id}/rendern")
    async def render_storyboard(sb_id: str, body: RenderIn):
        sb = get_or_404(sb_id)
        result = gross.render(sb, body.shot_ids, body.neuer_seed)
        return {"storyboard": gross.view(result["storyboard"]), "gestartet": result["gestartet"]}

    @app.delete("/api/storyboards/{sb_id}", status_code=204)
    async def delete_storyboard(sb_id: str):
        get_or_404(sb_id)
        studio.assistant.stop_storyboard(sb_id)
        gross.storyboards.delete(sb_id)
        return Response(status_code=204)
